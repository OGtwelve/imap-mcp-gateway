"""New mail, end to end: the real server and mail engine, throwaway Dovecot, and a stand-in for ChatGPT's callback.

Run by hand, with the Dovecot from e2e_imap.py. Three ways to the same mailbox: directly, through a relay that hides
IDLE and can cut connections, and through one like NetEase, which opens no folder before the client has sent ID.
"""

import asyncio
import base64
import contextlib
import imaplib
import json
import logging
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
import uvicorn

sys.path.insert(0, str(Path(__file__).parent))
import conftest
import deaf_proxy

from mail_mcp import watch
from mail_mcp.auth import OwnerProvider, create_credentials
from mail_mcp.config import load
from mail_mcp.engine import ImapEngine
from mail_mcp.server import build_app
from mail_mcp.watch import quote_folder

DOVECOT, RELAY, NETEASE, PORT = 31143, 31148, 31149, 18896
USER = f"watch{os.getpid()}@example.com"
BASE = f"http://127.0.0.1:{PORT}"
conftest.BASE = BASE
SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()
CHINESE = "工作 & 客户"
watch.POLL, watch.GAP, watch.RETRY, watch.RECONNECT = 1, 3, (1, 1, 1), (0.5, 1)
watch.RECHECK = 4  # below imap_hibernate_timeout of the test server, as the real value is below Dovecot's default


class Relay:
    """Passes everything on, except that the server does not mention IDLE. Can cut every connection."""

    def __init__(self):
        self.writers = []

    async def start(self):
        return await asyncio.start_server(self._handle, "127.0.0.1", RELAY)

    async def _handle(self, reader, writer):
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", DOVECOT)
        self.writers += [writer, up_writer]

        async def copy(source, target, hide):
            with contextlib.suppress(OSError):
                while data := await source.read(65536):
                    target.write(data.replace(b" IDLE", b"") if hide else data)
                    await target.drain()
            target.close()

        await asyncio.gather(copy(reader, up_writer, False), copy(up_reader, writer, True))

    def cut(self):
        for writer in self.writers:
            writer.close()
        self.writers.clear()


class Callback:
    def __init__(self):
        self.events, self.refuse = [], set()

    async def __call__(self, url, body, headers):
        message, name = json.loads(body), url.rpartition("/")[2]
        if message.get("type") == "verification":
            return 200, json.dumps({"challenge": message["challenge"]}).encode()
        self.events.append((name, time.monotonic(), message))
        return (503 if name in self.refuse else 200), b""

    def of(self, name):
        return [e for n, _, e in self.events if n == name]

    async def expect(self, name, count, seconds=10):
        ends = time.monotonic() + seconds
        while len(self.of(name)) < count:
            assert time.monotonic() < ends, f"{name}: {len(self.of(name))} of {count} events"
            await asyncio.sleep(0.02)
        return self.of(name)[count - 1]


class Sender:
    def __init__(self):
        self.client = imaplib.IMAP4("127.0.0.1", DOVECOT, timeout=10)
        self.client.login(USER, "testpass")

    def put(self, subject, sender="Zhang <z@example.com>", folder="INBOX", **headers):
        message = MIMEText("Hello.", "plain", "utf-8")
        message["Subject"], message["From"], message["To"] = Header(subject, "utf-8"), sender, USER
        for name, value in headers.items():
            message[name.replace("_", "-")] = value
        assert self.client.append(quote_folder(folder), None, None, message.as_bytes())[0] == "OK"
        return time.monotonic()


@contextlib.asynccontextmanager
async def running(config, callback):
    app = build_app(
        config,
        ImapEngine(config.engine_home),
        OwnerProvider(config.state_dir, config.resource, f"{BASE}/login"),
        callback,
    )
    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    try:
        yield
    finally:
        started = time.monotonic()
        server.should_exit = True
        await task
        assert time.monotonic() - started < 6, "the server is slow to stop"


async def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[log := Lines()])
    relay, callback, sender = Relay(), Callback(), Sender()
    await relay.start()
    await deaf_proxy.serve(NETEASE, DOVECOT, 0, mute=True, asked=[])
    for folder in (CHINESE, "Quiet", "Burst", "Off", "Poll", "Ease"):
        sender.client.create(quote_folder(folder))
    sender.put("already there")
    with tempfile.TemporaryDirectory() as tmp:
        config_file, state = Path(tmp) / "config.toml", Path(tmp) / "state"
        state.mkdir(mode=0o700)
        account = lambda name, port: (
            f'[accounts.{name}]\naddress = "{USER}"\nimap_host = "127.0.0.1"\nimap_port = {port}\nimap_tls = false\n'
            'quiet_senders = ["muted.example"]\n'
        )
        config_file.write_text(
            f'public_url = "{BASE}"\nstate_dir = "{state}"\nengine = "imap"\nport = {PORT}\nevents = true\n'
            + account("main", DOVECOT)
            + account("polled", RELAY)
            + account("ease", NETEASE)
        )
        creds = create_credentials(state / "credentials.json", conftest.PASSWORD)
        command = [str(Path(sys.executable).parent / "mail-mcp"), "setup-mailbox", "--config", str(config_file)]
        done = await asyncio.to_thread(
            subprocess.run, command, input="testpass\n" * 3, text=True, capture_output=True, start_new_session=True
        )
        assert done.returncode == 0, done.stdout + done.stderr
        config = load(config_file)

        async with running(config, callback):
            with httpx.Client(base_url=BASE, timeout=30) as http:
                h = conftest.Harness(http, None, None, creds, SimpleNamespace(now=time.time() - 30))
                token = (await asyncio.to_thread(h.tokens))["access_token"]

                async def subscribe(name, **arguments):
                    delivery = {"mode": "webhook", "url": f"https://callback.example/{name}", "secret": SECRET}
                    params = {"name": "mail.received", "arguments": arguments, "delivery": delivery, "cursor": None}
                    answer = (await asyncio.to_thread(h.rpc, "events/subscribe", params, token)).json()
                    assert "result" in answer, answer

                await subscribe("inbox")
                await subscribe("chinese", folder=CHINESE)
                await subscribe("quiet", folder="Quiet", ignore_from=["shop.example"], people_only=True)
                await subscribe("burst", folder="Burst")
                await subscribe("off", folder="Off")
                await subscribe("poll", account="polled", folder="Poll")
                await subscribe("ease", account="ease", folder="Ease")
                await log.expect('"watching"', 7)
                await asyncio.sleep(0.5)  # until each folder has its starting point

                async def opened():
                    sent = sender.put("会议改到周四")
                    event = await callback.expect("inbox", 1)
                    print(f"push: {next(t for n, t, _ in callback.events if n == 'inbox') - sent:.2f}s")
                    [message] = event["data"]["messages"]
                    assert (message["subject"], message["sender"]) == ("会议改到周四", "Zhang <z@example.com>"), message
                    asked = {"account": "main", "folder": event["data"]["folder"], "email_id": message["email_id"]}
                    read = await asyncio.to_thread(h.tool, "read_message", asked, token)
                    assert read["structuredContent"]["message"]["subject"] == "会议改到周四", read

                async def chinese():
                    sender.put("in a folder", folder=CHINESE)
                    assert (await callback.expect("chinese", 1))["data"]["folder"] == CHINESE

                async def quiet():
                    sender.put("muted", "a@muted.example", "Quiet")
                    sender.put("sale", "a@shop.example", "Quiet")
                    sender.put("newsletter", folder="Quiet", List_Unsubscribe="<https://example.com>")
                    await asyncio.sleep(1)
                    assert callback.of("quiet") == []
                    sender.put("from a person", folder="Quiet")
                    [message] = (await callback.expect("quiet", 1))["data"]["messages"]
                    assert message["subject"] == "from a person"

                async def burst():
                    for number in range(40):
                        sender.put(f"n{number}", folder="Burst")
                    await asyncio.sleep(watch.GAP + 1.5)
                    events = callback.of("burst")
                    assert len(events) <= 3, len(events)
                    assert sum(len(e["data"]["messages"]) + e["data"]["omitted"] for e in events) == 40, events
                    print(f"40 messages at once: {len(events)} events")

                async def polled():
                    sent = sender.put("polled 1", folder="Poll")
                    await callback.expect("poll", 1)
                    print(f"without IDLE, asked every {watch.POLL}s: {time.monotonic() - sent:.2f}s")
                    relay.cut()
                    sender.put("polled 2", folder="Poll")
                    [message] = (await callback.expect("poll", 2, 15))["data"]["messages"]
                    assert message["subject"] == "polled 2"
                    await log.expect('"connection lost"', 1)

                async def ease():
                    sender.put("needs ID", folder="Ease")
                    await callback.expect("ease", 1)

                await opened()  # alone, because it measures how long an event takes
                await asyncio.gather(chinese(), quiet(), burst(), polled(), ease())
                unseen = sender.client.status(quote_folder(CHINESE), "(UNSEEN)")[1][0]
                assert unseen.endswith(b"(UNSEEN 1)"), unseen  # watching marks nothing as read
                callback.refuse.add("off")
                sender.put("refused at first", folder="Off")
                await callback.expect("off", 2)

        assert callback.of("ease")[0]["data"]["messages"][0]["subject"] == "needs ID"
        callback.refuse.clear()
        tries = len(callback.of("off"))
        sender.put("arrived while off", folder="Off")
        before = len(log.lines)
        async with running(config, callback):
            await callback.expect("off", tries + 2)
            await asyncio.sleep(1.5)
        events = callback.of("off")
        assert len(events) == tries + 2, len(events)
        assert len({e["eventId"] for e in events[: tries + 1]}) == 1  # the same event, so ChatGPT can tell
        assert [m["subject"] for m in events[tries]["data"]["messages"]] == ["refused at first"]
        assert [m["subject"] for m in events[-1]["data"]["messages"]] == ["arrived while off"]
        for name, count in (("inbox", 1), ("chinese", 1), ("quiet", 1), ("poll", 2), ("ease", 1)):
            assert len(callback.of(name)) == count, name
        print("after a restart: the open event once more, the missed message once, nothing else")
        assert sum('"watching"' in line for line in log.lines[before:]) == 7
        text = "\n".join(log.lines) + (state / "events.sqlite3").read_bytes().decode("latin-1")
        assert "refused at first" not in text and "z@example.com" not in text
    print("OK")


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())

    async def expect(self, text, count):
        for _ in range(500):
            if sum(text in line for line in self.lines) >= count:
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"{text}: " + "\n".join(self.lines[-20:]))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException:
        print("\n".join(logging.getLogger().handlers[0].lines[-40:]))
        raise
