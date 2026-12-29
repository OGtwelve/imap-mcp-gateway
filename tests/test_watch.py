import asyncio
import base64
import json
import logging
import re

import aioimaplib
import pytest

from mail_mcp import watch
from mail_mcp.config import Account, load
from mail_mcp.events import DeliveryError, Position, Store, Subscription
from mail_mcp.mailbox import decode_folder
from mail_mcp.watch import ImapFolder, LoginRefused, NewMail, Watcher, WatchError, parse_fetch, quote_folder

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()


class Inbox:
    """A folder that a test fills. wait() ends the test's run when nothing is left to do."""

    how = "push"

    def __init__(self, last=0, validity=7):
        self.mail, self.last, self.validity, self.asked = [], last, validity, []

    def add(self, sender="Ann <ann@example.com>", subject="Hello", automatic=False):
        uid = max([self.last, *(m.uid for m in self.mail)]) + 1
        address = sender.rpartition("<")[2].rstrip(">")
        self.mail.append(NewMail(uid, sender, address, subject, "2026-12-29T10:00:00+08:00", automatic))
        return uid

    async def newer_than(self, uid):
        self.asked.append(uid)
        return [m for m in self.mail if m.uid > uid]


class Rig:
    def __init__(self, path, settings=""):
        (path / "config.toml").write_text(
            f'public_url = "https://mail.example.com"\nstate_dir = "{path}"\nengine = "fake"\nevents = true\n'
            f'[accounts.main]\naddress = "owner@example.com"\n{settings}\n'
            '[accounts.second]\naddress = "b@example.com"\n'
        )
        self.path, self.now, self.answers, self.events = path, 1_000_000.0, [], []
        self.restart()

    def restart(self):
        self.store = Store(self.path)
        config = load(self.path / "config.toml")
        self.watcher = Watcher(config, self.store, self.post, self.open, clock=lambda: self.now)

    async def open(self, account, folder):
        raise NotImplementedError

    async def post(self, url, body, headers):
        answer = self.answers.pop(0) if self.answers else 200
        self.events.append(json.loads(body))
        assert headers["webhook-id"] == self.events[-1]["eventId"]
        if isinstance(answer, Exception):
            raise answer
        return answer, b""

    def subscribe(self, name="sub_1", **arguments):
        url = f"https://callback.example/{name}"
        self.store.save(Subscription(name, "client", url, SECRET, None, 0, json.dumps(arguments), self.now + 86_400, 0))

    def look(self, inbox, name="main", folder="INBOX"):
        return asyncio.run(self.watcher.announce(inbox, name, folder))

    @property
    def subjects(self):
        return [[m["subject"] for m in e["data"]["messages"]] for e in self.events]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_only_mail_that_arrives_after_the_subscription_is_announced(rig):
    inbox = Inbox(last=20_000)
    rig.subscribe()
    rig.look(inbox)
    assert rig.events == [] and inbox.asked == [20_000]  # the old messages are not even listed
    uid = inbox.add(subject="会议改期")
    rig.look(inbox)
    [event] = rig.events
    assert event["name"] == "mail.received" and event["timestamp"] == "2026-12-29T10:00:00+08:00"
    message = {"email_id": str(uid), "sender": "Ann <ann@example.com>", "subject": "会议改期"}
    message["received"] = "2026-12-29T10:00:00+08:00"
    assert event["data"] == {"account": "main", "folder": "INBOX", "messages": [message], "omitted": 0}
    rig.now += 3600
    rig.look(inbox)
    assert len(rig.events) == 1


def test_a_second_subscriber_does_not_hear_about_older_mail(rig):
    inbox = Inbox()
    rig.subscribe("sub_1")
    rig.look(inbox)
    inbox.add(subject="one")
    rig.look(inbox)
    rig.subscribe("sub_2")
    rig.look(inbox)
    rig.now += 60
    inbox.add(subject="two")
    rig.look(inbox)
    assert rig.subjects == [["one"], ["two"], ["two"]]
    assert len({e["eventId"] for e in rig.events}) == 3


@pytest.mark.parametrize(
    "arguments",
    [
        {"ignore_from": ["Shop.example"]},
        {"ignore_from": ["news@SHOP.example"]},
        {"only_from": ["boss@example.com"]},
        {"people_only": True},
    ],
)
def test_filters_decide_before_anything_is_sent(rig, arguments):
    inbox = Inbox()
    rig.subscribe(**arguments)
    rig.look(inbox)
    inbox.add("Shop <news@shop.example>", "Sale", automatic=True)
    rig.look(inbox)
    assert rig.events == [] and rig.store.position("sub_1") == Position(7, 1)
    inbox.add("Boss <boss@example.com>", "Call me")
    inbox.add("Shop <news@shop.example>", "Sale again", automatic=True)
    rig.look(inbox)
    assert rig.subjects == [["Call me"]]


def test_senders_muted_in_the_config_wake_nobody(tmp_path):
    rig = Rig(tmp_path, 'quiet_senders = ["noreply@example.com"]')
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add("noreply@example.com")
    rig.look(inbox)
    assert rig.events == []


def test_a_burst_becomes_few_events_and_loses_nothing(rig):
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add(subject="first")
    assert rig.look(inbox) == watch.RECHECK
    for number in range(30):
        inbox.add(subject=str(number))
        rig.now += 0.5
        assert 0 < rig.look(inbox) <= watch.GAP
    assert rig.subjects == [["first"]]
    rig.now += watch.GAP
    rig.look(inbox)
    assert rig.subjects[1:] == [[str(n) for n in range(10, 30)]] and rig.events[1]["data"]["omitted"] == 10


@pytest.mark.parametrize("answer", [503, 404, DeliveryError("timeout")])
def test_a_failed_event_is_repeated_unchanged_even_after_a_restart(rig, answer):
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add(subject="one")
    rig.answers = [answer, answer]
    assert rig.look(inbox) == watch.RETRY[0]
    inbox.add(subject="two")
    assert 0 < rig.look(inbox) <= watch.RETRY[0] and len(rig.events) == 1  # not before its time
    rig.now += watch.RETRY[0]
    assert rig.look(inbox) == watch.RETRY[1]
    rig.restart()
    rig.look(inbox)
    assert rig.subjects == [["one"]] * 3
    assert rig.events[0] == rig.events[1] == rig.events[2]
    rig.now += watch.GAP
    rig.look(inbox)
    assert rig.subjects[3:] == [["two"]] and rig.events[3]["eventId"] != rig.events[0]["eventId"]


def test_mail_that_arrived_while_the_server_was_off_is_announced_once(rig):
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add(subject="missed")
    inbox.last = 1  # what a new connection reports
    rig.restart()
    rig.look(inbox)
    rig.restart()
    rig.look(inbox)
    assert rig.subjects == [["missed"]]


def test_a_renumbered_folder_is_not_announced_as_new(rig):
    rig.subscribe()
    rig.look(Inbox(last=5))
    renumbered = Inbox(validity=8)
    for _ in range(9):
        renumbered.add()
    renumbered.last = 9
    rig.look(renumbered)
    assert rig.events == [] and rig.store.position("sub_1") == Position(8, 9)


def test_a_message_deleted_before_it_could_be_sent_blocks_nothing(rig):
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add(subject="gone")
    rig.answers = [503]
    rig.look(inbox)
    inbox.mail.clear()
    inbox.last = 1
    rig.now += 60
    rig.look(inbox)
    inbox.add(subject="next")
    rig.look(inbox)
    assert rig.subjects == [["gone"], ["next"]]


@pytest.mark.parametrize(("status", "stays"), [(410, False), (413, True)])
def test_answers_that_make_repeating_pointless(rig, status, stays):
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add()
    rig.answers = [status]
    rig.look(inbox)
    rig.now += 3600
    rig.look(inbox)
    assert len(rig.events) == 1 and bool(rig.store.active(rig.now)) is stays


def test_nothing_about_a_message_is_stored_or_logged(rig, caplog):
    caplog.set_level(logging.INFO, "mail_mcp.audit")
    inbox = Inbox()
    rig.subscribe()
    rig.look(inbox)
    inbox.add("Ann Secret <ann@secret.example>", "Confidential")
    rig.answers = [503]
    rig.look(inbox)
    stored = b"".join(p.read_bytes() for p in rig.path.glob("events.sqlite3*"))
    for word in ("Confidential", "Secret", "secret.example"):
        assert word.encode() not in stored and word not in caplog.text
    assert '"messages": 1' in caplog.text and '"status": "503"' in caplog.text


def test_folders_are_watched_only_while_somebody_listens(rig, caplog):
    caplog.set_level(logging.INFO, "mail_mcp.audit")
    opened, closed, tries = [], [], []

    class Open(Inbox):
        async def wait(self, seconds):
            await asyncio.sleep(0.01)

        async def close(self):
            closed.append(self)

    async def open_folder(account, folder):
        if account.name == "second":
            tries.append(folder)
            raise LoginRefused("login refused")
        opened.append((account.name, folder))
        return Open()

    async def story():
        rig.watcher.open_folder = open_folder
        task = asyncio.create_task(rig.watcher.run())
        await asyncio.sleep(0.05)
        assert opened == []
        rig.subscribe("sub_1")
        rig.subscribe("sub_2", account="main", folder="INBOX", people_only=True)
        rig.subscribe("sub_3", folder="工作")
        rig.subscribe("sub_4", account="second")
        rig.watcher.changed.set()
        await asyncio.sleep(0.1)
        assert sorted(opened) == [("main", "INBOX"), ("main", "工作")]  # one connection for each folder
        assert tries == ["INBOX"] and '"again_in": 900' in caplog.text  # no more tries that could lock the account
        rig.store.delete("sub_3")
        rig.watcher.changed.set()
        await asyncio.sleep(0.1)
        assert len(closed) == 1
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert len(closed) == 2

    asyncio.run(story())


def test_a_lost_connection_is_opened_again(rig, monkeypatch, caplog):
    caplog.set_level(logging.INFO, "mail_mcp.audit")
    monkeypatch.setattr(watch, "RECONNECT", (0.01, 0.01))
    problems = [aioimaplib.Abort("private text"), TimeoutError(), ConnectionResetError(), ZeroDivisionError()]
    done = asyncio.Event()

    class Shaky(Inbox):
        async def wait(self, seconds):
            if problems:
                raise problems.pop(0)
            done.set()
            await asyncio.sleep(9)

        async def close(self):
            pass

    async def open_folder(account, folder):
        return Shaky()

    async def story():
        rig.watcher.open_folder = open_folder
        rig.subscribe()
        task = asyncio.create_task(rig.watcher.run())
        await asyncio.wait_for(done.wait(), 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(story())
    reasons = [json.loads(r.message).get("reason") for r in caplog.records if "stopped" in r.message]
    unexpected = "unexpected answer from the mail server"
    assert reasons == [unexpected, "timeout", "connection lost", "ZeroDivisionError"]
    assert "private text" not in caplog.text


class SmallServer:
    """Just enough IMAP for one connection, to say things at an awkward moment."""

    def __init__(self, login="OK done", late=False):
        self.login, self.late, self.fetches = login, late, 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        return Account("main", "owner@example.com", None, "127.0.0.1", port, False)

    async def __aexit__(self, *_):
        self.server.close()

    async def serve(self, reader, writer):
        say = lambda *lines: writer.write(b"".join(line.encode() + b"\r\n" for line in lines))
        say("* OK ready")
        while line := (await reader.readline()).decode():
            tag, command = line.split()[0], " ".join(line.split()[1:3]).upper()
            if command.startswith("CAPABILITY"):
                say("* CAPABILITY IMAP4rev1 IDLE", f"{tag} OK done")
            elif command.startswith("LOGIN"):
                say(f"{tag} {self.login}")
            elif command.startswith("EXAMINE"):
                say("* 0 EXISTS", "* OK [UIDVALIDITY 7] ok", "* OK [UIDNEXT 1] ok", f"{tag} OK done")
            elif command == "UID FETCH":
                self.fetches += 1
                if self.fetches == 1:  # the message arrives just after the server looked, and is reported only once
                    say("* 1 EXISTS", f"{tag} OK done")
                else:
                    say("* 1 FETCH (UID 1 BODY[HEADER.FIELDS (FROM)] {17}", "From: a@b.example", ")", f"{tag} OK done")
            elif command.startswith("IDLE"):
                say("+ idling")
                await reader.readline()
                say(f"{tag} OK done")
            else:
                say(f"{tag} OK done")


def test_mail_reported_during_a_look_is_not_left_waiting():
    async def check():
        async with SmallServer() as account:
            folder = await ImapFolder.open(account, "secret", "INBOX")
            assert await folder.newer_than(0) == []
            await asyncio.wait_for(folder.wait(60), 3)
            assert [m.uid for m in await folder.newer_than(0)] == [1]
            await folder.close()

    asyncio.run(check())


def test_mail_that_nobody_listens_for_does_not_hold_up_the_server(rig):
    async def check():
        async with SmallServer() as account:
            folder = await ImapFolder.open(account, "secret", "INBOX")
            await folder.newer_than(0)  # new mail is reported, and the last subscription ends right then

            async def opened(*_):
                return folder

            rig.watcher.open_folder = opened
            watching = asyncio.create_task(rig.watcher._watch("main", "INBOX"))
            await asyncio.sleep(0.3)  # would never return if the watch did not pause
            assert not watching.done() and folder._client.has_pending_idle()
            watching.cancel()
            await asyncio.gather(watching, return_exceptions=True)

    asyncio.run(check())


@pytest.mark.parametrize(
    "answer,error",
    [
        ("NO [AUTHENTICATIONFAILED] wrong password", LoginRefused),
        ("NO LOGIN failed", LoginRefused),
        ("NO [UNAVAILABLE] Maximum number of connections exceeded", WatchError),
        ("NO [LIMIT] too many", WatchError),
    ],
)
def test_a_busy_server_is_not_taken_for_a_wrong_password(answer, error):
    async def check():
        async with SmallServer(login=answer) as account:
            with pytest.raises(WatchError) as caught:
                await ImapFolder.open(account, "secret", "INBOX")
            assert type(caught.value) is error

    asyncio.run(check())


def test_folder_names_are_encoded_for_the_server():
    assert quote_folder("~peter/mail/台北/日本語") == '"~peter/mail/&U,BTFw-/&ZeVnLIqe-"'  # the example in RFC 3501
    for name in ("INBOX", "A&B", 'say "hi" \\', "Entwürfe & mehr", "😀"):
        quoted = quote_folder(name)
        assert quoted.isascii() and decode_folder(re.sub(r"\\(.)", r"\1", quoted[1:-1])) == name


def fetched(headers, before=b"UID 5 ", after=b""):
    head = b'1 FETCH (' + before + b'INTERNALDATE "29-Dec-2026 18:07:55 +0800" BODY[HEADER.FIELDS (FROM)] {9}'
    [mail] = parse_fetch([head, bytearray(headers), after + b")", b"Fetch completed."])
    return mail


@pytest.mark.parametrize("place", [{}, {"before": b"", "after": b" UID 5"}])
def test_an_answer_of_the_mail_server_is_read(place):
    headers = "From: =?utf-8?b?5byg77yM5LiJ?= <Zhang@Example.com>\r\n"
    headers += "Subject: =?utf-8?b?5Lya6K6u?=\r\n =?utf-8?b?5pS55pyf?=\r\n\r\n"
    mail = fetched(headers.encode(), **place)
    assert (mail.uid, mail.address, mail.subject) == (5, "Zhang@Example.com", "会议改期")
    assert mail.sender == "张，三 <Zhang@Example.com>" and mail.received == "2026-12-29T18:07:55+08:00"
    assert not mail.automatic


@pytest.mark.parametrize(
    "header",
    [
        "List-Unsubscribe: <https://example.com/u>",
        "List-Id: <a.example.com>",
        "Precedence: bulk",
        "Auto-Submitted: auto-generated",
        "From: No Reply <no-reply@example.com>",
        "From: noreply@example.com",
    ],
)
def test_mail_from_programs_is_recognized(header):
    sender = "" if header.startswith("From") else "From: a@example.com\r\n"
    assert fetched(f"{sender}{header}\r\n\r\n".encode()).automatic


@pytest.mark.parametrize(
    ("header", "address"),
    [
        (b"From: \xc4\xe3\xba\xc3 <gbk@example.com>", "gbk@example.com"),
        (b'From: "Doe, Jane" <jane@example.com>', "jane@example.com"),
        (b"From: broken <<x@example.com", "x@example.com"),
        (b"From: =?utf-8?b?MSwy?= <comma@example.com>", "comma@example.com"),
        (b"From:", ""),
        (b"X: y", ""),
    ],
)
def test_broken_headers_do_not_stop_the_watch(header, address):
    mail = fetched(header + b"\r\nSubject: \xff\xfe\r\nAuto-Submitted: no\r\n\r\n")
    assert mail.address == address
    assert (mail.sender + mail.subject).encode()


def test_an_answer_without_messages_is_fine():
    assert parse_fetch([b"Fetch completed."]) == []
