"""An IMAP proxy that makes a good server behave like others.

As Tencent Exmail, it ignores search words and is slow with headers. As NetEase (`mute`), it opens no folder before the
client has sent ID, and finds nothing when asked for words. It counts those questions in `asked`.
"""

import asyncio
import re

WORDS = re.compile(rb'(?:SUBJECT|FROM|TEXT|BODY) (?:"(?:[^"\\]|\\.)*"|\{\d+\}|[^ \r\n]+) ?|\b(?:UN)?SEEN\b ?')


async def serve(port: int, upstream: int, seconds_per_header: float, mute: bool = False, asked=None) -> asyncio.Server:
    async def handle(reader, writer):
        identified = not mute
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", upstream, limit=2**26)

        async def commands():
            nonlocal identified
            while line := await reader.readline():
                tag, _, command = line.partition(b" ")
                identified = identified or command.upper().startswith(b"ID (")
                if not identified and re.match(rb"(SELECT|EXAMINE|STATUS|APPEND)\b", command, re.I):
                    writer.write(tag + b" NO SELECT Unsafe Login. Please contact kefu@188.com for help\r\n")
                    continue
                if re.match(rb"\S+ UID SEARCH ", line, re.I):
                    while literal := re.search(rb"\{(\d+)\}\r\n$", line):
                        writer.write(b"+ go ahead\r\n")
                        await reader.readexactly(int(literal[1]))
                        line = line[: -2] + b" " + (await reader.readline()).lstrip()
                    if mute and re.search(rb"\b(SUBJECT|FROM|TEXT|BODY)\b", line):
                        asked.append(line)
                        writer.write(b"* SEARCH\r\n" + tag + b" OK SEARCH completed\r\n")
                        continue
                    if not mute:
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
