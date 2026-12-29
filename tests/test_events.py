import asyncio
import base64
import json
import logging
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import harness
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from standardwebhooks import Webhook

from mail_mcp.events import DeliveryError, Poster, Store, _public, send_test_events

URL = "https://callback.example/hook/secret-path"
SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()
OTHER_SECRET = "whsec_" + base64.b64encode(b"n" * 32).decode()


class Callback:
    """Stands in for ChatGPT's callback. Checks every signature with the official library."""

    def __init__(self):
        self.received, self.secret, self.answer = [], SECRET, None

    async def __call__(self, url, body, headers):
        message = Webhook(self.secret).verify(body, headers)
        assert headers["webhook-id"] == message.get("eventId", headers["webhook-id"])
        self.received.append((url, message, headers))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer or (200, json.dumps({"challenge": message.get("challenge")}).encode())


@pytest.fixture
def callback():
    return Callback()


@pytest.fixture
def e(tmp_path, callback):
    with harness(tmp_path, settings="events = true", post=callback) as made:
        made.token = made.tokens()["access_token"]
        made.store = Store(tmp_path)
        yield made


def subscribe(e, method="events/subscribe", token=None, **override):
    params = {
        "name": "mail.received",
        "arguments": {"folder": "INBOX"},
        "delivery": {"mode": "webhook", "url": URL, "secret": SECRET},
        "cursor": None,
    } | override
    return e.rpc(method, params, token or e.token).json()


def initialize(h, token):
    params = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    return h.rpc("initialize", params, token).json()["result"]["capabilities"]


def active(e):
    return e.store.active(time.time())


def test_events_are_off_by_default(h):
    token = h.tokens()["access_token"]
    assert "events" not in initialize(h, token)
    assert "error" in h.rpc("events/list", {}, token).json()


def test_events_are_announced_next_to_the_tools(e):
    capabilities = initialize(e, e.token)
    assert capabilities["events"] == {} and "tools" in capabilities
    assert len(e.rpc("tools/list", {}, e.token).json()["result"]["tools"]) == 4
    assert e.tool("search_messages", {"account": "main"}, e.token)["structuredContent"]["total"] == 2
    [event] = e.rpc("events/list", {}, e.token).json()["result"]["events"]
    assert (event["name"], event["delivery"]) == ("mail.received", ["webhook"])


@pytest.mark.parametrize("method", ["events/list", "events/subscribe", "events/unsubscribe"])
def test_events_need_a_login_and_the_right_host(e, callback, method):
    assert e.rpc(method).status_code == 401
    assert e.rpc(method, token="wrong").status_code == 401
    assert e.rpc(method, {}, e.token, {"Host": "evil.example"}).status_code == 421
    assert e.rpc(method, {}, e.token, {"Origin": "https://evil.example"}).status_code == 403
    assert callback.received == []


def test_a_subscription_is_stored_after_the_callback_proves_itself(e, callback):
    result = subscribe(e)["result"]
    [(url, message, headers)] = callback.received
    assert url == URL and message["type"] == "verification" and len(message["challenge"]) > 30
    assert headers["X-MCP-Subscription-Id"] == result["id"]
    assert result["cursor"] is None and result["truncated"] is False
    left = datetime.fromisoformat(result["refreshBefore"]) - datetime.now(UTC)
    assert timedelta(hours=23) < left <= timedelta(hours=24)
    [s] = active(e)
    assert (s.id, s.host) == (result["id"], "callback.example")


@pytest.mark.parametrize(
    "answer,reason",
    [
        (DeliveryError("timeout"), "timeout"),
        ((200, b'{"challenge": "guess"}'), "challenge_failed"),
        ((200, b"[]"), "challenge_failed"),
        ((200, b"not json"), "challenge_failed"),
        ((302, b""), "http_3xx"),
        ((500, b"secret detail"), "http_5xx"),
    ],
)
def test_a_callback_that_fails_the_check_is_not_stored(e, callback, caplog, answer, reason):
    callback.answer = answer
    with caplog.at_level(logging.INFO, "mail_mcp.audit"):
        error = subscribe(e)["error"]
    assert error["code"] == -32015 and error["data"] == {"reason": reason, "host": "callback.example"}
    assert active(e) == []
    assert reason in caplog.text and "callback.example" in caplog.text
    assert "secret" not in caplog.text and SECRET not in caplog.text


@pytest.mark.parametrize(
    "override",
    [
        {"name": "other"},
        {"arguments": {"folder": "Private"}},
        {"arguments": {"account": "other"}},
        {"arguments": {"folder": 5}},
        {"arguments": {"unknown": "x"}},
        {"arguments": {"ignore_from": "example.com"}},
        {"arguments": {"ignore_from": ["*"]}},
        {"arguments": {"ignore_from": ["Ann <ann@example.com>"]}},
        {"arguments": {"only_from": ["example.com"] * 101}},
        {"arguments": {"people_only": "yes"}},
        {"arguments": []},
        {"delivery": None},
        {"delivery": {"mode": "poll", "url": URL, "secret": SECRET}},
        {"ttlMs": "long"},
        *(
            {"delivery": {"mode": "webhook", "url": url, "secret": SECRET}}
            for url in (
                "http://callback.example/x",
                "https://user@callback.example/x",
                "https://callback.example:8443/x",
                "https://callback.example/x#y",
                "https://[bad",
                "https:///x",
                7,
            )
        ),
        *(
            {"delivery": {"mode": "webhook", "url": URL, "secret": secret}}
            for secret in ("", "k" * 40, "whsec_", "whsec_***", "whsec_" + base64.b64encode(b"short").decode())
        ),
    ],
)
def test_bad_requests_send_nothing(e, callback, override):
    assert subscribe(e, **override)["error"]["code"] == -32602
    assert callback.received == [] and active(e) == []


def test_filters_belong_to_the_subscription(e):
    filters = {"ignore_from": ["news@example.com", "example.net"], "only_from": [], "people_only": True}
    plain, filtered = subscribe(e)["result"]["id"], subscribe(e, arguments=filters | {"folder": None})["result"]["id"]
    assert plain != filtered and {s.id: json.loads(s.arguments) for s in active(e)}[filtered] == filters


@pytest.mark.parametrize("ttl,days", [(1, 600 / 86400), (3_600_000, 1 / 24), (None, 7), (10**12, 7)])
def test_lifetime_is_limited(e, ttl, days):
    left = datetime.fromisoformat(subscribe(e, ttlMs=ttl)["result"]["refreshBefore"]) - datetime.now(UTC)
    assert abs(left - timedelta(days=days)) < timedelta(seconds=10)


def test_refresh_keeps_one_subscription_and_signs_with_both_secrets_for_a_while(e, callback):
    first = subscribe(e)["result"]["id"]
    again = subscribe(e, delivery={"mode": "webhook", "url": URL, "secret": OTHER_SECRET})["result"]["id"]
    assert first == again and len(active(e)) == 1
    assert len(callback.received) == 1, "a callback that was checked is not checked again on every refresh"
    for callback.secret in (SECRET, OTHER_SECRET):
        assert asyncio.run(send_test_events(e.store, callback)) == [("callback.example", "accepted (200)")]


def test_unsubscribe_and_revoke_stop_delivery(e, callback, tmp_path):
    subscribe(e)
    other = subscribe(e, arguments={})["result"]["id"]
    gone = {"delivery": {"url": URL}}
    assert subscribe(e, "events/unsubscribe", **gone)["result"] == {}
    assert subscribe(e, "events/unsubscribe", **gone)["result"] == {}, "asking twice is fine"
    assert [s.id for s in active(e)] == [other]
    command = [sys.executable, "-c", "from mail_mcp.cli import main; main()"]
    subprocess.run([*command, "revoke", "--config", tmp_path / "config.toml"], check=True, capture_output=True)
    assert active(e) == []
    command += ["test-event", "--config", tmp_path / "config.toml"]
    empty = subprocess.run(command, capture_output=True, text=True)
    assert empty.returncode == 1 and "not subscribed" in empty.stdout


def test_the_number_of_subscriptions_is_limited(e):
    urls = [f"https://callback.example/{n}" for n in range(11)]
    results = [subscribe(e, delivery={"mode": "webhook", "url": u, "secret": SECRET}) for u in urls]
    assert all("result" in r for r in results[:10]) and results[10]["error"]["code"] == -32025


def test_test_event_matches_the_published_format(e, callback):
    subscribe(e, arguments={"account": "main", "folder": "INBOX"})
    assert asyncio.run(send_test_events(e.store, callback)) == [("callback.example", "accepted (200)")]
    event = callback.received[-1][1]
    [published] = e.rpc("events/list", {}, e.token).json()["result"]["events"]
    schema = published["payloadSchema"]
    assert set(event) == {"eventId", "name", "timestamp", "data", "cursor"} and event["name"] == published["name"]
    assert set(event["data"]) == set(schema["required"])
    [message] = event["data"]["messages"]
    assert set(message) == set(schema["properties"]["messages"]["items"]["required"])
    callback.answer = (410, b"")
    assert asyncio.run(send_test_events(e.store, callback)) == [("callback.example", "REFUSED (410)")]
    callback.answer = DeliveryError("unreachable")
    assert asyncio.run(send_test_events(e.store, callback)) == [("callback.example", "FAILED (unreachable)")]


def test_the_log_shows_how_a_client_looked_for_events(e, caplog):
    with caplog.at_level(logging.INFO, "mail_mcp.audit"):
        initialize(e, e.token)
        e.rpc("server/discover", {}, e.token)
        subscribe(e, arguments={"folder": "Private"})
    lines = [json.loads(r.message) for r in caplog.records if "mcp_events" in r.message]
    assert [(r["method"], r.get("result")) for r in lines] == [
        ("initialize", None),
        ("server/discover", "passed on"),
        ("events/subscribe", "error"),
    ]
    assert lines[0]["protocol"] == "2025-06-18" and lines[2]["host"] == "callback.example"


# the real connection


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "100.64.0.1", "::1", "::ffff:10.0.0.1"])
def test_private_addresses_are_not_public(address):
    assert not _public(address)
    assert _public("1.1.1.1") and _public("2606:4700:4700::1111")


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    folder, key, now = tmp_path_factory.mktemp("tls"), ec.generate_private_key(ec.SECP256R1()), datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "callback.example")])
    builder = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
    day = timedelta(days=1)
    builder = builder.serial_number(1).not_valid_before(now - day).not_valid_after(now + day)
    names = x509.SubjectAlternativeName([x509.DNSName("callback.example")])
    certificate = builder.add_extension(names, False).sign(key, hashes.SHA256())
    pem = serialization.Encoding.PEM
    private = key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    (folder / "all.pem").write_bytes(private + certificate.public_bytes(pem))
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.headers["Host"], self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(302 if self.path == "/redirect" else 200)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "all.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    trust = ssl.create_default_context(cadata=certificate.public_bytes(pem).decode())
    yield server.server_port, trust, seen
    server.shutdown()


def post(tls, url, allowed=lambda a: True, trust=None, addresses=("127.0.0.1",)):
    async def resolve(host):
        return list(addresses)

    return asyncio.run(Poster(resolve, allowed, trust or tls[1], tls[0])(url, b"{}", {}))


def test_the_checked_address_is_used_with_the_real_name(tls):
    assert post(tls, "https://callback.example/a?b=1") == (200, b"ok")
    assert tls[2][-1] == ("callback.example", "/a?b=1", b"{}")
    count = len(tls[2])
    assert post(tls, "https://callback.example/redirect")[0] == 302 and len(tls[2]) == count + 1


@pytest.mark.parametrize("first", ["127.0.0.2", "::1"])
def test_the_next_address_is_tried_when_one_does_not_connect(tls, first):
    assert post(tls, "https://callback.example/", addresses=(first, "127.0.0.1")) == (200, b"ok")
    with pytest.raises(DeliveryError, match="not_public"):
        post(tls, "https://callback.example/", allowed=lambda a: a == "127.0.0.1", addresses=("127.0.0.1", first))


def test_connection_failures_have_a_category(tls):
    with pytest.raises(DeliveryError, match="tls_error"):
        post(tls, "https://other.example/")
    with pytest.raises(DeliveryError, match="tls_error"):
        post(tls, "https://callback.example/", trust=True)
    count = len(tls[2])
    with pytest.raises(DeliveryError, match="not_public"):
        post(tls, "https://callback.example/", allowed=_public)
    assert len(tls[2]) == count
    with pytest.raises(DeliveryError, match="unreachable"):
        post((1, tls[1]), "https://callback.example/")

    async def broken(host):
        raise socket.gaierror(-2, "Name or service not known")

    with pytest.raises(DeliveryError, match="dns_error"):
        asyncio.run(Poster(broken)("https://callback.example/", b"{}", {}))
