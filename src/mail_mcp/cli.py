import argparse
import asyncio
import getpass
import logging
import os
import sys

import uvicorn

from .auth import OwnerProvider, create_credentials
from .config import load
from .engine import FakeEngine, ImapEngine
from .events import Poster, Store, send_test_events
from .mailbox import check, send_test, setup_mailbox
from .server import build_app

COMMANDS = ["init", "setup-mailbox", "check", "serve", "revoke", "test-event", "test-send"]


def main() -> None:
    parser = argparse.ArgumentParser(prog="mail-mcp")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("address", nargs="?", help="for test-send: who receives the test message")
    parser.add_argument("--config", default="/etc/mail-mcp/config.toml")
    args = parser.parse_args()
    if (args.command == "test-send") != bool(args.address):
        parser.error("test-send needs an address, and the other commands take none")
    os.umask(0o077)
    config = load(args.config)

    if args.command == "init":
        config.state_dir.mkdir(parents=True, exist_ok=True)
        path = config.state_dir / "credentials.json"
        if path.exists():
            sys.exit(f"{path} already exists; remove it first to start over")
        password = getpass.getpass("Choose a login password (12+ characters): ")
        if password != getpass.getpass("Repeat it: "):
            sys.exit("the passwords differ")
        try:
            data = create_credentials(path, password)
        except ValueError as e:
            sys.exit(str(e))
        print("\nShown once. Do not paste it into any chat.\n")
        print(f"Authenticator app key (time-based, 6 digits): {data['totp_secret']}")
        return

    if args.command == "setup-mailbox":
        return setup_mailbox(config)
    if args.command == "check":
        return check(config)

    if args.command == "test-send":
        return send_test(config, args.address)
    if args.command == "test-event":
        results = asyncio.run(send_test_events(Store(config.state_dir), Poster()))
        for host, outcome in results:
            print(f"{host}: {outcome}")
        if not results:
            print("Nothing to notify: ChatGPT has not subscribed yet.")
        sys.exit(0 if results and all(o.startswith("accepted") for _, o in results) else 1)

    provider = OwnerProvider(config.state_dir, config.resource, f"{config.public_url}/login")
    if args.command == "revoke":
        provider.revoke_all()
        Store(config.state_dir).clear()
        print("All logins revoked. The next ChatGPT connection you log in to becomes the only one accepted.")
        return

    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s", stream=sys.stdout)
    for noisy in ("mcp", "httpx"):  # httpx would log the callback address of every event
        logging.getLogger(noisy).setLevel(logging.WARNING)
    engine = FakeEngine() if config.engine == "fake" else ImapEngine(config.engine_home, config.search_encoding)
    app = build_app(config, engine, provider)
    # URLs carry one-time login IDs, so requests are not logged.
    uvicorn.run(app, host=config.host, port=config.port, access_log=False, server_header=False, log_level="warning")


if __name__ == "__main__":
    main()
