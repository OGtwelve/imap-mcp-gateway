import pytest

from mail_mcp.config import Account
from mail_mcp.mailbox import decode_folder, parse_folders, pick_drafts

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
