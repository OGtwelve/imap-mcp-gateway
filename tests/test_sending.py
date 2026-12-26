import asyncio
import logging
from types import SimpleNamespace

import pytest
from conftest import CLIENT, harness

from mail_mcp import mailbox
from mail_mcp.auth import chatgpt_client
from mail_mcp.config import Account, ConfigError, load
from mail_mcp.engine import EngineError, FakeEngine
from mail_mcp.sending import MailSender, NotSent, Outbox

SENDING = 'smtp_host = "smtp.example.com"\nsend_to = ["boss@example.com", "Team.example"]\nsend_limit = 3'
MESSAGE = {"account": "main", "to": ["boss@example.com"], "subject": "Hi", "body": "Hello"}
FAILED = {"status": "failed", "detail": "smtp-recipient-rejected"}
UNKNOWN = {"status": "unknown", "detail": "smtp-data-unknown"}
NO_COPY = {"status": "skipped", "mailbox": None, "detail": None}


@pytest.fixture
def h(tmp_path):
    with harness(tmp_path, SENDING) as made:
        yield made


@pytest.fixture
def token(h):
    return h.tokens()["access_token"]


def account(**changes):
    return Account("main", "owner@example.com", **{"smtp_host": "s", "send_to": ("*",)} | changes)


def message(n=0, **changes):
    return {"to": ["a@example.com"], "subject": f"Subject {n}", "body": "Body"} | changes


def test_sending_is_off_unless_configured(tmp_path):
    with harness(tmp_path) as h:
        assert h.published_scopes() == ["mail.read", "mail.draft"]
        assert "cannot send" in h.http.get(h.login_path()).text
        token = h.tokens()["access_token"]
        assert "send_message" not in {t["name"] for t in h.rpc("tools/list", token=token).json()["result"]["tools"]}
        assert h.tool("send_message", MESSAGE, token)["isError"]
        assert "may_send_to" not in str(h.tool("list_accounts", {}, token))
        assert h.engine.sent == [] and not (tmp_path / "sent.sqlite3").exists()


def test_a_message_is_sent(h, token):
    tools = {t["name"]: t for t in h.rpc("tools/list", token=token).json()["result"]["tools"]}
    hints = tools["send_message"]["annotations"]
    assert hints["destructiveHint"] and hints["openWorldHint"] and not hints["readOnlyHint"]
    reply = {"cc": ["Anna@team.example"], "in_reply_to": "<1@x>", "references": "<0@x> <1@x>"}
    result = h.tool("send_message", MESSAGE | reply, token)["structuredContent"]
    assert result["status"] == "sent" and result["accepted_for"] == ["boss@example.com", "Anna@team.example"]
    assert result["copy_saved_in"] == "Sent"
    content = {k: v for k, v in MESSAGE.items() if k != "account"}
    assert h.engine.sent == [{"account_name": "main"} | content | reply]
    accounts = h.tool("list_accounts", {}, token)["structuredContent"]["accounts"]
    assert accounts[0]["may_send_to"] == ["boss@example.com", "team.example"]


@pytest.mark.parametrize("extra", [
    {"attachments": ["/etc/passwd"]}, {"bcc": ["x@team.example"]}, {"from_address": "ceo@example.com"},
    {"reply_to": "x@evil.example"}, {"html_body": "<b>x</b>"}, {"account_name": "other"},
])
def test_other_engine_options_never_reach_the_engine(h, token, extra):
    h.tool("send_message", MESSAGE | extra, token)
    content = {k: v for k, v in MESSAGE.items() if k != "account"}
    assert all(args == {"account_name": "main"} | content for args in h.engine.sent)


@pytest.mark.parametrize("address", [
    "someone@example.com", "boss@example.com.evil.example", "x@sub.team.example", "x@notteam.example",
    "x@team.example.",
    "boss@example.com, x@evil.example", "boss@example.com\nBcc: x@evil.example", "boss@example.com\n",
    "Boss <boss@example.com>", "boss@example.com <x@evil.example>", '"boss@example.com"@evil.example',
    "x@evil.example(boss@example.com)", "boss@example.com;x@evil.example", "@team.example", "team.example", "",
    "x@evil.example@team.example", "x%evil.example@example.com", "bоss@example.com", "boss@exаmple.com", "*", "x@*",
])
@pytest.mark.parametrize("field", ["to", "cc"])
def test_other_recipients_are_refused(h, token, address, field):
    people = {"to": ["boss@example.com"]} | {field: ["boss@example.com", address]}
    result = h.tool("send_message", MESSAGE | people, token)
    assert result["isError"] and "not sent" in str(result) and h.engine.sent == []


def test_headers_must_be_one_line(h, token):
    for field in ("subject", "in_reply_to", "references"):
        result = h.tool("send_message", MESSAGE | {field: "x\r\nBcc: x@evil.example"}, token)
        assert result["isError"] and "single line" in str(result)
    assert h.engine.sent == []


def test_a_login_from_before_cannot_send(tmp_path):
    with harness(tmp_path) as h:
        old = h.tokens()
    creds = (tmp_path / "credentials.json").read_text()
    (tmp_path / "credentials.json").unlink()
    with harness(tmp_path, SENDING) as h:
        (tmp_path / "credentials.json").write_text(creds)
        renewed = h.refresh(old["refresh_token"]).json()
        everything = "mail.read mail.draft mail.send"
        more = {"grant_type": "refresh_token", "refresh_token": renewed["refresh_token"], "scope": everything}
        assert h.exchange(None, **more).status_code == 400
        client, refresh = chatgpt_client(CLIENT, everything.split()), h.provider.load_refresh_token
        token = asyncio.run(refresh(client, renewed["refresh_token"]))
        forced = asyncio.run(h.provider.exchange_refresh_token(client, token, everything.split()))
        assert forced.scope == "mail.read mail.draft"
        for token in (old["access_token"], renewed["access_token"], forced.access_token):
            assert not h.tool("list_accounts", {}, token)["isError"]
            result = h.tool("send_message", MESSAGE, token)
            assert result["isError"] and "revoke" in str(result)
        assert h.engine.sent == []


def test_the_login_page_says_who_may_be_written_to(h):
    english = h.http.get(h.login_path()).text
    assert "SEND mail in your name to boss@example.com, team.example, up to 3 messages a day" in english
    assert "cannot send" not in english and "cannot delete or move" in english
    chinese = h.http.get(h.login_path(), headers={"Accept-Language": "zh-CN"}).text
    assert "以你的名义发送邮件给 boss@example.com, team.example,每天最多 3 封" in chinese and "不能发送" not in chinese
    without = h.http.get(h.login_path(scope="mail.read mail.draft")).text
    assert "SEND" not in without and "cannot send" in without


def test_the_limit_and_repeats_survive_a_restart(tmp_path):
    clock = SimpleNamespace(now=1e9)

    def send(engine, n, **changes):
        sender = MailSender(engine, Outbox(tmp_path, lambda: clock.now))
        return asyncio.run(sender.send(account(send_limit=3), message(n, **changes)))

    engine = FakeEngine()
    send(engine, 1)
    with pytest.raises(NotSent, match="same message"):
        send(engine, 1, to=["A@example.com"])
    clock.now += 3601
    send(engine, 1)
    send(engine, 2)
    with pytest.raises(NotSent, match="limit of 3 messages"):
        send(engine, 3)
    clock.now += 24 * 3600
    send(engine, 3)
    assert len(engine.sent) == 4
    assert (tmp_path / "sent.sqlite3").stat().st_mode & 0o077 == 0
    stored = (tmp_path / "sent.sqlite3").read_bytes()
    assert b"Subject" not in stored and b"a@example.com" not in stored


class Answers:
    """An engine that gives the prepared answers, one per call."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    async def call(self, tool, args):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"delivery": [{"target": a} | o for a, o in zip(args["to"], answer, strict=True)], "sent_copy": NO_COPY}


SENT = {"status": "succeeded", "detail": None}


@pytest.mark.parametrize("answer,status", [
    (EngineError("the mail server did not answer in time", uncertain=True), "unknown"),
    ([UNKNOWN], "unknown"),
])
def test_an_unknown_result_is_not_sent_again(tmp_path, answer, status):
    engine = Answers(answer)
    sender = MailSender(engine, Outbox(tmp_path))
    result = asyncio.run(sender.send(account(), message()))
    assert result["status"] == status and "Do not send it again" in result["advice"]
    with pytest.raises(NotSent, match="may have been"):
        asyncio.run(sender.send(account(), message()))
    assert engine.calls == 1


@pytest.mark.parametrize("answer,reason", [
    (EngineError("provider_failure: mutation provider request failed"), "provider_failure"),
    ([FAILED], "smtp-recipient-rejected"),
])
def test_a_certain_failure_can_be_tried_again_and_does_not_count(tmp_path, answer, reason):
    sender = MailSender(Answers(answer, answer, [SENT]), Outbox(tmp_path))
    for _ in range(2):
        with pytest.raises(NotSent, match=reason):
            asyncio.run(sender.send(account(send_limit=1), message()))
    assert asyncio.run(sender.send(account(send_limit=1), message()))["status"] == "sent"


def test_one_refused_recipient_is_reported(tmp_path):
    sender = MailSender(Answers([SENT, FAILED]), Outbox(tmp_path))
    result = asyncio.run(sender.send(account(), message(to=["a@example.com", "b@example.com"])))
    assert result["status"] == "partly sent"
    assert result["accepted_for"] == ["a@example.com"] and result["refused_for"] == ["b@example.com"]


def test_sending_finishes_when_chatgpt_hangs_up(tmp_path):
    log, finished = [], []

    class Slow(FakeEngine):
        async def call(self, tool, args):
            await asyncio.sleep(0.05)
            finished.append(tool)
            return await super().call(tool, args)

    async def run():
        sender = MailSender(Slow(), Outbox(tmp_path), log.append)
        request = asyncio.create_task(sender.send(account(), message()))
        await asyncio.sleep(0.01)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        await asyncio.sleep(0.1)

    asyncio.run(run())
    assert finished == ["send_email"] and [r["result"] for r in log] == ["sent"]


def test_audit_names_recipients_but_no_content(h, token, caplog):
    with caplog.at_level(logging.INFO, logger="mail_mcp.audit"):
        h.tool("send_message", MESSAGE, token)
        h.tool("send_message", MESSAGE | {"to": ["x@evil.example"]}, token)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "mail_mcp.audit")
    assert '"recipients": ["boss@example.com"], "result": "sent"' in text
    assert '"recipients": ["x@evil.example"], "result": "not sent"' in text
    assert "Hello" not in text and "Hi" not in text


HOST, ANYONE = 'smtp_host = "s.example"\n', 'send_to = ["*"]\n'


@pytest.mark.parametrize("lines", [
    HOST, ANYONE, HOST + "send_to = []", HOST + 'send_to = "*"', HOST + 'send_to = ["*.example.com"]',
    HOST + 'send_to = ["*@example.com"]', HOST + 'send_to = ["@example.com"]', HOST + 'send_to = ["com"]',
    HOST + 'send_to = [""]', HOST + ANYONE + "smtp_tls = false", HOST + ANYONE + "send_limit = 0",
    HOST + ANYONE + "send_limit = true", 'sender_name = "A\\nBcc: x@evil.example"',
])
def test_unclear_sending_settings_are_rejected(tmp_path, lines):
    path = tmp_path / "c.toml"
    start = 'public_url = "https://m.example"\nstate_dir = "/x"\nengine = "fake"\n[accounts.main]\naddress = "a@b.c"\n'
    path.write_text(start + HOST + ANYONE)
    load(path)
    path.write_text(start + lines)
    with pytest.raises(ConfigError, match="accounts.main"):
        load(path)


def test_port_587_means_starttls():
    assert account(smtp_port=587).smtp_starttls and not account(smtp_port=465).smtp_starttls


@pytest.mark.parametrize("copies,good,advice", [(0, False, False), (1, True, False), (2, True, True)])
def test_the_test_message_reports_double_copies(tmp_path, monkeypatch, capsys, copies, good, advice):
    class Engine(FakeEngine):
        async def call(self, tool, args):
            if tool != "list_emails_metadata":
                return await super().call(tool, args)
            assert args["mailbox"] == "Sent"
            row = {"email_id": "1", "subject": self.sent[0]["subject"], "sender": ""}
            row["date"] = "2026-12-26T10:00:00+00:00"
            return {"mailbox": "Sent", "total": copies, "emails": [row] * copies}

    monkeypatch.setattr(mailbox, "ImapEngine", lambda *_: Engine())
    config = SimpleNamespace(engine_home=tmp_path, search_encoding="auto", state_dir=tmp_path)
    assert asyncio.run(mailbox._send_test(config, account(), "a@example.com", wait=0)) is good
    output = capsys.readouterr().out
    assert f"Copies in Sent: {copies}" in output and ("save_sent_copy = false" in output) is advice
