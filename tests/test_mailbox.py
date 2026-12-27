import imaplib
import smtplib

import pytest

from mail_mcp.config import load
from mail_mcp.mailbox import DRAFTS, SENT, decode_folder, measure_inbox, parse_folders, pick, setup_mailbox

ROWS = [
    rb'(\HasNoChildren) "/" "INBOX"',
    rb'(\HasNoChildren) "/" "Drafts"',
    rb'(\HasChildren) "/" "&UXZO1mWHTvZZOQ-"',
    rb'(\HasNoChildren) "/" "&UXZO1mWHTvZZOQ-/AI"',
    rb'(\HasNoChildren) NIL R&-D',
]


def test_folder_names_are_decoded():
    assert list(parse_folders(ROWS)) == ["INBOX", "Drafts", "其他文件夹", "其他文件夹/AI", "R&D"]
    assert decode_folder("&g0l6P3ux-") == "草稿箱"


class StalledInbox:
    """Answers the search, then never sends the dates."""

    state = "AUTH"

    def select(self, *_, **__):
        return "OK", [b"3"]

    def uid(self, command, *_):
        if command == "FETCH" and _[0] != "1":
            raise TimeoutError("timed out")
        if command == "FETCH":
            return "OK", [b'1 (UID 1 INTERNALDATE "05-Nov-2026 08:00:00 +0000")']
        return "OK", [b"1 2 3"]

    def shutdown(self): ...


def test_a_stalled_inbox_is_reported_and_does_not_stop_setup():
    client = StalledInbox()
    report = measure_inbox(client)
    assert report.startswith("INBOX: 3 messages, search")
    assert report.endswith(", oldest from 2026-11-05 then stopped: timed out")
    assert client.state == "LOGOUT"


def test_a_refused_inbox_is_not_reported_as_empty():
    client = StalledInbox()
    client.error = imaplib.IMAP4.error
    client.select = lambda *_, **__: ("NO", [b"SELECT Unsafe Login. Please contact kefu@188.com for help"])
    assert measure_inbox(client).startswith("INBOX: then stopped: SELECT Unsafe Login")


# Folder names seen at QQ, NetEase, Alibaba and Feishu, without marks.
@pytest.mark.parametrize("names,drafts,sent", [
    (["INBOX", "Sent Messages", "Drafts", "Deleted Messages", "Junk"], "Drafts", "Sent Messages"),
    (["INBOX", "草稿箱", "已发送", "已删除", "垃圾邮件"], "草稿箱", "已发送"),
    (["INBOX", "草稿", "已发送", "已删除邮件", "垃圾邮件"], "草稿", "已发送"),
])
def test_folders_of_chinese_providers(names, drafts, sent):
    folders = dict.fromkeys(names, [])
    assert (pick("", DRAFTS, folders), pick("", SENT, folders)) == (drafts, sent)


@pytest.mark.parametrize("host,expected", [
    ("imap.163.com", True), ("IMAP.126.com", True), ("imap.yeah.net", True), ("imap.vip.163.com", True),
    ("imap.188.com", True), ("imap.qiye.163.com", False), ("imap.qq.com", False), ("imap.163.com.example", False),
])
def test_netease_is_never_asked_for_words(tmp_path, host, expected):
    path = tmp_path / "c.toml"
    path.write_text(
        'public_url = "https://m.example"\nstate_dir = "/x"\nengine = "imap"\n'
        f'[accounts.main]\naddress = "a@b.c"\nimap_host = "{host}"\n'
    )
    assert load(path).no_words == ({"main"} if expected else set())


def test_marked_drafts_folder_wins_over_a_name():
    rows = [rb'(\Drafts) "/" "Entwurf"', rb'() "/" "Drafts"']
    assert pick("", DRAFTS, parse_folders(rows)) == "Entwurf"


@pytest.mark.parametrize("rows,configured,expected", [
    (ROWS, "", "Drafts"),
    ([rb'() "/" "&g0l6P3ux-"'], "", "草稿箱"),
    ([rb'() "/" "INBOX"'], "", None),
    ([rb'() "/" "Drafts"', rb'() "/" "&g0l6P3ux-"'], "", None),
    (ROWS, "INBOX", "INBOX"),
    (ROWS, "Missing", None),
])
def test_drafts_folder_choice(rows, configured, expected):
    assert pick(configured, DRAFTS, parse_folders(rows)) == expected


def test_a_failed_login_keeps_the_previous_mailbox(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(
        f'public_url = "https://m.example"\nstate_dir = "{tmp_path}"\nengine = "imap"\n'
        '[accounts.main]\naddress = "a@b.c"\nimap_host = "new.example"\nimap_port = 1993\n'
    )
    config = load(path)
    config.engine_home.mkdir()
    (config.engine_home / "engine.sqlite3").write_text("previous settings")
    tried = []

    def refuse(host, port, **_):
        tried.append((host, port))
        raise OSError("connection refused")

    monkeypatch.setattr("imaplib.IMAP4_SSL", refuse)
    monkeypatch.setattr("getpass.getpass", lambda _: "secret")
    with pytest.raises(SystemExit, match="main: login failed: connection refused"):
        setup_mailbox(config)
    assert tried == [("new.example", 1993)]
    assert (config.engine_home / "engine.sqlite3").read_text() == "previous settings"


@pytest.mark.parametrize("rows,configured,expected", [
    ([rb'() "/" "INBOX"', rb'() "/" "Sent Messages"', rb'() "/" "Drafts"'], "", "Sent Messages"),
    ([rb'(\Sent) "/" "Gesendet"', rb'() "/" "Sent"'], "", "Gesendet"),
    ([rb'(\Sent) "/" "Sent"', rb'() "/" "Sent Messages"'], "Sent Messages", "Sent Messages"),
    ([rb'() "/" "Sent"', rb'() "/" "Sent Messages"'], "", None),
])
def test_sent_folder_choice(rows, configured, expected):
    assert pick(configured, SENT, parse_folders(rows)) == expected


def test_a_failed_login_for_sending_keeps_the_previous_mailbox(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(
        f'public_url = "https://m.example"\nstate_dir = "{tmp_path}"\nengine = "imap"\n'
        '[accounts.main]\naddress = "a@b.c"\nimap_host = "i.example"\n'
        'smtp_host = "s.example"\nsmtp_port = 587\nsend_to = ["*"]\n'
    )
    config = load(path)
    config.engine_home.mkdir()
    (config.engine_home / "engine.sqlite3").write_text("previous settings")
    steps = []

    class Client:
        def __init__(self, host, port, **_):
            steps.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *_): ...

        def starttls(self, context):
            steps.append("encrypted" if context.check_hostname else "encrypted, name not checked")

        def login(self, user, password):
            steps.append((user, password))
            raise smtplib.SMTPAuthenticationError(535, b"wrong password")

    monkeypatch.setattr("smtplib.SMTP", Client)
    monkeypatch.setattr("getpass.getpass", lambda _: "secret")
    monkeypatch.setattr("mail_mcp.mailbox.list_folders", lambda *_: ({"INBOX": [], "Drafts": []}, "INBOX: 0"))
    with pytest.raises(SystemExit, match="login to s.example for sending failed"):
        setup_mailbox(config)
    assert steps == [("s.example", 587), "encrypted", ("a@b.c", "secret")]
    assert (config.engine_home / "engine.sqlite3").read_text() == "previous settings"
