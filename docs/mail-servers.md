[← README](../README.md) · [简体中文](mail-servers.zh-CN.md)

# Mail servers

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
| QQ Mail | `imap.qq.com` | `smtp.qq.com` | [Authorization code](https://service.mail.qq.com/detail?search=imap), after turning on IMAP |
| NetEase 163, 126 | `imap.163.com`, `imap.126.com` | `smtp.163.com`, `smtp.126.com` | [Authorization code](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81), after turning on IMAP |
| Alibaba Mail | `imap.qiye.aliyun.com` | `smtp.qiye.aliyun.com` | [Client password](https://help.aliyun.com/zh/document_detail/36576.html). An administrator has to allow mail clients |
| Feishu Mail | `imap.feishu.cn` | `smtp.feishu.cn` | [Dedicated password](https://www.feishu.cn/hc/en-US/articles/902478147400-log-in-to-feishu-mail-through-a-third-party-email-client) from the desktop app. An administrator has to allow mail clients |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [App password](https://support.google.com/mail/answer/185833), which needs 2-Step Verification |
| iCloud Mail | `imap.mail.me.com` | `smtp.mail.me.com`, port 587 | [App-specific password](https://support.apple.com/en-us/102525). Apple may expect only the part before the @ as the login name, which is not supported yet |
| Outlook.com, Microsoft 365 | Not supported | Not supported | They no longer accept passwords over IMAP |

For a self-hosted server, use its own name. Its certificate must be valid.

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

- The login name is always the full mail address. Servers that expect a different one do not work yet.
- In folders with more than 10,000 messages, a plain listing covers recent mail only. Ask for a period to go further
  back.
- Some mail servers, Tencent Exmail among them, ignore the words of a search and return everything. The gateway
  notices this and compares subjects and senders itself, from new to old. One call takes up to about 30 seconds and
  covers a few hundred messages; ChatGPT is told how far it got and how to continue. Naming a period makes it much
  faster. Searching message text is refused on such servers, because the answer would be wrong.
- On any server, a search for non-English words that finds nothing is checked this way too, so it takes longer.
- Each call starts the IMAP engine, which takes about two seconds and leaves no process running in between.
