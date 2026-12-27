import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest

from mail_mcp.engine import EngineError
from mail_mcp.search import MailSearch

NOW = datetime(2026, 12, 26, 15, 30, tzinfo=UTC)
INBOX = {"account_name": "main", "mailbox": "INBOX"}


class Server:
    """A mail server and engine with one message every `hours`.

    It silently ignores the conditions in `deaf`, as Tencent Exmail does, and finds nothing for those in `mute`, as
    NetEase does.
    """

    def __init__(
        self, count=2000, hours=6, deaf=("subject", "from_address", "text", "seen"), limit=10_000, delay=0.0, mute=()
    ):
        self.mail = [
            {
                "email_id": str(count - i),
                "subject": f"{'发票' if i % 100 == 7 else 'Report'} {i}",
                "sender": f"{'Zhang San' if i % 250 == 9 else 'Other'} <s{i}@example.com>",
                "date": (NOW - timedelta(hours=hours * i, minutes=5)).isoformat(),
                "arrived": NOW - timedelta(hours=hours * i, minutes=5),
                "unread": i % 3 == 0,
            }
            for i in range(count)
        ]
        self.deaf, self.mute, self.limit, self.delay = set(deaf) | set(mute), set(mute), limit, delay
        self.calls, self.running, self.fail_after = [], 0, None
        self.chinese = True

    async def call(self, tool, args):
        assert tool == "list_emails_metadata"
        self.calls.append(args)
        self.running += 1
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.running -= 1
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise EngineError("connection lost")
        rows = self.mail
        for name, get in (("subject", lambda m: m["subject"]), ("from_address", lambda m: m["sender"])):
            if (word := args.get(name)) and name not in self.deaf:
                rows = [m for m in rows if word.lower() in get(m).lower() and (word.isascii() or self.chinese)]
        if "text" in args and "text" not in self.deaf:
            rows = [m for m in rows if args["text"].lower() in (m["subject"] + m["sender"]).lower()]
        if self.mute & {k for k, v in args.items() if v}:
            rows = []
        if "seen" in args and "seen" not in self.deaf:
            rows = [m for m in rows if m["unread"] is not args["seen"]]
        since, before = args.get("since"), args.get("before")
        rows = [m for m in rows if not since or m["arrived"] >= datetime.fromisoformat(since)]
        rows = [m for m in rows if not before or m["arrived"] < datetime.fromisoformat(before)]
        if len(rows) > self.limit:
            raise EngineError("query_too_broad: metadata search exceeded 10000 candidate UIDs")
        page, size = args.get("page", 1), args.get("page_size", 10)
        return {"mailbox": "INBOX", "total": len(rows), "emails": rows[(page - 1) * size : page * size]}


def ask(search, **args):
    return asyncio.run(search(INBOX | args))


def searcher(server, budget=30):
    return MailSearch(server, budget, lambda: NOW)


def expected(server, word, field="subject"):
    return [m["email_id"] for m in server.mail if word.lower() in m[field].lower()]


def ids(result):
    return [m["email_id"] for m in result["emails"]]


@pytest.mark.parametrize("limit", [10_000, 1000])
def test_only_real_matches_come_from_a_server_that_ignores_the_words(limit):
    server = Server(limit=limit)
    search = searcher(server)
    assert ids(ask(search, subject="发票", page_size=5)) == expected(server, "发票")[:5]
    assert ids(ask(search, from_address="zhang  san", page_size=5)) == expected(server, "Zhang San", "sender")[:5]
    both = ask(search, subject="report", from_address="zhang san", page_size=3)
    assert ids(both) == expected(server, "Zhang San", "sender")[:3]
    assert "total" not in both, "the number of messages in the period is not the number of matches"


WORDS = ("subject", "from_address", "text")


def test_a_server_that_finds_nothing_is_not_believed():
    server = Server(deaf=(), mute=WORDS)
    search = searcher(server)
    assert ids(ask(search, subject="Report 1998")) == ["2"]
    assert ids(ask(search, from_address="zhang san", page_size=5)) == expected(server, "Zhang San", "sender")[:5]
    with pytest.raises(EngineError, match="message text"):
        ask(search, text="Report")
    assert ask(searcher(Server(deaf=())), subject="no such words")["emails"] == []


def test_a_server_known_to_stall_never_gets_search_words():
    server = Server(deaf=(), mute=WORDS)
    search = MailSearch(server, 30, lambda: NOW, no_words={"main"})
    assert ids(ask(search, subject="Report 1998")) == ["2"]
    assert ids(ask(search, from_address="zhang san", page_size=5, seen=False)) == [
        i for i in expected(server, "Zhang San", "sender") if server.mail[2000 - int(i)]["unread"]
    ][:5]
    with pytest.raises(EngineError, match="message text"):
        ask(search, text="Report")
    assert server.calls and not any(args.get(word) for args in server.calls for word in WORDS)


def test_a_server_that_refuses_words_is_replaced():
    server = Server(deaf=())
    answer = server.call

    async def refuse(tool, args):
        if args.get("subject"):
            raise EngineError("IMAP SEARCH failed: BAD invalid command")
        return await answer(tool, args)

    server.call = refuse
    assert ids(ask(searcher(server), subject="发票", page_size=5)) == expected(server, "发票")[:5]


def test_a_server_that_hangs_on_words_is_not_asked_twice():
    server = Server(deaf=())
    answer = server.call

    async def hang(tool, args):
        if args.get("subject"):
            await asyncio.sleep(60)
        return await answer(tool, args)

    server.call = hang
    search = searcher(server, budget=0.5)
    with pytest.raises(EngineError, match="call again"):
        ask(search, subject="Report 7")
    assert ids(ask(search, subject="发票", page_size=1)) == expected(server, "发票")[:1]


def test_one_slow_answer_does_not_discredit_a_good_server():
    server = Server(deaf=())
    search = searcher(server, budget=0.5)
    ask(search, subject="发票")
    server.delay = 1
    with pytest.raises(EngineError, match="did not answer"):
        ask(search, subject="发票")
    server.delay = 0
    assert ask(search, subject="发票")["total"] == 20


def test_a_mailbox_with_only_chinese_subjects_can_still_be_tested():
    for mute, answered_by_server in ((WORDS, False), ((), True)):
        server = Server(count=30, deaf=(), mute=mute)
        for m in server.mail:
            m["subject"] = "会议通知"
        server.mail[20]["subject"] = "Invoice"
        result = ask(searcher(server), subject="invoice")
        assert ids(result) == ["10"] and ("total" in result) is answered_by_server


def test_the_whole_folder_is_searched_when_time_allows():
    server = Server()
    result = ask(searcher(server), subject="Report 1998")
    assert ids(result) == ["2"] and "more" not in result
    nothing = ask(searcher(server), subject="no such words")
    assert nothing["emails"] == [] and "more" not in nothing


def test_a_good_server_does_the_search_itself():
    server = Server(deaf=())
    search = searcher(server)
    result = ask(search, subject="发票", page_size=5)
    assert ids(result) == expected(server, "发票")[:5] and result["total"] == 20
    assert len(server.calls) == 4, "three questions to test the server, one search"
    assert ids(ask(search, subject="发票", page_size=5)) == ids(result) and len(server.calls) == 5


def test_chinese_words_that_find_nothing_are_checked_here():
    server = Server(deaf=())
    server.chinese = False
    assert ids(ask(searcher(server), subject="发票", page_size=5)) == expected(server, "发票")[:5]


@pytest.mark.parametrize("args,message", [({"text": "x"}, "message text"), ({"seen": False}, "unread")])
def test_conditions_that_cannot_be_compared_are_refused(args, message):
    with pytest.raises(EngineError, match=message):
        ask(searcher(Server()), **args)
    assert "emails" in ask(searcher(Server(deaf=())), **args)


def test_unread_matches():
    server = Server(deaf=("subject",))
    unread = {m["email_id"] for m in server.mail if m["unread"]}
    found = ids(ask(searcher(server), subject="发票", seen=False, page_size=5))
    assert found == [i for i in expected(server, "发票") if i in unread][:5]


def test_time_limit_and_continuing_reach_every_message_once():
    server = Server(delay=0.05)
    search, found, args, rounds = searcher(server, budget=0.23), [], {}, 0
    while True:
        started = asyncio.run(timed(search(INBOX | {"subject": "发票", "page_size": 25} | args)))
        result, seconds = started
        assert seconds < 1
        rounds += 1
        found += ids(result)
        if "more" not in result:
            break
        assert rounds < 60, result
        if "before=" in result["more"]:
            args = {"before": result["more"].split("before=")[1].split(" ")[0]}
    assert rounds > 2 and found == expected(server, "发票")
    assert server.running == 0, "nothing keeps running after the time limit"


async def timed(call):
    loop = asyncio.get_running_loop()
    started = loop.time()
    return await call, loop.time() - started


def test_pages_continue_without_gaps():
    server = Server()
    search = searcher(server)
    pages = [ids(ask(search, subject="发票", page=n, page_size=6)) for n in (1, 2, 3, 4)]
    assert sum(pages, []) == expected(server, "发票")


def test_headers_are_reused_for_the_next_word():
    server = Server(count=300)
    search = searcher(server)
    ask(search, subject="no such words")
    before = len(server.calls)
    assert ids(ask(search, subject="发票")) == expected(server, "发票")
    assert len(server.calls) - before <= 1, "only asks whether there is older mail"


def test_requested_period_is_respected():
    server = Server()
    since, before = NOW - timedelta(days=60, hours=3), NOW - timedelta(days=20, hours=7)
    result = ask(searcher(server), subject="发票", since=since.isoformat(), before=before.isoformat(), page_size=25)
    inside = [m["email_id"] for m in server.mail if since <= datetime.fromisoformat(m["date"]) < before]
    assert ids(result) == [i for i in expected(server, "发票") if i in inside] != []
    assert "more" not in result
    scanned = [c for c in server.calls if c["page_size"] == 100]
    assert scanned and all(since <= datetime.fromisoformat(c["since"]) for c in scanned)
    assert all(datetime.fromisoformat(c["before"]) <= before for c in scanned)


def test_the_arrival_time_decides_not_the_date_a_sender_wrote():
    server = Server()
    server.mail[7]["date"] = "2001-01-01T00:00:00+00:00"
    since, before = server.mail[9]["arrived"].isoformat(), server.mail[6]["arrived"].isoformat()
    assert ids(ask(searcher(server), subject="发票", since=since, before=before)) == [server.mail[7]["email_id"]]


def test_words_match_regardless_of_width_and_accents():
    server = Server(count=3)
    server.mail[0]["subject"], server.mail[1]["subject"] = "Café（通知）", "其他"
    assert ids(ask(searcher(server), subject="cafe(通知)")) == [server.mail[0]["email_id"]]


@pytest.mark.parametrize("args", [{"text": "x"}, {"seen": False}])
def test_an_empty_folder_or_week_does_not_hide_a_bad_server(args):
    server = Server()
    search = searcher(server)
    mail, server.mail = server.mail, []
    assert ask(search, **args)["emails"] == []
    server.mail = [m for m in mail if m["arrived"] < NOW - timedelta(days=30)]
    with pytest.raises(EngineError, match="cannot"):
        ask(search, **args)


def test_a_folder_too_large_to_test_is_not_trusted_with_unread():
    with pytest.raises(EngineError, match="unread"):
        ask(searcher(Server(deaf=(), limit=10)), seen=False)


def test_the_time_limit_covers_testing_the_server():
    with pytest.raises(EngineError, match="shorter period"):
        ask(searcher(Server(delay=0.2), budget=0.1), subject="发票")
    result, seconds = asyncio.run(timed(searcher(Server(delay=0.1), budget=0.35)(INBOX | {"subject": "发票"})))
    assert seconds < 0.6 and "more" in result


def test_an_empty_period_is_finished_at_once():
    server = Server()
    since, before = NOW - timedelta(days=5), NOW - timedelta(days=9)
    result = ask(searcher(server), subject="发票", since=since.isoformat(), before=before.isoformat())
    assert result["emails"] == [] and "more" not in result


def test_an_error_keeps_what_was_found_but_is_not_hidden():
    server = Server(count=9000, hours=1)
    server.fail_after = 6
    result = ask(searcher(server), subject="发票", page_size=25)
    assert result["emails"] and "before=" in result["more"]
    server.fail_after = 1
    with pytest.raises(EngineError, match="connection lost"):
        ask(searcher(server), subject="发票")


def test_abandoned_search_stops_its_calls():
    server = Server(delay=5)

    async def abandon():
        task = asyncio.create_task(searcher(server)._scan(INBOX, {"subject": "x"}, time.monotonic() + 30))
        await asyncio.sleep(0.05)
        assert server.running == 2
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert server.running == 0

    asyncio.run(abandon())


def test_plain_listing_skips_the_slow_index():
    server = Server(count=20)
    result = ask(searcher(server))
    assert result["total"] == 20 and "only_since" not in result and server.calls[0]["subject"] == ""


def test_a_huge_folder_is_listed_only_as_far_back_as_needed():
    server = Server(count=2000, hours=6, limit=1000)
    search = searcher(server)
    assert ask(search, page_size=5)["only_since"] == (NOW - timedelta(days=7)).isoformat()
    assert len(server.calls) == 2
    ask(search, page_size=5)
    assert len(server.calls) == 3, "remembers that the folder is huge"
    assert ask(search, page_size=25, page=3)["only_since"] == (NOW - timedelta(days=90)).isoformat()
    with pytest.raises(EngineError, match="shorter period"):
        ask(search, since="2001-01-01T00:00:00+00:00")
