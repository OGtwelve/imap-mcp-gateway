"""Single-owner OAuth authorization server storage and login checks.

The MCP SDK implements the protocol (PKCE, redirect matching, client authentication, expiry).
This module supplies one pre-registered client, the owner's login, and hashed token storage.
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
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

SCOPES = ["mail.read", "mail.draft"]
SUBJECT = "owner"
LOGIN_TTL = 600
CODE_TTL = 120
ACCESS_TTL = 3600
REFRESH_TTL = 60 * 24 * 3600
# A lost response on a slow link makes ChatGPT retry the old refresh token. Accept that briefly.
REFRESH_GRACE = 120
MAX_FAILURES = 5
FAILURE_WINDOW = 900

_REDIRECT = re.compile(
    r"https://chatgpt\.com/(?:connector/oauth/[A-Za-z0-9_-]{1,200}|connector_platform_oauth_redirect)"
)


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
        "client_id": f"chatgpt-{secrets.token_hex(8)}",
        "client_secret": secrets.token_urlsafe(32),
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    return data


# --- OAuth client --------------------------------------------------------------------------------


class ChatGPTClient(OAuthClientInformationFull):
    """ChatGPT's callback contains an ID that is unknown until the plugin is created."""

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        if redirect_uri is None or not _REDIRECT.fullmatch(str(redirect_uri)):
            raise InvalidRedirectUriError("redirect_uri is not a ChatGPT callback")
        return redirect_uri


# --- provider ------------------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS grants (
  hash TEXT PRIMARY KEY, kind TEXT NOT NULL, family TEXT NOT NULL,
  body TEXT NOT NULL, expires REAL NOT NULL, rotated REAL
);
CREATE TABLE IF NOT EXISTS totp_used (counter INTEGER PRIMARY KEY);
"""


class LoginRefused(Exception):
    def __init__(self, reason: str, status: int):
        super().__init__(reason)
        self.status = status


class OwnerProvider:
    def __init__(self, state_dir: Path, resource: str, login_url: str, clock: Callable[[], float] = time.time):
        self._secrets = json.loads((state_dir / "credentials.json").read_text())
        self._resource = resource
        self._login_url = login_url
        self._now = clock
        self._failures: list[float] = []
        path = state_dir / "auth.sqlite3"
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self._client = ChatGPTClient(
            client_id=self._secrets["client_id"],
            client_secret=self._secrets["client_secret"],
            client_name="ChatGPT",
            redirect_uris=[AnyUrl("https://chatgpt.com/connector_platform_oauth_redirect")],
            token_endpoint_auth_method="client_secret_post",  # noqa: S106
            grant_types=["authorization_code", "refresh_token"],
            scope=" ".join(SCOPES),
        )

    # storage: only hashes of codes and tokens are written

    def _put(self, kind: str, family: str, body: str, ttl: int) -> str:
        self._db.execute("DELETE FROM grants WHERE expires < ?", (self._now(),))
        value = secrets.token_urlsafe(32)
        self._db.execute(
            "INSERT INTO grants VALUES (?,?,?,?,?,NULL)", (_digest(value), kind, family, body, self._now() + ttl)
        )
        return value

    def _get(self, kind: str, value: str) -> tuple[str, str, float | None] | None:
        return self._db.execute(
            "SELECT family, body, rotated FROM grants WHERE hash=? AND kind=? AND expires>=?",
            (_digest(value), kind, self._now()),
        ).fetchone()

    def _take(self, kind: str, value: str) -> str | None:
        """Read and delete in one statement, so a value can be used once."""
        row = self._db.execute(
            "DELETE FROM grants WHERE hash=? AND kind=? AND expires>=? RETURNING body",
            (_digest(value), kind, self._now()),
        ).fetchone()
        return row[0] if row else None

    def revoke_all(self) -> None:
        self._db.execute("DELETE FROM grants")

    # login

    def pending(self, request_id: str) -> AuthorizationParams | None:
        row = self._get("login", request_id)
        return AuthorizationParams.model_validate_json(row[1]) if row else None

    def login(self, request_id: str, password: str, code: str) -> str:
        """Check the owner's credentials and return the ChatGPT callback URL."""
        now = self._now()
        self._failures = [t for t in self._failures if t > now - FAILURE_WINDOW]
        if len(self._failures) >= MAX_FAILURES:
            raise LoginRefused("locked", 429)
        if self.pending(request_id) is None:
            raise LoginRefused("expired", 400)
        expected = self._secrets["password"]
        password_ok = hmac.compare_digest(hash_password(password, bytes.fromhex(self._secrets["salt"])), expected)
        counter = self._match_totp(code, now)
        if not password_ok or counter is None or not self._claim_totp(counter):
            self._failures.append(now)
            raise LoginRefused("wrong", 401)
        body = self._take("login", request_id)
        if body is None:
            raise LoginRefused("expired", 400)
        params = AuthorizationParams.model_validate_json(body)
        auth_code = self._put("code", secrets.token_hex(16), body, CODE_TTL)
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
        return self._client if hmac.compare_digest(client_id.encode(), self._client.client_id.encode()) else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise NotImplementedError("dynamic client registration is disabled")

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if (params.resource or "").rstrip("/") != self._resource:
            raise AuthorizeError("invalid_request", "resource must be this MCP server")
        params = params.model_copy(update={"resource": self._resource, "scopes": params.scopes or SCOPES})
        return f"{self._login_url}?req={self._put('login', '', params.model_dump_json(), LOGIN_TTL)}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = self._get("code", authorization_code)
        if row is None:
            return None
        params = AuthorizationParams.model_validate_json(row[1])
        return AuthorizationCode(
            code=authorization_code,
            scopes=params.scopes or [],
            expires_at=self._now() + CODE_TTL,  # expiry is already enforced by _get
            client_id=client.client_id,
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
        return self._issue(secrets.token_hex(16), authorization_code.scopes, authorization_code.scopes)

    def _issue(self, family: str, scopes: list[str], refresh_scopes: list[str]) -> OAuthToken:
        access = self._put("access", family, json.dumps(scopes), ACCESS_TTL)
        refresh = self._put("refresh", family, json.dumps(refresh_scopes), REFRESH_TTL)
        return OAuthToken(
            access_token=access, refresh_token=refresh, expires_in=ACCESS_TTL, scope=" ".join(scopes)
        )

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._get("refresh", refresh_token)
        if row is None:
            return None
        family, body, rotated = row
        if rotated is not None and self._now() - rotated > REFRESH_GRACE:
            # A long-replaced token came back: treat the whole login as stolen.
            self._db.execute("DELETE FROM grants WHERE family=?", (family,))
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=json.loads(body),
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
            "UPDATE grants SET rotated=COALESCE(rotated, ?) WHERE hash=?",
            (self._now(), _digest(refresh_token.token)),
        )
        return self._issue(row[0], scopes, refresh_token.scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._get("access", token)
        if row is None:
            return None
        return AccessToken(
            token=token,
            client_id=self._client.client_id,
            scopes=json.loads(row[1]),
            resource=self._resource,
            subject=SUBJECT,
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self._db.execute(
            "DELETE FROM grants WHERE family=(SELECT family FROM grants WHERE hash=?)", (_digest(token.token),)
        )
