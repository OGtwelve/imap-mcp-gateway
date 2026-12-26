from urllib.parse import parse_qs, urlparse

import pytest
from conftest import BASE, PASSWORD, REDIRECT

from mail_mcp.auth import REFRESH_GRACE, create_credentials, totp


def test_totp_matches_rfc_6238_vector():
    assert totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30) == "287082"


def test_metadata_is_consistent(h):
    server = h.http.get("/.well-known/oauth-authorization-server").json()
    resource = h.http.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == f"{BASE}/mcp"
    assert resource["authorization_servers"] == [server["issuer"]]
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert "registration_endpoint" not in server


def test_mcp_requires_a_token_and_points_to_metadata(h):
    response = h.rpc("tools/list")
    assert response.status_code == 401
    assert "/.well-known/oauth-protected-resource/mcp" in response.headers["www-authenticate"]
    assert h.rpc("tools/list", token="nonsense").status_code == 401


def test_full_flow(h):
    response = h.login()
    location = urlparse(response.headers["location"])
    assert response.status_code == 303 and response.headers["location"].startswith(REDIRECT + "?")
    query = parse_qs(location.query)
    assert query["state"] == ["st"]
    tokens = h.exchange(query["code"][0]).json()
    assert h.rpc("tools/list", token=tokens["access_token"]).status_code == 200
    assert h.exchange(query["code"][0]).status_code == 400, "a code works once"


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/cb",
        "https://chatgpt.com.evil.example/connector/oauth/a",
        "https://chatgpt.com/other",
        "https://chatgpt.com/connector/oauth/a/../../x",
        "http://chatgpt.com/connector/oauth/a",
        "https://chatgpt.com/connector/oauth/a?next=https://evil.example",
        None,
    ],
)
def test_foreign_callbacks_are_refused_without_redirect(h, uri):
    response = h.authorize(redirect_uri=uri)
    assert response.status_code == 400 and "location" not in response.headers


@pytest.mark.parametrize("resource", [None, "https://other.example/mcp"])
def test_wrong_resource_is_refused(h, resource):
    assert "error=invalid_request" in h.authorize(resource=resource).headers["location"]


def test_unknown_client_and_bad_secret_and_bad_verifier(h):
    assert h.authorize(client_id="someone").status_code == 400
    code = parse_qs(urlparse(h.login().headers["location"]).query)["code"][0]
    assert h.exchange(code, client_secret="wrong").status_code == 401
    assert h.exchange(code, code_verifier="x" * 64).status_code == 400


def test_registration_is_closed(h):
    assert h.http.post("/register", json={"redirect_uris": [REDIRECT]}).status_code == 404


def test_wrong_password_or_code(h):
    path = h.login_path()
    assert h.login(path, password="wrong").status_code == 401
    assert h.login(path, code="000000").status_code == 401
    assert h.login(path).status_code == 303
    assert h.login(path).status_code == 400, "a login link works once"


def test_dynamic_code_cannot_be_replayed(h):
    code = h.code_now()
    assert h.login(h.login_path(), code=code).status_code == 303
    assert h.login(h.login_path(), code=code).status_code == 401


def test_lockout_blocks_even_the_right_password_then_ends(h):
    path = h.login_path()
    for _ in range(5):
        assert h.login(path, password="wrong").status_code == 401
    assert h.login(path).status_code == 429
    h.clock.now += 901
    assert h.login(h.login_path()).status_code == 303


def test_access_token_expires_and_refresh_works(h):
    tokens = h.tokens()
    h.clock.now += 3601
    assert h.rpc("tools/list", token=tokens["access_token"]).status_code == 401
    fresh = h.refresh(tokens["refresh_token"]).json()
    assert h.rpc("tools/list", token=fresh["access_token"]).status_code == 200


def test_refresh_retry_is_tolerated_but_late_reuse_revokes_everything(h):
    first = h.tokens()
    second = h.refresh(first["refresh_token"]).json()
    assert h.refresh(first["refresh_token"]).status_code == 200, "retry after a lost response"
    h.clock.now += REFRESH_GRACE + 1
    assert h.refresh(first["refresh_token"]).status_code == 400
    assert h.rpc("tools/list", token=second["access_token"]).status_code == 401
    assert h.refresh(second["refresh_token"]).status_code == 400


def test_revoke_all(h):
    tokens = h.tokens()
    h.provider.revoke_all()
    assert h.rpc("tools/list", token=tokens["access_token"]).status_code == 401


def test_nothing_usable_is_stored(h, tmp_path):
    tokens = h.tokens()
    stored = b"".join(p.read_bytes() for p in tmp_path.glob("auth.sqlite3*"))
    assert tokens["access_token"].encode() not in stored
    assert tokens["refresh_token"].encode() not in stored
    assert PASSWORD not in (tmp_path / "credentials.json").read_text()
    for path in (tmp_path / "credentials.json", tmp_path / "auth.sqlite3"):
        assert path.stat().st_mode & 0o077 == 0


def test_credentials_are_never_overwritten(tmp_path):
    create_credentials(tmp_path / "c.json", PASSWORD)
    with pytest.raises(FileExistsError):
        create_credentials(tmp_path / "c.json", PASSWORD)
    with pytest.raises(ValueError):
        create_credentials(tmp_path / "d.json", "short")


def test_login_page_is_locked_down(h):
    page = h.http.get(h.login_path())
    assert page.status_code == 200 and "owner@example.com" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert h.http.get("/login?req=<script>").status_code == 400


def test_login_page_language(h):
    path = h.login_path()
    assert "Allow access" in h.http.get(path).text
    assert "允许访问" in h.http.get(path, headers={"Accept-Language": "zh-CN,zh;q=0.9"}).text
