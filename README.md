# imap-mcp-gateway

[![CI](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml)

[简体中文](README.zh-CN.md)

Let ChatGPT, including [dots](https://learn.chatgpt.com/docs/dots), work with any IMAP mailbox, while your own
server decides which folders it can see.

Useful for mail hosts that have no ChatGPT plugin, such as Tencent Exmail (WeCom mail), QQ Mail, NetEase 163 or a
self-hosted server.

```
ChatGPT ──HTTPS + OAuth──> nginx ──> mail-mcp ──> mcp-email-server ──IMAP──> your mailbox
                                       │
                 folder allowlist · 4 tools · login page · audit log
```

IMAP is handled by [mcp-email-server](https://github.com/Wh1isper/mcp-email-server). This project adds what is
needed to put it on the public internet for one person.

> **Status: early.** Automated tests cover the login flow, the access rules, the installer and a real IMAP server
> (Dovecot). It has not yet been confirmed with a live ChatGPT connection or a commercial mail provider. The login
> page and token storage are this project's own code, built on the MCP SDK, and have had no independent audit.

## What ChatGPT can do

| Tool | Effect |
| --- | --- |
| `list_accounts` | Lists accounts and readable folders |
| `search_messages` | Searches one allowed folder |
| `read_message` | Reads one message without marking it as read |
| `save_draft` | Saves a draft. You review and send it yourself |

There is no tool to send, delete or move mail, or to fetch attachments. The IMAP engine is also configured with
draft permission only and no SMTP settings, so a bug in this layer still cannot send or delete.

## Safety model

- **Folder allowlist.** By default only a folder named `AI` is readable. You choose what goes in it, by hand or with
  a mail rule. The list lives in a root-owned file and cannot be changed through ChatGPT.
- **One owner.** Login needs a password and an authenticator code. There is one OAuth client, open registration is
  off, and only ChatGPT callback addresses are accepted.
- **Little to steal.** OAuth tokens are stored as hashes. The mail password is stored on your server, readable only
  by the service user. Use a client-specific password so you can revoke it separately.
- **Quiet logs.** The audit log records tool, folder, message ID and draft recipients. It never records subjects,
  bodies or search text.

What it does **not** protect against:

- **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
- **Prompt injection.** A message can contain instructions aimed at the model. This server limits what it can do
  *here*, not what ChatGPT can do with its other tools. Put only suitable mail in the allowed folder.

## Install

You need Ubuntu 24.04 with nginx, a domain name pointing to the server, and a ChatGPT account that shows
**Add custom MCP server** under Plugins.

```bash
curl -fLO https://github.com/OGtwelve/imap-mcp-gateway/releases/latest/download/mail-mcp.tar.gz
tar xzf mail-mcp.tar.gz && cd mail-mcp

export DOMAIN=mail-mcp.example.com MAILBOX=you@example.com IMAP_HOST=imap.example.com
sudo -E bash install.sh preflight   # changes nothing
sudo -E bash install.sh install
```

The installer adds one system user, one systemd service and one nginx site. It does not edit existing sites. If they
are missing, it also installs `python3-venv` and `certbot`, whose timer renews the certificate. In
mainland China, also set `PIP_INDEX=https://mirrors.cloud.tencent.com/pypi/simple/`; packages are verified by hash.

It starts with **invented mail**, so you can test the connection first:

1. Open [chatgpt.com/plugins](https://chatgpt.com/plugins), select **+**, then **Add custom MCP server**.
2. Server URL: `https://<your domain>/mcp`. Authentication: **OAuth**, with the client ID and secret the installer
   printed.
3. Log in on the page that opens. Ask ChatGPT to list the messages in the `AI` folder. You should see two test
   messages.

Then create the `AI` folder in your mailbox and switch to real mail:

```bash
sudo -E bash install.sh go-live
```

This checks the mail login, the folders and the drafts folder first, and keeps the invented mail if anything fails.
Afterwards, ask ChatGPT to list the folder again. If that fails, see `sudo journalctl -u mail-mcp`.

## Operate

| Task | Command |
| --- | --- |
| Check mail login, drafts folder and Chinese search | `sudo mail-mcp-admin check` |
| Log out every ChatGPT connection | `sudo mail-mcp-admin revoke` |
| Change readable folders | Edit `/etc/mail-mcp/config.toml`, then `sudo systemctl restart mail-mcp` |
| Change the mail password | `sudo mail-mcp-admin setup-mailbox`, then `sudo systemctl restart mail-mcp` |
| Audit log | `sudo journalctl -u mail-mcp` |
| Remove | `sudo bash install.sh uninstall` |

## Limits

- New mail does not notify ChatGPT. Ask your dot to check on a schedule.
- Outlook.com and Microsoft 365 do not work, because they no longer accept passwords over IMAP.
- Each call starts the IMAP engine, which takes about two seconds and leaves no process running in between.

## Develop

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

`tests/e2e_imap.py` runs against a local Dovecot, and `deploy/test_install.sh` tests the installer in a container.
The commands are in [ci.yml](.github/workflows/ci.yml).

MIT licensed. Not affiliated with OpenAI or Tencent.
