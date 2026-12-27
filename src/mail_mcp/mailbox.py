"""Owner-run setup and checks. Output never contains mail content, so it is safe to share."""

import asyncio
import base64
import getpass
import imaplib
import json
import re
import secrets
import shutil
import smtplib
import ssl
import subprocess
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from importlib.metadata import version

from .config import Account, Config
from .engine import EngineError, ImapEngine, engine_env
from .search import MailSearch
from .sending import MailSender, NotSent, Outbox


def decode_folder(raw: str) -> str:
    """Decode IMAP modified UTF-7 (RFC 3501 5.1.3)."""

    def part(match: re.Match[str]) -> str:
        if not match[1]:
            return "&"
        data = match[1].replace(",", "/")
        return base64.b64decode(data + "=" * (-len(data) % 4)).decode("utf-16-be")

    return re.sub(r"&([^-]*)-", part, raw)


def parse_folders(rows: list) -> dict[str, list[bytes]]:
    """Map each folder name to the marks that the server gives it."""
    folders = {}
    for row in rows:
        if isinstance(row, bytes) and (m := re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) "?(.*?)"?$', row)):
            folders[decode_folder(m[2].decode("ascii", "replace"))] = m[1].lower().split()
    return folders


def list_folders(account: Account, password: str) -> tuple[dict[str, list[bytes]], str]:
    """Return the folders and a report on how the inbox answers."""
    if account.imap_tls:
        client = imaplib.IMAP4_SSL(
            account.imap_host, account.imap_port, ssl_context=ssl.create_default_context(), timeout=15
        )
    else:
        client = imaplib.IMAP4(account.imap_host, account.imap_port, timeout=15)
    with client:
        if "LOGINDISABLED" in client.capabilities:
            raise client.error("the server accepts no passwords, only OAuth, which is not supported here")
        client.login(account.imap_user or account.address, password)
        if "ID" in client.capabilities:  # without it, NetEase refuses to open folders: "Unsafe Login"
            with suppress(imaplib.IMAP4.error):
                client.xatom("ID", f'("name" "imap-mcp-gateway" "version" "{version("imap-mcp-gateway")}")')
        return parse_folders(client.list()[1]), measure_inbox(client)


def measure_inbox(client: imaplib.IMAP4) -> str:
    """Time the steps that listing the inbox needs, so that a slow server can be told from a large folder."""
    report = ["INBOX:"]  # kept piece by piece, so that a stall loses nothing measured before it
    try:
        started = time.monotonic()
        status, answer = client.select("INBOX", readonly=True)
        if status != "OK":
            raise client.error((answer[0] or b"cannot be opened").decode("utf-8", "replace"))
        uids = (client.uid("SEARCH", "ALL")[1][0] or b"").split()
        report.append(f" {len(uids)} messages, search {time.monotonic() - started:.1f}s")
        if uids:  # some providers show only the last 30 days unless told otherwise
            arrived = imaplib.Internaldate2tuple(client.uid("FETCH", uids[0].decode(), "(INTERNALDATE)")[1][0] or b"")
            report.append(f", oldest from {time.strftime('%Y-%m-%d', arrived)}" if arrived else "")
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


DRAFTS = (b"\\drafts", {"drafts", "draft", "草稿箱", "草稿夹", "草稿"})
SENT = (b"\\sent", {"sent", "sent messages", "sent items", "sent mail", "已发送", "已发送邮件", "已发邮件"})


def pick(configured: str, kind: tuple[bytes, set[str]], folders: dict[str, list[bytes]]) -> str | None:
    """Some servers, such as Tencent Exmail, do not mark their special folders, so fall back to common names."""
    if configured:
        return configured if configured in folders else None
    mark, names = kind
    found = [n for n, marks in folders.items() if mark in marks] or [n for n in folders if n.lower() in names]
    return found[0] if len(found) == 1 else None


def log_in_to_smtp(account: Account, password: str) -> None:
    tls = ssl.create_default_context()
    if account.smtp_tls and not account.smtp_starttls:
        client = smtplib.SMTP_SSL(account.smtp_host, account.smtp_port, context=tls, timeout=15)
    else:
        client = smtplib.SMTP(account.smtp_host, account.smtp_port, timeout=15)
    with client:
        if account.smtp_starttls:
            client.starttls(context=tls)
        client.login(account.smtp_user or account.address, password)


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


LOGIN_HINT = (
    "Many providers want a separate password for mail clients here, not the one for their website, and IMAP has to be\n"
    "turned on there first. See https://github.com/OGtwelve/imap-mcp-gateway/blob/main/docs/mail-servers.md"
)


def setup_mailbox(config: Config) -> None:
    """Check every login first, then rebuild the engine's settings from the config file."""
    ready = []
    for account in config.accounts.values():
        password = getpass.getpass(f"Mail client password for {account.address}: ")
        try:
            folders, speed = list_folders(account, password)
        except (OSError, imaplib.IMAP4.error) as e:
            sys.exit(f"{account.name}: login failed: {e}\n{LOGIN_HINT}")
        print(f"{account.name}: login works. Folders on the server:")
        for name in folders:
            print(f"  {'[readable]' if account.can_read(name) else '          '} {name}")
        for name in set(account.readable_folders or ()) - set(folders):
            print(f"  WARNING: readable folder {name!r} does not exist; copy the exact name from this list")
        drafts = pick(account.drafts_folder, DRAFTS, folders)
        if drafts is None:
            sys.exit(f"{account.name}: cannot tell which folder holds drafts; set drafts_folder in the config")
        print(f"  Drafts are saved in: {drafts}")
        print(f"  {speed}")
        sent = None
        if account.can_send:
            try:
                log_in_to_smtp(account, password)
            except (OSError, smtplib.SMTPException) as e:
                sys.exit(f"{account.name}: login to {account.smtp_host} for sending failed: {e}")
            people = ", ".join(account.send_to) or "anyone"
            print(f"  Sending: login to {account.smtp_host} works. Allowed recipients: {people}")
            if account.save_sent_copy:
                sent = pick(account.sent_folder, SENT, folders)
                if sent is None:
                    sys.exit(f"{account.name}: cannot tell which folder holds sent mail; set sent_folder in the config")
                print(f"  Copies of sent mail are saved in: {sent}")
            else:
                print("  Copies of sent mail: left to the mail server")
        ready.append((account, password, drafts, sent))

    shutil.rmtree(config.engine_home, ignore_errors=True)
    config.engine_home.mkdir(mode=0o700)
    _engine(config, "config", "init", "--database", str(config.engine_home / "engine.sqlite3"))
    revision = _find(_engine(config, "config", "policy"), "revision")
    # The engine may save drafts to anyone. It has no delete or move grant. Only accounts that the owner set up for
    # sending get SMTP settings and a send grant. This program checks send_to, because the engine has only one list
    # for drafts and sending.
    policy = ("--allowed-mutations", "draft", "--allowed-recipients", "*")
    _engine(config, "config", "update-policy", "--expected-revision", str(revision), *policy)
    for account, password, drafts, sent in ready:
        tls = "--imap-ssl" if account.imap_tls else "--no-imap-ssl"
        grants, sending, passwords = "draft", [], password + "\n"
        if account.can_send:
            grants, passwords = "draft,send", passwords * 2
            sending = ["--smtp-host", account.smtp_host, "--smtp-port", str(account.smtp_port)]
            sending += ["--smtp-user", account.smtp_user or account.address]
            sending += ["--smtp-ssl" if account.smtp_tls and not account.smtp_starttls else "--no-smtp-ssl"]
            sending += ["--smtp-starttls"] * account.smtp_starttls
            sending += ["--sent-folder", sent] if sent else ["--no-save-to-sent"]
        _engine(
            config, "account", "add", account.name, "--email", account.address,
            "--full-name", account.sender_name or account.address,
            "--imap-host", account.imap_host, "--imap-port", str(account.imap_port),
            "--imap-user", account.imap_user or account.address,
            tls, "--allowed-mutations", grants, "--drafts-mailbox", drafts, *sending, "--password-stdin",
            stdin=passwords,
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


def send_test(config: Config, address: str) -> None:
    """Send an invented message the way ChatGPT would, and see what the mail server does with it."""
    account = next((a for a in config.accounts.values() if a.can_send and a.may_send_to(address)), None)
    if account is None:
        sys.exit(f"cannot send to {address}: smtp_host is not set in the config, or send_to does not list the address")
    sys.exit(0 if asyncio.run(_send_test(config, account, address)) else 1)


async def _send_test(config: Config, account: Account, address: str, wait: float = 5) -> bool:
    engine = ImapEngine(config.engine_home, config.search_encoding)
    message = {
        "to": [address],
        "subject": f"测试邮件 Test message {secrets.token_hex(3)}",
        "body": "这是 imap-mcp-gateway 发出的测试邮件。\nThis is a test message from imap-mcp-gateway.\n",
    }
    files = [("测试附件 test.txt", "测试附件。\nThis is a test attachment.\n".encode())]
    try:
        result = await MailSender(engine, Outbox(config.state_dir)).send(account, message, files)
    except NotSent as e:
        print(f"{account.name}: not sent: {e}")
        return False
    print(f"{account.name}: {result['status']}, with one attachment, subject: {message['subject']}")
    if "advice" in result:
        print(f"  {result['advice']}")
    if result["status"] != "sent":
        return False
    # Some mail servers keep a copy by themselves, and may take a while. Look for it whether or not one was saved here.
    saved = result.get("copy_saved_in")
    if account.save_sent_copy and saved is None:
        print("  The mail server refused to save a copy. Looking for one that it keeps by itself.")
    try:
        folder = saved or await _find_sent_folder(engine, account)
        if folder is None:
            print("  Cannot tell which folder holds sent mail. Set sent_folder in the config.")
            return False
        copies = await _count_copies(engine, account, folder, message["subject"], bool(saved), wait)
    except EngineError as e:
        print(f"  Could not look for copies: {e}")
        return False
    print(f"  Copies in {folder}: {copies}")
    if copies > 1 or (copies and account.save_sent_copy and not saved):
        print("  The mail server keeps a copy by itself. Set save_sent_copy = false, then set up the mailbox again.")
    if not copies:
        print("  The message was sent, but no copy has appeared. Look again in a few minutes. If there is still none,")
        print("  your provider may have a setting to keep mail that was sent through SMTP.")
    return copies > 0 or not account.save_sent_copy


async def _find_sent_folder(engine: ImapEngine, account: Account) -> str | None:
    rows = (await engine.call("list_mailboxes", {"account_name": account.name}))["result"]
    return pick(account.sent_folder, SENT, {r["name"]: [f.lower().encode() for f in r["flags"]] for r in rows})


async def _count_copies(
    engine: ImapEngine, account: Account, folder: str, subject: str, saved: bool, wait: float
) -> int:
    """Wait up to a minute for the first copy, or a few seconds for a second one."""
    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    args = {"account_name": account.name, "mailbox": folder, "page_size": 25, "since": since}
    copies = 0
    for _ in range(3 if saved else 12):
        await asyncio.sleep(wait)
        rows = (await MailSearch(engine)(args))["emails"]
        copies = sum(r["subject"] == subject for r in rows)
        if copies > saved:
            break
    return copies


async def _check(config: Config) -> bool:
    good = True
    search = MailSearch(ImapEngine(config.engine_home, config.search_encoding), no_words=config.no_words)
    for account in config.accounts.values():
        try:
            engine = ImapEngine(config.engine_home, config.search_encoding)
            args = {"account_name": account.name, "mailbox_role": "drafts", "page_size": 1, "subject": ""}
            await engine.call("list_emails_metadata", args)
            print(f"{account.name}: drafts folder found")
        except EngineError as e:
            good = False
            print(f"{account.name}: drafts folder FAILED: {e}")
        if account.can_send:
            try:
                _engine(config, "account", "test", account.name, "outgoing")
                print(f"{account.name}: login for sending works; nothing was sent")
            except SystemExit as e:
                good = False
                print(f"{account.name}: login for sending FAILED: {e}")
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
                    if await search.distrusts(base, condition):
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
