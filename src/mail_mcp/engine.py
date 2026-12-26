"""Access to mail. The real engine is mcp-email-server, started per call over stdio."""

import asyncio
import itertools
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# The only engine tools this process will ever call.
ENGINE_TOOLS = frozenset({"list_mailboxes", "list_emails_metadata", "get_emails_content", "save_draft"})
CALL_TIMEOUT = 50


class EngineError(RuntimeError):
    pass


def engine_env(home: Path) -> dict[str, str]:
    return {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


class Engine(Protocol):
    huge_folders: set[tuple[str, str]]  # folders with more messages than the engine will sort

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...


async def list_messages(engine: Engine, args: dict[str, Any]) -> dict[str, Any]:
    """List one folder quickly, whatever its size."""
    folder = (str(args.get("account_name")), str(args.get("mailbox")))
    plain = not args.keys() & {"subject", "from_address", "text", "seen", "since", "before"}
    # Without a filter the engine first indexes 1,000 full headers, which can outlast CALL_TIMEOUT on every call.
    # Any filter skips that, and an empty subject matches everything.
    args = {"subject": ""} | args
    if not (plain and folder in engine.huge_folders):
        try:
            return await engine.call("list_emails_metadata", args)
        except EngineError as e:
            if "query_too_broad" not in str(e):
                raise
            if "since" in args:
                raise EngineError("too many messages; choose a shorter period with since and before") from None
        if plain:
            engine.huge_folders.add(folder)
    # The engine refuses to sort more than 10,000 messages, so go back only as far as this page needs.
    end = datetime.fromisoformat(args["before"]) if "before" in args else datetime.now(UTC)
    wanted = args.get("page", 1) * args.get("page_size", 10)
    best = None
    for days in (7, 90, 365, 1095):
        since = (end - timedelta(days=days)).isoformat()
        try:
            best = await engine.call("list_emails_metadata", args | {"since": since}) | {"only_since": since}
        except EngineError as e:
            if "query_too_broad" not in str(e):
                raise
            break
        if best["total"] >= wanted:
            break
    if best is None:
        raise EngineError("too many messages; choose a shorter period with since and before")
    return best


class ImapEngine:
    def __init__(self, home: Path, search_encoding: str = "auto"):
        # Running the module directly avoids depending on PATH. The child gets no inherited environment.
        self._params = StdioServerParameters(
            command=sys.executable,
            args=["-c", "from mcp_email_server.cli import app; app()", "stdio"],
            env=engine_env(home) | {"MCP_EMAIL_SERVER_IMAP_NON_ASCII_SEARCH": search_encoding},
            cwd=str(home),
        )
        self._slots = asyncio.Semaphore(2)
        self.huge_folders: set[tuple[str, str]] = set()

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool not in ENGINE_TOOLS:
            raise EngineError(f"engine tool not allowed: {tool}")
        async with self._slots:
            try:
                async with asyncio.timeout(CALL_TIMEOUT):
                    # The engine logs search text to stderr. Drop it so mail content stays out of the journal.
                    with open(os.devnull, "w") as devnull:
                        async with stdio_client(self._params, devnull) as (read, write):
                            async with ClientSession(read, write) as session:
                                await session.initialize()
                                result = await session.call_tool(tool, args)
            except TimeoutError:
                raise EngineError("the mail server did not answer in time") from None
        if result.isError:
            text = " ".join(getattr(c, "text", "") for c in result.content).strip()
            raise EngineError(text[:300] or "the mail engine reported an error")
        return result.structuredContent or {}


class FakeEngine:
    """Invented mail for connection tests. Never contacts a mail server."""

    def __init__(self) -> None:
        self.huge_folders: set[tuple[str, str]] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.drafts: list[dict[str, Any]] = []
        self._ids = itertools.count(1)
        rows = [
            (
                "INBOX",
                "101",
                "测试邮件:项目会议改到周四",
                "Test Sender <sender@example.com>",
                "会议改到周四下午三点,请确认是否能参加。",
            ),
            ("INBOX", "102", "Fake invoice 2026-001", "Billing <billing@example.com>", "An invented invoice."),
            ("Archive", "900", "Archived test message", "Old Sender <old@example.com>", "An archived message."),
        ]
        self._mail = [
            {
                "folder": folder,
                "email_id": uid,
                "message_id": f"<{uid}@example.com>",
                "subject": subject,
                "sender": sender,
                "to": ["owner@example.com"],
                "cc": [],
                "date": "2026-12-26T10:00:00+08:00",
                "body": body,
            }
            for folder, uid, subject, sender, body in rows
        ]

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool not in ENGINE_TOOLS:
            raise EngineError(f"engine tool not allowed: {tool}")
        self.calls.append((tool, args))
        if tool == "list_mailboxes":
            names = ("INBOX", "Archive", "Drafts")
            return {"result": [{"name": n, "delimiter": "/", "flags": []} for n in names]}
        if tool == "save_draft":
            draft = {**args, "email_id": str(next(self._ids)), "mailbox": "Drafts", "status": "saved"}
            self.drafts.append(draft)
            return {k: draft.get(k) for k in ("subject", "to", "cc", "email_id", "mailbox", "status")}
        folder = args.get("mailbox") or "INBOX"
        mail = [m for m in self._mail if m["folder"] == folder]
        if tool == "get_emails_content":
            found = [m for m in mail if m["email_id"] in args["email_ids"]]
            return {"mailbox": folder, "emails": [_without(m, "folder") for m in found]}
        for field, key in (("subject", "subject"), ("from_address", "sender"), ("text", "body")):
            if needle := args.get(field):
                mail = [m for m in mail if needle.lower() in m[key].lower()]
        for bound, keep in (("since", lambda d, b: d >= b), ("before", lambda d, b: d < b)):
            if value := args.get(bound):
                limit = datetime.fromisoformat(value)
                mail = [m for m in mail if keep(datetime.fromisoformat(m["date"]), limit)]
        return {"mailbox": folder, "total": len(mail), "emails": [_without(m, "folder", "body") for m in mail]}


def _without(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in keys}
