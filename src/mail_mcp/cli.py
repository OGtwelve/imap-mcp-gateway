import argparse
import getpass
import logging
import os
import sys

import uvicorn

from .auth import OwnerProvider, create_credentials
from .config import load
from .engine import FakeEngine, ImapEngine
from .mailbox import check, setup_mailbox
from .server import build_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="mail-mcp")
    parser.add_argument("command", choices=["init", "setup-mailbox", "check", "serve", "revoke"])
    parser.add_argument("--config", default="/etc/mail-mcp/config.toml")
    args = parser.parse_args()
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
        print("\nShown once. Do not paste these into any chat.\n")
        print(f"Authenticator app key (time-based, 6 digits): {data['totp_secret']}")
        print(f"ChatGPT OAuth client ID:     {data['client_id']}")
        print(f"ChatGPT OAuth client secret: {data['client_secret']}")
        return

    if args.command == "setup-mailbox":
        return setup_mailbox(config)
    if args.command == "check":
        return check(config)

    provider = OwnerProvider(config.state_dir, config.resource, f"{config.public_url}/login")
    if args.command == "revoke":
        provider.revoke_all()
        print("All logins revoked. ChatGPT must connect again.")
        return

    logging.basicConfig(level=logging.INFO, format="%(name)s %(message)s", stream=sys.stdout)
    logging.getLogger("mcp").setLevel(logging.WARNING)
    engine = FakeEngine() if config.engine == "fake" else ImapEngine(config.engine_home, config.search_encoding)
    app = build_app(config, engine, provider)
    # URLs carry one-time login IDs, so requests are not logged.
    uvicorn.run(app, host=config.host, port=config.port, access_log=False, server_header=False, log_level="warning")


if __name__ == "__main__":
    main()
