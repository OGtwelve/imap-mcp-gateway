import base64
import hashlib
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from mail_mcp.auth import OwnerProvider, create_credentials, totp
from mail_mcp.config import load
from mail_mcp.engine import FakeEngine
from mail_mcp.server import build_app

BASE = "https://mail.example.com"
CLIENT = "https://chatgpt.com/oauth/abc_123-X/client.json"
REDIRECT = "https://chatgpt.com/connector/oauth/abc_123-X"
OTHER = {
    "client_id": "https://chatgpt.com/oauth/other/client.json",
    "redirect_uri": "https://chatgpt.com/connector/oauth/other",
}
PASSWORD = "correct horse battery"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


@dataclass
class Harness:
    http: TestClient
    engine: FakeEngine
    provider: OwnerProvider
    creds: dict
    clock: SimpleNamespace
    ids: list = field(default_factory=lambda: [0])

    def published_scopes(self):
        """A client asks for the scopes that the protected resource metadata lists."""
        return self.http.get("/.well-known/oauth-protected-resource/mcp").json()["scopes_supported"]

    def authorize(self, **override):
        query = {
            "scope": " ".join(self.published_scopes()),
            "response_type": "code",
            "client_id": CLIENT,
            "redirect_uri": REDIRECT,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "st",
            "resource": f"{BASE}/mcp",
        } | override
        return self.http.get("/authorize", params={k: v for k, v in query.items() if v is not None})

    def login_path(self, **override):
        location = urlparse(self.authorize(**override).headers["location"])
        return f"{location.path}?{location.query}"

    def code_now(self):
        self.clock.now += 30  # each code works once
        return totp(self.creds["totp_secret"], int(self.clock.now) // 30)

    def login(self, path=None, password=PASSWORD, code=None):
        path = path or self.login_path()
        return self.http.post(path, data={"password": password, "code": code or self.code_now()})

    def exchange(self, code, **override):
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER,
            "client_id": CLIENT,
        } | override
        return self.http.post("/token", data=form)

    def refresh(self, token):
        return self.exchange(None, grant_type="refresh_token", refresh_token=token)

    def tokens(self, **override):
        response = self.login(self.login_path(**override))
        code = parse_qs(urlparse(response.headers["location"]).query)["code"][0]
        return self.exchange(code).json()

    def rpc(self, method, params=None, token=None, headers=None):
        self.ids[0] += 1
        base = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if token:
            base["Authorization"] = f"Bearer {token}"
        body = {"jsonrpc": "2.0", "id": self.ids[0], "method": method, "params": params or {}}
        return self.http.post("/mcp", json=body, headers=base | (headers or {}))

    def tool(self, name, args, token):
        return self.rpc("tools/call", {"name": name, "arguments": args}, token).json()["result"]


@pytest.fixture
def h(tmp_path, request):
    with harness(tmp_path, getattr(request, "param", 'readable_folders = ["INBOX"]')) as made:
        yield made


@contextmanager
def harness(tmp_path, folders='readable_folders = ["INBOX"]', settings="", post=None):
    (tmp_path / "config.toml").write_text(
        f'public_url = "{BASE}"\nstate_dir = "{tmp_path}"\nengine = "fake"\n{settings}\n'
        '[accounts.main]\naddress = "owner@example.com"\n'
        f'{folders}\n'
    )
    config = load(tmp_path / "config.toml")
    creds = create_credentials(tmp_path / "credentials.json", PASSWORD)
    clock = SimpleNamespace(now=time.time())
    provider = OwnerProvider(tmp_path, config.resource, f"{BASE}/login", config.scopes, lambda: clock.now)
    engine = FakeEngine()
    with TestClient(build_app(config, engine, provider, post), base_url=BASE, follow_redirects=False) as http:
        yield Harness(http, engine, provider, creds, clock)


def dumps(value):
    return json.dumps(value, ensure_ascii=False)
