"""End to end: real server process, real engine, throwaway Dovecot. Run by hand, not by pytest.

# deploy/dovecot.test.conf hides the Drafts marker, as Tencent Exmail does.
docker run -d --name mailmcp-dovecot -e USER_PASSWORD='{plain}testpass' -p 127.0.0.1:31143:31143 \\
  -v $PWD/deploy/dovecot.test.conf:/etc/dovecot/conf.d/99-test.conf:ro dovecot/dovecot
"""

import asyncio
import imaplib
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).parent))
import conftest
import deaf_proxy

from mail_mcp.auth import create_credentials
from mail_mcp.events import Store, Subscription

DEAF, NETEASE = 31144, 31147
WORD_SEARCHES = []
PORT, USER = 18899, f"owner{os.getpid()}@example.com"
BASE = f"http://127.0.0.1:{PORT}"
conftest.BASE = BASE
UNIT = "mail-mcp-e2e"
SANDBOX = bool(os.environ.get("E2E_SYSTEMD"))  # run the server with the options of deploy/mail-mcp.service
BIN = str(Path(sys.executable).parent / "mail-mcp")


def serve_command(state: Path, config: Path) -> list[str]:
    command = [BIN, "serve", "--config", str(config)]
    if not SANDBOX:
        return command
    unit = (Path(__file__).parent.parent / "deploy/mail-mcp.service").read_text()
    options = [line for line in unit.split("[Service]")[1].split("[Install]")[0].splitlines() if "=" in line]
    skip = ("#", "User=", "Group=", "ExecStart=", "Restart", "StateDirectory")
    options = [o for o in options if not o.startswith(skip)]
    options += [f"User={os.environ['USER']}", f"ReadWritePaths={state}"]
    run = ["sudo", "systemd-run", "--quiet", "--pipe", "--wait", "--collect", f"--unit={UNIT}"]
    return run + [f"--property={o}" for o in options] + command


def seed():
    m = imaplib.IMAP4("127.0.0.1", 31143, timeout=10)
    m.login(USER, "testpass")
    m.create("AI")
    for folder, subject, body in (
        ("AI", "季度报告初稿", "请查收附件之前的说明。\n" + "长" * 25_000),
        ("AI", "Plain ascii", "hello"),
        ("INBOX", "Second message", "hello again"),
        ("INBOX", "机密 PRIVATE", "do not leak"),
    ):
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"], msg["From"], msg["To"] = Header(subject, "utf-8"), "Zhang <z@example.com>", USER
        msg["Message-ID"], msg["Date"] = f"<{abs(hash(subject))}@example.com>", "Sat, 26 Dec 2026 10:00:00 +0800"
        assert m.append(folder, None, None, msg.as_bytes())[0] == "OK"
    # A folder above the engine's limit of 10,000 messages: old copies of one message, and two recent ones.
    m.create("Huge")
    old = b"From: a@example.com\r\nSubject: old\r\nDate: Wed, 01 Jan 2020 00:00:00 +0000\r\n\r\nx\r\n"
    m.append("Huge", None, '"01-Jan-2020 00:00:00 +0000"', old)
    m.select("Huge")
    for _ in range(14):
        assert m.copy("1:*", "Huge")[0] == "OK"
        m.noop()
    for subject in (b"recent 1", b"recent 2"):
        m.append("Huge", None, None, old.replace(b"old", subject))
    # Arrival times in another time zone, across several day borders. One sender wrote a wrong date.
    m.create("Dates")
    now = time.time()
    for i in range(24):
        arrived = time.strftime("%d-%b-%Y %H:%M:%S +0800", time.gmtime(now - 3600 * (3 * i + 1) + 8 * 3600))
        m.append("Dates", None, f'"{arrived}"', old.replace(b"old", b"Shift %d" % i))
    return m


def start_deaf_server():
    loop = asyncio.new_event_loop()
    loop.run_until_complete(deaf_proxy.serve(DEAF, 31143, 0.001))
    loop.run_until_complete(deaf_proxy.serve(NETEASE, 31143, 0.001, mute=True, asked=WORD_SEARCHES))
    threading.Thread(target=loop.run_forever, daemon=True).start()


def main():
    imap = seed()
    start_deaf_server()
    with tempfile.TemporaryDirectory(dir="/var/lib/mail-mcp-e2e" if SANDBOX else None) as tmp:
        state = Path(tmp) / "state"
        state.mkdir(mode=0o700)
        config = Path(tmp) / "config.toml"
        config.write_text(
            f'public_url = "{BASE}"\nstate_dir = "{state}"\nengine = "imap"\nport = {PORT}\n'
            "events = true\n[accounts.main]\n"
            f'address = "{USER}"\nimap_host = "127.0.0.1"\n'
            "imap_port = 31143\nimap_tls = false\n"
            # The same mailbox behind a server that ignores search words.
            f'[accounts.deaf]\naddress = "{USER}"\nimap_host = "127.0.0.1"\nimap_port = {DEAF}\nimap_tls = false\n'
            'quiet_senders = ["z@example.com"]\n'
            # And behind one like NetEase. The login name is not the address, as at iCloud.
            f'[accounts.netease]\naddress = "someone@example.com"\nimap_user = "{USER}"\n'
            f'imap_host = "127.0.0.1"\nimap_port = {NETEASE}\nimap_tls = false\n'
        )
        creds = create_credentials(state / "credentials.json", conftest.PASSWORD)
        run = lambda *a, **k: subprocess.run([BIN, *a, "--config", str(config)], text=True, capture_output=True, **k)
        # getpass falls back to stdin when there is no terminal.
        setup = run("setup-mailbox", input="testpass\ntestpass\ntestpass\n", start_new_session=True)
        print(setup.stdout or setup.stderr[-600:])
        assert setup.returncode == 0 and "[readable] AI" in setup.stdout and "saved in: Drafts" in setup.stdout
        assert "INBOX: 2 messages, search" in setup.stdout and "2 headers" in setup.stdout, setup.stdout
        assert setup.stdout.count("INBOX: 2 messages, search") == 3 and "stopped" not in setup.stdout, setup.stdout
        # Somebody listens to new mail. e2e_watch.py covers the events; this shows that the sandbox allows watching.
        callback, now = ("https://callback.invalid/x", "whsec_" + "a" * 44), time.time()
        Store(state).save(Subscription("sub_test", "client", *callback, None, 0, '{"folder": "AI"}', now + 600, now))
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True}
        server = subprocess.Popen(serve_command(state, config), **pipes)
        checker = subprocess.Popen([BIN, "check", "--config", str(config)], stdout=subprocess.PIPE, text=True)
        try:
            with httpx.Client(base_url=BASE, timeout=60) as http:
                for _ in range(100):
                    try:
                        http.get("/login")
                        break
                    except httpx.ConnectError:
                        time.sleep(0.1)
                h = conftest.Harness(http, None, None, creds, SimpleNamespace(now=time.time() - 30))
                token = h.tokens()["access_token"]
                call = lambda name, args: timed(name, lambda: h.tool(name, {"account": "main"} | args, token))
                deaf = {"account": "deaf", "folder": "AI"}

                def ordinary():
                    accounts = timed("list_accounts", lambda: h.tool("list_accounts", {}, token))["structuredContent"]
                    assert {"INBOX", "AI", "Drafts"} <= set(accounts["accounts"][0]["readable_folders"]), accounts
                    listed = call("search_messages", {"folder": "AI"})["structuredContent"]
                    assert listed["total"] == 2, listed
                    found = call("search_messages", {"folder": "AI", "subject": "季度报告"})["structuredContent"]
                    hit = found["emails"]
                    assert [m["subject"] for m in hit] == ["季度报告初稿"], hit
                    message = call("read_message", {"folder": "AI", "email_id": hit[0]["email_id"]})
                    body = message["structuredContent"]["message"]["body"]
                    assert "TRUNCATED" in body
                    more = {"folder": "AI", "email_id": hit[0]["email_id"], "body_offset": 20_000}
                    assert "长" in call("read_message", more)["structuredContent"]["message"]["body"]
                    inbox = call("search_messages", {})["structuredContent"]
                    assert {m["subject"] for m in inbox["emails"]} == {"机密 PRIVATE", "Second message"}, inbox
                    huge = call("search_messages", {"folder": "Huge"})["structuredContent"]
                    assert {m["subject"] for m in huge["emails"]} == {"recent 1", "recent 2"}, huge
                    assert huge["only_since"], huge
                    assert call("search_messages", {"folder": "Missing"})["isError"]
                    [event] = h.rpc("events/list", {}, token).json()["result"]["events"]
                    assert event["name"] == "mail.received"
                    reply = {"to": ["new@example.net"], "subject": "回复:季度报告初稿", "body": "收到"}
                    reply["in_reply_to"] = hit[0]["message_id"]
                    reply |= {"text_files": [{"name": "a.txt", "content": "附件"}], "attachment_count": 1}
                    draft = call("save_draft", reply)
                    assert not draft.get("isError") and draft["structuredContent"]["sent"] is False, draft

                def ignored_words():
                    muted = call("search_messages", deaf)["structuredContent"]
                    assert muted["emails"] == [] and muted["left_out_from_muted_senders"] == 2, muted
                    for words in ({"subject": "季度报告"}, {"sender": "zhang", "subject": "初稿"}):
                        found = call("search_messages", deaf | words)["structuredContent"]
                        assert [m["subject"] for m in found["emails"]] == ["季度报告初稿"], found
                    assert call("search_messages", deaf | {"sender": "nobody"})["structuredContent"]["emails"] == []
                    for words in ({"text": "hello"}, {"folder": "Huge", "text": "hello"}, {"unread_only": True}):
                        assert "This mail server cannot" in str(call("search_messages", deaf | words)), words
                    recent = deaf | {"folder": "Huge", "subject": "recent 2"}
                    recent = call("search_messages", recent)["structuredContent"]
                    assert [m["subject"] for m in recent["emails"]] == ["recent 2"], recent

                def identified():
                    netease = {"account": "netease", "folder": "AI"}
                    listed = call("search_messages", netease)["structuredContent"]["emails"]
                    [plain] = [m["email_id"] for m in listed if m["subject"] == "Plain ascii"]
                    assert "hello" in str(call("read_message", netease | {"email_id": plain}))
                    draft = {"account": "netease", "to": ["new@example.net"], "subject": "Reply", "body": "Hi"}
                    saved = call("save_draft", draft)
                    assert not saved.get("isError") and saved["structuredContent"]["mailbox"] == "Drafts", saved

                def ignored_words_across_days():
                    shifts = deaf | {"folder": "Dates", "subject": "shift"}
                    rows, more = [], {}
                    while True:
                        part = call("search_messages", shifts | {"page_size": 8} | more)["structuredContent"]
                        rows += [m["subject"] for m in part["emails"]]
                        if "more" not in part:
                            break
                        more = dict(w.rstrip(".").split("=") for w in part["more"].split() if "=" in w)
                        more["page"] = int(more["page"])
                    assert rows == [f"Shift {i}" for i in range(24)], rows
                    ago = lambda hours: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600 * hours))
                    period = shifts | {"since": ago(30), "before": ago(12)}
                    period = call("search_messages", period)["structuredContent"]
                    assert [m["subject"] for m in period["emails"]] == [f"Shift {i}" for i in range(4, 10)], period

                # Independent of each other. The server runs two mail engines at a time.
                with ThreadPoolExecutor() as pool:
                    parts = (ordinary, ignored_words_across_days, ignored_words, identified)
                    for part in [pool.submit(f) for f in parts]:
                        part.result()
        finally:
            if SANDBOX:
                subprocess.run(["sudo", "systemctl", "stop", UNIT], check=False)
            else:
                server.terminate()
        logs = server.communicate(timeout=10)[0]
        report = checker.communicate(timeout=60)[0]
        print(report)
        assert checker.returncode == 0 and "drafts folder found" in report
        assert "main/INBOX: subject search works, done by the mail server" in report
        assert "deaf/INBOX: subject search works, done by this gateway" in report
        assert "deaf/INBOX: the mail server cannot search message text" in report
        assert "netease/INBOX: subject search works, done by this gateway" in report
        assert "netease/INBOX: the mail server cannot search message text" in report
        assert "netease/INBOX: the mail server cannot search unread" not in report
        assert WORD_SEARCHES, "the server was asked for words, and not believed"
        assert '"tool": "save_draft"' in logs, logs
        assert '"event": "watch", "account": "main", "result": "watching", "how": "push"' in logs, logs
        assert "季度" not in logs and token not in logs and "收到" not in logs
        imap.select("Drafts", readonly=True)
        [reply] = imap.search(None, "HEADER", "In-Reply-To", '""')[1][0].split()
        raw = imap.fetch(reply, "(FLAGS RFC822)")[1]
        assert b"\\Draft" in raw[0][0] and b"new@example.net" in raw[0][1] and b"In-Reply-To" in raw[0][1]
        assert b'filename="a.txt"' in raw[0][1], raw
        imap.select("AI", readonly=True)
        assert len(imap.search(None, "UNSEEN")[1][0].split()) == 2, "reading must not mark mail as read"
        for path in state.rglob("*"):
            assert path.stat().st_mode & 0o077 == 0, path
    print("E2E OK")


def timed(name, call):
    started = time.monotonic()
    result = call()
    print(f"  {name}: {time.monotonic() - started:.2f}s")
    return result


main()
