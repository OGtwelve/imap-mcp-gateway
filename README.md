# imap-mcp-gateway

[![CI](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml)

[简体中文](README.zh-CN.md)

Let ChatGPT, including [dots](https://learn.chatgpt.com/docs/dots), work with any IMAP mailbox, through your own
server, without giving it a way to send or delete mail.

Useful for mail hosts that have no ChatGPT plugin, such as Tencent Exmail (WeCom mail), QQ Mail, NetEase 163 or a
self-hosted server.

```
ChatGPT ──HTTPS + OAuth──> nginx ──> mail-mcp ──> mcp-email-server ──IMAP──> your mailbox
                                       │
                 4 tools · login page · optional folder limit · audit log
```

IMAP is handled by [mcp-email-server](https://github.com/Wh1isper/mcp-email-server). This project adds what is
needed to put it on the public internet for one person.

> **Status: early.** Automated tests cover the login flow, the access rules, the installer and a real IMAP server
> (Dovecot). It works with ChatGPT on a Plus account. Login, listing and subject search are confirmed with
> Tencent Exmail; other commercial providers are untested. The login page and token storage are this project's own code, built on the MCP
> SDK, and have had no independent audit.

## What ChatGPT can do

| Tool | Effect |
| --- | --- |
| `list_accounts` | Lists accounts and readable folders |
| `search_messages` | Lists or searches one folder, the inbox by default, by date, subject, sender or text |
| `read_message` | Reads one message without marking it as read |
| `save_draft` | Saves a draft. You review and send it yourself |

There is no tool to send, delete or move mail, or to fetch attachments. The IMAP engine is also configured with
draft permission only and no SMTP settings, so a bug in this layer still cannot send or delete.

## Safety model

- **Optional folder limit.** By default every folder is readable. Set `readable_folders` to allow only some. The list
  lives in a root-owned file and cannot be changed through ChatGPT.
- **One owner.** Login needs a password and an authenticator code.
- **One connection.** Only ChatGPT can ask for access, and the first ChatGPT connection you log in to becomes the only
  one accepted. Anyone else who points their ChatGPT at your server is refused. Until that first login, do not log in
  through a link you did not start yourself.
- **Little to steal.** OAuth tokens are stored as hashes. The mail password is stored on your server, readable only
  by the service user. Use a client-specific password so you can revoke it separately.
- **Quiet logs.** The audit log records tool, folder, message ID and draft recipients. It never records subjects,
  bodies or search text. Subjects and senders fetched for a search are kept in memory to speed up the next one, and
  are not written to disk.

What it does **not** protect against:

- **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
- **Prompt injection.** A message can contain instructions aimed at the model. This server limits what it can do
  *here*, not what ChatGPT can do with its other tools. If your inbox receives sign-in codes or password resets,
  consider a folder limit.

## Install

You need Ubuntu 24.04 with nginx, a domain name pointing to the server, and a ChatGPT account that shows
**Add custom MCP server** at [chatgpt.com/plugins](https://chatgpt.com/plugins) in a browser. OpenAI's help page lists
this for Business and Enterprise. It has also appeared on Plus, but not for everyone, so check before you install.

> The desktop app's **Settings → MCP servers** (STDIO or Streamable HTTP) is a different feature. It configures local
> tasks on that computer, and ChatGPT on the web does not read it.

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
2. Server URL: `https://<your domain>/mcp`. Authentication: **OAuth**. There is nothing else to fill in.
3. Log in on the page that opens. Ask ChatGPT to list the messages in the inbox. You should see two test messages.

Then switch to real mail:

```bash
sudo -E bash install.sh go-live
```

This checks the mail login, the folders and the drafts folder first, and keeps the invented mail if anything fails.
Afterwards, ask ChatGPT to list the inbox again. If that or the login fails, `sudo journalctl -u mail-mcp` shows why.

## Operate

| Task | Command |
| --- | --- |
| Check mail login, drafts folder and search | `sudo mail-mcp-admin check` |
| Log out ChatGPT, or replace the connection after adding it again | `sudo mail-mcp-admin revoke` |
| Limit readable folders | Edit `/etc/mail-mcp/config.toml`, then `sudo systemctl restart mail-mcp` |
| Change the mail password | `sudo mail-mcp-admin setup-mailbox`, then `sudo systemctl restart mail-mcp` |
| Audit log | `sudo journalctl -u mail-mcp` |
| Remove | `sudo bash install.sh uninstall` |

## Trial: notifications for new mail

ChatGPT can subscribe to a server through [MCP Events](https://developers.openai.com/plugins/build/mcp-events). The
subscription part works here; watching the mailbox is not built yet. The trial shows whether your account may
subscribe and whether your server can reach ChatGPT's callback address. It sends only an invented message.

1. Add `events = true` to `/etc/mail-mcp/config.toml`, above `[accounts.main]`, and run
   `sudo systemctl restart mail-mcp`.
2. Open the connection at [chatgpt.com/plugins](https://chatgpt.com/plugins) and select **Refresh**. The event
   `mail.received` should appear next to the tools.
3. Ask your dot to subscribe to `mail.received` and to tell you when it fires.
4. Run `sudo mail-mcp-admin test-event`. Your dot should react to a test message.

If a step fails, `sudo journalctl -u mail-mcp | grep mcp_events` shows how far it got. While a subscription exists, its
callback address and signing key are stored on your server. `sudo mail-mcp-admin revoke` deletes them.

A server in mainland China can receive the subscription but cannot reach the callback address, so `reason` is
`unreachable`. There is no working solution yet. The [relay](relay/README.md) is an experiment that ChatGPT has refused
so far.

## Limits

- New mail does not notify ChatGPT yet. Ask your dot to check on a schedule, or help test the trial below.
- Outlook.com and Microsoft 365 do not work, because they no longer accept passwords over IMAP.
- In folders with more than 10,000 messages, a plain listing covers recent mail only. Ask for a period to go further
  back.
- Some mail servers, Tencent Exmail among them, ignore the words of a search and return everything. The gateway
  notices this and compares subjects and senders itself, from new to old. One call takes up to about 30 seconds and
  covers a few hundred messages; ChatGPT is told how far it got and how to continue. Naming a period makes it much
  faster. Searching message text is refused on such servers, because the answer would be wrong.
- On any server, a search for non-English words that finds nothing is checked this way too, so it takes longer.
- Each call starts the IMAP engine, which takes about two seconds and leaves no process running in between.

## Develop

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

`tests/e2e_imap.py` runs against a local Dovecot, and `deploy/test_install.sh` tests the installer in a container.
The commands are in [ci.yml](.github/workflows/ci.yml).

MIT licensed. Not affiliated with OpenAI or Tencent.
