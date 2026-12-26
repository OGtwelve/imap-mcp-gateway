"""Owner-run setup and checks. Output never contains mail content, so it is safe to share."""

import asyncio
import base64
import getpass
import imaplib
import json
import re
import shutil
import ssl
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

from .config import Account, Config
from .engine import EngineError, ImapEngine, engine_env
from .search import MailSearch


def decode_folder(raw: str) -> str:
    """Decode IMAP modified UTF-7 (RFC 3501 5.1.3)."""

    def part(match: re.Match[str]) -> str:
        if not match[1]:
            return "&"
        data = match[1].replace(",", "/")
        return base64.b64decode(data + "=" * (-len(data) % 4)).decode("utf-16-be")

    return re.sub(r"&([^-]*)-", part, raw)


def parse_folders(rows: list) -> dict[str, bool]:
    """Map each folder name to whether the server marks it as the Drafts folder."""
    folders = {}
    for row in rows:
        if isinstance(row, bytes) and (m := re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) "?(.*?)"?$', row)):
            folders[decode_folder(m[2].decode("ascii", "replace"))] = b"\\drafts" in m[1].lower()
    return folders


def list_folders(account: Account, password: str) -> tuple[dict[str, bool], str]:
    """Return the folders and a report on how the inbox answers."""
    if account.imap_tls:
        client = imaplib.IMAP4_SSL(
            account.imap_host, account.imap_port, ssl_context=ssl.create_default_context(), timeout=15
        )
    else:
        client = imaplib.IMAP4(account.imap_host, account.imap_port, timeout=15)
    with client:
        client.login(account.address, password)
        return parse_folders(client.list()[1]), measure_inbox(client)


def measure_inbox(client: imaplib.IMAP4) -> str:
    """Time the steps that listing the inbox needs, so that a slow server can be told from a large folder."""
    report = ["INBOX:"]  # kept piece by piece, so that a stall loses nothing measured before it
    try:
        started = time.monotonic()
        client.select("INBOX", readonly=True)
        uids = (client.uid("SEARCH", "ALL")[1][0] or b"").split()
        report.append(f" {len(uids)} messages, search {time.monotonic() - started:.1f}s")
        for count, what, item in ((500, "dates", "(INTERNALDATE)"), (25, "headers", "(BODY.PEEK[HEADER])")):
            if chosen := uids[-count:]:
                started = time.monotonic()
                client.uid("FETCH", b",".join(chosen).decode(), item)
                report.append(f", {len(chosen)} {what} {time.monotonic() - started:.1f}s")
    except (OSError, imaplib.IMAP4.error) as e:
        report.append(f" then stopped: {e}")
        client.shutdown()
        client.state = "LOGOUT"  # nothing more can be sent on this connection
    return "".join(report)


def pick_drafts(account: Account, folders: dict[str, bool]) -> str | None:
    """Some servers, such as Tencent Exmail, do not mark their Drafts folder, so fall back to common names."""
    if account.drafts_folder:
        return account.drafts_folder if account.drafts_folder in folders else None
    marked = [name for name, drafts in folders.items() if drafts]
    named = [name for name in folders if name.lower() in {"drafts", "draft", "草稿箱", "草稿夹", "草稿"}]
    found = marked or named
    return found[0] if len(found) == 1 else None


def _engine(config: Config, *args: str, stdin: str | None = None) -> dict:
    command = [sys.executable, "-c", "from mcp_email_server.cli import app; app()", *args, "--json"]
    where = {"env": engine_env(config.engine_home), "cwd": config.engine_home}
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=60, **where)
    try:
        document = json.loads(done.stdout)
    except json.JSONDecodeError:
        sys.exit(f"mail engine failed: {(done.stderr or done.stdout).strip()[-400:]}")
    if not document["ok"]:
        sys.exit(f"mail engine refused {args[0]} {args[1]}: {document['error']['message']}")
    return document["data"]


def setup_mailbox(config: Config) -> None:
    """Check every login first, then rebuild the engine's settings from the config file."""
    ready = []
    for account in config.accounts.values():
        password = getpass.getpass(f"Mail client password for {account.address}: ")
        try:
            folders, speed = list_folders(account, password)
        except (OSError, imaplib.IMAP4.error) as e:
            sys.exit(f"{account.name}: login failed: {e}")
        print(f"{account.name}: login works. Folders on the server:")
        for name in folders:
            print(f"  {'[readable]' if account.can_read(name) else '          '} {name}")
        for name in set(account.readable_folders or ()) - set(folders):
            print(f"  WARNING: readable folder {name!r} does not exist; copy the exact name from this list")
        drafts = pick_drafts(account, folders)
        if drafts is None:
            sys.exit(f"{account.name}: cannot tell which folder holds drafts; set drafts_folder in the config")
        print(f"  Drafts are saved in: {drafts}")
        print(f"  {speed}")
        ready.append((account, password, drafts))

    shutil.rmtree(config.engine_home, ignore_errors=True)
    config.engine_home.mkdir(mode=0o700)
    _engine(config, "config", "init", "--database", str(config.engine_home / "engine.sqlite3"))
    revision = _find(_engine(config, "config", "policy"), "revision")
    # The engine may save drafts to anyone. It has no send, delete or move grant and no SMTP settings.
    policy = ("--allowed-mutations", "draft", "--allowed-recipients", "*")
    _engine(config, "config", "update-policy", "--expected-revision", str(revision), *policy)
    for account, password, drafts in ready:
        tls = "--imap-ssl" if account.imap_tls else "--no-imap-ssl"
        _engine(
            config, "account", "add", account.name, "--email", account.address, "--full-name", account.address,
            "--imap-host", account.imap_host, "--imap-port", str(account.imap_port), "--imap-user", account.address,
            tls, "--allowed-mutations", "draft", "--drafts-mailbox", drafts, "--password-stdin", stdin=password + "\n",
        )  # fmt: skip


def _find(value: object, key: str) -> int:
    if isinstance(value, dict):
        if isinstance(value.get(key), int):
            return value[key]
        for item in value.values():
            if (found := _find(item, key)) >= 0:
                return found
    return -1


def check(config: Config) -> None:
    ok = asyncio.run(_check(config))
    sys.exit(0 if ok else 1)


async def _check(config: Config) -> bool:
    good = True
    search = MailSearch(ImapEngine(config.engine_home, config.search_encoding))
    for account in config.accounts.values():
        try:
            engine = ImapEngine(config.engine_home, config.search_encoding)
            args = {"account_name": account.name, "mailbox_role": "drafts", "page_size": 1, "subject": ""}
            await engine.call("list_emails_metadata", args)
            print(f"{account.name}: drafts folder found")
        except EngineError as e:
            good = False
            print(f"{account.name}: drafts folder FAILED: {e}")
        for folder in account.readable_folders or ("INBOX",):
            where = f"{account.name}/{folder}"
            base = {"account_name": account.name, "mailbox": folder}
            try:
                started = time.monotonic()
                result = await search(base | {"page_size": 25})
                period = f" since {result['only_since'][:10]}" if "only_since" in result else ""
                print(f"{where}: {result['total']} messages{period}, listing works ({_since(started)})")
                rows = result["emails"]
                if not rows:
                    continue
                sample = next((m for m in rows if _chinese(m["subject"])), rows[0])
                word = _chinese(sample["subject"]) or sample["subject"][:30]
                started = time.monotonic()
                since = (datetime.fromisoformat(rows[-1]["date"]) - timedelta(days=3)).astimezone(UTC).isoformat()
                query = base | {"subject": word, "page_size": 25, "since": since}
                found = await search(query) if word else {"emails": rows}
                right = sample["email_id"] in {m["email_id"] for m in found["emails"]}
                how = "by this gateway" if "searched_back_to" in found else "by the mail server"
                print(f"{where}: subject search {'works' if right else 'FAILED'}, done {how} ({_since(started)})")
                good = good and right
                for condition, name in (("text", "message text"), ("seen", "unread messages")):
                    if await search.ignores(base, condition):
                        print(f"{where}: the mail server cannot search {name}; ChatGPT is told so")
            except EngineError as e:
                good = False
                print(f"{where}: FAILED: {e}")
    return good


def _since(started: float) -> str:
    return f"{time.monotonic() - started:.1f}s"


def _chinese(subject: str) -> str | None:
    match = re.search(r"[\u4e00-\u9fff]{2,4}", subject)
    return match[0] if match else None
