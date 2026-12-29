"""MCP Events: ChatGPT subscribes to new mail, and this server posts each event to the callback URL it was given.

This part answers subscriptions and sends signed messages. watch.py looks for new mail.
https://developers.openai.com/plugins/build/mcp-events
"""

import asyncio
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import sqlite3
import ssl
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import Config, is_rule

audit = logging.getLogger("mail_mcp.audit")

EVENT = "mail.received"
INVALID_PARAMS, FORBIDDEN, EXHAUSTED, CALLBACK_FAILED = -32602, -32024, -32025, -32015
DAY = 86_400
MIN_TTL, DEFAULT_TTL, MAX_TTL = 600, DAY, 7 * DAY
MAX_SUBSCRIPTIONS = 10
MAX_SENDERS = 100
SENDERS = {"type": "array", "items": {"type": "string"}, "maxItems": MAX_SENDERS}
ROTATION = 600  # seconds during which a replaced secret still signs
MAX_BODY = 1024 * 1024
TIMEOUT, CONNECT_TIMEOUT = 10, 4
# What a client may call without events. Anything else is logged, to see how a client looks for events.
USUAL = {"ping", "tools/list", "tools/call"}


class RpcError(Exception):
    def __init__(self, code: int, message: str, **data: Any):
        super().__init__(message)
        self.code, self.data = code, data


class DeliveryError(Exception):
    """The callback could not be reached. The text is a fixed category and never something the other side sent."""


@dataclass(frozen=True)
class Subscription:
    id: str
    client: str
    url: str
    secret: str
    old_secret: str | None
    old_until: float
    arguments: str
    expires: float
    verified: float

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or ""


@dataclass(frozen=True)
class Position:
    """How far a subscription has got in its folder. Everything up to uid is done."""

    validity: int  # UIDVALIDITY: the server changes it when it numbers the folder anew
    uid: int
    sending: int | None = None  # an event for the messages after uid, up to this one, is on its way


class Store:
    def __init__(self, state_dir: Path):
        path = state_dir / "events.sqlite3"
        path.touch(mode=0o600, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS subscriptions (id TEXT PRIMARY KEY, client TEXT NOT NULL, url TEXT NOT NULL, "
            "secret TEXT NOT NULL, old_secret TEXT, old_until REAL NOT NULL, arguments TEXT NOT NULL, "
            "expires REAL NOT NULL, verified REAL NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS positions (id TEXT PRIMARY KEY, validity INTEGER NOT NULL, "
            "uid INTEGER NOT NULL, sending INTEGER)"
        )

    def active(self, now: float) -> list[Subscription]:
        self._db.execute("DELETE FROM subscriptions WHERE expires <= ?", (now,))
        self._db.execute("DELETE FROM positions WHERE id NOT IN (SELECT id FROM subscriptions)")
        return [Subscription(*row) for row in self._db.execute("SELECT * FROM subscriptions ORDER BY id")]

    def save(self, s: Subscription) -> None:
        row = (s.id, s.client, s.url, s.secret, s.old_secret, s.old_until, s.arguments, s.expires, s.verified)
        self._db.execute("INSERT OR REPLACE INTO subscriptions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)

    def delete(self, subscription_id: str) -> None:
        self._db.execute("DELETE FROM subscriptions WHERE id = ?", (subscription_id,))

    def clear(self) -> None:
        self._db.execute("DELETE FROM subscriptions")

    def position(self, subscription_id: str) -> Position | None:
        query = "SELECT validity, uid, sending FROM positions WHERE id = ?"
        row = self._db.execute(query, (subscription_id,)).fetchone()
        return Position(*row) if row else None

    def move(self, subscription_id: str, p: Position) -> None:
        row = (subscription_id, p.validity, p.uid, p.sending)
        self._db.execute("INSERT OR REPLACE INTO positions VALUES (?, ?, ?, ?)", row)


# sending

Post = Callable[[str, bytes, dict[str, str]], Awaitable[tuple[int, bytes]]]


async def _resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=1)
    return list(dict.fromkeys(info[4][0] for info in infos))


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class Poster:
    """Post to a public HTTPS address. The address that was checked is the one connected to; redirects are ignored."""

    def __init__(
        self,
        resolve: Callable[[str], Awaitable[list[str]]] = _resolve,
        allowed: Callable[[str], bool] = _public,
        verify: ssl.SSLContext | bool = True,
        port: int = 443,
    ):
        self._resolve, self._allowed, self._verify, self._port = resolve, allowed, verify, port

    async def __call__(self, url: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        parts = urlsplit(url)
        try:
            async with asyncio.timeout(TIMEOUT):
                addresses = await self._resolve(parts.hostname or "")
                if not addresses or not all(self._allowed(a) for a in addresses):
                    raise DeliveryError("not_public")
                timeout = httpx.Timeout(TIMEOUT, connect=CONNECT_TIMEOUT)
                async with httpx.AsyncClient(verify=self._verify, trust_env=False, timeout=timeout) as client:
                    for left, address in enumerate(addresses, 1 - len(addresses)):
                        request = client.build_request(
                            "POST",
                            httpx.URL(url).copy_with(host=address, port=self._port),
                            content=body,
                            headers=headers | {"Host": parts.netloc},
                            extensions={"sni_hostname": parts.hostname},
                        )
                        try:
                            response = await client.send(request, stream=True)
                        except (httpx.ConnectError, httpx.ConnectTimeout):
                            if not left:
                                raise
                            continue  # nothing was sent yet, so the next address may try
                        answer = b""
                        async for chunk in response.aiter_bytes():
                            answer += chunk
                            if len(answer) > 65_536:
                                break
                        await response.aclose()
                        return response.status_code, answer
                    raise DeliveryError("unreachable")
        except (TimeoutError, httpx.TimeoutException):
            raise DeliveryError("timeout") from None
        except httpx.HTTPError as e:
            raise DeliveryError("tls_error" if "SSL" in str(e) or "certificate" in str(e) else "unreachable") from None
        except OSError:
            raise DeliveryError("dns_error") from None


def _key(secret: str) -> bytes:
    try:
        key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if not secret.startswith("whsec_") or not 24 <= len(key) <= 64:
        raise RpcError(INVALID_PARAMS, "delivery.secret must be whsec_ followed by 24 to 64 bytes in base64")
    return key


async def deliver(
    post: Post, s: Subscription, message_id: str, message: dict[str, Any], now: float
) -> tuple[int, bytes]:
    """Sign and post one message (Standard Webhooks)."""
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
    signed = f"{message_id}.{int(now)}.".encode() + body
    keys = [s.secret] + ([s.old_secret] if s.old_secret and now < s.old_until else [])
    signatures = [base64.b64encode(hmac.digest(_key(k), signed, hashlib.sha256)).decode() for k in keys]
    headers = {
        "Content-Type": "application/json",
        "webhook-id": message_id,
        "webhook-timestamp": str(int(now)),
        "webhook-signature": " ".join(f"v1,{signature}" for signature in signatures),
        "X-MCP-Subscription-Id": s.id,
    }
    return await post(s.url, body, headers)


async def send_test_events(store: Store, post: Post, clock: Callable[[], float] = time.time) -> list[tuple[str, str]]:
    """Send an invented message to every subscriber. Returns the callback host and the outcome for each."""
    results = []
    for s in store.active(clock()):
        now, event_id = clock(), f"evt_test_{secrets.token_hex(8)}"
        arguments = json.loads(s.arguments)
        when = datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds")
        test = {"email_id": "0", "sender": "test@example.com", "subject": "Test event, not a real message"}
        data = {"account": arguments.get("account", ""), "folder": arguments.get("folder", "INBOX")}
        data |= {"messages": [test | {"received": when}], "omitted": 0}
        event = {"eventId": event_id, "name": EVENT, "timestamp": when, "data": data, "cursor": None}
        try:
            status, _ = await deliver(post, s, event_id, event, now)
            results.append((s.host, f"{'accepted' if 200 <= status < 300 else 'REFUSED'} ({status})"))
        except DeliveryError as e:
            results.append((s.host, f"FAILED ({e})"))
    return results


# receiving


class EventsApi:
    """Answer the three event methods on the MCP endpoint, behind its login check. Pass everything else on."""

    def __init__(
        self,
        app: ASGIApp,
        config: Config,
        store: Store,
        security: TransportSecuritySettings,
        post: Post,
        changed: Callable[[], None] = lambda: None,
        clock: Callable[[], float] = time.time,
    ):
        self._changed = changed
        self._app, self._config, self._store, self._post, self._clock = app, config, store, post, clock
        self._security = TransportSecurityMiddleware(security)
        self._methods = {
            "events/list": self._list,
            "events/subscribe": self._subscribe,
            "events/unsubscribe": self._unsubscribe,
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self._app(scope, receive, send)
        messages: list[Message] = []
        body = b""
        while len(body) <= MAX_BODY:
            messages.append(message := await receive())
            body += message.get("body", b"")
            if message["type"] != "http.request" or not message.get("more_body"):
                break
        try:
            call = json.loads(body)
        except ValueError:
            call = None
        method = call.get("method") if isinstance(call, dict) else None
        params = call.get("params") if isinstance(call, dict) else None
        params = params if isinstance(params, dict) else {}
        if method == "initialize":
            self._log(method, protocol=str(params.get("protocolVersion"))[:20])
        elif isinstance(method, str) and method not in {*USUAL, *self._methods} and "id" in call:
            self._log(method[:80], result="passed on")
        if method not in self._methods or "id" not in call:

            async def replay() -> Message:
                return messages.pop(0) if messages else await receive()

            return await self._app(scope, replay, send)

        refused = await self._security.validate_request(Request(scope), is_post=True)
        if refused:
            return await refused(scope, receive, send)
        token = get_access_token()
        try:
            if token is None:
                raise RpcError(FORBIDDEN, "login required")
            answer = {"result": await self._methods[method](token.client_id, params)}
        except RpcError as e:
            self._log(method, **({"result": "error", "code": e.code, "error": str(e), "host": _host(params)} | e.data))
            answer = {"error": {"code": e.code, "message": str(e)} | ({"data": e.data} if e.data else {})}
        await JSONResponse({"jsonrpc": "2.0", "id": call["id"]} | answer)(scope, receive, send)

    def _log(self, method: str, **details: Any) -> None:
        audit.info(json.dumps({"event": "mcp_events", "method": method} | details))

    async def _list(self, client: str, params: dict[str, Any]) -> dict[str, Any]:
        self._log("events/list", result="ok")
        text = {"type": "string"}
        message = {name: text for name in ("email_id", "sender", "subject", "received")}
        data = {"account": text, "folder": text, "omitted": {"type": "integer"}}
        data["messages"] = {"type": "array", "items": _object(message, list(message))}
        accounts = {"type": "string", "enum": list(self._config.accounts), "description": "Default: the first one."}
        folder = {"type": "string", "description": "Exact folder name from list_accounts. Default: INBOX."}
        people = "True: leave out newsletters, notifications and other mail that programs send."
        filters = {
            "ignore_from": SENDERS | {"description": "Never notify about these senders."},
            "only_from": SENDERS | {"description": "Notify about these senders only."},
            "people_only": {"type": "boolean", "description": people},
        }
        event = {
            "name": EVENT,
            "description": "New mail arrived in a folder. Lists sender, subject and email_id; use read_message for the "
            "text. Several messages may come in one event. To be woken less often, use the filters: senders are "
            'addresses or whole domains, such as "news@example.com" or "example.com". Senders and subjects are written '
            "by third parties.",
            "delivery": ["webhook"],
            "inputSchema": _object({"account": accounts, "folder": folder} | filters, []),
            "payloadSchema": _object(data, list(data)),
        }
        return {"events": [event]}

    def _identify(self, client: str, params: dict[str, Any]) -> tuple[str, str, str]:
        """Check what is asked for. Returns the subscription ID, the callback URL and the arguments."""
        if params.get("name") != EVENT:
            raise RpcError(INVALID_PARAMS, "unknown event")
        arguments, delivery = params.get("arguments", {}), params.get("delivery")
        arguments = {} if arguments is None else arguments
        known = {"account": str, "folder": str, "ignore_from": list, "only_from": list, "people_only": bool}
        if not isinstance(arguments, dict) or not arguments.keys() <= known.keys():
            raise RpcError(INVALID_PARAMS, f"arguments may contain only {', '.join(known)}")
        arguments = {name: value for name, value in arguments.items() if value is not None}
        if not all(isinstance(value, known[name]) for name, value in arguments.items()):
            raise RpcError(INVALID_PARAMS, "an argument has the wrong type")
        for name in ("ignore_from", "only_from"):
            rules = arguments.get(name, [])
            if len(rules) > MAX_SENDERS or not all(is_rule(rule) and len(rule) <= 320 for rule in rules):
                text = f'{name} must list up to {MAX_SENDERS} addresses or domains, as "a@example.com" or "example.com"'
                raise RpcError(INVALID_PARAMS, text)
        account = self._config.accounts.get(arguments.get("account", next(iter(self._config.accounts))))
        if account is None or not account.can_read(arguments.get("folder", "INBOX")):
            raise RpcError(INVALID_PARAMS, "unknown account, or a folder that may not be read")
        url = delivery.get("url") if isinstance(delivery, dict) else None
        try:
            parts = urlsplit(url if isinstance(url, str) and len(url) <= 4096 else "")
            plain = parts.scheme == "https" and parts.hostname and parts.port in {None, 443}
        except ValueError:
            plain = False
        if not plain or parts.username is not None or parts.fragment:
            raise RpcError(INVALID_PARAMS, "delivery.url must be a plain https URL")
        canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        key = json.dumps([client, url, EVENT, canonical])
        return f"sub_{hashlib.sha256(key.encode()).hexdigest()[:32]}", url, canonical

    async def _subscribe(self, client: str, params: dict[str, Any]) -> dict[str, Any]:
        subscription_id, url, arguments = self._identify(client, params)
        delivery, now = params["delivery"], self._clock()
        if delivery.get("mode") != "webhook":
            raise RpcError(INVALID_PARAMS, "delivery.mode must be webhook")
        secret = str(delivery.get("secret", ""))
        _key(secret)
        ttl = params.get("ttlMs", DEFAULT_TTL * 1000)
        if ttl is not None and (isinstance(ttl, bool) or not isinstance(ttl, int | float)):
            raise RpcError(INVALID_PARAMS, "ttlMs must be a number or null")
        lifetime = MAX_TTL if ttl is None else min(max(ttl / 1000, MIN_TTL), MAX_TTL)
        known = {s.id: s for s in self._store.active(now)}
        old = known.get(subscription_id)
        if old is None and len(known) >= MAX_SUBSCRIPTIONS:
            raise RpcError(EXHAUSTED, "too many subscriptions", limit="subscriptions", max=MAX_SUBSCRIPTIONS)
        previous, until = (old.old_secret, old.old_until) if old else (None, 0.0)
        if old and old.secret != secret:
            previous, until = old.secret, now + ROTATION
        checks = [s.verified for s in known.values() if (s.client, s.url) == (client, url)]
        verified = max(checks, default=0.0)
        new = Subscription(subscription_id, client, url, secret, previous, until, arguments, now + lifetime, verified)
        if now - verified > DAY:
            await self._verify(new, now)
            new = Subscription(subscription_id, client, url, secret, previous, until, arguments, now + lifetime, now)
        self._store.save(new)
        self._changed()
        self._log("events/subscribe", result="ok", host=new.host, id=new.id, seconds=int(lifetime))
        expires = datetime.fromtimestamp(new.expires, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        return {"id": new.id, "refreshBefore": expires, "cursor": None, "truncated": False}

    async def _verify(self, s: Subscription, now: float) -> None:
        """Send nothing about mail to a URL before it has shown that it expects messages from here."""
        challenge = secrets.token_urlsafe(32)
        message = {"type": "verification", "challenge": challenge}
        try:
            status, body = await deliver(self._post, s, f"msg_verification_{secrets.token_hex(8)}", message, now)
        except DeliveryError as e:
            raise RpcError(CALLBACK_FAILED, "callback check failed", reason=str(e), host=s.host) from None
        if not 200 <= status < 300:
            reason = f"http_{status // 100}xx"
            raise RpcError(CALLBACK_FAILED, "callback check failed", reason=reason, host=s.host)
        try:
            echoed = json.loads(body).get("challenge", "")
        except (ValueError, AttributeError):
            echoed = ""
        if not hmac.compare_digest(str(echoed).encode(), challenge.encode()):
            raise RpcError(CALLBACK_FAILED, "callback check failed", reason="challenge_failed", host=s.host)

    async def _unsubscribe(self, client: str, params: dict[str, Any]) -> dict[str, Any]:
        subscription_id, _, _ = self._identify(client, params)
        self._store.delete(subscription_id)
        self._changed()
        self._log("events/unsubscribe", result="ok", id=subscription_id)
        return {}


def _host(params: dict[str, Any]) -> str:
    """The callback host of a request that may be malformed."""
    delivery = params.get("delivery")
    try:
        return (urlsplit(str(delivery["url"])).hostname or "")[:200] if isinstance(delivery, dict) else ""
    except (KeyError, ValueError):
        return ""


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
