"""Single-owner OAuth authorization server storage and login checks.

The MCP SDK implements the protocol (PKCE, redirect matching, client authentication, expiry).
This module recognizes ChatGPT, checks the owner's login, and stores tokens as hashes.

ChatGPT identifies itself with a Client ID Metadata Document: its client_id is a chatgpt.com URL that names one
connection. The usual next step is to download that URL. This server matches its fixed form instead, because it may
run where chatgpt.com is unreachable. The first connection the owner logs in to is then the only one accepted.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import time
from collections.abc import Callable
from pathlib import Path

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

SUBJECT = "owner"
LOGIN_TTL = 600
CODE_TTL = 120
ACCESS_TTL = 3600
REFRESH_TTL = 60 * 24 * 3600
# A lost response on a slow link makes ChatGPT retry the old refresh token. Accept that briefly.
REFRESH_GRACE = 120
MAX_FAILURES = 5
FAILURE_WINDOW = 900

_CLIENT_ID = re.compile(r"https://chatgpt\.com/oauth/([A-Za-z0-9_-]{1,200})/client\.json")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# --- owner credentials ---------------------------------------------------------------------------


def hash_password(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26).hex()


def totp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret)
    mac = hmac.digest(key, struct.pack(">Q", counter), "sha1")
    offset = mac[-1] & 0x0F
    return f"{(struct.unpack('>I', mac[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def create_credentials(path: Path, password: str) -> dict[str, str]:
    """Write a new credential file and return it. Refuses to replace an existing one."""
    if len(password) < 12:
        raise ValueError("password must have at least 12 characters")
    salt = secrets.token_bytes(16)
    data = {
        "salt": salt.hex(),
        "password": hash_password(password, salt),
        "totp_secret": base64.b32encode(secrets.token_bytes(20)).decode(),
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    return data


# --- OAuth client --------------------------------------------------------------------------------


def chatgpt_client(client_id: str, scopes: list[str]) -> OAuthClientInformationFull | None:
    """Describe the ChatGPT connection named by client_id, which may only use its own callback."""
    match = _CLIENT_ID.fullmatch(client_id)
    if match is None:
        return None
    return OAuthClientInformationFull(
        client_id=client_id,
        client_name="ChatGPT",
        redirect_uris=[AnyUrl(f"https://chatgpt.com/connector/oauth/{match[1]}")],
        token_endpoint_auth_method="none",  # noqa: S106
        grant_types=["authorization_code", "refresh_token"],
        scope=" ".join(scopes),
    )


# --- provider ------------------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tokens (
  hash TEXT PRIMARY KEY, kind TEXT NOT NULL, family TEXT NOT NULL, client TEXT NOT NULL,
  body TEXT NOT NULL, expires REAL NOT NULL, rotated REAL
);
CREATE TABLE IF NOT EXISTS paired (id INTEGER PRIMARY KEY CHECK (id = 1), client TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS totp_used (counter INTEGER PRIMARY KEY);
"""


class LoginRefused(Exception):
    def __init__(self, reason: str, status: int):
        super().__init__(reason)
        self.status = status


class OwnerProvider:
    def __init__(
        self,
        state_dir: Path,
        resource: str,
        login_url: str,
        scopes: list[str],
        clock: Callable[[], float] = time.time,
    ):
        self._secrets = json.loads((state_dir / "credentials.json").read_text())
        self._resource = resource
        self._login_url = login_url
        self._scopes = scopes
        self._now = clock
        self._failures: list[float] = []
        path = state_dir / "auth.sqlite3"
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    # storage: only hashes of codes and tokens are written

    def _put(self, kind: str, family: str, client: str, body: str, ttl: int) -> str:
        self._db.execute("DELETE FROM tokens WHERE expires < ?", (self._now(),))
        value = secrets.token_urlsafe(32)
        self._db.execute(
            "INSERT INTO tokens VALUES (?,?,?,?,?,?,NULL)",
            (_digest(value), kind, family, client, body, self._now() + ttl),
        )
        return value

    def _get(self, kind: str, value: str) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT family, client, body, rotated FROM tokens WHERE hash=? AND kind=? AND expires>=?",
            (_digest(value), kind, self._now()),
        ).fetchone()

    def _take(self, kind: str, value: str) -> sqlite3.Row | None:
        """Read and delete in one statement, so a value can be used once."""
        return self._db.execute(
            "DELETE FROM tokens WHERE hash=? AND kind=? AND expires>=? RETURNING client, body",
            (_digest(value), kind, self._now()),
        ).fetchone()

    def _accepts(self, client_id: str) -> bool:
        row = self._db.execute("SELECT client FROM paired").fetchone()
        return row is None or row["client"] == client_id

    def revoke_all(self) -> None:
        """Forget every login and the paired connection, so that a new connection can take its place."""
        self._db.execute("DELETE FROM tokens")
        self._db.execute("DELETE FROM paired")

    # login

    def pending(self, request_id: str) -> bool:
        row = self._get("login", request_id)
        return row is not None and self._accepts(row["client"])

    def requested(self, request_id: str) -> list[str]:
        """What a pending login would grant."""
        row = self._get("login", request_id)
        return AuthorizationParams.model_validate_json(row["body"]).scopes or [] if row else []

    def login(self, request_id: str, password: str, code: str) -> str:
        """Check the owner's credentials and return the ChatGPT callback URL."""
        now = self._now()
        self._failures = [t for t in self._failures if t > now - FAILURE_WINDOW]
        if len(self._failures) >= MAX_FAILURES:
            raise LoginRefused("locked", 429)
        if not self.pending(request_id):
            raise LoginRefused("expired", 400)
        expected = self._secrets["password"]
        password_ok = hmac.compare_digest(hash_password(password, bytes.fromhex(self._secrets["salt"])), expected)
        counter = self._match_totp(code, now)
        if not password_ok or counter is None or not self._claim_totp(counter):
            self._failures.append(now)
            raise LoginRefused("wrong", 401)
        request = self._take("login", request_id)
        if request is None:
            raise LoginRefused("expired", 400)
        self._db.execute("INSERT OR IGNORE INTO paired VALUES (1, ?)", (request["client"],))
        params = AuthorizationParams.model_validate_json(request["body"])
        auth_code = self._put("code", "", request["client"], request["body"], CODE_TTL)
        return construct_redirect_uri(str(params.redirect_uri), code=auth_code, state=params.state)

    def _match_totp(self, code: str, now: float) -> int | None:
        current = int(now) // 30
        matches = [
            c for c in (current - 1, current, current + 1)
            if hmac.compare_digest(totp(self._secrets["totp_secret"], c).encode(), code.encode())
        ]
        return matches[0] if matches else None

    def _claim_totp(self, counter: int) -> bool:
        self._db.execute("DELETE FROM totp_used WHERE counter < ?", (counter - 10,))
        return self._db.execute("INSERT OR IGNORE INTO totp_used VALUES (?)", (counter,)).rowcount == 1

    # OAuthAuthorizationServerProvider

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return chatgpt_client(client_id, self._scopes) if self._accepts(client_id) else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise NotImplementedError("dynamic client registration is disabled")

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if (params.resource or "").rstrip("/") != self._resource:
            raise AuthorizeError("invalid_request", "resource must be this MCP server")
        params = params.model_copy(update={"resource": self._resource, "scopes": params.scopes or self._scopes})
        return f"{self._login_url}?req={self._put('login', '', client.client_id, params.model_dump_json(), LOGIN_TTL)}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = self._get("code", authorization_code)
        if row is None:
            return None
        params = AuthorizationParams.model_validate_json(row["body"])
        return AuthorizationCode(
            code=authorization_code,
            scopes=params.scopes or [],
            expires_at=self._now() + CODE_TTL,  # expiry is already enforced by _get
            client_id=row["client"],  # the SDK refuses a code or token that belongs to another client
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=SUBJECT,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if self._take("code", authorization_code.code) is None:
            raise TokenError("invalid_grant", "authorization code was already used")
        scopes = authorization_code.scopes
        return self._issue(secrets.token_hex(16), authorization_code.client_id, scopes, scopes)

    def _issue(self, family: str, client: str, scopes: list[str], refresh_scopes: list[str]) -> OAuthToken:
        access = self._put("access", family, client, json.dumps(scopes), ACCESS_TTL)
        refresh = self._put("refresh", family, client, json.dumps(refresh_scopes), REFRESH_TTL)
        return OAuthToken(
            access_token=access, refresh_token=refresh, expires_in=ACCESS_TTL, scope=" ".join(scopes)
        )

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._get("refresh", refresh_token)
        if row is None:
            return None
        if row["rotated"] is not None and self._now() - row["rotated"] > REFRESH_GRACE:
            # A long-replaced token came back: treat the whole login as stolen.
            self._db.execute("DELETE FROM tokens WHERE family=?", (row["family"],))
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row["client"],
            scopes=json.loads(row["body"]),
            resource=self._resource,
            subject=SUBJECT,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        row = self._get("refresh", refresh_token.token)
        if row is None:
            raise TokenError("invalid_grant", "refresh token does not exist")
        self._db.execute(
            "UPDATE tokens SET rotated=COALESCE(rotated, ?) WHERE hash=?",
            (self._now(), _digest(refresh_token.token)),
        )
        # Only the login page can add a permission, so a renewed token gets at most what was approved there.
        granted = [s for s in scopes if s in refresh_token.scopes]
        return self._issue(row["family"], row["client"], granted, refresh_token.scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._get("access", token)
        if row is None:
            return None
        return AccessToken(
            token=token,
            client_id=row["client"],
            scopes=json.loads(row["body"]),
            resource=self._resource,
            subject=SUBJECT,
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self._db.execute(
            "DELETE FROM tokens WHERE family=(SELECT family FROM tokens WHERE hash=?)", (_digest(token.token),)
        )
