import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import harness

from mail_mcp import mailbox
from mail_mcp.config import Account, ConfigError, load
from mail_mcp.engine import EngineError, FakeEngine
from mail_mcp.sending import MailSender, NotSent, Outbox

SENDING = 'smtp_host = "smtp.example.com"\nsend_to = ["boss@example.com", "Team.example"]\nsend_limit = 3'
HOST, ANYONE = 'smtp_host = "s.example"\n', 'send_to = ["*"]\n'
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
    return Account("main", "owner@example.com", **{"smtp_host": "s"} | changes)


def message(n=0, **changes):
    return {"to": ["a@example.com"], "subject": f"Subject {n}", "body": "Body"} | changes


def test_sending_is_off_unless_configured(tmp_path):
    with harness(tmp_path) as h:
        assert h.published_scopes() == ["mail.read", "mail.draft"]
        assert "cannot send" in h.http.get(h.login_path()).text
        token = h.tokens()["access_token"]
        assert "send_message" not in {t["name"] for t in h.rpc("tools/list", token=token).json()["result"]["tools"]}
        assert h.tool("send_message", MESSAGE, token)["isError"]
        assert "send" not in str(h.tool("list_accounts", {}, token))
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
    assert accounts[0]["can_send"] and accounts[0]["may_send_only_to"] == ["boss@example.com", "team.example"]


@pytest.mark.parametrize("extra", [
    {"attachments": ["/etc/passwd"]}, {"bcc": ["x@team.example"]}, {"from_address": "ceo@example.com"},
    {"reply_to": "x@evil.example"}, {"html_body": "<b>x</b>"}, {"account_name": "other"},
])
def test_other_engine_options_never_reach_the_engine(h, token, extra):
    h.tool("send_message", MESSAGE | extra, token)
    content = {k: v for k, v in MESSAGE.items() if k != "account"}
    assert all(args == {"account_name": "main"} | content for args in h.engine.sent)


OTHERS = [
    "someone@example.com", "boss@example.com.evil.example", "x@sub.team.example", "x@notteam.example",
    "x@team.example.",
    "boss@example.com, x@evil.example", "boss@example.com\nBcc: x@evil.example", "boss@example.com\n",
    "Boss <boss@example.com>", "boss@example.com <x@evil.example>", '"boss@example.com"@evil.example',
    "x@evil.example(boss@example.com)", "boss@example.com;x@evil.example", "@team.example", "team.example", "",
    "x@evil.example@team.example", "x%evil.example@example.com", "bоss@example.com", "boss@exаmple.com", "*", "x@*",
]


def test_other_recipients_are_refused(h, token):
    for address in OTHERS:
        for field in ("to", "cc"):
            people = {"to": ["boss@example.com"]} | {field: ["boss@example.com", address]}
            result = h.tool("send_message", MESSAGE | people, token)
            assert result["isError"] and "not sent" in str(result) and h.engine.sent == [], (address, field)


def test_headers_must_be_one_line(h, token):
    for field in ("subject", "in_reply_to", "references"):
        result = h.tool("send_message", MESSAGE | {field: "x\r\nBcc: x@evil.example"}, token)
        assert result["isError"] and "single line" in str(result)
    assert h.engine.sent == []


def test_turning_sending_on_or_off_needs_no_new_login(tmp_path):
    """ChatGPT asks for the scopes it saw when the connection was added, even after they change."""
    with harness(tmp_path) as h:
        old = h.tokens()
    creds = (tmp_path / "credentials.json").read_text()

    def again(settings):
        (tmp_path / "credentials.json").unlink()
        return harness(tmp_path, settings)

    with again(SENDING) as h:
        (tmp_path / "credentials.json").write_text(creds)
        renewed = h.refresh(old["refresh_token"]).json()
        for n, token in enumerate((old["access_token"], renewed["access_token"])):
            assert not h.tool("send_message", MESSAGE | {"subject": f"{n}"}, token)["isError"]
        assert len(h.engine.sent) == 2
    with again("") as h:
        # From a version that listed a scope for sending.
        assert h.authorize(scope="mail.read mail.draft mail.send").headers["location"].startswith("https://mail.example")
        assert "error=invalid_scope" in h.authorize(scope="mail.read mail.delete").headers["location"]


def test_the_login_page_says_what_is_possible(tmp_path):
    chinese = {"Accept-Language": "zh-CN"}
    for settings, english_text, chinese_text in (
        (HOST, "<li>Send mail in your name</li>", "<li>用你的名义发送邮件</li>"),
        (SENDING, "Send mail in your name to boss@example.com, team.example",
         "只能发给：boss@example.com、team.example"),
        ("", "It cannot send, delete or move mail.", "它不能发送、删除或移动邮件。"),
    ):  # fmt: skip
        folder = tmp_path / str(len(settings))
        folder.mkdir()
        with harness(folder, settings) as h:
            for page, text in ((h.http.get(h.login_path()), english_text),
                               (h.http.get(h.login_path(), headers=chinese), chinese_text)):  # fmt: skip
                assert text in page.text and "owner@example.com" in page.text
                assert ("cannot send" in page.text or "不能发送" in page.text) is (settings == "")


def test_the_limit_and_repeats_survive_a_restart(tmp_path):
    clock = SimpleNamespace(now=1e9)

    def send(engine, n, **changes):
        sender = MailSender(engine, Outbox(tmp_path, lambda: clock.now))
        return asyncio.run(sender.send(account(send_limit=3), message(n, **changes)))

    engine = FakeEngine()
    send(engine, 1)
    with pytest.raises(NotSent, match="same message"):
        send(engine, 1, to=["A@example.com"])
    clock.now += 601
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


class Reader(FakeEngine):
    """Keeps what the attached files hold while the engine runs, as they are deleted afterwards."""

    def __init__(self, fail=None):
        super().__init__()
        self.paths, self.files, self.fail = [], [], fail

    async def call(self, tool, args):
        paths = [Path(p) for p in args.get("attachments", [])]
        self.paths += paths
        self.files.append({p.name: p.read_bytes() for p in paths})
        assert all(p.parent.parent.stat().st_mode & 0o077 == 0 for p in paths)
        if self.fail:
            raise self.fail
        return await super().call(tool, args)


@pytest.mark.parametrize("fail", [None, EngineError("refused"), EngineError("no answer", uncertain=True)])
def test_files_are_attached_and_then_deleted(tmp_path, fail):
    engine, log = Reader(fail), []
    files = [("报价 表.csv", "苹果,3\n".encode()), ("a.pdf", b"%PDF")]
    sending = MailSender(engine, Outbox(tmp_path), log.append).send(account(), message(), files)
    if fail and not fail.uncertain:
        with pytest.raises(NotSent):
            asyncio.run(sending)
    else:
        result = asyncio.run(sending)
        assert fail or result["attached"] == ["报价 表.csv", "a.pdf"]
    assert engine.files == [dict(files)]
    assert len(engine.paths) == 2 and not any(p.exists() or p.parent.exists() for p in engine.paths)
    assert log[0]["files"] == 2 and "报价" not in str(log) and "苹果" not in str(log)


def test_a_changed_file_makes_a_new_message(tmp_path):
    sender = MailSender(Reader(), Outbox(tmp_path))
    asyncio.run(sender.send(account(), message(), [("a.txt", b"one")]))
    asyncio.run(sender.send(account(), message(), [("a.txt", b"two")]))
    with pytest.raises(NotSent, match="same message"):
        asyncio.run(sender.send(account(), message(), [("a.txt", b"two")]))


def test_chatgpt_can_attach_files(h, token, monkeypatch, caplog):
    """The form of the file object is prescribed by OpenAI: these four properties, two of them required."""
    tools = {t["name"]: t for t in h.rpc("tools/list", token=token).json()["result"]["tools"]}
    for name in ("send_message", "save_draft"):
        schema = tools[name]["inputSchema"]
        assert tools[name]["_meta"]["openai/fileParams"] == ["files"]
        assert schema["properties"]["files"]["type"] == "array" and "files" not in schema["required"]
        file = schema["$defs"][schema["properties"]["files"]["items"]["$ref"].split("/")[-1]]
        assert file["required"] == ["download_url", "file_id"]
        types = {k: v["type"] for k, v in file["properties"].items()}
        assert types == dict.fromkeys(("download_url", "file_id", "mime_type", "file_name"), "string")

    async def download(links, log):
        log({"event": "file", "host": "files.oaiusercontent.com"})
        return [(link.file_name, b"%PDF") for link in links]

    monkeypatch.setattr("mail_mcp.attachments.download", download)
    link = {"download_url": "https://files.oaiusercontent.com/1", "file_id": "file_1", "file_name": "b.pdf"}
    files = {"text_files": [{"name": "a.txt", "content": "Hello file"}], "files": [link], "attachment_count": 2}
    with caplog.at_level(logging.INFO, logger="mail_mcp.audit"):
        sent = h.tool("send_message", MESSAGE | files, token)["structuredContent"]
        draft = h.tool("save_draft", MESSAGE | files, token)["structuredContent"]
    assert '"host": "files.oaiusercontent.com"' in caplog.text
    assert sent["attached"] == draft["attached"] == ["a.txt", "b.pdf"] and draft["sent"] is False
    for args in (h.engine.sent[0], h.engine.drafts[0]):
        assert [Path(p).name for p in args["attachments"]] == ["a.txt", "b.pdf"]
        assert not any(Path(p).exists() for p in args["attachments"]) and not {"text_files", "files"} & set(args)

    wrong = [
        {"text_files": ["/etc/passwd"]}, {"text_files": [{"name": "a.txt", "content": ""}]}, {"files": ["file_1"]},
        {"files": "/mnt/data/b.pdf"}, {"files": [{"file_id": "file_1"}]}, {"attachment_count": 1},
        {"text_files": [{"name": "../a.txt", "content": "x"}]},
    ]
    for n, args in enumerate(wrong):
        for tool in ("send_message", "save_draft"):
            changes = {"subject": f"wrong {n}", "attachment_count": 1} | args
            assert h.tool(tool, MESSAGE | changes, token)["isError"], args
    assert len(h.engine.sent) == len(h.engine.drafts) == 1


def test_audit_names_recipients_but_no_content(h, token, caplog):
    with caplog.at_level(logging.INFO, logger="mail_mcp.audit"):
        h.tool("send_message", MESSAGE, token)
        h.tool("send_message", MESSAGE | {"to": ["x@evil.example"]}, token)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "mail_mcp.audit")
    assert '"recipients": ["boss@example.com"], "result": "sent"' in text
    assert '"recipients": ["x@evil.example"], "result": "not sent"' in text
    assert "Hello" not in text and "Hi" not in text


@pytest.mark.parametrize("rule", ["", 'send_to = ["*"]'])
def test_anyone_can_be_written_to_without_a_limit_unless_configured(tmp_path, rule):
    with harness(tmp_path, HOST + rule) as h:
        token = h.tokens()["access_token"]
        for n in range(25):
            args = MESSAGE | {"to": [f"someone@place{n}.example"], "subject": f"{n}"}
            assert not h.tool("send_message", args, token)["isError"]
        assert "may_send_only_to" not in str(h.tool("list_accounts", {}, token))
        assert h.tool("send_message", MESSAGE | {"to": ["a@x.example\nBcc: b@x.example"]}, token)["isError"]
        assert len(h.engine.sent) == 25


@pytest.mark.parametrize("lines", [
    ANYONE, HOST + "send_to = []", HOST + 'send_to = "*"', HOST + 'send_to = ["*.example.com"]',
    HOST + 'send_to = ["*@example.com"]', HOST + 'send_to = ["@example.com"]', HOST + 'send_to = ["com"]',
    HOST + 'send_to = [""]', HOST + ANYONE + "smtp_tls = false", HOST + "send_limit = -1",
    HOST + "send_limit = true", 'sender_name = "A\\nBcc: x@evil.example"',
])
def test_unclear_sending_settings_are_rejected(tmp_path, lines):
    path = tmp_path / "c.toml"
    start = 'public_url = "https://m.example"\nstate_dir = "/x"\nengine = "fake"\n[accounts.main]\naddress = "a@b.c"\n'
    for fine in (HOST, HOST + ANYONE, HOST + "send_limit = 0"):
        path.write_text(start + fine)
        load(path)
    path.write_text(start + lines)
    with pytest.raises(ConfigError, match="accounts.main"):
        load(path)


def test_port_587_means_starttls():
    assert account(smtp_port=587).smtp_starttls and not account(smtp_port=465).smtp_starttls


@pytest.mark.parametrize("host,line,expected", [
    ("smtp.exmail.qq.com", "", False), ("smtp.qq.com", "", False),
    ("smtp.exmail.qq.com", "save_sent_copy = true", True), ("smtp.163.com", "", False), ("smtp.yeah.net", "", False),
    ("smtp.gmail.com", "", False), ("smtp.qiye.163.com", "", True),
    ("smtp.example.com", "", True), ("smtp.example.com", "save_sent_copy = false", False), ("notqq.com", "", True),
])
def test_some_servers_keep_the_copies_themselves(tmp_path, host, line, expected):
    path = tmp_path / "c.toml"
    start = 'public_url = "https://m.example"\nstate_dir = "/x"\nengine = "fake"\n[accounts.main]\naddress = "a@b.c"\n'
    path.write_text(f'{start}smtp_host = "{host}"\n{ANYONE}{line}\n')
    assert load(path).accounts["main"].save_sent_copy is expected


def test_no_copy_is_reported_when_the_mail_server_keeps_it(tmp_path):
    result = asyncio.run(MailSender(FakeEngine(), Outbox(tmp_path)).send(account(save_sent_copy=False), message()))
    assert result["status"] == "sent" and "copy_saved_in" not in result


REFUSED = {"status": "failed", "mailbox": "Sent Messages", "detail": None}


@pytest.mark.parametrize("save,answer,copies,good,says", [
    (True, None, [1, 1, 1], True, ["Copies in Sent: 1"]),
    (True, None, [1, 2], True, ["Copies in Sent: 2", "save_sent_copy = false"]),
    (True, REFUSED, [0, 1], True, ["refused to save", "Copies in Sent Messages: 1", "save_sent_copy = false"]),
    (False, NO_COPY, [0, 0, 1], True, ["Copies in Sent Messages: 1"]),
    (False, NO_COPY, [0] * 12, True, ["Copies in Sent Messages: 0", "The message was sent"]),
])
def test_the_test_message_looks_for_copies(tmp_path, monkeypatch, capsys, save, answer, copies, good, says):
    counts = iter(copies)

    class Engine(FakeEngine):
        async def call(self, tool, args):
            if tool == "list_mailboxes":
                return {"result": [{"name": n, "flags": []} for n in ("INBOX", "Sent Messages")]}
            if tool == "send_email":
                result = await super().call(tool, args)
                return result | ({"sent_copy": answer} if answer else {})
            assert args["mailbox"] == ("Sent Messages" if answer else "Sent")
            row = {"email_id": "1", "subject": self.sent[0]["subject"], "sender": ""}
            row["date"] = "2026-12-26T10:00:00+00:00"
            count = next(counts)
            return {"mailbox": args["mailbox"], "total": count, "emails": [row] * count}

    monkeypatch.setattr(mailbox, "ImapEngine", lambda *_: Engine())
    config = SimpleNamespace(engine_home=tmp_path, search_encoding="auto", state_dir=tmp_path)
    box = account(save_sent_copy=save)
    assert asyncio.run(mailbox._send_test(config, box, "a@example.com", wait=0)) is good
    output = capsys.readouterr().out
    assert all(words in output for words in says) and next(counts, None) is None
    assert ("save_sent_copy = false" in output) is ("save_sent_copy = false" in says)
