"""Owner-controlled configuration. Nothing here can be changed through MCP."""

import re
import tomllib
from dataclasses import dataclass
from email.utils import parseaddr
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# "*" for anyone, a domain, or an address. No other wildcards, so that a typo cannot allow more than it says.
_RULE = re.compile(r"\*|(?:[^@\s,*]+@)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

# What other people found out about some providers. The rest is found out by asking the server.
_NETEASE = re.compile(r"(?:imap|smtp)\.(?:(?:vip\.)?(?:163|126)\.com|188\.com|yeah\.net)")


def _keeps_sent_mail(host: str) -> bool:
    """Whether the server for sending puts a copy into the folder for sent mail by itself."""
    return host.endswith(".qq.com") or host == "smtp.gmail.com" or bool(_NETEASE.fullmatch(host))


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Account:
    name: str
    address: str
    readable_folders: tuple[str, ...] | None = None  # None: every folder
    imap_host: str = ""
    imap_port: int = 993
    imap_tls: bool = True
    drafts_folder: str = ""
    smtp_host: str = ""  # empty: this account cannot send
    smtp_port: int = 465
    smtp_tls: bool = True
    send_to: tuple[str, ...] = ()  # addresses or domains; empty: anyone
    send_limit: int = 0  # messages in 24 hours; 0: no limit
    save_sent_copy: bool = True
    sent_folder: str = ""
    sender_name: str = ""  # what recipients see next to the address
    quiet_senders: tuple[str, ...] = ()  # addresses or domains that a plain listing leaves out
    imap_user: str = ""  # login name for reading; empty: the address
    smtp_user: str = ""  # the same for sending

    @property
    def can_send(self) -> bool:
        return bool(self.smtp_host)

    @property
    def no_words(self) -> bool:
        """NetEase finds nothing when asked for words, and yeah.net is then slow for minutes. So never ask."""
        return bool(_NETEASE.fullmatch(self.imap_host.lower()))

    @property
    def smtp_starttls(self) -> bool:
        return self.smtp_tls and self.smtp_port == 587

    def may_send_to(self, address: str) -> bool:
        return not self.send_to or listed(address, self.send_to)

    def is_quiet(self, sender: str) -> bool:
        """The sender as it appears in the message, such as "Shop <news@example.com>"."""
        return listed(parseaddr(sender)[1], self.quiet_senders)

    def can_read(self, folder: str) -> bool:
        return self.readable_folders is None or folder in self.readable_folders


def is_rule(value: object) -> bool:
    """Whether this names an address or a domain, and not everyone."""
    return isinstance(value, str) and value != "*" and bool(_RULE.fullmatch(value))


def listed(address: str, rules: tuple[str, ...]) -> bool:
    address = address.lower()
    return any(rule in {address, address.rpartition("@")[2]} for rule in rules)


@dataclass(frozen=True)
class Config:
    public_url: str
    state_dir: Path
    engine: str
    search_encoding: str
    host: str
    port: int
    accounts: dict[str, Account]
    events: bool = False

    @property
    def engine_home(self) -> Path:
        return self.state_dir / "engine"

    @property
    def no_words(self) -> frozenset[str]:
        return frozenset(a.name for a in self.accounts.values() if a.no_words)

    @property
    def resource(self) -> str:
        return f"{self.public_url}/mcp"


def _sending(name: str, item: dict[str, Any]) -> dict[str, Any]:
    host, rules = item.get("smtp_host", ""), item.get("send_to", ["*"])
    if not isinstance(rules, list) or not rules or not all(isinstance(r, str) and _RULE.fullmatch(r) for r in rules):
        raise ConfigError(
            f'accounts.{name}.send_to must list addresses or domains, as "example.com"; without it, anyone is allowed'
        )
    if "send_to" in item and not host:
        raise ConfigError(f"accounts.{name}: send_to has no effect without smtp_host")
    # A copy saved here would be a second one, or is refused, as by Tencent with "Mail has saved by smtp!".
    tls, copy = item.get("smtp_tls", True), item.get("save_sent_copy", not _keeps_sent_mail(host.lower()))
    if not isinstance(tls, bool) or not isinstance(copy, bool):
        raise ConfigError(f"accounts.{name}: smtp_tls and save_sent_copy must be true or false")
    if not tls and host not in {"localhost", "127.0.0.1"}:
        raise ConfigError(f"accounts.{name}.smtp_tls can only be off for a local test server")
    limit = item.get("send_limit", 0)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ConfigError(f"accounts.{name}.send_limit must be a number of messages; leave it out for no limit")
    return {
        "smtp_host": host,
        "smtp_port": int(item.get("smtp_port", 465)),
        "smtp_tls": tls,
        "send_to": () if "*" in rules else tuple(r.lower() for r in rules),
        "send_limit": limit,
        "save_sent_copy": copy,
        "sent_folder": item.get("sent_folder", ""),
    }


def load(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text("utf-8"))
    url = str(raw.get("public_url", "")).rstrip("/")
    parsed = urlparse(url)
    local = parsed.hostname in {"localhost", "127.0.0.1"}
    if not parsed.hostname or parsed.path or (parsed.scheme != "https" and not local):
        raise ConfigError("public_url must be an https origin without a path")
    engine = raw.get("engine")
    if engine not in {"fake", "imap"}:
        raise ConfigError('engine must be "fake" or "imap"')
    host = raw.get("host", "127.0.0.1")
    if host not in {"127.0.0.1", "::1"}:
        raise ConfigError("host must be a loopback address; put a TLS proxy in front")
    accounts = {}
    for name, item in raw.get("accounts", {}).items():
        folders = item.get("readable_folders")
        if folders is not None:
            if not isinstance(folders, list) or not folders or not all(isinstance(f, str) and f for f in folders):
                raise ConfigError(f"accounts.{name}.readable_folders must list at least one folder, or be left out")
            folders = tuple(folders)
        imap_host, tls = item.get("imap_host", ""), item.get("imap_tls", True)
        if engine == "imap" and not imap_host:
            raise ConfigError(f"accounts.{name}.imap_host is required")
        if not tls and imap_host not in {"localhost", "127.0.0.1"}:
            raise ConfigError(f"accounts.{name}.imap_tls can only be off for a local test server")
        port, drafts = int(item.get("imap_port", 993)), item.get("drafts_folder", "")
        sender_name = item.get("sender_name", "")
        if not isinstance(sender_name, str) or not sender_name.isprintable():
            raise ConfigError(f"accounts.{name}.sender_name must be one line of text")
        quiet = item.get("quiet_senders", [])
        if not isinstance(quiet, list) or not all(is_rule(q) for q in quiet):
            raise ConfigError(f'accounts.{name}.quiet_senders must list addresses or domains, as "example.com"')
        users = {key: item[key] for key in ("imap_user", "smtp_user") if key in item}
        if not all(isinstance(u, str) and u and u.isprintable() for u in users.values()):
            raise ConfigError(f"accounts.{name}: imap_user and smtp_user must be login names, or be left out")
        extra = {"sender_name": sender_name, "quiet_senders": tuple(q.lower() for q in quiet)} | users
        sending = _sending(name, item) | extra
        accounts[name] = Account(name, item["address"], folders, imap_host, port, tls, drafts, **sending)
    if not accounts:
        raise ConfigError("at least one account is required")
    encoding = raw.get("search_encoding", "auto")
    if encoding not in {"auto", "quoted", "literal"}:
        raise ConfigError('search_encoding must be "auto", "quoted" or "literal"')
    events = raw.get("events", False)
    if not isinstance(events, bool):
        raise ConfigError("events must be true or false")
    return Config(url, Path(raw["state_dir"]), engine, encoding, host, int(raw.get("port", 18890)), accounts, events)
