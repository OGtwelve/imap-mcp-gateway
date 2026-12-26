"""Files for a message or draft: text that ChatGPT writes, and files it hands over as download links."""

import asyncio
import mimetypes
import re
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

File = tuple[str, bytes]
MAX_FILES = 10
MAX_BYTES = 10 * 1024 * 1024  # all files of one message; more may not leave a small server in time
DEADLINE = 30
TRIES = 12
TEXT = "txt csv tsv md json xml yaml yml ics"
OTHER = "pdf docx xlsx pptx doc xls ppt rtf odt ods odp png jpg jpeg gif webp heic mp3 m4a wav mp4 zip"
_ENDING = re.compile(rf"\.(?:{'|'.join([*TEXT.split(), *OTHER.split()])})", re.IGNORECASE)
_TEXT_NAME = re.compile(rf"[^/\\]{{1,60}}\.(?:{'|'.join(TEXT.split())})", re.IGNORECASE)
# Where OpenAI keeps files. Anyone could register a similar Azure name, but could only serve a file from it: no redirect
# is followed, no secret is sent, and a certificate for the name rules out machines on the local network.
_HOST = re.compile(r"(?:[a-z0-9-]+\.)+oaiusercontent\.com|oaisdmntpr[a-z0-9]{1,14}\.blob\.core\.windows\.net")


class BadFile(ValueError):
    """A file that cannot be attached. Nothing was sent or saved."""


class TextFile(BaseModel):
    name: str = Field(max_length=70, description="With its ending: .txt, .csv, .tsv, .md, .json, .xml, .yaml or .ics.")
    content: str = Field(min_length=1, max_length=100_000, description="The complete text of the file.")


class ChatGptFile(BaseModel):
    """The object that ChatGPT fills in for each field named in openai/fileParams. OpenAI prescribes this form."""

    download_url: str
    file_id: str
    mime_type: str = ""
    file_name: str = ""


async def collect(
    texts: Sequence[TextFile], links: Sequence[ChatGptFile], count: int, log: Callable[[dict[str, Any]], None]
) -> list[File]:
    """Return every file, or fail. A message must not go out without a file that the owner expects in it."""
    if len(texts) + len(links) != count:
        raise BadFile(
            f"attachment_count is {count}, but {len(texts) + len(links)} files arrived in text_files and files. "
            "Pass every file again, with the right count"
        )
    files = [_text(t.name, t.content) for t in texts]
    if links:
        files += await download(links, log)
    if sum(len(data) for _, data in files) > MAX_BYTES:
        raise BadFile(f"the files are larger than {MAX_BYTES // 2**20} MB together")
    return files


def _text(name: str, content: str) -> File:
    if not _TEXT_NAME.fullmatch(name) or not name.isprintable() or name.startswith("."):
        raise BadFile(f"file name {name!r} is not allowed; use a short name that ends in .txt, .csv, .md or .json")
    # Excel reads a table as UTF-8 only if it starts with this mark.
    mark = "\ufeff" if name.lower().endswith((".csv", ".tsv")) and not content.isascii() else ""
    return name, (mark + content.removeprefix(mark)).encode()


def clean_name(link: ChatGptFile, number: int) -> str:
    """ChatGPT cannot change these names, so make them safe instead of refusing them."""
    name = re.split(r"[/\\]", link.file_name)[-1]
    name = "".join(c for c in name if c.isprintable()).strip(" .")
    if "." not in name:
        kind = mimetypes.guess_extension(link.mime_type.split(";")[0].strip()) or ""
        name = f"{name or f'file-{number}'}{kind}"
    stem, ending = Path(name).stem, Path(name).suffix
    if not _ENDING.fullmatch(ending):
        raise BadFile(f"files of the type {ending or 'without an ending'} cannot be attached")
    return stem[:60] + ending


async def download(
    links: Sequence[ChatGptFile],
    log: Callable[[dict[str, Any]], None],
    transport: httpx.AsyncBaseTransport | None = None,
    pause: float = 0.3,
) -> list[File]:
    names = [clean_name(link, n) for n, link in enumerate(links, 1)]
    timeout = httpx.Timeout(DEADLINE, connect=8)
    plain = {"Accept-Encoding": "identity"}
    async with httpx.AsyncClient(trust_env=False, timeout=timeout, transport=transport, headers=plain) as client:
        # One after the other, so that only one file at a time counts against the memory limit.
        data, left, until = [], MAX_BYTES, time.monotonic() + DEADLINE
        for link in links:
            data.append(await _fetch(client, link.download_url, left, until, log, pause))
            left -= len(data[-1])
    return list(zip(names, data, strict=True))


async def _fetch(
    client: httpx.AsyncClient, link: str, limit: int, until: float, log: Callable[[dict[str, Any]], None], pause: float
) -> bytes:
    """Links carry a signature, so only their host is logged. Some networks cut every other connection: try again."""
    try:
        url = httpx.URL(link)
    except httpx.InvalidURL:
        raise BadFile("ChatGPT passed no usable download link") from None
    record: dict[str, Any] = {"event": "file", "host": url.host[:100]}
    if url.scheme != "https" or url.port is not None or url.userinfo or not _HOST.fullmatch(url.host):
        log(record | {"result": "host not allowed"})
        raise BadFile(f"the download link points to {url.host[:100]!r}, which is not a known file host of OpenAI")
    started, result, tries = time.monotonic(), "", 0
    try:
        async with asyncio.timeout_at(asyncio.get_running_loop().time() + until - time.monotonic()):
            while tries < TRIES:
                tries += 1
                try:
                    async with client.stream("GET", url) as response:
                        if response.status_code != 200:
                            result = f"HTTP {response.status_code}"
                            break
                        data = b""
                        async for chunk in response.aiter_bytes():
                            data += chunk
                            if len(data) > limit:
                                result = "too large"
                                raise BadFile(f"the files are larger than {MAX_BYTES // 2**20} MB together")
                        result = "ok"
                        return data
                except httpx.TransportError as e:
                    result = type(e).__name__
                    await asyncio.sleep(pause)
    except TimeoutError:
        result = f"timeout, {result}" if result else "timeout"
    finally:
        log(record | {"result": result, "tries": tries, "seconds": round(time.monotonic() - started, 2)})
    if result.startswith("HTTP"):
        raise BadFile(f"OpenAI answered {result} for the file; the link may have expired, so pass the file again")
    raise BadFile(f"this server could not download the file from {url.host}. Tell the owner; do not send without it")


@contextmanager
def attached(files: Sequence[File]) -> Iterator[dict[str, list[str]]]:
    """Write the files where only the mail engine finds them, and delete them afterwards.

    The engine attaches whatever path it is given, so paths are made here and never come from ChatGPT.
    """
    if not files:
        yield {}
        return
    with tempfile.TemporaryDirectory(prefix="mail-mcp-") as folder:
        paths = []
        for number, (name, data) in enumerate(files):
            (Path(folder) / str(number)).mkdir()  # two files may have the same name
            paths.append(Path(folder) / str(number) / name)
            paths[-1].write_bytes(data)
        yield {"attachments": [str(p) for p in paths]}
