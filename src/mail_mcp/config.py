"""Owner-controlled configuration. Nothing here can be changed through MCP."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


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

    def can_read(self, folder: str) -> bool:
        return self.readable_folders is None or folder in self.readable_folders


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
    def resource(self) -> str:
        return f"{self.public_url}/mcp"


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
        accounts[name] = Account(name, item["address"], folders, imap_host, port, tls, drafts)
    if not accounts:
        raise ConfigError("at least one account is required")
    encoding = raw.get("search_encoding", "auto")
    if encoding not in {"auto", "quoted", "literal"}:
        raise ConfigError('search_encoding must be "auto", "quoted" or "literal"')
    events = raw.get("events", False)
    if not isinstance(events, bool):
        raise ConfigError("events must be true or false")
    return Config(url, Path(raw["state_dir"]), engine, encoding, host, int(raw.get("port", 18890)), accounts, events)
