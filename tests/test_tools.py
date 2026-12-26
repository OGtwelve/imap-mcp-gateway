import asyncio
import logging

import pytest
from conftest import dumps

from mail_mcp.config import Account, ConfigError, load
from mail_mcp.engine import ENGINE_TOOLS, EngineError, FakeEngine, ImapEngine

INBOX = {"account": "main", "folder": "INBOX"}
EVERY_FOLDER = pytest.mark.parametrize("h", [""], indirect=True)
DRAFT = {"account": "main", "to": ["a@example.com"], "subject": "Hi", "body": "Hello"}


@pytest.fixture
def token(h):
    return h.tokens()["access_token"]


def test_exact_tool_list_and_annotations(h, token):
    tools = {t["name"]: t for t in h.rpc("tools/list", token=token).json()["result"]["tools"]}
    assert set(tools) == {"list_accounts", "search_messages", "read_message", "save_draft"}
    assert {n for n, t in tools.items() if t["annotations"]["readOnlyHint"]} == set(tools) - {"save_draft"}


@pytest.mark.parametrize("name", [
    "delete_emails", "email_command", "send_email", "send_message", "send_draft", "forward_email", "get_emails_content",
])
def test_engine_tools_cannot_be_called_by_name(h, token, name):
    assert h.tool(name, {"account_name": "main"}, token)["isError"]
    assert h.engine.calls == []


def test_search_and_read_in_allowed_folder(h, token):
    found = h.tool("search_messages", INBOX | {"subject": "项目会议"}, token)["structuredContent"]
    assert [m["email_id"] for m in found["emails"]] == ["101"] and "body" not in found["emails"][0]
    message = h.tool("read_message", INBOX | {"email_id": "101"}, token)["structuredContent"]["message"]
    assert "周四下午三点" in message["body"]
    assert h.engine.calls[-1][1]["mark_as_read"] is False


@pytest.mark.parametrize("folder", ["Archive", "archive", "inbox", " INBOX", "INBOX/", "Drafts", "Sent Messages", ""])
def test_other_folders_are_refused_before_the_engine(h, token, folder):
    for name, extra in (("search_messages", {}), ("read_message", {"email_id": "900"})):
        result = h.tool(name, {"account": "main", "folder": folder} | extra, token)
        assert result["isError"] and "Archived" not in dumps(result)
    assert h.engine.calls == []


@pytest.mark.parametrize("args,warned", [
    ({"subject": "项目会议"}, False),
    ({"subject": "没有这个词"}, False),
    ({"text": "没有这个词"}, True),
    ({"subject": "nothing"}, False),
    ({}, False),
])
def test_chatgpt_is_warned_about_a_doubtful_search(h, token, args, warned):
    result = h.tool("search_messages", INBOX | args, token)["structuredContent"]
    assert ("warning" in result) is warned


def test_message_in_another_folder_is_not_reachable_by_id(h, token):
    result = h.tool("read_message", INBOX | {"email_id": "900"}, token)
    assert result["isError"] and "archived" not in dumps(result)


def test_a_folder_list_hides_other_folder_names(h, token):
    accounts = h.tool("list_accounts", {}, token)["structuredContent"]["accounts"]
    assert accounts[0]["readable_folders"] == ["INBOX"] and h.engine.calls == []


@EVERY_FOLDER
def test_without_a_folder_list_everything_is_readable(h, token):
    accounts = h.tool("list_accounts", {}, token)["structuredContent"]["accounts"]
    assert accounts[0]["readable_folders"] == ["INBOX", "Archive", "Drafts"]
    archived = {"account": "main", "folder": "Archive"}
    assert h.tool("search_messages", archived, token)["structuredContent"]["total"] == 1
    assert "archived" in dumps(h.tool("read_message", archived | {"email_id": "900"}, token))
    assert h.tool("search_messages", {"account": "main"}, token)["structuredContent"]["mailbox"] == "INBOX"
    assert "every folder" in h.http.get(h.login_path()).text


@EVERY_FOLDER
def test_without_a_folder_list_sending_and_deleting_stay_impossible(h, token):
    for name in ("send_email", "delete_emails", "move_emails", "email_command"):
        assert h.tool(name, {"account_name": "main"}, token)["isError"]
    assert h.engine.calls == []


def test_unknown_account_is_refused(h, token):
    assert h.tool("search_messages", {"account": "other", "folder": "INBOX"}, token)["isError"]
    assert h.tool("save_draft", DRAFT | {"account": "other"}, token)["isError"]
    assert h.engine.calls == []


def test_draft_is_saved_not_sent(h, token):
    result = h.tool("save_draft", DRAFT, token)["structuredContent"]
    assert result["sent"] is False and len(h.engine.drafts) == 1
    assert [name for name, _ in h.engine.calls] == ["save_draft"]


@pytest.mark.parametrize(
    "extra", [{"attachments": ["/etc/passwd"]}, {"bcc": ["x@evil.example"]}, {"from_address": "x@y.z"}]
)
def test_dangerous_draft_arguments_never_reach_the_engine(h, token, extra):
    h.tool("save_draft", DRAFT | extra, token)
    assert all(not (set(args) & set(extra)) for _, args in h.engine.calls)


QUIET = 'quiet_senders = ["Billing@example.com", "news.example"]'


@pytest.mark.parametrize("h", [QUIET], indirect=True)
def test_muted_senders_are_left_out_unless_asked_for(h, token):
    everything = {"101", "102"}
    listed = h.tool("search_messages", INBOX, token)["structuredContent"]
    assert [m["email_id"] for m in listed["emails"]] == ["101"] and listed["left_out_from_muted_senders"] == 1
    for args in ({"include_quiet": True}, {"sender": "example.com"}, {"subject": ""} | {"include_quiet": True}):
        found = h.tool("search_messages", INBOX | args, token)["structuredContent"]
        assert {m["email_id"] for m in found["emails"]} == everything and "left_out_from_muted_senders" not in found
    for args in ({"sender": "billing"}, {"subject": "invoice"}, {"text": "invented invoice"}):
        found = h.tool("search_messages", INBOX | args, token)["structuredContent"]
        assert [m["email_id"] for m in found["emails"]] == ["102"], args
    assert not h.tool("read_message", INBOX | {"email_id": "102"}, token)["isError"]


@pytest.mark.parametrize("h", [QUIET], indirect=True)
def test_a_page_of_muted_mail_does_not_look_like_an_empty_inbox(h, token):
    real, muted = h.engine._mail[:2]

    def listing(mail, **args):
        h.engine._mail = [m | {"email_id": str(n)} for n, m in enumerate(mail, 1)]
        found = h.tool("search_messages", INBOX | args, token)["structuredContent"]
        shown = [m["email_id"] for m in found["emails"]]
        return shown, found.get("left_out_from_muted_senders"), found.get("more", "")[-7:]

    assert listing([muted] * 22 + [real]) == (["23"], 22, "")
    assert listing([muted] * 10 + [real] * 2) == (["11", "12"], 10, "")
    assert listing([real] + [muted] * 9 + [real]) == (["1"], 9, "page=2.")
    assert listing([muted] * 10) == ([], 10, "")
    assert listing([muted] * 45 + [real]) == ([], 40, "page=5.")
    assert listing([muted] * 45 + [real], page=5) == (["46"], 5, "")
    assert listing([real] * 11) == ([str(n) for n in range(1, 11)], None, "")


@pytest.mark.parametrize("sender,quiet", [
    ("Billing <billing@example.com>", True), ("BILLING@EXAMPLE.COM", True), ('"News, daily" <a@news.example>', True),
    ("billing@example.com <boss@example.com>", False), ("a@sub.news.example", False),
    ("Boss <boss@example.com>", False), ("", False),
])
def test_muted_senders_are_matched_by_address(sender, quiet):
    assert Account("main", "a@b.c", quiet_senders=("billing@example.com", "news.example")).is_quiet(sender) is quiet


@pytest.mark.parametrize("value", ['"x@y.z"', '["*"]', '["Shop <x@y.z>"]'])
def test_unclear_muted_senders_are_rejected(tmp_path, value):
    path = tmp_path / "c.toml"
    start = 'public_url = "https://m.example"\nstate_dir = "/x"\nengine = "fake"\n[accounts.main]\naddress = "a@b.c"\n'
    path.write_text(f"{start}quiet_senders = {value}")
    with pytest.raises(ConfigError, match="quiet_senders"):
        load(path)


def test_one_login_covers_everything_that_is_set_up(h):
    token = h.tokens(scope="mail.read")["access_token"]
    assert not h.tool("save_draft", DRAFT, token)["isError"]


def test_draft_scope_alone_cannot_use_the_server(h):
    token = h.tokens(scope="mail.draft")["access_token"]
    assert h.rpc("tools/list", token=token).status_code == 403


def test_other_hosts_are_refused(h, token):
    assert h.rpc("tools/list", token=token, headers={"Host": "evil.example"}).status_code == 421
    assert h.rpc("tools/list", token=token, headers={"Origin": "https://evil.example"}).status_code == 403


def test_audit_has_no_subject_or_body(h, token, caplog):
    with caplog.at_level(logging.INFO, logger="mail_mcp.audit"):
        h.tool("read_message", INBOX | {"email_id": "101"}, token)
        h.tool("save_draft", DRAFT, token)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "mail_mcp.audit")
    assert '"email_id": "101"' in text and "a@example.com" in text
    assert "周四" not in text and "Hello" not in text and "Hi" not in text


@pytest.mark.parametrize("make", [FakeEngine, lambda: ImapEngine("/nonexistent")])
def test_engine_wrapper_refuses_other_tools(make):
    reading = {"list_mailboxes", "list_emails_metadata", "get_emails_content"}
    assert ENGINE_TOOLS == reading | {"save_draft", "send_email"}
    with pytest.raises(EngineError):
        asyncio.run(make().call("delete_emails", {}))


@pytest.mark.parametrize(
    "old,new",
    [
        ('"https://m.example"', '"http://m.example"'),
        ('engine = "fake"', 'engine = "other"'),
        ('["AI"]', "[]"),
        ('engine = "fake"', 'engine = "fake"\nhost = "0.0.0.0"'),
    ],
)
def test_unsafe_config_is_rejected(tmp_path, old, new):
    good = (
        'public_url = "https://m.example"\nstate_dir = "/tmp/x"\nengine = "fake"\n'
        '[accounts.main]\naddress = "a@b.c"\nreadable_folders = ["AI"]\n'
    )
    path = tmp_path / "c.toml"
    path.write_text(good)
    load(path)
    path.write_text(good.replace(old, new))
    with pytest.raises(ConfigError):
        load(path)
