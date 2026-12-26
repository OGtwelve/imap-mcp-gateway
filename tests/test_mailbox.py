import pytest

from mail_mcp.config import Account, load
from mail_mcp.mailbox import decode_folder, measure_inbox, parse_folders, pick_drafts, setup_mailbox

ROWS = [
    rb'(\HasNoChildren) "/" "INBOX"',
    rb'(\HasNoChildren) "/" "Drafts"',
    rb'(\HasChildren) "/" "&UXZO1mWHTvZZOQ-"',
    rb'(\HasNoChildren) "/" "&UXZO1mWHTvZZOQ-/AI"',
    rb'(\HasNoChildren) NIL R&-D',
]


def account(drafts=""):
    return Account("main", "a@b.c", ("AI",), drafts_folder=drafts)


def test_folder_names_are_decoded():
    assert list(parse_folders(ROWS)) == ["INBOX", "Drafts", "其他文件夹", "其他文件夹/AI", "R&D"]
    assert decode_folder("&g0l6P3ux-") == "草稿箱"


class StalledInbox:
    """Answers the search, then never sends the dates."""

    state = "AUTH"

    def select(self, *_, **__): ...

    def uid(self, command, *_):
        if command == "FETCH":
            raise TimeoutError("timed out")
        return "OK", [b"1 2 3"]

    def shutdown(self): ...


def test_a_stalled_inbox_is_reported_and_does_not_stop_setup():
    client = StalledInbox()
    report = measure_inbox(client)
    assert report.startswith("INBOX: 3 messages, search") and report.endswith("then stopped: timed out")
    assert client.state == "LOGOUT"


def test_marked_drafts_folder_wins_over_a_name():
    rows = [rb'(\Drafts) "/" "Entwurf"', rb'() "/" "Drafts"']
    assert pick_drafts(account(), parse_folders(rows)) == "Entwurf"


@pytest.mark.parametrize("rows,configured,expected", [
    (ROWS, "", "Drafts"),
    ([rb'() "/" "&g0l6P3ux-"'], "", "草稿箱"),
    ([rb'() "/" "INBOX"'], "", None),
    ([rb'() "/" "Drafts"', rb'() "/" "&g0l6P3ux-"'], "", None),
    (ROWS, "INBOX", "INBOX"),
    (ROWS, "Missing", None),
])
def test_drafts_folder_choice(rows, configured, expected):
    assert pick_drafts(account(configured), parse_folders(rows)) == expected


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
