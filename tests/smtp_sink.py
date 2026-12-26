"""An SMTP server that keeps what it receives. It offers little: no SMTPUTF8, as Tencent Exmail, and no 8BITMIME.

It refuses recipients named refused@, and hangs up without an answer after a message to lost@.
"""

import asyncio
import base64


class Sink:
    def __init__(self, user: str, password: str):
        self.login = f"\0{user}\0{password}".encode()
        self.received: list[tuple[str, list[str], bytes]] = []
        self.logins: list[bool] = []

    async def serve(self, port: int) -> asyncio.Server:
        return await asyncio.start_server(self._handle, "127.0.0.1", port, limit=2**24)

    async def _handle(self, reader, writer):
        def say(*lines):
            writer.write("".join(f"{line}\r\n" for line in lines).encode())

        say("220 sink ready")
        sender, people, known = "", [], False
        while line := (await reader.readline()).decode("ascii", "strict").strip():
            verb = line.upper()
            if verb.startswith("EHLO"):
                say("250-sink", "250-PIPELINING", "250-SIZE 73400320", "250 AUTH PLAIN")
            elif verb.startswith("AUTH PLAIN"):
                if not (given := line[10:].strip()):
                    say("334 ")
                    given = (await reader.readline()).decode().strip()
                known = base64.b64decode(given) == self.login
                self.logins.append(known)
                say("235 ok" if known else "535 wrong password")
            elif verb == "QUIT":
                say("221 bye")
                break
            elif not known:
                say("530 log in first")
            elif verb.startswith("MAIL FROM:"):
                sender, people = line[10:].split(">")[0].strip(" <"), []
                say("250 ok")
            elif verb.startswith("RCPT TO:"):
                person = line[8:].strip(" <>")
                if person.startswith("refused@"):
                    say("550 no such mailbox")
                else:
                    people.append(person)
                    say("250 ok")
            elif verb == "DATA":
                say("354 go ahead")
                body = await reader.readuntil(b"\r\n.\r\n")
                self.received.append((sender, people, body))
                if any(p.startswith("lost@") for p in people):
                    break
                say("250 queued")
            else:
                say("250 ok")
        writer.close()
