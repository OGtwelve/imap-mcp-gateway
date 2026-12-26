"""An IMAP proxy that makes a good server behave like Tencent Exmail: search words are ignored, headers are slow."""

import asyncio
import re

WORDS = re.compile(rb'(?:SUBJECT|FROM|TEXT|BODY) (?:"(?:[^"\\]|\\.)*"|\{\d+\}|[^ \r\n]+) ?|\b(?:UN)?SEEN\b ?')


async def serve(port: int, upstream: int, seconds_per_header: float) -> asyncio.Server:
    async def handle(reader, writer):
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", upstream, limit=2**26)

        async def commands():
            while line := await reader.readline():
                if re.match(rb"\S+ UID SEARCH ", line, re.I):
                    while literal := re.search(rb"\{(\d+)\}\r\n$", line):
                        writer.write(b"+ go ahead\r\n")
                        await reader.readexactly(int(literal[1]))
                        line = line[: -2] + b" " + (await reader.readline()).lstrip()
                    line = WORDS.sub(b"", re.sub(rb"CHARSET \S+ ", b"", line, flags=re.I)).rstrip()
                    line += b" ALL\r\n" if line.upper().endswith(b"SEARCH") else b"\r\n"
                elif b"BODY.PEEK[HEADER]" in line:
                    await asyncio.sleep(seconds_per_header * (line.count(b",") + 1))
                up_writer.write(line)
                await up_writer.drain()
            up_writer.close()

        async def answers():
            while data := await up_reader.read(65536):
                writer.write(data)
                await writer.drain()
            writer.close()

        await asyncio.gather(commands(), answers(), return_exceptions=True)

    return await asyncio.start_server(handle, "127.0.0.1", port, limit=2**26)
