import asyncio
from pathlib import Path

import httpx
import pytest

from mail_mcp import attachments
from mail_mcp.attachments import BadFile, ChatGptFile, TextFile, attached, clean_name, collect, download

LINK = "https://files.oaiusercontent.com/file-1?sig=SECRET"


def link(url=LINK, name="report.pdf", kind="application/pdf"):
    return ChatGptFile(download_url=url, file_id="file_1", mime_type=kind, file_name=name)


def get(handler, *links, log=None):
    records = [] if log is None else log
    return asyncio.run(download(links or [link()], records.append, httpx.MockTransport(handler), pause=0))


def test_files_are_downloaded_and_only_the_host_is_logged():
    log, asked = [], []

    def handler(request):
        asked.append((str(request.url), dict(request.headers)))
        return httpx.Response(200, content=b"%PDF" + request.url.path.encode())

    azure = "https://oaisdmntpreastus2.blob.core.windows.net/files/2?sig=SECRET"
    assert get(handler, link(), link(azure, "图 表.png"), log=log) == [
        ("report.pdf", b"%PDF/file-1"), ("图 表.png", b"%PDF/files/2")
    ]
    assert [url for url, _ in asked] == [LINK, azure]
    assert not {"authorization", "cookie"} & {name for _, headers in asked for name in headers}
    assert [(r["host"], r["result"], r["tries"]) for r in log] == [
        ("files.oaiusercontent.com", "ok", 1), ("oaisdmntpreastus2.blob.core.windows.net", "ok", 1)
    ]
    assert "SECRET" not in str(log) and "report" not in str(log)


@pytest.mark.parametrize("url", [
    "http://files.oaiusercontent.com/x", "https://oaiusercontent.com/x", "https://oaiusercontent.com.evil.example/x",
    "https://evil-oaiusercontent.com/x", "https://files.oaiusercontent.com@evil.example/x",
    "https://user:pass@files.oaiusercontent.com/x", "https://files.oaiusercontent.com:8443/x", "https://127.0.0.1/x",
    "https://localhost/x", "https://169.254.169.254/latest/meta-data", "file:///etc/passwd", "/etc/passwd", "",
    "https://evil.blob.core.windows.net/x", "https://oaisdmntpreastus2.blob.core.windows.net.evil.example/x",
    "https://[::1]/x", "sandbox:/mnt/data/report.pdf", "https://files.oaiusercontent.com\\@evil.example/x",
])
def test_other_addresses_are_never_contacted(url):
    def handler(request):
        raise AssertionError(f"contacted {request.url}")

    with pytest.raises(BadFile):
        get(handler, link(url))


def test_a_redirect_is_not_followed():
    asked = []

    def handler(request):
        asked.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/"})

    with pytest.raises(BadFile, match="HTTP 302"):
        get(handler)
    assert asked == ["files.oaiusercontent.com"]


@pytest.mark.parametrize("cuts,works", [(5, True), (11, True), (12, False)])
def test_a_cut_connection_is_tried_again(cuts, works):
    log = []

    class Cut(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"half"
            raise httpx.ReadError("Connection reset by peer")

    def handler(request):
        handler.calls += 1
        if handler.calls > cuts:
            return httpx.Response(200, content=b"whole")
        if handler.calls % 2:
            raise httpx.ConnectError("Connection reset by peer")
        return httpx.Response(200, stream=Cut())

    handler.calls = 0
    if works:
        assert get(handler, log=log) == [("report.pdf", b"whole")]
    else:
        with pytest.raises(BadFile, match="could not download the file from files.oaiusercontent.com"):
            get(handler, log=log)
    assert [r["tries"] for r in log] == [min(cuts + 1, 12)]


def test_a_refused_link_is_not_tried_again():
    asked = []
    with pytest.raises(BadFile, match="HTTP 403"):
        get(lambda request: asked.append(1) or httpx.Response(403))
    assert asked == [1]


def test_a_slow_download_ends(monkeypatch):
    monkeypatch.setattr(attachments, "DEADLINE", 0.05)
    log = []

    async def handler(request):
        await asyncio.sleep(5)

    with pytest.raises(BadFile, match="could not download"):
        get(handler, log=log)
    assert log[0]["result"] == "timeout"


def test_size_counts_all_files_together(monkeypatch):
    monkeypatch.setattr(attachments, "MAX_BYTES", 2**20)
    handler = lambda request: httpx.Response(200, content=b"x" * 600_000)
    assert len(get(handler)[0][1]) == 600_000
    with pytest.raises(BadFile, match="larger than 1 MB together"):
        get(handler, link(), link())
    texts = [TextFile(name="a.txt", content="长" * 90_000)] * 4
    with pytest.raises(BadFile, match="larger than 1 MB together"):
        asyncio.run(collect(texts, [], 4, print))


@pytest.mark.parametrize("name,kind,expected", [
    ("report.pdf", "", "report.pdf"), ("/mnt/data/报告.docx", "", "报告.docx"), ("..\\..\\a.PNG", "", "a.PNG"),
    ("", "image/png", "file-1.png"), ("chart", "image/png", "chart.png"), ("../../etc/x.txt", "", "x.txt"),
    ("a\u202ecod.pdf", "", "acod.pdf"), ("a\r\nBcc: x.pdf", "", "aBcc: x.pdf"),
    ("x" * 300 + ".pdf", "", "x" * 60 + ".pdf"),
    ("v1.2.tar.zip", "", "v1.2.tar.zip"), ("..pdf", "application/pdf", "pdf.pdf"),
])
def test_names_from_chatgpt_are_made_safe(name, kind, expected):
    assert clean_name(link(name=name, kind=kind), 1) == expected


@pytest.mark.parametrize("name,kind", [
    ("setup.exe", "application/pdf"), ("page.html", "text/html"), ("run.sh", ""), ("", ""), ("a.pdf.exe", ""),
    ("..", ""),
])
def test_other_types_are_refused_before_a_download(name, kind):
    with pytest.raises(BadFile, match="cannot be attached"):
        get(lambda request: httpx.Response(200), link(name=name, kind=kind))


@pytest.mark.parametrize("texts,count", [(0, 1), (1, 0), (1, 2)])
def test_a_missing_file_stops_everything(texts, count):
    """ChatGPT sometimes drops a file on the way, without an error."""
    with pytest.raises(BadFile, match=f"attachment_count is {count}, but {texts} files arrived"):
        asyncio.run(collect([TextFile(name="a.txt", content="x")] * texts, [], count, print))


BAD_NAMES = [
    "../a.txt", "/etc/passwd", "/etc/a.txt", "a/b.txt", "a\\b.txt", "..", ".txt", "..txt", "a", "a.exe", "a.txt.exe",
    "a.html", "a.docx", "a.txt\n", "a\n.txt", "a\0.txt", "a\u202etxt.exe", "a\u202eexe.txt", "x" * 61 + ".txt", "",
]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_unsafe_names_for_text_files_are_refused(name):
    with pytest.raises(BadFile, match="not allowed"):
        asyncio.run(collect([TextFile(name=name, content="x")], [], 1, print))


def test_tables_are_marked_as_utf_8():
    texts = [TextFile(name=n, content=c) for n, c in (("a.csv", "名称\n"), ("b.CSV", "\ufeff名称\n"), ("c.csv", "a\n"))]
    mark = b"\xef\xbb\xbf"
    expected = [mark + "名称\n".encode(), mark + "名称\n".encode(), b"a\n"]
    assert [data for _, data in asyncio.run(collect(texts, [], 3, print))] == expected


def test_files_exist_only_while_the_engine_runs():
    with attached([("a.txt", b"1"), ("a.txt", b"2")]) as extra:
        paths = [Path(p) for p in extra["attachments"]]
        assert [(p.name, p.read_bytes()) for p in paths] == [("a.txt", b"1"), ("a.txt", b"2")]
        folder = paths[0].parent.parent
        assert folder.stat().st_mode & 0o077 == 0
    assert not folder.exists()
    with attached([]) as extra:
        assert extra == {}
