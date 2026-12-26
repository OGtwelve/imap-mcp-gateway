"""Owner-run setup and checks. Output never contains mail content, so it is safe to share."""

import asyncio
import base64
import email
import email.policy
import getpass
import imaplib
import json
import re
import shutil
import ssl
import subprocess
import sys
import time

from .config import Account, Config
from .engine import EngineError, ImapEngine, engine_env, list_messages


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
        probe_search(client, uids[-500:], report)
    except (OSError, imaplib.IMAP4.error) as e:
        report.append(f" then stopped: {e}")
        client.shutdown()
        client.state = "LOGOUT"  # nothing more can be sent on this connection
    return "".join(report)


# Chinese providers differ in which of these forms they understand.
SEARCH_FORMS = (
    ("utf-8 quoted", "UTF-8", False), ("utf-8 literal", "UTF-8", True),
    ("gbk quoted", "GBK", False), ("gbk literal", "GBK", True), ("no charset", None, False),
)  # fmt: skip


def _subject(header: bytes) -> str:
    try:
        return str(email.message_from_bytes(header, policy=email.policy.default)["subject"] or "")
    except Exception:  # Python's header parser fails in many ways on malformed mail, which is common in real inboxes
        return ""


def probe_search(client: imaplib.IMAP4, uids: list[bytes], report: list[str]) -> None:
    """Search for a word from a recent subject in several forms. Reports how many messages matched, never the word."""
    if not uids:
        return
    started = time.monotonic()
    rows = client.uid("FETCH", b",".join(uids).decode(), "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")[1]
    report.append(f", {len(uids)} subjects {time.monotonic() - started:.1f}s")
    subjects = [_subject(row[1]) for row in reversed(rows) if isinstance(row, tuple)]
    for language, pattern in (("Chinese", r"[\u4e00-\u9fff]{2,4}"), ("English", r"\b[A-Za-z]{4,12}\b")):
        word = next((m[0] for s in subjects if (m := re.search(pattern, s))), None)
        if word is None:
            continue
        expected = sum(word.lower() in s.lower() for s in subjects)
        report.append(f"\n  {language} search, at least {expected} expected:")
        for label, charset, literal in SEARCH_FORMS if language == "Chinese" else (("found", None, False),):
            data = word.encode(charset or "utf-8", "ignore")
            args = ("CHARSET", charset, "SUBJECT") if charset else ("SUBJECT",)
            if literal:
                client.literal = data
            try:
                status, found = client.uid("SEARCH", *args, *(() if literal else (b'"' + data + b'"',)))
                result = str(len((found[0] or b"").split())) if status == "OK" else "refused"
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error:
                result = "refused"
            report.append(f"{'' if report[-1].endswith(':') else ','} {label} {result}")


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
    for account in config.accounts.values():
        try:
            engine = ImapEngine(config.engine_home, config.search_encoding)
            args = {"account_name": account.name, "mailbox_role": "drafts", "page_size": 1}
            await list_messages(engine, args)
            print(f"{account.name}: drafts folder found")
        except EngineError as e:
            good = False
            print(f"{account.name}: drafts folder FAILED: {e}")
        for folder in account.readable_folders or ("INBOX",):
            where = f"{account.name}/{folder}"
            base = {"account_name": account.name, "mailbox": folder}
            try:
                engine = ImapEngine(config.engine_home, config.search_encoding)
                started = time.monotonic()
                result = await list_messages(engine, base | {"page_size": 25})
                seconds = f"{time.monotonic() - started:.1f}s"
                period = f" since {result['only_since'][:10]}" if "only_since" in result else ""
                print(f"{where}: {result['total']} messages{period}, listing works ({seconds})")
                sample = next((m for m in result["emails"] if _chinese(m["subject"])), None)
                if sample is None:
                    print(f"{where}: no Chinese subject among the latest 25, so Chinese search was not tested")
                    continue
                word = _chinese(sample["subject"])
                works = {}
                for encoding in ("auto", "quoted"):
                    engine = ImapEngine(config.engine_home, encoding)
                    found = await list_messages(engine, base | {"subject": word, "page_size": 100})
                    right = all(word in m["subject"] for m in found["emails"])
                    works[encoding] = right and sample["email_id"] in {m["email_id"] for m in found["emails"]}
                print(f"{where}: Chinese search: auto={_word(works['auto'])} quoted={_word(works['quoted'])}")
                if not works.get(config.search_encoding, True):
                    # Not a reason to stop: everything else works, and search_messages warns ChatGPT.
                    print("  -> ChatGPT cannot rely on Chinese search here. Listing, reading and drafts still work.")
                    if works["quoted"]:
                        print('  -> set search_encoding = "quoted" in the config')
            except EngineError as e:
                good = False
                print(f"{where}: FAILED: {e}")
    return good


def _word(ok: bool) -> str:
    return "works" if ok else "WRONG"


def _chinese(subject: str) -> str | None:
    match = re.search(r"[\u4e00-\u9fff]{2,4}", subject)
    return match[0] if match else None
