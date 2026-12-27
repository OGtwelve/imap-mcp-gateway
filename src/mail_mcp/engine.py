"""Access to mail. The real engine is mcp-email-server, started per call over stdio."""

import asyncio
import itertools
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# The only engine tools this process will ever call.
ENGINE_TOOLS = frozenset({"list_mailboxes", "list_emails_metadata", "get_emails_content", "save_draft", "send_email"})
CALL_TIMEOUT = 50


class EngineError(RuntimeError):
    def __init__(self, message: str, uncertain: bool = False):
        super().__init__(message)
        self.uncertain = uncertain  # the engine was cut off, so what it did is unknown


def engine_env(home: Path) -> dict[str, str]:
    return {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


class Engine(Protocol):
    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...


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

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool not in ENGINE_TOOLS:
            raise EngineError(f"engine tool not allowed: {tool}")
        async with self._slots:
            result = None
            try:
                async with asyncio.timeout(CALL_TIMEOUT) as limit:
                    # The engine logs search text to stderr. Drop it so mail content stays out of the journal.
                    with open(os.devnull, "w") as devnull:
                        async with stdio_client(self._params, devnull) as (read, write):
                            async with ClientSession(read, write) as session:
                                await session.initialize()
                                result = await session.call_tool(tool, args)
            except TimeoutError:
                raise EngineError("the mail server did not answer in time", uncertain=True) from None
            except BaseExceptionGroup as e:
                # An answer that arrives while the engine is being stopped makes the stdio client fail with its own
                # error, which hides why it was stopped.
                if asyncio.current_task().cancelling():
                    raise asyncio.CancelledError from None
                if limit.expired():
                    raise EngineError("the mail server did not answer in time", uncertain=True) from None
                if result is None:
                    raise EngineError("the mail engine stopped unexpectedly", uncertain=True) from e
        if result.isError:
            text = " ".join(getattr(c, "text", "") for c in result.content).strip()
            raise EngineError(text[:300] or "the mail engine reported an error")
        return result.structuredContent or {}


class FakeEngine:
    """Invented mail for connection tests. Never contacts a mail server."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.drafts: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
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
        if tool == "send_email":
            self.sent.append(args)
            return {
                "delivery": [{"status": "succeeded", "target": a, "detail": None} for a in recipients(args)],
                "message_id": f"<sent-{len(self.sent)}@example.com>",
                "sent_copy": {"status": "succeeded", "mailbox": "Sent", "detail": None},
            }
        folder = args.get("mailbox") or "INBOX"
        mail = [m for m in self._mail if m["folder"] == folder]
        if tool == "get_emails_content":
            found = [m for m in mail if m["email_id"] in args["email_ids"]]
            return {"mailbox": folder, "emails": [_without(m, "folder") for m in found]}
        for field, keys in (("subject", "subject"), ("from_address", "sender"), ("text", "subject sender body")):
            if needle := args.get(field):
                mail = [m for m in mail if any(needle.lower() in m[key].lower() for key in keys.split())]
        for bound, keep in (("since", lambda d, b: d >= b), ("before", lambda d, b: d < b)):
            if value := args.get(bound):
                limit = datetime.fromisoformat(value)
                mail = [m for m in mail if keep(datetime.fromisoformat(m["date"]), limit)]
        page, size = args.get("page", 1), args.get("page_size", 10)
        rows = [_without(m, "folder", "body") for m in mail[(page - 1) * size : page * size]]
        return {"mailbox": folder, "page": page, "page_size": size, "total": len(mail), "emails": rows}


def recipients(args: dict[str, Any]) -> list[str]:
    return [*args["to"], *args.get("cc", [])]


def _without(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in keys}
