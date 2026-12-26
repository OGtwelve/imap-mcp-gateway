import asyncio
import logging
from datetime import UTC, datetime

import pytest
from conftest import dumps

from mail_mcp.config import ConfigError, load
from mail_mcp.engine import ENGINE_TOOLS, EngineError, FakeEngine, ImapEngine, list_messages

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


@pytest.mark.parametrize("name", ["delete_emails", "email_command", "send_email", "send_draft", "get_emails_content"])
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


def test_plain_listing_skips_the_slow_index(h, token):
    result = h.tool("search_messages", INBOX, token)["structuredContent"]
    assert result["total"] == 2 and "only_since" not in result
    assert h.engine.calls[-1][1]["subject"] == ""


class HugeFolder(FakeEngine):
    """Accepts only periods of up to a year, and says how many messages each period holds."""

    per_day = 1

    async def call(self, tool, args):
        await super().call(tool, args)
        end = datetime.fromisoformat(args["before"]) if "before" in args else datetime.now(UTC)
        days = (end - datetime.fromisoformat(args["since"])).days if "since" in args else 9999
        if days > 366:
            raise EngineError("query_too_broad: metadata search exceeded 10000 candidate UIDs")
        return {"total": days * self.per_day, "emails": []}


def test_a_huge_folder_goes_back_only_as_far_as_needed():
    engine = HugeFolder()
    ask = lambda **args: asyncio.run(list_messages(engine, {"account_name": "main", "mailbox": "INBOX"} | args))
    before = "2027-01-01T00:00:00+08:00"
    assert ask(before=before, page_size=5)["only_since"] == "2026-12-25T00:00:00+08:00"
    assert ask(before=before, page_size=25, page=3)["only_since"] == "2026-10-03T00:00:00+08:00"
    assert ask(before=before, page_size=25, page=100)["total"] == 365, "the longest period that is accepted"
    engine.calls.clear()
    assert ask(page_size=5)["total"] == 7 and len(engine.calls) == 2
    assert ask(page_size=5)["total"] == 7 and len(engine.calls) == 3, "remembers that the folder is huge"
    assert ask(subject="x", page_size=5)["total"] == 7 and len(engine.calls) == 5, "a search tries all mail first"
    with pytest.raises(EngineError, match="shorter period"):
        ask(since="2001-01-01T00:00:00+00:00")
    assert len(engine.calls) == 6, "a period chosen by the caller is never changed"


@pytest.mark.parametrize("args,warned", [
    ({"subject": "项目会议"}, False),
    ({"subject": "没有这个词"}, True),
    ({"text": "没有这个词"}, True),
    ({"subject": "nothing"}, False),
    ({}, False),
])
def test_chatgpt_is_warned_about_a_doubtful_search(h, token, args, warned):
    result = h.tool("search_messages", INBOX | args, token)["structuredContent"]
    assert ("warning" in result) is warned


def test_chatgpt_is_warned_when_the_server_ignores_the_search(h, token, monkeypatch):
    everything = asyncio.run(FakeEngine().call("list_emails_metadata", {"mailbox": "INBOX"}))
    monkeypatch.setattr(h.engine, "call", lambda *_: asyncio.sleep(0, everything))
    assert "warning" in h.tool("search_messages", INBOX | {"subject": "invoice"}, token)["structuredContent"]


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


def test_read_scope_cannot_draft(h):
    token = h.tokens(scope="mail.read")["access_token"]
    assert not h.tool("list_accounts", {}, token)["isError"]
    assert h.tool("save_draft", DRAFT, token)["isError"]
    assert h.engine.calls == []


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
    assert ENGINE_TOOLS == {"list_mailboxes", "list_emails_metadata", "get_emails_content", "save_draft"}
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
