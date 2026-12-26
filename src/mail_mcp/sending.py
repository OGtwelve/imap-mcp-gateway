"""Sending mail. Off unless the owner names a mail server for it in the config file."""

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .attachments import File, attached
from .config import Account
from .engine import Engine, EngineError, recipients

DAY = 24 * 3600
REPEAT_WINDOW = 600  # ChatGPT repeats a call when an answer takes too long
# A bare address only. Anything else could be read differently here than by the mail server.
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
UNCERTAIN = (
    "It is unknown whether this message was sent. Do not send it again. Tell the owner to look in the Sent folder, or "
    "to ask the recipient."
)


class NotSent(RuntimeError):
    """The message was certainly not sent."""


class Outbox:
    """Remembers when messages were sent, to limit their number and refuse repeats. Holds no content or addresses."""

    def __init__(self, state_dir: Path, clock: Callable[[], float] = time.time):
        path = state_dir / "sent.sqlite3"
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        table = "sent (account TEXT NOT NULL, digest TEXT NOT NULL, at REAL NOT NULL)"
        self._db.execute(f"CREATE TABLE IF NOT EXISTS {table}")
        self._now = clock

    def reserve(self, account: Account, digest: str) -> int:
        now = self._now()
        self._db.execute("DELETE FROM sent WHERE at < ?", (now - DAY,))
        repeat = "SELECT 1 FROM sent WHERE account=? AND digest=? AND at>?"
        if self._db.execute(repeat, (account.name, digest, now - REPEAT_WINDOW)).fetchone():
            raise NotSent("the same message was already sent, or may have been, within the last 10 minutes")
        [count] = self._db.execute("SELECT count(*) FROM sent WHERE account=?", (account.name,)).fetchone()
        if account.send_limit and count >= account.send_limit:
            raise NotSent(f"the limit of {account.send_limit} messages in 24 hours is reached; save a draft instead")
        return self._db.execute("INSERT INTO sent VALUES (?,?,?)", (account.name, digest, now)).lastrowid or 0

    def release(self, row: int) -> None:
        self._db.execute("DELETE FROM sent WHERE rowid=?", (row,))


class MailSender:
    def __init__(self, engine: Engine, outbox: Outbox, log: Callable[[dict[str, Any]], None] = lambda _: None):
        self._engine = engine
        self._outbox = outbox
        self._log = log
        self._running: set[asyncio.Task[dict[str, Any]]] = set()

    async def send(self, account: Account, message: dict[str, Any], files: Sequence[File] = ()) -> dict[str, Any]:
        """Send one plain-text message: to, cc, subject, body, in_reply_to, references."""
        # Once started, sending finishes even if ChatGPT hangs up. Stopping halfway would leave the result unknown.
        task = asyncio.create_task(self._logged(account, message, files))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        return await asyncio.shield(task)

    async def _logged(self, account: Account, message: dict[str, Any], files: Sequence[File]) -> dict[str, Any]:
        record = {"tool": "send_message", "account": account.name, "recipients": recipients(message)}
        record |= {"files": len(files)} if files else {}
        started, outcome = time.monotonic(), "error"
        try:
            check(account, message)
            result = await self._send(account, message, files)
            outcome = result["status"]
            return result
        except NotSent:
            outcome = "not sent"
            raise
        finally:
            self._log(record | {"result": outcome, "seconds": round(time.monotonic() - started, 2)})

    async def _send(self, account: Account, message: dict[str, Any], files: Sequence[File]) -> dict[str, Any]:
        contents = sorted([name, hashlib.sha256(data).hexdigest()] for name, data in files)
        people = sorted(a.lower() for a in recipients(message))
        content = json.dumps([people, message["subject"], message["body"], contents])
        row = 0
        try:
            with attached(files) as extra:
                row = self._outbox.reserve(account, hashlib.sha256(content.encode()).hexdigest())
                result = await self._engine.call("send_email", {"account_name": account.name, **message, **extra})
        except EngineError as e:
            if e.uncertain:
                return {"status": "unknown", "advice": UNCERTAIN}
            self._outbox.release(row)
            raise NotSent(str(e)) from None
        by_status: dict[str, list[str]] = {"succeeded": [], "failed": [], "unknown": []}
        for item in result["delivery"]:
            by_status[item["status"]].append(item["target"])
        if not by_status["succeeded"] and not by_status["unknown"]:
            self._outbox.release(row)
            reasons = sorted({str(item.get("detail")) for item in result["delivery"]})
            raise NotSent(f"the mail server refused it ({', '.join(reasons)})")
        copy = result["sent_copy"]
        answer: dict[str, Any] = {
            "status": "unknown" if by_status["unknown"] else "partly sent" if by_status["failed"] else "sent",
            "accepted_for": by_status["succeeded"],
            "message_id": result.get("message_id"),
        }
        if account.save_sent_copy:
            answer["copy_saved_in"] = copy["mailbox"] if copy["status"] == "succeeded" else None
        if files:
            answer["attached"] = [name for name, _ in files]
        if by_status["failed"]:
            answer["refused_for"] = by_status["failed"]
        if by_status["unknown"]:
            answer["advice"] = UNCERTAIN
        return answer


def check(account: Account, message: dict[str, Any]) -> None:
    if not account.can_send:
        raise NotSent("sending is turned off for this account; save a draft instead")
    if wrong := [a for a in recipients(message) if not ADDRESS.fullmatch(a)]:
        raise NotSent(f"use bare addresses such as name@example.com, not {wrong[0]!r}")
    if refused := [a for a in recipients(message) if not account.may_send_to(a)]:
        raise NotSent(
            f"the owner has not allowed sending to {', '.join(refused)}; allowed: {', '.join(account.send_to)}. "
            "Save a draft instead"
        )
    headers = [message["subject"], message.get("in_reply_to") or "", message.get("references") or ""]
    if any(ord(c) < 32 or ord(c) == 127 for c in "".join(headers)):
        raise NotSent("the subject and message IDs must be a single line")
