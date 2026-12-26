"""End to end for sending: real server process, real engine, throwaway Dovecot and a small SMTP server.

Needs the same Dovecot container as e2e_imap.py. Run by hand, not by pytest.
"""

import asyncio
import email
import email.policy
import imaplib
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).parent))
import conftest
import smtp_sink

from mail_mcp.auth import create_credentials

PORT, SMTP, USER = 18898, 31145, f"sender{os.getpid()}@example.com"
BASE = f"http://127.0.0.1:{PORT}"
conftest.BASE = BASE
BIN = str(Path(sys.executable).parent / "mail-mcp")


def sent_folder():
    m = imaplib.IMAP4("127.0.0.1", 31143, timeout=10)
    m.login(USER, "testpass")
    return m


def main():
    imap = sent_folder()
    imap.create('"Sent Messages"')
    sink = smtp_sink.Sink(USER, "testpass")
    loop = asyncio.new_event_loop()
    loop.run_until_complete(sink.serve(SMTP))
    threading.Thread(target=loop.run_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "state"
        state.mkdir(mode=0o700)
        config = Path(tmp) / "config.toml"
        box = f'address = "{USER}"\nimap_host = "127.0.0.1"\nimap_port = 31143\nimap_tls = false\n'
        start = f'public_url = "{BASE}"\nstate_dir = "{state}"\nengine = "imap"\nport = {PORT}\n[accounts.main]\n{box}'
        smtp = f'smtp_host = "127.0.0.1"\nsmtp_port = {SMTP}\nsmtp_tls = false\nsend_to = ["example.net"]\n'
        smtp += 'sent_folder = "Sent Messages"\nsender_name = "张三, Example"\n'
        creds = create_credentials(state / "credentials.json", conftest.PASSWORD)
        run = lambda *a, **k: subprocess.run([BIN, *a, "--config", str(config)], text=True, capture_output=True, **k)
        setup = lambda words: run("setup-mailbox", input=words, start_new_session=True)

        config.write_text(start)
        plain = setup("testpass\n")
        assert plain.returncode == 0 and "Sending" not in plain.stdout, plain.stderr
        before = (state / "engine/engine.sqlite3").read_bytes()
        config.write_text(start + smtp.replace(str(SMTP), "1"))
        failed = setup("testpass\n")
        assert failed.returncode == 1 and "for sending failed" in failed.stderr, failed.stderr
        assert (state / "engine/engine.sqlite3").read_bytes() == before, "a failed setup must keep the old settings"
        config.write_text(start + smtp + f"[accounts.quiet]\n{box}")
        done = setup("testpass\ntestpass\n")
        print(done.stdout or done.stderr)
        assert done.returncode == 0 and "Copies of sent mail are saved in: Sent Messages" in done.stdout
        assert sink.logins == [True] and sink.received == []

        server = subprocess.Popen([BIN, "serve", "--config", str(config)], stdout=subprocess.PIPE, text=True)
        checks = [subprocess.Popen([BIN, *a, "--config", str(config)], stdout=subprocess.PIPE, text=True)
                  for a in (["check"], ["test-send", "me@example.net"])]  # fmt: skip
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
                send = lambda **a: h.tool("send_message", {"account": "main", "subject": "s", "body": "b"} | a, token)
                body = "你好,\n收到,谢谢。\n.\n" + "长" * 2000
                reply = {"subject": "回复:季度报告初稿", "body": body, "in_reply_to": "<1@example.com>"}
                sent = send(to=["zhang@example.net"], cc=["li@example.net"], **reply)["structuredContent"]
                assert sent["status"] == "sent" and sent["copy_saved_in"] == "Sent Messages", sent
                half = send(to=["ok@example.net", "refused@example.net"])["structuredContent"]
                assert half["status"] == "partly sent" and half["refused_for"] == ["refused@example.net"], half
                none = send(to=["refused@example.net"])
                assert none["isError"] and "not sent" in str(none), none
                lost = send(to=["lost@example.net"])["structuredContent"]
                assert lost["status"] == "unknown" and "Do not send it again" in lost["advice"], lost
                assert send(to=["lost@example.net"])["isError"]
                assert send(to=["x@example.org"])["isError"]
                assert send(account="quiet", to=["zhang@example.net"])["isError"]
        finally:
            server.terminate()
        logs = server.communicate(timeout=10)[0]
        report, test = (c.communicate(timeout=60)[0] for c in checks)
        print(report + test)
        assert [c.returncode for c in checks] == [0, 0]
        assert "main: login for sending works" in report and "quiet: login for sending" not in report
        assert "main: sent, subject: 测试邮件" in test and "Copies in Sent Messages: 1" in test

        everyone = sorted(p for _, people, _ in sink.received for p in people)
        assert everyone == sorted(f"{n}@example.net" for n in ("zhang", "li", "ok", "lost", "me")), everyone
        assert all(sender == USER for sender, _, _ in sink.received)
        [raw] = [m for _, people, m in sink.received if "zhang@example.net" in people]
        received = email.message_from_bytes(raw[:-3].replace(b"\r\n..", b"\r\n."), policy=email.policy.default)
        assert received["Subject"] == reply["subject"] and received["In-Reply-To"] == "<1@example.com>"
        assert received["From"].addresses[0].display_name == "张三, Example", received["From"]
        assert received["To"] == "zhang@example.net" and received["Cc"] == "li@example.net"
        assert received.get_content().rstrip("\n").replace("\r\n", "\n") == body
        imap.select('"Sent Messages"', readonly=True)
        assert len(imap.search(None, "ALL")[1][0].split()) == 3, "one copy each: the reply, half, and the test message"
        assert logs.count('"tool": "send_message"') == 7, logs
        assert "季度" not in logs and "收到" not in logs and token not in logs
        for path in state.rglob("*"):
            assert path.stat().st_mode & 0o077 == 0, path
    print("E2E SENDING OK")


main()
