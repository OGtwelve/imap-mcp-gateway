# imap-mcp-gateway

[![CI](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml)

[简体中文](README.zh-CN.md)

Let ChatGPT, including [dots](https://learn.chatgpt.com/docs/dots), work with any IMAP mailbox, through your own
server. It cannot delete mail, and it can send only if you turn that on and list who it may write to.

Useful for mail hosts that have no ChatGPT plugin, such as Tencent Exmail (WeCom mail), QQ Mail, NetEase 163 or a
self-hosted server.

```
ChatGPT ──HTTPS + OAuth──> nginx ──> mail-mcp ──> mcp-email-server ──IMAP──> your mailbox
                                       │
                 mail tools · login page · folder and recipient limits · audit log
```

IMAP is handled by [mcp-email-server](https://github.com/Wh1isper/mcp-email-server). This project adds what is
needed to put it on the public internet for one person.

## Status

Early, but in use with Tencent Exmail and a ChatGPT Plus account. As of December 2026:

| Part | State |
| --- | --- |
| Login and connection from ChatGPT | Works |
| List and read mail | Works. Listing is confirmed with Tencent Exmail |
| Search by subject or sender | Works. Subject search is confirmed with Tencent Exmail |
| Save a draft | Works. Tencent Exmail accepts drafts from the mail engine, but one from ChatGPT is not confirmed there yet |
| Other mail providers | Should work over standard IMAP, but untested. See [Mail servers](#mail-servers) |
| Hear about new mail | Ask your dot to check every hour. Instant notifications [do not work yet](#new-mail) |
| [Send mail](#send-mail) | Off by default. A test message through Tencent Exmail arrived. Not yet confirmed from ChatGPT |
| Attach files to a message or draft | Text files that ChatGPT writes, such as .txt and .csv. PDF, Office files and images [do not work yet](#attachments) |
| Delete or move mail, open attachments | Not offered |

Automated tests cover the login flow, the access rules, the installer and a real IMAP server (Dovecot). The login page
and token storage are this project's own code, built on the MCP SDK, and have had no independent audit.

## What ChatGPT can do

| Tool | Effect |
| --- | --- |
| `list_accounts` | Lists accounts and readable folders |
| `search_messages` | Lists or searches one folder, the inbox by default, by date, subject, sender or text |
| `read_message` | Reads one message without marking it as read |
| `save_draft` | Saves a draft. You review and send it yourself |
| `send_message` | Sends a message at once. Exists only if you [turn it on](#send-mail) |

There is no tool to delete or move mail, or to open attachments. Unless you turn on sending, the mail engine has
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
- **Quiet logs.** The audit log records tool, folder, message ID and the recipients of drafts and sent mail. It never
  records subjects, bodies or search text. Subjects and senders fetched for a search are kept in memory to speed up
  the next one, and are not written to disk.

What it does **not** protect against:

- **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
- **Prompt injection.** A message can contain instructions aimed at the model. This server limits what it can do
  *here*, not what ChatGPT can do with its other tools. If your inbox receives sign-in codes or password resets,
  consider a folder limit. If you turn on sending, such a message could also make ChatGPT write to someone on your
  list, so keep the list short.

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

[Mail servers](#mail-servers) lists the `IMAP_HOST` of common providers. If yours does not use port 993, also set
`IMAP_PORT`.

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

## Mail servers

The gateway is not tied to one provider. The address, server and port are in `/etc/mail-mcp/config.toml`, which only
root can edit:

```toml
[accounts.main]
address = "you@example.com"      # also used as the login name
imap_host = "imap.example.com"
imap_port = 993
# drafts_folder = "Drafts"       # only if setup-mailbox cannot find it
# readable_folders = ["INBOX"]   # leave out to allow every folder
```

The port must be encrypted from the start (TLS), which is normally 993. Port 143 with STARTTLS is not supported. The
settings for sending are under [Send mail](#send-mail).

### Change the server, port or mailbox

1. Edit the file: `sudo nano /etc/mail-mcp/config.toml`
2. Run `sudo mail-mcp-admin setup-mailbox` and enter the password for mail clients. It logs in to the new server first.
   If that fails, the previous mailbox stays in use.
3. Run `sudo mail-mcp-admin check`. It tests the drafts folder, listing and search, and prints no mail content.
4. Run `sudo systemctl restart mail-mcp`.

ChatGPT stays connected, so you do not have to add the server again. Running `install.sh install` again does not change
these settings. If you still serve the invented mail, run `sudo -E bash install.sh go-live` instead of steps 2 to 4.

### Use several mailboxes

Add a block for each one, such as `[accounts.work]`, then follow steps 2 to 4. `setup-mailbox` asks for every password
again. ChatGPT sees all of them and can be told which to use.

### Common providers

All of these answered with a valid certificate in December 2026. The port is 993 for reading and 465 for sending,
unless the table says otherwise. Only Tencent Exmail has been used with a real mailbox. If you try another one, please
open an issue with the output of `check`.

| Provider | `imap_host` | `smtp_host` | Password to enter |
| --- | --- | --- | --- |
| Tencent Exmail (WeCom mail) | `imap.exmail.qq.com` | `smtp.exmail.qq.com` | Client-specific password if secure login is on. An administrator may have to allow IMAP |
| QQ Mail | `imap.qq.com` | `smtp.qq.com` | [Authorization code](https://service.mail.qq.com/detail?search=imap), after turning on IMAP |
| NetEase 163, 126 | `imap.163.com`, `imap.126.com` | `smtp.163.com`, `smtp.126.com` | [Authorization code](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81), after turning on IMAP |
| Alibaba Mail | `imap.qiye.aliyun.com` | `smtp.qiye.aliyun.com` | [Client password](https://help.aliyun.com/zh/document_detail/36576.html). An administrator has to allow mail clients |
| Feishu Mail | `imap.feishu.cn` | `smtp.feishu.cn` | [Dedicated password](https://www.feishu.cn/hc/en-US/articles/902478147400-log-in-to-feishu-mail-through-a-third-party-email-client) from the desktop app. An administrator has to allow mail clients |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [App password](https://support.google.com/mail/answer/185833), which needs 2-Step Verification |
| iCloud Mail | `imap.mail.me.com` | `smtp.mail.me.com`, port 587 | [App-specific password](https://support.apple.com/en-us/102525). Apple may expect only the part before the @ as the login name, which is not supported yet |
| Outlook.com, Microsoft 365 | Not supported | Not supported | They no longer accept passwords over IMAP |

For a self-hosted server, use its own name. Its certificate must be valid.

## Send mail

Off by default. When it is on, ChatGPT can send plain-text messages and replies in your name, without you pressing
send. To turn it on:

1. Add these lines to the mailbox in `/etc/mail-mcp/config.toml`, for example under `[accounts.main]`:

   ```toml
   smtp_host = "smtp.example.com"
   smtp_port = 465                  # or 587 for STARTTLS, which is untested so far
   send_to = ["colleague@example.com", "example.net"]
   # sender_name = "Your Name"      # shown to recipients; the address if left out
   # send_limit = 20                # messages in 24 hours
   # sent_folder = "Sent Messages"  # only if setup-mailbox cannot find it
   # save_sent_copy = false         # only if test-send says so. Off by itself for smtp.exmail.qq.com and smtp.qq.com
   ```

   `send_to` takes addresses and whole domains. `"*"` allows anyone, which is not recommended.
2. Run `sudo mail-mcp-admin setup-mailbox`. It also logs in to the SMTP server, with the same password, and sends
   nothing. Then run `sudo systemctl restart mail-mcp`.
3. Run `sudo mail-mcp-admin test-send colleague@example.com`. This sends a real test message with a small
   attachment, and looks for a copy in the folder for sent mail. That can take a minute.
4. Run `sudo mail-mcp-admin revoke`, then connect again in ChatGPT and log in. A login from before you turned on
   sending cannot send. The login page must name everyone ChatGPT may write to. If it does not, or if the tool
   `send_message` does not appear, select **Refresh** on the connection. If that does not help, delete the connection
   and add it again.

The gateway enforces these rules, whatever ChatGPT asks for:

- Only recipients in `send_to`. For anyone else, ChatGPT is told to save a draft.
- At most `send_limit` messages in 24 hours, and never the same message twice within an hour.
- Plain text, with [text files](#attachments) attached if you like. No hidden copies, no other sender name and no other
  reply address.
- If the connection breaks at the wrong moment, ChatGPT is told that the result is unknown and not to send again.

The gateway cannot tell whether you asked for a message. That is up to ChatGPT, which may or may not ask you first. If
you want to approve every message, leave sending off and send the drafts yourself.

To add or remove a recipient, edit `send_to` and restart. To turn sending off, remove `smtp_host` and `send_to`, then
repeat step 2.

### Attachments

ChatGPT can attach up to five files to a message or draft if it writes their content itself: `.txt`, `.csv`, `.tsv`,
`.md`, `.json`, `.xml`, `.yaml` and `.ics`, up to 100,000 characters each. For example: "Send this table to
colleague@example.com as a CSV file." The files are deleted from your server once the message is sent or saved.

PDF, Word, Excel and image files cannot be attached yet, whether you uploaded them or ChatGPT made them. ChatGPT hands
over such files as download links, and it is still open whether servers in mainland China can reach these reliably.

### Copies of sent mail

The gateway saves a copy of each sent message in your folder for sent mail. Tencent Exmail does not allow this: it
answers `Mail has saved by smtp!` and keeps a copy by itself, which can take a while to appear. QQ Mail is reported to
do the same. For their servers, the gateway therefore saves none.

## Operate

| Task | Command |
| --- | --- |
| Check mail login, drafts folder and search, and the login for sending | `sudo mail-mcp-admin check` |
| Send a test message | `sudo mail-mcp-admin test-send <address>` |
| Change the mail server, port, mailbox or password | See [Mail servers](#change-the-server-port-or-mailbox) |
| Log out ChatGPT, or replace the connection after adding it again | `sudo mail-mcp-admin revoke` |
| Limit readable folders | Edit `/etc/mail-mcp/config.toml`, then `sudo systemctl restart mail-mcp` |
| Audit log | `sudo journalctl -u mail-mcp` |
| Remove | `sudo bash install.sh uninstall` |

## New mail

### What works: a check every hour

Give your dot a standing task. Replace the example senders with your own:

> Every hour, list the messages that arrived in my inbox since your last check. Ignore newsletters, promotions and
> automatic notifications, and everything from news@example.com and example.net. Always tell me about mail from
> boss@example.com. For the rest, give me the sender, the subject and whether I need to answer. Open a message only if
> you cannot tell from its subject. If nothing is left, do not message me.

ChatGPT applies this filter itself, so it still sees the sender and subject of every new message.

### What does not work yet: instant notifications

ChatGPT can subscribe to a server through [MCP Events](https://developers.openai.com/plugins/build/mcp-events). The
gateway offers the event `mail.received`, but so far only `sudo mail-mcp-admin test-event` sends one, with an invented
message. Watching the mailbox and filtering senders are not built, because delivery has to work first:

| Step | Result in December 2026 |
| --- | --- |
| ChatGPT Plus finds the event and asks to subscribe | Works |
| A server in mainland China contacts ChatGPT's callback address | Fails. `connectors.api.openai.com` resolves to a wrong address there, so the subscription is never completed |
| The same server goes through a [relay](relay/README.md) on Cloudflare in the United States | Fails. OpenAI answers `unsupported_country_region_territory` or a block page |
| A server outside mainland China | Not tried with a real subscription. The callback address answers normally from the United States |

If your server is outside mainland China, you can try it:

1. Add `events = true` to `/etc/mail-mcp/config.toml`, above `[accounts.main]`, or change the existing line. Then run
   `sudo systemctl restart mail-mcp`.
2. Open the connection at [chatgpt.com/plugins](https://chatgpt.com/plugins) and select **Refresh**. The event
   `mail.received` should appear next to the tools.
3. Ask your dot to subscribe to `mail.received` and to tell you when it fires.
4. Run `sudo mail-mcp-admin test-event`. Your dot should react to a test message.

If a step fails, `sudo journalctl -u mail-mcp | grep mcp_events` shows how far it got. While a subscription exists, its
callback address and signing key are stored on your server. `sudo mail-mcp-admin revoke` deletes them.

## Limits

- The login name is always the full mail address. Servers that expect a different one do not work yet.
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

`tests/e2e_imap.py` and `tests/e2e_smtp.py` run against a local Dovecot, and `deploy/test_install.sh` tests the
installer in a container.
The commands are in [ci.yml](.github/workflows/ci.yml).

MIT licensed. Not affiliated with OpenAI or Tencent.
