"""Watch folders that ChatGPT subscribed to, and post an event for new mail.

Nothing about a message is stored: only how far each subscription has got, as UIDs. A message is read from the mail
server again whenever its event has to be sent again.
"""

import asyncio
import binascii
import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import ssl
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import message_from_bytes, policy
from importlib.metadata import version
from typing import Any, Protocol

import aioimaplib

from .config import Account, Config, listed
from .engine import engine_env
from .events import EVENT, DeliveryError, Position, Post, Store, Subscription, deliver

audit = logging.getLogger("mail_mcp.audit")

# Seconds after which a folder is looked at even if the server reported nothing. Reports can be missing: Dovecot can put
# waiting connections to sleep (imap_hibernate_timeout), and is silent about a message that arrives at that moment.
RECHECK = 25
POLL = 20  # the same for servers without IDLE
GAP = 30  # at least this long between two events of one subscription; what arrives meanwhile goes into the next one
MAX_LISTED = 20  # messages named in one event
RETRY = (10, 30, 60, 300, 900)  # after a failed delivery
RECONNECT = (5, 15, 60, 300)
LOGIN_REFUSED = 900  # providers lock accounts that keep trying
COMMAND_TIMEOUT, FETCH_TIMEOUT = 30, 120

FIELDS = "FROM SUBJECT LIST-ID LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED"
_BUSY = (b"[UNAVAILABLE]", b"[LIMIT]", b"[INUSE]", b"[SERVERBUG]")  # RFC 5530 and 9051: not about the password
_ROBOT = re.compile(r"(?:no|do-?not)[-_.]?reply.*|mailer-daemon|notifications?", re.IGNORECASE)


class WatchError(Exception):
    """The text is a fixed category and never something the mail server sent."""


class LoginRefused(WatchError):
    pass


@dataclass(frozen=True)
class NewMail:
    uid: int
    sender: str  # as written in the message
    address: str
    subject: str
    received: str
    automatic: bool


class Folder(Protocol):
    """An open connection to one folder."""

    validity: int
    last: int  # the highest UID when the folder was opened
    how: str

    async def wait(self, seconds: float) -> None: ...
    async def newer_than(self, uid: int) -> list[NewMail]: ...
    async def close(self) -> None: ...


# mail server


class ImapFolder:
    def __init__(self, account: Account, client: aioimaplib.IMAP4):
        self._account, self._client = account, client
        self.validity = self.last = 0
        self.how = ""
        self._news = False  # the server reported a new message since the last look
        self._listen()

    def _listen(self) -> None:
        """Notice every report of new mail. The library drops those that arrive while it waits for something else."""
        protocol = self._client.protocol
        passed_on = protocol._untagged_response

        def notice(line: bytes) -> Any:
            self._news = self._news or bool(re.match(rb"\* \d+ EXISTS", line))
            return passed_on(line)

        protocol._untagged_response = notice

    @classmethod
    async def open(cls, account: Account, password: str, name: str) -> "ImapFolder":
        where = {"host": account.imap_host, "port": account.imap_port, "timeout": COMMAND_TIMEOUT}
        if account.imap_tls:
            client: aioimaplib.IMAP4 = aioimaplib.IMAP4_SSL(**where, ssl_context=ssl.create_default_context())
        else:
            client = aioimaplib.IMAP4(**where)
        folder = cls(account, client)
        try:
            await client.wait_hello_from_server()
            await folder._log_in(password)
            await folder._examine(name)
        except BaseException:
            await folder.close()
            raise
        return folder

    async def _log_in(self, password: str) -> None:
        answer = await self._client.login(self._account.imap_user or self._account.address, password)
        if answer.result != "OK":
            if any(code in line.upper() for line in answer.lines for code in _BUSY):
                raise WatchError("mail server is busy or has too many connections")
            raise LoginRefused("login refused")
        await self._client.protocol.capability()  # some servers offer more after the login
        if self._client.has_capability("ID"):  # without it, NetEase refuses to open folders: "Unsafe Login"
            me = f'("name" "imap-mcp-gateway" "version" "{version("imap-mcp-gateway")}")'
            await self._run("ID", me)
        self.how = "push" if self._client.has_capability("IDLE") else f"every {POLL}s"

    async def _run(self, name: str, *args: str) -> aioimaplib.Response:
        protocol = self._client.protocol
        return await protocol.execute(aioimaplib.Command(name, protocol.new_tag(), *args, timeout=COMMAND_TIMEOUT))

    async def _examine(self, name: str) -> None:
        # Read-only: nothing here can mark a message as read.
        answer = await self._client.examine(quote_folder(name))
        if answer.result != "OK":
            raise WatchError("folder cannot be opened")
        self._client.protocol.state = aioimaplib.SELECTED  # the library forgets this for EXAMINE
        text = b"\n".join(line for line in answer.lines if isinstance(line, bytes))
        validity, following = (re.search(rb"\[%s (\d+)" % key, text) for key in (b"UIDVALIDITY", b"UIDNEXT"))
        self.validity = int(validity[1]) if validity else 0
        if following:
            self.last = int(following[1]) - 1
        elif not re.search(rb"(?m)^0 EXISTS", text):  # UIDNEXT is optional, but the last message tells as well
            self.last = max((m.uid for m in await self._fetch("*")), default=0)

    async def wait(self, seconds: float) -> None:
        """Return after a while, or as soon as the server reports a new message."""
        if self._news:  # it did so during the last look, which may have missed it
            self._news = False  # only once: if nobody looks, the next wait has to be a real one
            return
        idle = await self._start_idle() if self.how == "push" else None
        if idle is None:
            await asyncio.sleep(min(seconds, POLL))
        else:
            ends = time.monotonic() + min(seconds, RECHECK)
            try:
                while (left := ends - time.monotonic()) > 0 and not idle.done() and not self._news:
                    # Short steps, because a connection that is gone reports nothing here.
                    with contextlib.suppress(TimeoutError):
                        await self._client.wait_server_push(timeout=min(left, 5))
                    self._check_connection()
            finally:
                self._client.idle_done()
            await asyncio.wait_for(idle, COMMAND_TIMEOUT)
        self._check_connection()
        await self._client.noop()  # some servers mention new mail only now

    async def _start_idle(self) -> asyncio.Future[Any] | None:
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                return await self._client.idle_start(timeout=RECHECK * 2)
        except aioimaplib.Abort:  # offered, but refused
            self._check_connection()
            self.how = f"every {POLL}s"
            return None

    def _check_connection(self) -> None:
        transport = self._client.protocol.transport
        if transport is None or transport.is_closing():
            raise WatchError("connection lost")

    async def newer_than(self, uid: int) -> list[NewMail]:
        self._news = False
        # By UID range, because some servers ignore the conditions of a search. "n:*" always includes the last message.
        return sorted((m for m in await self._fetch(f"{uid + 1}:*") if m.uid > uid), key=lambda m: m.uid)

    async def _fetch(self, uids: str) -> list[NewMail]:
        items = f"(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS ({FIELDS})])"
        answer = await self._client.protocol.fetch(uids, items, by_uid=True, timeout=FETCH_TIMEOUT)
        if answer.result != "OK":
            raise WatchError("messages cannot be listed")
        return parse_fetch(answer.lines)

    async def close(self) -> None:
        protocol = self._client.protocol
        with contextlib.suppress(Exception):
            if protocol.transport is not None and not protocol.transport.is_closing():
                await asyncio.wait_for(self._client.logout(), 5)
        with contextlib.suppress(Exception):
            if protocol.transport is not None:
                protocol.transport.close()
        for task in list(self._client.tasks):
            task.cancel()


def quote_folder(name: str) -> str:
    """Encode in IMAP modified UTF-7 (RFC 3501 5.1.3), quoted."""

    def part(match: re.Match[str]) -> str:
        if match[0] == "&":
            return "&-"
        code = match[0].encode("utf-16-be")
        return "&" + binascii.b2a_base64(code, newline=False).decode().rstrip("=").replace("/", ",") + "-"

    encoded = re.sub(r"&|[^\x20-\x7e]+", part, name)
    return '"' + encoded.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_fetch(lines: list[bytes | bytearray]) -> list[NewMail]:
    """Read the answer to one FETCH. The library marks message data by its type."""
    found: list[tuple[bytes, bytes]] = []
    for line in lines:
        if isinstance(line, bytearray):
            if found:
                found[-1] = (found[-1][0], bytes(line))
        elif re.match(rb"\d+ FETCH ", line):
            found.append((line, b""))
        elif found:
            found[-1] = (found[-1][0] + b" " + line, found[-1][1])
    return [_describe(int(m[1]), text, headers) for text, headers in found if (m := re.search(rb"\bUID (\d+)", text))]


def _describe(uid: int, text: bytes, headers: bytes) -> NewMail:
    message = message_from_bytes(headers, policy=policy.default)
    sender, address = _header(message, "From"), ""
    with contextlib.suppress(Exception):  # a broken header may fail in many ways
        address = message["From"].addresses[0].addr_spec
    if "@" not in address:
        found = re.search(rb"(?im)^From:[^\r\n]*?([^\s<>\"',;:]+@[^\s<>\"',;:]+)", headers)
        address = found[1].decode("ascii", "replace") if found else ""
    robot = (
        bool(_header(message, "List-Id") or _header(message, "List-Unsubscribe"))
        or _header(message, "Precedence").lower() in {"bulk", "list", "junk"}
        or _header(message, "Auto-Submitted").lower() not in {"", "no"}
        or bool(_ROBOT.fullmatch(address.rpartition("@")[0]))
    )
    arrived = re.search(rb'INTERNALDATE "([^"]+)"', text)
    try:
        received = datetime.strptime(arrived[1].decode().strip(), "%d-%b-%Y %H:%M:%S %z").isoformat()
    except (TypeError, ValueError):
        received = ""
    return NewMail(uid, sender[:300], address, _header(message, "Subject")[:300], received, robot)


def _header(message: Any, name: str) -> str:
    try:
        text = " ".join(str(message[name] or "").split())
        return text.encode("utf-8", "replace").decode()  # an event with bytes that are no text could not be sent
    except Exception:  # the parser of the standard library fails on some broken headers
        return ""


# deciding and sending


@dataclass
class Pace:
    not_before: float = 0
    failures: int = 0


@dataclass
class Watcher:
    config: Config
    store: Store
    post: Post
    open_folder: Callable[[Account, str], Any]
    clock: Callable[[], float] = time.time
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    _pace: dict[str, Pace] = field(default_factory=dict)

    async def run(self) -> None:
        """Keep one connection for each folder that somebody subscribed to, and none otherwise."""
        tasks: dict[tuple[str, str], asyncio.Task[None]] = {}
        try:
            while True:
                self.changed.clear()
                try:
                    wanted = set(self._subscribers())
                except sqlite3.Error:  # such as a disk that is full; the folders are watched as before
                    wanted = set(tasks)
                for place in tasks.keys() - wanted:
                    tasks.pop(place).cancel()
                for place in wanted - tasks.keys():
                    tasks[place] = asyncio.create_task(self._watch(*place))
                # Another process may end subscriptions, so look again now and then.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.changed.wait(), RECHECK)
        finally:
            for task in tasks.values():
                task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)

    def _subscribers(self) -> dict[tuple[str, str], list[Subscription]]:
        found: dict[tuple[str, str], list[Subscription]] = {}
        for s in self.store.active(self.clock()):
            asked = json.loads(s.arguments)
            name = asked.get("account") or next(iter(self.config.accounts))
            folder = asked.get("folder") or "INBOX"
            account = self.config.accounts.get(name)
            if account and account.can_read(folder):  # the config may have changed since
                found.setdefault((name, folder), []).append(s)
        return found

    async def _watch(self, name: str, where: str) -> None:
        failures = 0
        while True:
            folder: Folder | None = None
            reason = "error"
            try:
                folder = await self.open_folder(self.config.accounts[name], where)
                self._log(name, result="watching", how=folder.how)
                failures = 0
                while True:
                    delay = await self.announce(folder, name, where)
                    await folder.wait(delay)
            except LoginRefused as e:
                reason, failures = str(e), len(RECONNECT)
            except WatchError as e:
                reason = str(e)
            except (TimeoutError, aioimaplib.CommandTimeout):
                reason = "timeout"
            except OSError as e:
                reason = "tls_error" if isinstance(e, ssl.SSLError) else "connection lost"
            except aioimaplib.Error:  # its text may quote the server
                reason = "unexpected answer from the mail server"
            except Exception as e:  # keep watching, but leave a trace of what went wrong
                reason = type(e).__name__
            finally:
                if folder:
                    await folder.close()
            delay = RECONNECT[failures] if failures < len(RECONNECT) else LOGIN_REFUSED
            self._log(name, result="stopped", reason=reason, again_in=delay)
            failures = min(failures + 1, len(RECONNECT) - 1)
            await asyncio.sleep(delay)

    async def announce(self, folder: Folder, name: str, where: str) -> float:
        """Send what is new to every subscriber of this folder. Returns how long the next look may wait."""
        subscribers = self._subscribers().get((name, where), [])
        places = {}
        for s in subscribers:
            place = self.store.position(s.id)
            if place is None or place.validity != folder.validity:
                # New here, or the server numbered the folder anew: start with what arrives from now on.
                place = Position(folder.validity, folder.last)
                self.store.move(s.id, place)
            places[s.id] = place
        if not places:
            return RECHECK
        mail = await folder.newer_than(min(p.uid for p in places.values()))
        folder.last = max([folder.last, *(m.uid for m in mail)])
        waits = [await self._tell(s, places[s.id], mail, name, where) for s in subscribers]
        return min(waits)

    async def _tell(self, s: Subscription, place: Position, mail: list[NewMail], name: str, where: str) -> float:
        new = [m for m in mail if m.uid > place.uid and (place.sending is None or m.uid <= place.sending)]
        if not new:
            if place.sending is not None:  # deleted before it could be announced
                self.store.move(s.id, Position(place.validity, place.sending))
            return RECHECK
        pace, now = self._pace.setdefault(s.id, Pace()), self.clock()
        if now < pace.not_before:
            return pace.not_before - now
        upto = new[-1].uid
        wanted = [m for m in new if self._wanted(m, s, name)]
        if not wanted:
            self.store.move(s.id, Position(place.validity, upto))
            self._log(name, result="left out", messages=len(new))
            return RECHECK
        # Fixes which messages belong to this event, so that a repeated event has the same ID and the same content.
        self.store.move(s.id, Position(place.validity, place.uid, upto))
        key = f"{s.id} {place.validity} {place.uid} {upto}"
        event = {
            "eventId": f"evt_{hashlib.sha256(key.encode()).hexdigest()[:32]}",
            "name": EVENT,
            "timestamp": wanted[-1].received or datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"),
            "data": {
                "account": name,
                "folder": where,
                "messages": [
                    {"email_id": str(m.uid), "sender": m.sender, "subject": m.subject, "received": m.received}
                    for m in wanted[-MAX_LISTED:]
                ],
                "omitted": max(len(wanted) - MAX_LISTED, 0),
            },
            "cursor": None,
        }
        try:
            status, _ = await deliver(self.post, s, event["eventId"], event, now)
            outcome = str(status)
        except DeliveryError as e:
            status, outcome = 0, str(e)
        self._log(name, result="sent", messages=len(wanted), left_out=len(new) - len(wanted), status=outcome)
        if status == 410:  # nobody listens there any more
            self.store.delete(s.id)
            return RECHECK
        if 200 <= status < 300 or status == 413:  # 413: too large, and would be next time
            self.store.move(s.id, Position(place.validity, upto))
            pace.not_before, pace.failures = now + GAP, 0
            return GAP if any(m.uid > upto for m in mail) else RECHECK
        delay = RETRY[min(pace.failures, len(RETRY) - 1)]
        pace.not_before, pace.failures = now + delay, pace.failures + 1
        return delay

    def _wanted(self, mail: NewMail, s: Subscription, name: str) -> bool:
        asked = json.loads(s.arguments)
        muted = (*self.config.accounts[name].quiet_senders, *(a.lower() for a in asked.get("ignore_from", ())))
        only = tuple(a.lower() for a in asked.get("only_from", ()))
        if listed(mail.address, muted) or (only and not listed(mail.address, only)):
            return False
        return not (asked.get("people_only") and mail.automatic)

    def _log(self, account: str, **details: Any) -> None:
        audit.info(json.dumps({"event": "watch", "account": account} | details))


def imap_opener(config: Config) -> Callable[[Account, str], Any]:
    async def open_folder(account: Account, name: str) -> ImapFolder:
        return await ImapFolder.open(account, await stored_password(config, account), name)

    return open_folder


_ASK_ENGINE = """
import sys
from pathlib import Path
from mcp_email_server.managed import ManagedCatalog
account = ManagedCatalog(Path(sys.argv[1])).load_account(sys.argv[2])
sys.stdout.write(account.incoming.password.get_secret_value())
"""


async def stored_password(config: Config, account: Account) -> str:
    """Ask the engine's store, so that the password is kept in one place only.

    As everywhere, the engine's code runs in a process of its own. It reads the home folder, which may be out of reach.
    """
    home = config.engine_home
    command = [sys.executable, "-c", _ASK_ENGINE, str(home / "engine.sqlite3"), account.name]
    quiet = {"stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.DEVNULL}
    try:
        child = await asyncio.create_subprocess_exec(*command, env=engine_env(home), cwd=home, **quiet)
    except FileNotFoundError:
        raise LoginRefused("no stored password; run setup-mailbox") from None
    try:
        password = (await asyncio.wait_for(child.communicate(), COMMAND_TIMEOUT))[0].decode()
    finally:
        if child.returncode is None:
            child.kill()
    if child.returncode or not password:
        raise LoginRefused("no stored password; run setup-mailbox")
    return password
