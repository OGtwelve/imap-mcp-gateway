<div align="center">

# 📬 imap-mcp-gateway

<p><img src="docs/images/banner.png" width="860" alt="Your mailbox, inside ChatGPT: read, search, draft and send"></p>

**Let ChatGPT read, search, draft and send your mail.<br>Any IMAP mailbox, through your own server.**

[![CI](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/OGtwelve/imap-mcp-gateway?color=1d4fd7)](https://github.com/OGtwelve/imap-mcp-gateway/releases/latest)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-1d4fd7)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-1d4fd7?logo=python&logoColor=white)
![MCP server](https://img.shields.io/badge/MCP-server-1d4fd7)

[简体中文](README.zh-CN.md) · [Quick start](#-quick-start) · [What works](#-what-works) · [Docs](#-docs)

</div>

## 💬 Just ask

- 📥 *"What came in today that I need to answer?"*
- 🔎 *"Find the invoice from Example Ltd. in October."*
- 📝 *"Draft a polite reply: we need until Friday."*
- 📎 *"Send this table to colleague@example.com as a CSV file."*
- ⚡ *"Tell me as soon as a customer writes. Ignore newsletters."*, with [dots](https://learn.chatgpt.com/docs/dots)

## ✨ Why this one

- ⚡ **New mail wakes your dot.** Your server filters first, so noise does not wake it. Needs a server outside mainland China
- 🏠 **Your server, your password.** The mail password stays there. ChatGPT never sees it, and there is no monthly limit
- 🌏 **Knows the quirks of Chinese mailboxes**: steps for Tencent Exmail (WeCom mail), QQ Mail and NetEase 163
- 🔐 **Only you.** Password plus authenticator code (TOTP), and only one ChatGPT connection is accepted
- 🧯 **Cannot delete or move mail.** There is no tool for it
- 🔕 **Mute noisy senders.** They stay searchable
- 🧪 **Try it with invented mail first**, then switch to the real mailbox

## 🚦 What works

As of December 2026. The project is young.

| | State |
| --- | --- |
| 📥 List, read and search mail | ✅ In use with Tencent Exmail and ChatGPT Plus |
| 📝 Save drafts | ✅ Works with Tencent Exmail and ChatGPT Plus |
| 📤 [Send mail](docs/sending.md) | ✅ In use with Tencent Exmail and ChatGPT Plus |
| 📎 [Attach files](docs/sending.md#attachments) | ✅ Works with Tencent Exmail and ChatGPT Plus. For PDF, Office files and images, your server must be able to reach OpenAI's file hosts |
| ⏰ [Hourly check for new mail](docs/new-mail.md#a-check-every-hour) | ✅ In use with a dot |
| ⚡ [Instant notifications](docs/new-mail.md#instant-notifications) | 🆕 Works with a dot and a test mailbox. Not from mainland China |

**Mailboxes**

[![Tencent Exmail: in use](https://img.shields.io/badge/Tencent_Exmail-in_use-2ea44f)](docs/mail-servers.md#tencent-exmail-step-by-step)
[![QQ Mail: should work](https://img.shields.io/badge/QQ_Mail-should_work-dbab09)](docs/mail-servers.md#qq-mail-step-by-step)
[![163 and 126: should work](https://img.shields.io/badge/163_·_126-should_work-dbab09)](docs/mail-servers.md#netease-step-by-step)
[![Alibaba Mail: should work](https://img.shields.io/badge/Alibaba_Mail-should_work-dbab09)](docs/mail-servers.md#common-providers)
[![Feishu Mail: should work](https://img.shields.io/badge/Feishu_Mail-should_work-dbab09)](docs/mail-servers.md#common-providers)
[![Self-hosted: should work](https://img.shields.io/badge/self--hosted-should_work-dbab09)](docs/mail-servers.md#self-hosted-servers)
[![Gmail: official plugin](https://img.shields.io/badge/Gmail-official_plugin-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_1p_95d39881713c8191931482a62d6edff9)
[![Outlook: official plugin](https://img.shields.io/badge/Outlook-official_plugin-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_1p_6bcb5879c73c819196abc70016166099)
[![iCloud Mail: official plugin](https://img.shields.io/badge/iCloud_Mail-official_plugin-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_6a99cb6846448190875813bf1e8e5504)

**Gmail, Outlook or iCloud?** Select the badge to open the official plugin in ChatGPT, or find it at
[chatgpt.com/plugins](https://chatgpt.com/plugins). It needs no server. The other badges lead to the setup steps.

**No server?** The same page has hosted plugins from other companies for any IMAP mailbox. They store your mail password.

"Should work" means that the server answers, but nobody has reported a real mailbox yet. Tried one? Please
[open an issue](https://github.com/OGtwelve/imap-mcp-gateway/issues). Addresses and passwords for each are in
[Mail servers](docs/mail-servers.md#common-providers).

## 🚀 Quick start

**You need** Ubuntu 24.04 with nginx, a domain name that points to it, and a ChatGPT account that shows
**Add custom MCP server** at [chatgpt.com/plugins](https://chatgpt.com/plugins). OpenAI lists it for
Business and Enterprise. Some Plus accounts have it too, so check first.

**1. Install**

```bash
curl -fLO https://github.com/OGtwelve/imap-mcp-gateway/releases/latest/download/mail-mcp.tar.gz
tar xzf mail-mcp.tar.gz && cd mail-mcp

export DOMAIN=mail-mcp.example.com MAILBOX=you@example.com IMAP_HOST=imap.example.com
sudo -E bash install.sh preflight   # changes nothing
sudo -E bash install.sh install
```

It adds one system user, one service and one nginx site, and leaves your other sites alone.

> 🔑 **Have an authenticator app ready**, such as Google Authenticator, Microsoft Authenticator or 1Password. The
> installer asks you to choose a login password, then shows a key **once**. Add the key to the app by hand, as
> *time-based* (TOTP). You need the password and the 6-digit code whenever you connect ChatGPT.
> [Lost it?](docs/security.md#login-password-and-verification-code)

**2. Connect ChatGPT**

At [chatgpt.com/plugins](https://chatgpt.com/plugins), select **+**, then **Add custom MCP server**. Enter
`https://<your domain>/mcp` with **OAuth**, and log in. Ask ChatGPT to list your inbox: you should see two invented
messages.

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/login.dark.png">
  <img src="docs/images/login.png" width="300" alt="Login page: allow ChatGPT to read mail, save drafts and send mail">
</picture></p>

**3. Switch to your real mail**

```bash
sudo -E bash install.sh go-live
```

It tests the mail login first and changes nothing if that fails.

**4. Want it to send, too?** Add your `smtp_host`. [Here is how](docs/sending.md).

<details>
<summary>Good to know when installing</summary>

- Tencent Exmail (WeCom mail) needs a few settings first. [Here are the steps](docs/mail-servers.md#tencent-exmail-step-by-step).
- If your mail server does not use port 993, also set `IMAP_PORT`.
- In mainland China, also set `PIP_INDEX=https://mirrors.cloud.tencent.com/pypi/simple/`. Packages are verified by hash.
- If `python3-venv` or `certbot` is missing, it is installed. The timer of `certbot` renews the certificate.
- **Settings → MCP servers** in the ChatGPT desktop app is a different feature, for local tasks on that computer.
- If something fails, `sudo journalctl -u mail-mcp` shows why.
- To upgrade, download the new package and run `install` again with the same settings.

</details>

## 🔒 Before you connect a real mailbox

> [!IMPORTANT]
> - **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
> - **Mail can contain instructions aimed at the AI.** This could make ChatGPT send or reveal something. You can limit
>   the readable folders (`readable_folders`) and the recipients (`send_to`).

The login page and token storage have had no independent audit. More in [Safety model](docs/security.md).

## 🧩 How it works

```mermaid
flowchart LR
    A["💬 ChatGPT"] -- "HTTPS + OAuth" --> B["🏠 Your server<br>imap-mcp-gateway"] -- "IMAP + SMTP" --> C["📬 Your mailbox"]
```

| Tool | What it does |
| --- | --- |
| `list_accounts` | Lists mailboxes and readable folders |
| `search_messages` | Lists or searches one folder by date, subject, sender or text |
| `read_message` | Reads one message, without marking it as read |
| `save_draft` | Saves a draft, for you to send |
| `send_message` | Sends a message. Exists only after you add `smtp_host` |

The mail itself is handled by [mcp-email-server](https://github.com/Wh1isper/mcp-email-server). This project puts it on
the public internet safely, for one person.

## 🧰 Everyday commands

| Task | Command |
| --- | --- |
| Check that everything works | `sudo mail-mcp-admin check` |
| Send a test message | `sudo mail-mcp-admin test-send <address>` |
| Change settings | `sudo nano /etc/mail-mcp/config.toml`, then `sudo systemctl restart mail-mcp` |
| Log out ChatGPT, or accept a new connection | `sudo mail-mcp-admin revoke` |
| Set a new login password and authenticator key | [Three commands](docs/security.md#login-password-and-verification-code) |
| See what ChatGPT did | `sudo journalctl -u mail-mcp` |
| Remove | `sudo bash install.sh uninstall` |

## 📚 Docs

- 📮 [Mail servers](docs/mail-servers.md): addresses of common providers, change the mailbox, use several, limits
- 📤 [Send mail](docs/sending.md): turn it on, attachments, copies of sent mail
- 🔔 [New mail](docs/new-mail.md): instant notifications, hourly check, mute senders
- 🔒 [Safety model](docs/security.md): login password and TOTP code, what is protected and what is not

## 🤝 Develop

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

Further tests run against a real IMAP server and test the installer in a container. The commands are in
[ci.yml](.github/workflows/ci.yml). Issues and pull requests are welcome.

[Apache 2.0](LICENSE): free to use, change and sell. If you pass on a copy or something built from it, keep
[NOTICE](NOTICE), which names this project as the source. Versions up to 0.10.0 were released under MIT.

Not affiliated with OpenAI or Tencent
