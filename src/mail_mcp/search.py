"""Listing and searching without trusting the mail server.

Some servers accept a search but ignore its words and return the whole folder, as Tencent Exmail does. Others find
nothing at all, as NetEase does. Every condition is therefore tested once with questions whose answers are known. If a
server fails, subjects and senders are compared here, on headers fetched from new to old, and other conditions are
refused. Fetched headers stay in memory for a while and are never stored.
"""

import asyncio
import math
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from typing import Any

from .engine import Engine, EngineError

Args = dict[str, Any]
Row = dict[str, Any]

BUDGET = 30  # seconds for one tool call; how long ChatGPT waits is not documented
PAGE = 100  # the engine's largest page
KEEP = 3600  # seconds to keep fetched headers
KEEP_RECENT = 120  # the same for periods that can still change
MAX_PAGES = 200
OLDEST = datetime(1990, 1, 1, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NONSENSE = "zqxjkvbwqzx"
REFUSALS = {
    "text": "This mail server cannot search message text. Search by subject or sender, or list messages by date and "
    "read the likely ones.",
    "seen": "This mail server cannot filter unread messages. List recent messages by date instead.",
}


def _too_broad(e: EngineError) -> bool:
    return "query_too_broad" in str(e)


def _plain(text: str) -> str:
    """Drop differences in case, width, accents and spacing, which servers ignore too."""
    letters = (c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join("".join(letters).split()).casefold()


class MailSearch:
    def __init__(
        self,
        engine: Engine,
        budget: float = BUDGET,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        no_words: Collection[str] = (),  # accounts whose server must not even be tested with words
    ):
        self._engine = engine
        self._budget = budget
        self._now = now
        self._huge: set[tuple[str, str]] = set()
        self._no_words = no_words
        self._wrong: dict[tuple[str, str], bool] = {}
        self._pages: OrderedDict[tuple, tuple[float, dict[str, Any]]] = OrderedDict()

    async def __call__(self, args: Args) -> dict[str, Any]:
        deadline = time.monotonic() + self._budget
        words = {k: args[k] for k in ("subject", "from_address") if args.get(k)}
        try:
            async with asyncio.timeout(self._budget):
                result = await self._ask_server(args, words)
        except TimeoutError:
            for condition in words:  # it may hang on words, so if that was not known yet, compare here from now on
                self._wrong.setdefault((args["account_name"], condition), True)
            raise EngineError(
                "the mail server did not answer in time; call again, or choose a shorter period with since and before"
            ) from None
        return result or await self._scan(args, words, deadline)

    async def _ask_server(self, args: Args, words: dict[str, str]) -> dict[str, Any] | None:
        """Let the server do the work. Return None if its answer cannot be trusted."""
        for condition, refusal in REFUSALS.items():
            if condition in args and await self.distrusts(args, condition):
                raise EngineError(refusal)
        if not words:
            return await self._list(args)
        try:
            if any([await self.distrusts(args, condition) for condition in words]):
                return None
            result = await self._engine.call("list_emails_metadata", args)
        except EngineError:
            return None  # some servers refuse words that are not ASCII; if it is down, comparing here fails as well
        # Finding nothing is only believable for plain ASCII, which every server can compare.
        believable = result["emails"] or all(w.isascii() for w in words.values())
        return result if believable and all(_matches(row, words) for row in result["emails"]) else None

    async def distrusts(self, args: Args, condition: str) -> bool:
        """Find out whether the server gets a search condition wrong. The answer is remembered for the account."""
        if args["account_name"] in self._no_words and condition != "seen":
            return True
        key = (args["account_name"], condition)
        if key in self._wrong:
            return self._wrong[key]
        now = self._now()
        base = {"account_name": args["account_name"], "mailbox": args["mailbox"], "page_size": 1, "subject": ""}
        base["before"] = now.isoformat()
        # Nothing matches a nonsense word. Read and unread messages add up to all of them.
        tests = [{"seen": True}, {"seen": False}] if condition == "seen" else [{condition: NONSENSE}]
        for days in (7, 90, 1095, None):  # an empty period proves nothing
            period = base | ({"since": (now - timedelta(days=days)).isoformat()} if days else {})
            asked = [period | {"page_size": 10}, *(period | test for test in tests)]
            (every, rows), *found = await asyncio.gather(*map(self._count, asked))
            matches = sum(count for count, _ in found)
            if every == math.inf:
                return True  # cannot tell, so do not trust it
            if every:
                if condition == "seen":
                    self._wrong[key] = matches > 1.5 * every
                else:
                    self._wrong[key] = matches > 0 or not await self._finds_known_mail(args, period, condition, rows)
                return self._wrong[key]
        return False  # an empty folder has only correct answers

    async def _finds_known_mail(self, args: Args, period: Args, condition: str, rows: list[Row]) -> bool:
        """Search for a word from a message that is certainly there. Some servers never find anything."""
        if condition == "subject":
            words = [w for row in rows for w in re.findall(r"[A-Za-z0-9]{3,30}", row["subject"])]
            if rows and not words:
                return not await self.distrusts(args, "from_address")
        else:
            words = [a for row in rows if "@" in (a := parseaddr(row["sender"])[1]) and a.isascii()]
        return bool(words) and (await self._count(period | {condition: words[0]}))[0] > 0

    async def _count(self, args: Args) -> tuple[float, list[Row]]:
        try:
            result = await self._engine.call("list_emails_metadata", args)
            return result["total"], result["emails"]
        except EngineError as e:
            if not _too_broad(e):
                raise
            return math.inf, []

    # listing

    async def _list(self, args: Args) -> dict[str, Any]:
        folder = (args["account_name"], args["mailbox"])
        unfiltered = not args.keys() & {"text", "seen", "since", "before"}
        # Without a filter the engine first indexes 1,000 full headers, which can outlast its time limit on every call.
        # Any filter skips that, and an empty subject matches everything.
        args = {"subject": ""} | args
        if not (unfiltered and folder in self._huge):
            try:
                return await self._engine.call("list_emails_metadata", args)
            except EngineError as e:
                if not _too_broad(e):
                    raise
                if "since" in args:
                    raise EngineError("too many messages; choose a shorter period with since and before") from None
            if unfiltered:
                self._huge.add(folder)
        # The engine refuses to sort more than 10,000 messages, so go back only as far as this page needs.
        end = datetime.fromisoformat(args["before"]) if "before" in args else self._now()
        best = None
        for days in (7, 90, 365, 1095):
            since = (end - timedelta(days=days)).isoformat()
            try:
                result = await self._engine.call("list_emails_metadata", args | {"since": since})
            except EngineError as e:
                if not _too_broad(e):
                    raise
                break
            best = result | {"only_since": since}
            if best["total"] >= args.get("page", 1) * args.get("page_size", 10):
                break
        if best is None:
            raise EngineError("too many messages; choose a shorter period with since and before")
        return best

    # searching here

    async def _scan(self, args: Args, words: dict[str, str], deadline: float) -> dict[str, Any]:
        """Compare headers from new to old until the page is full, the period ends, or time runs out."""
        since = datetime.fromisoformat(args["since"]) if "since" in args else OLDEST
        before = datetime.fromisoformat(args["before"]) if "before" in args else None
        page, size = args.get("page", 1), args.get("page_size", 10)
        base = {k: args[k] for k in ("account_name", "mailbox", "text", "seen") if k in args}
        low = min(before, self._now()) if before else self._now()
        start_of_scan = low
        # Periods lie on a fixed grid of days, so that the next search can use the same ones again.
        top = -(-(low - EPOCH) // timedelta(days=1))
        days, hits, finished = 2, [], False
        while len(hits) < page * size and not (finished := low <= since):
            periods = []
            for _ in range(2):  # the engine runs two calls at a time
                bottom = (top - 1) // days * days
                start, end = EPOCH + timedelta(days=bottom), EPOCH + timedelta(days=top)
                periods.append((max(start, since), min(end, before) if before else end))
                top = bottom
                if start <= since:
                    break
            counts = []
            for (start, _), rows in zip(periods, await self._fetch(base, periods, deadline), strict=True):
                if isinstance(rows, EngineError) and low == start_of_scan:
                    raise rows
                if not isinstance(rows, list):
                    break
                hits += [row for row in rows if _matches(row, words)]
                low = start
                counts.append(len(rows))
            if len(counts) < len(periods):
                break
            if not counts[-1] and low > since and await self._is_oldest(base, low, deadline):
                finished = True
                break
            if max(counts) < 0.7 * PAGE:
                days = min(days * (2 if max(counts) > 15 else 4), 1024)
            elif max(counts) > 2 * PAGE:
                days = max(days // 2, 1)
        found = {"mailbox": args["mailbox"], "page": page, "page_size": size}
        found["emails"] = hits[(page - 1) * size : page * size]
        found["searched_back_to"] = max(low, since).isoformat()
        if len(hits) > page * size:
            found["more"] = f"More matches were found. Call again with page={page + 1}."
        elif low == start_of_scan > since and not finished:
            found["more"] = "Not finished: this period holds many messages. Call again with the same arguments."
        elif low > since and not finished:
            cursor = low.isoformat()
            found["more"] = f"Older messages were not searched yet. Call again with before={cursor} and page=1."
        return found

    async def _is_oldest(self, base: Args, date: datetime, deadline: float) -> bool:
        """Find out whether the folder has nothing before this date."""
        query = base | {"subject": "", "before": date.isoformat(), "page_size": 1}
        try:
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                return (await self._engine.call("list_emails_metadata", query))["total"] == 0
        except (EngineError, TimeoutError):
            return False

    async def _fetch(self, base: Args, periods: list, deadline: float) -> list[list[Row] | EngineError | None]:
        """Return the messages of each period, an error, or None if time ran out."""
        tasks = [asyncio.create_task(self._period(base, start, end)) for start, end in periods]
        try:
            await asyncio.wait(tasks, timeout=max(0, deadline - time.monotonic()))
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(result, EngineError):
                raise result
        return [None if isinstance(r, asyncio.CancelledError) else r for r in results]

    async def _period(self, base: Args, start: datetime, end: datetime) -> list[Row]:
        first = await self._page(base, start, end, 1)
        others = range(2, -(-first["total"] // PAGE) + 1)
        rest = await asyncio.gather(*(self._page(base, start, end, number) for number in others))
        return [row for page in (first, *rest) for row in page["emails"]]

    async def _page(self, base: Args, start: datetime, end: datetime, number: int) -> dict[str, Any]:
        key = (*sorted(base.items()), start, end, number)
        now = time.monotonic()
        while self._pages and (len(self._pages) > MAX_PAGES or next(iter(self._pages.values()))[0] < now):
            self._pages.popitem(last=False)
        if key in self._pages and self._pages[key][0] >= now:
            return self._pages[key][1]
        period = {"subject": "", "since": start.isoformat(), "page": number, "page_size": PAGE, "order": "desc"}
        if end <= self._now():
            period["before"] = end.isoformat()
        page = await self._engine.call("list_emails_metadata", base | period)
        recent = end > self._now() or "seen" in base
        self._pages[key] = (time.monotonic() + (KEEP_RECENT if recent else KEEP), page)
        return page


def _matches(row: Row, words: dict[str, str]) -> bool:
    fields = {"subject": "subject", "from_address": "sender"}
    return all(_plain(word) in _plain(row[fields[name]]) for name, word in words.items())

