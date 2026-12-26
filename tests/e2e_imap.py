"""End to end: real server process, real engine, throwaway Dovecot. Run by hand, not by pytest.

# deploy/dovecot.test.conf hides the Drafts marker, as Tencent Exmail does.
docker run -d --name mailmcp-dovecot -e USER_PASSWORD='{plain}testpass' -p 127.0.0.1:31143:31143 \\
  -v $PWD/deploy/dovecot.test.conf:/etc/dovecot/conf.d/99-test.conf:ro dovecot/dovecot
"""

import imaplib
import os
import subprocess
import sys
import tempfile
import time
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).parent))
import conftest

from mail_mcp.auth import create_credentials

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
    return m


def main():
    imap = seed()
    with tempfile.TemporaryDirectory(dir="/var/lib/mail-mcp-e2e" if SANDBOX else None) as tmp:
        state = Path(tmp) / "state"
        state.mkdir(mode=0o700)
        config = Path(tmp) / "config.toml"
        config.write_text(
            f'public_url = "{BASE}"\nstate_dir = "{state}"\nengine = "imap"\nport = {PORT}\n[accounts.main]\n'
            f'address = "{USER}"\nimap_host = "127.0.0.1"\n'
            "imap_port = 31143\nimap_tls = false\n"
        )
        creds = create_credentials(state / "credentials.json", conftest.PASSWORD)
        run = lambda *a, **k: subprocess.run([BIN, *a, "--config", str(config)], text=True, capture_output=True, **k)
        # getpass falls back to stdin when there is no terminal.
        setup = run("setup-mailbox", input="testpass\n", start_new_session=True)
        print(setup.stdout or setup.stderr[-600:])
        assert setup.returncode == 0 and "[readable] AI" in setup.stdout and "saved in: Drafts" in setup.stdout
        assert "INBOX: 1 messages, search" in setup.stdout and "1 headers" in setup.stdout, setup.stdout
        forms = "utf-8 quoted 1, utf-8 literal 1, gbk quoted 1, gbk literal 1"
        assert f"Chinese search, at least 1 expected: {forms}" in setup.stdout
        assert "English search, at least 1 expected: found 1" in setup.stdout and "机密" not in setup.stdout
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
                accounts = timed("list_accounts", lambda: h.tool("list_accounts", {}, token))["structuredContent"]
                assert {"INBOX", "AI", "Drafts"} <= set(accounts["accounts"][0]["readable_folders"]), accounts
                listed = call("search_messages", {"folder": "AI"})["structuredContent"]
                assert listed["total"] == 2, listed
                hit = call("search_messages", {"folder": "AI", "subject": "季度报告"})["structuredContent"]["emails"]
                assert [m["subject"] for m in hit] == ["季度报告初稿"], hit
                message = call("read_message", {"folder": "AI", "email_id": hit[0]["email_id"]})
                body = message["structuredContent"]["message"]["body"]
                assert "TRUNCATED" in body
                more = {"folder": "AI", "email_id": hit[0]["email_id"], "body_offset": 20_000}
                assert "长" in call("read_message", more)["structuredContent"]["message"]["body"]
                inbox = call("search_messages", {})["structuredContent"]
                assert [m["subject"] for m in inbox["emails"]] == ["机密 PRIVATE"], inbox
                huge = call("search_messages", {"folder": "Huge"})["structuredContent"]
                assert {m["subject"] for m in huge["emails"]} == {"recent 1", "recent 2"} and huge["only_since"], huge
                assert call("search_messages", {"folder": "Missing"})["isError"]
                reply = {"to": ["new@example.net"], "subject": "回复:季度报告初稿", "body": "收到"}
                reply["in_reply_to"] = hit[0]["message_id"]
                draft = call("save_draft", reply)
                assert not draft.get("isError") and draft["structuredContent"]["sent"] is False, draft
        finally:
            if SANDBOX:
                subprocess.run(["sudo", "systemctl", "stop", UNIT], check=False)
            else:
                server.terminate()
        logs = server.communicate(timeout=10)[0]
        report = checker.communicate(timeout=40)[0]
        print(report)
        assert checker.returncode == 0 and "drafts folder found" in report and "auto=works" in report
        assert '"tool": "save_draft"' in logs, logs
        assert "季度" not in logs and token not in logs and "收到" not in logs
        imap.select("Drafts", readonly=True)
        raw = imap.fetch("1", "(FLAGS RFC822)")[1]
        assert b"\\Draft" in raw[0][0] and b"new@example.net" in raw[0][1] and b"In-Reply-To" in raw[0][1]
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
