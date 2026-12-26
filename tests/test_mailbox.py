import imaplib

import pytest

from mail_mcp.config import Account
from mail_mcp.mailbox import _subject, decode_folder, measure_inbox, parse_folders, pick_drafts

ROWS = [
    rb'(\HasNoChildren) "/" "INBOX"',
    rb'(\HasNoChildren) "/" "Drafts"',
    rb'(\HasChildren) "/" "&UXZO1mWHTvZZOQ-"',
    rb'(\HasNoChildren) "/" "&UXZO1mWHTvZZOQ-/AI"',
    rb'(\HasNoChildren) NIL R&-D',
]


def account(drafts=""):
    return Account("main", "a@b.c", ("AI",), drafts_folder=drafts)


def test_folder_names_are_decoded():
    assert list(parse_folders(ROWS)) == ["INBOX", "Drafts", "其他文件夹", "其他文件夹/AI", "R&D"]
    assert decode_folder("&g0l6P3ux-") == "草稿箱"


class StalledInbox:
    """Answers the search, then never sends the dates."""

    state = "AUTH"

    def select(self, *_, **__): ...

    def uid(self, command, *_):
        if command == "FETCH":
            raise TimeoutError("timed out")
        return "OK", [b"1 2 3"]

    def shutdown(self): ...


def test_a_stalled_inbox_is_reported_and_does_not_stop_setup():
    client = StalledInbox()
    report = measure_inbox(client)
    assert report.startswith("INBOX: 3 messages, search") and report.endswith("then stopped: timed out")
    assert client.state == "LOGOUT"


class StalledSearch(StalledInbox):
    """Knows only the first Chinese form, refuses the second, and drops the connection on the third."""

    literal = None

    def __init__(self):
        self.searches = 0

    def uid(self, command, *args):
        if command == "FETCH":
            return "OK", [(b"1 (UID 1", b"Subject: =?utf-8?b?5Lya6K6u6YCa55+l?=\r\n\r\n"), b")"]
        self.searches += "SUBJECT" in args
        if self.searches == 2:
            raise imaplib.IMAP4.error("BAD")
        if self.searches == 3:
            raise imaplib.IMAP4.abort("connection closed")
        return "OK", [b"1"]


@pytest.mark.parametrize("header", [
    b"", b"\xff\xfe", b"Subject: \xd6\xd0\xce\xc4\r\n", b"Subject: =?gb2312?B?!!!?= =?x-none?Q?=ZZ?=\r\n",
    b"Subject: =?utf-8?q?=?=\r\n =?\r\n", b"Subject:\r\n\r\n",
])
def test_malformed_subjects_do_not_stop_setup(header):
    assert isinstance(_subject(header), str)


def test_a_dropped_search_keeps_the_earlier_results():
    report = measure_inbox(StalledSearch())
    assert "at least 1 expected: utf-8 quoted 1, utf-8 literal refused then stopped: connection closed" in report
    assert "会议" not in report


def test_marked_drafts_folder_wins_over_a_name():
    rows = [rb'(\Drafts) "/" "Entwurf"', rb'() "/" "Drafts"']
    assert pick_drafts(account(), parse_folders(rows)) == "Entwurf"


@pytest.mark.parametrize("rows,configured,expected", [
    (ROWS, "", "Drafts"),
    ([rb'() "/" "&g0l6P3ux-"'], "", "草稿箱"),
    ([rb'() "/" "INBOX"'], "", None),
    ([rb'() "/" "Drafts"', rb'() "/" "&g0l6P3ux-"'], "", None),
    (ROWS, "INBOX", "INBOX"),
    (ROWS, "Missing", None),
])
def test_drafts_folder_choice(rows, configured, expected):
    assert pick_drafts(account(configured), parse_folders(rows)) == expected
