[← README](../README.md) · [简体中文](mail-servers.zh-CN.md)

# Mail servers

The gateway is not tied to one provider. The address, server and port are in `/etc/mail-mcp/config.toml`, which only
root can edit:

```toml
[accounts.main]
address = "you@example.com"
imap_host = "imap.example.com"
imap_port = 993
# drafts_folder = "Drafts"       # only if setup-mailbox cannot find it
# readable_folders = ["INBOX"]   # leave out to allow every folder
# imap_user = "you"              # only if the login name is not the full address
# smtp_user = "you"              # the same for sending
```

The port must be encrypted from the start (TLS), which is normally 993. Port 143 with STARTTLS is not supported. The
settings for sending are under [Send mail](sending.md).

## Change the server, port or mailbox

1. Edit the file: `sudo nano /etc/mail-mcp/config.toml`
2. Run `sudo mail-mcp-admin setup-mailbox` and enter the password for mail clients. It logs in to the new server first.
   If that fails, the previous mailbox stays in use.
3. Run `sudo mail-mcp-admin check`. It tests the drafts folder, listing and search, and prints no mail content.
4. Run `sudo systemctl restart mail-mcp`.

ChatGPT stays connected, so you do not have to add the server again. Running `install.sh install` again does not change
these settings. If you still serve the invented mail, run `sudo -E bash install.sh go-live` instead of steps 2 to 4.

## Use several mailboxes

Add a block for each one, such as `[accounts.work]`, then follow steps 2 to 4. `setup-mailbox` asks for every password
again. ChatGPT sees all of them and can be told which to use.

## Try a mailbox without touching the one in use

ChatGPT does not see this one. Nothing in the live setup changes, and no restart is needed. The last line sends a real
test message.

```bash
sudo install -d -o mailmcp -g mailmcp -m 700 /var/lib/mail-mcp-trial
sudo tee /etc/mail-mcp/trial.toml >/dev/null <<'EOF'
public_url = "https://trial.invalid"
state_dir = "/var/lib/mail-mcp-trial"
engine = "imap"
[accounts.trial]
address = "you@example.com"
imap_host = "imap.example.com"
smtp_host = "smtp.example.com"
EOF
sudo mail-mcp-admin setup-mailbox --config /etc/mail-mcp/trial.toml
sudo mail-mcp-admin check --config /etc/mail-mcp/trial.toml
sudo mail-mcp-admin test-send you@example.com --config /etc/mail-mcp/trial.toml
```

To remove it again, delete `/etc/mail-mcp/trial.toml` and `/var/lib/mail-mcp-trial`, which holds the password.

## Common providers

All of these answered with a valid certificate in December 2026. The port is 993 for reading and 465 for sending,
unless the table says otherwise. Only Tencent Exmail has been used with a real mailbox. If you try another one, please
open an issue with the output of `check`.

For Gmail, Outlook and iCloud Mail, ChatGPT has its own plugins, which need no server. They are listed here only for
completeness.

As of December 2026, we found no official ChatGPT plugin for the others. Two of them have an official interface for other
AI tools: [Alibaba Mail](https://help.aliyun.com/zh/document_detail/2925708.html), for its AI premium edition only, and
[Feishu](https://open.feishu.cn/document/mcp_open_tools/feishu-cli-let-ai-actually-do-your-work-in-feishu), as a
command-line tool.

| Provider | `imap_host` | `smtp_host` | Password to enter |
| --- | --- | --- | --- |
| Tencent Exmail (WeCom mail) | `imap.exmail.qq.com` | `smtp.exmail.qq.com` | Client-specific password if secure login is on. An administrator may have to allow IMAP. See the [steps](#tencent-exmail-step-by-step) |
| QQ Mail, Foxmail | `imap.qq.com` | `smtp.qq.com` | Authorization code. See the [steps](#qq-mail-step-by-step) and [QQ's help](https://service.mail.qq.com/detail?search=imap) |
| NetEase 163, 126, yeah.net, 188 | `imap.163.com`, `imap.126.com`, `imap.yeah.net`, `imap.188.com` | The same with `smtp` | Authorization code. See the [steps](#netease-step-by-step) and [NetEase's help](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81) |
| NetEase VIP | `imap.vip.163.com`, `imap.vip.126.com` | The same with `smtp` | As above |
| NetEase business mail | `imap.qiye.163.com` | `smtp.qiye.163.com` | [Authorization password](https://office.163.com/helpCenter/mail/d/1967865131602903042.html). An administrator may have to allow IMAP |
| Alibaba Mail | `imap.qiye.aliyun.com`, or `imap.aliyun.com` for personal addresses | The same with `smtp` | [Client password](https://help.aliyun.com/zh/document_detail/36576.html). For companies, an administrator has to allow mail clients |
| Feishu Mail, Lark Mail | `imap.feishu.cn`, `imap.larksuite.com` | The same with `smtp` | [Dedicated password](https://www.feishu.cn/hc/en-US/articles/902478147400-log-in-to-feishu-mail-through-a-third-party-email-client) from the desktop app. An administrator has to allow mail clients |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [App password](https://support.google.com/mail/answer/185833), which needs 2-Step Verification |
| iCloud Mail | `imap.mail.me.com` | `smtp.mail.me.com`, port 587 | [App-specific password](https://support.apple.com/en-us/102525). If the login fails, set `imap_user` to the part before the @ |
| Outlook.com, Microsoft 365 | Not supported | Not supported | They no longer accept passwords over IMAP |

### Self-hosted servers

Use the name of your own server. Its certificate must be valid. If it wants a login name other than the full address, set
`imap_user` and `smtp_user`. The automatic tests run against Dovecot.

### QQ Mail step by step

The menus are in Chinese.

1. Log in at [mail.qq.com](https://mail.qq.com/) and open 设置 → 账号与安全 → 安全设置. In the old design it is under
   设置 → 账号 or 账户.
2. Turn on IMAP/SMTP and select 生成授权码. QQ shows the authorization code only once.
3. If there is a choice of how much mail clients can see (收取选项), select 全部. Otherwise old mail may be missing.
4. Use `imap.qq.com` with port 993 and `smtp.qq.com` with port 465. Enter the authorization code as the mail password.

### NetEase step by step

This covers 163.com, 126.com, yeah.net, 188.com and the VIP mailboxes. The menus are in Chinese.

1. Log in on the website and open 设置 → POP3/SMTP/IMAP.
2. Turn on IMAP/SMTP and create an authorization code (授权码). If you delete it there later, the gateway is locked out
   at once.
3. On the same page, set 收取选项 to 全部. With the last 30 days selected, older mail is invisible to every client.
   `setup-mailbox` prints the date of the oldest message it can see.
4. Use the servers from the table, with port 465 for sending. Port 587 does not work there. Enter the authorization code
   as the mail password.

NetEase servers behave differently from others. The gateway takes care of the following, which was mostly found out by
[netease-mail-mcp](https://github.com/SeraFxy/netease-mail-mcp):

- They refuse to open folders ("Unsafe Login") until a client has said who it is.
- They find nothing when asked for words. The gateway never asks them, and compares subjects and senders itself.
  Searching message text is therefore not possible.
- They keep a copy of sent mail by themselves, so the gateway does not save a second one.

### Tencent Exmail step by step

The menus are in Chinese.

1. An administrator allows IMAP in the WeCom admin console, under 协作 → 邮件 → 安全管理 → 客户端访问权限.
2. Log in to the mailbox at [exmail.qq.com](https://exmail.qq.com/) and turn on IMAP under 设置 → 收发信设置.
3. Under 设置 → 邮箱绑定, link WeChat, turn on secure login (安全登录), and select 生成新密码 to get a client-specific
   password.
4. Enter this password when `go-live` or `setup-mailbox` asks for the mail password.

The [WeCom help center](https://open.work.weixin.qq.com/help2/pc/19902) shows step 3 with pictures. Turning secure login
off makes all client-specific passwords invalid.

## Limits

- In folders with more than 10,000 messages, a plain listing covers recent mail only. Ask for a period to go further
  back.
- Some mail servers give wrong answers to a search. Tencent Exmail ignores the words and returns everything, and NetEase
  finds nothing. The gateway tests every server for both before it believes an answer. If a server fails, the gateway
  compares subjects and senders itself, from new to old. One call takes up to about 30 seconds and
  covers a few hundred messages; ChatGPT is told how far it got and how to continue. Naming a period makes it much
  faster. Searching message text is refused on such servers, because the answer would be wrong.
- On any server, a search for non-English words that finds nothing is checked this way too, so it takes longer.
- Each call starts the IMAP engine, which takes about two seconds and leaves no process running in between.
