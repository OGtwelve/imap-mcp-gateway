import json
from urllib.parse import parse_qs, urlparse

import pytest
from conftest import BASE, OTHER, PASSWORD, REDIRECT

from mail_mcp.auth import REFRESH_GRACE, create_credentials, totp


def test_totp_matches_rfc_6238_vector():
    assert totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30) == "287082"


def test_metadata_is_consistent(h):
    server = h.http.get("/.well-known/oauth-authorization-server").json()
    resource = h.http.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == f"{BASE}/mcp"
    assert resource["authorization_servers"] == [server["issuer"]]
    assert resource["scopes_supported"] == server["scopes_supported"] == ["mail.read", "mail.draft"]
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["client_id_metadata_document_supported"] is True
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    # Advertising these would make ChatGPT register, or use an ID that all connections share.
    assert "registration_endpoint" not in server
    assert "authorization_response_iss_parameter_supported" not in server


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
        "https://chatgpt.com/connector/oauth/abc_123-X?next=https://evil.example",
        "https://chatgpt.com/connector/oauth/other",
        "https://chatgpt.com/connector_platform_oauth_redirect",
    ],
)
def test_foreign_callbacks_are_refused_without_redirect(h, uri):
    response = h.authorize(redirect_uri=uri)
    assert response.status_code == 400 and "location" not in response.headers


@pytest.mark.parametrize("resource", [None, "https://other.example/mcp"])
def test_wrong_resource_is_refused(h, resource):
    assert "error=invalid_request" in h.authorize(resource=resource).headers["location"]


@pytest.mark.parametrize(
    "client_id",
    [
        "someone",
        "https://evil.example/oauth/abc_123-X/client.json",
        "https://chatgpt.com.evil.example/oauth/abc_123-X/client.json",
        "https://chatgpt.com/oauth/a/../b/client.json",
        "https://chatgpt.com/oauth/abc_123-X/client.json?x=1",
        "https://chatgpt.com/oauth/abc_123-X/client.json\n",
        "https://chatgpt.com/oauth/client.json",
    ],
)
def test_only_a_chatgpt_connection_is_a_client(h, client_id):
    response = h.authorize(client_id=client_id)
    assert response.status_code == 400 and "location" not in response.headers


def test_bad_verifier(h):
    code = parse_qs(urlparse(h.login().headers["location"]).query)["code"][0]
    assert h.exchange(code, code_verifier="x" * 64).status_code == 400
    assert h.exchange(code, code_verifier=None).status_code == 400


def test_first_login_pairs_one_connection(h):
    early = h.login_path(**OTHER)
    assert h.http.get(early).status_code == 200, "opening a link does not pair"
    h.login(h.login_path(), password="wrong")
    assert h.authorize(**OTHER).status_code == 302, "a failed login does not pair"
    tokens = h.tokens()
    refused = h.authorize(**OTHER)
    assert refused.status_code == 400 and "location" not in refused.headers
    assert h.http.get(early).status_code == 400, "links opened before pairing stop working"
    assert h.login(early).status_code == 400
    assert h.refresh(tokens["refresh_token"]).status_code == 200
    assert h.login().status_code == 303, "the paired connection can log in again"


def test_strangers_cannot_lock_out_the_owner_after_pairing(h):
    early = h.login_path(**OTHER)
    h.tokens()
    for _ in range(10):
        assert h.login(early, password="wrong").status_code == 400
    assert h.login().status_code == 303


def test_revoke_allows_a_new_connection(h):
    h.tokens()
    h.provider.revoke_all()
    assert h.login(h.login_path(**OTHER)).headers["location"].startswith(OTHER["redirect_uri"] + "?")
    assert h.authorize().status_code == 400


def test_codes_and_tokens_belong_to_one_client(h, monkeypatch):
    code = parse_qs(urlparse(h.login().headers["location"]).query)["code"][0]
    monkeypatch.setattr(h.provider, "_accepts", lambda client_id: True)  # test the binding without the pairing
    assert h.exchange(code, client_id=OTHER["client_id"]).status_code == 400
    tokens = h.exchange(code).json()
    stolen = h.exchange(None, grant_type="refresh_token", refresh_token=tokens["refresh_token"], **OTHER)
    assert stolen.status_code == 400
    assert h.refresh(tokens["refresh_token"]).status_code == 200


def test_refusals_are_logged_without_secrets(h, caplog):
    caplog.set_level("INFO", logger="mail_mcp.audit")
    h.authorize(client_id="https://chatgpt.com/oauth/client.json", state="secret-state")
    h.authorize(resource="https://other.example/mcp", state="secret-state")
    h.exchange("secret-code", client_id=None)
    h.exchange("secret-code")
    h.http.post("/register", json={"redirect_uris": [REDIRECT]})
    events = [json.loads(r.message) for r in caplog.records]
    assert [(e["path"], e["status"]) for e in events] == [
        ("/authorize", 400), ("/authorize", 302), ("/token", 401), ("/token", 400), ("/register", 404),
    ]
    assert "https://chatgpt.com/oauth/client.json" in events[0]["error_description"]
    caplog.clear()
    tokens = h.tokens()
    h.refresh(tokens["refresh_token"])
    logged = " ".join(r.message for r in caplog.records)
    assert "oauth_refused" not in logged and "secret" not in str(events)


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
    assert "Log in and allow" in h.http.get(path).text
    assert "登录并允许" in h.http.get(path, headers={"Accept-Language": "zh-CN,zh;q=0.9"}).text
