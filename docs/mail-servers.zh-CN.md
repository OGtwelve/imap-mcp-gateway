[← README](../README.zh-CN.md) · [English](mail-servers.md)

# 邮箱服务器

网关不绑定某一家邮箱。邮箱地址、服务器和端口都在 `/etc/mail-mcp/config.toml` 里，只有 root 能改：

```toml
[accounts.main]
address = "you@example.com"      # 同时用作登录名
imap_host = "imap.example.com"
imap_port = 993
# drafts_folder = "Drafts"       # setup-mailbox 找不到草稿箱时才需要
# readable_folders = ["INBOX"]   # 不写就是所有文件夹都可读
```

端口必须一开始就加密（TLS），一般是 993，不支持 143 端口的 STARTTLS。发信的设置见[发送邮件](sending.zh-CN.md)。

## 改服务器、端口或邮箱

1. 编辑文件：`sudo nano /etc/mail-mcp/config.toml`
2. 运行 `sudo mail-mcp-admin setup-mailbox`，输入邮件客户端用的密码。它会先登录新服务器，失败的话继续用原来的邮箱。
3. 运行 `sudo mail-mcp-admin check`，检查草稿箱、列表和搜索，不会显示邮件内容。
4. 运行 `sudo systemctl restart mail-mcp`。

ChatGPT 的连接不受影响，不用重新添加。重新运行 `install.sh install` 不会改这些设置。如果现在还是假邮件，第 2 到 4 步换成 `sudo -E bash install.sh go-live`。

## 同时用多个邮箱

每个邮箱加一段配置，例如 `[accounts.work]`，再做第 2 到 4 步。`setup-mailbox` 会把每个邮箱的密码都重新问一遍。ChatGPT 能看到所有邮箱，你可以告诉它用哪一个。

## 常见邮箱

下面这些地址在 2026 年 12 月都能连上，证书有效，除非表里另有说明，收信用 993 端口，发信用 465 端口。真正用真实邮箱跑过的只有腾讯企业邮。试过其他邮箱的话，欢迎提 issue 附上 `check` 的输出。

Gmail、Outlook 和 iCloud 邮箱有 ChatGPT 官方插件，不需要服务器，建议直接用；列在这里只是供参考。

截至 2026 年 12 月，其他几家没有找到 ChatGPT 官方插件。其中两家有官方接口，给别的 AI 工具用：[阿里邮箱](https://help.aliyun.com/zh/document_detail/2925708.html)（仅限 AI 尊享版）和[飞书](https://open.feishu.cn/document/mcp_open_tools/feishu-cli-let-ai-actually-do-your-work-in-feishu)（命令行工具）。

| 邮箱 | `imap_host` | `smtp_host` | 填什么密码 |
| --- | --- | --- | --- |
| 腾讯企业邮（企业微信邮箱） | `imap.exmail.qq.com` | `smtp.exmail.qq.com` | 开了安全登录的用客户端专用密码，见[步骤](#企业微信邮箱怎么开启)；可能要管理员先放行 IMAP |
| QQ 邮箱 | `imap.qq.com` | `smtp.qq.com` | 开启 IMAP 后生成的[授权码](https://service.mail.qq.com/detail?search=imap) |
| 网易 163、126 | `imap.163.com`、`imap.126.com` | `smtp.163.com`、`smtp.126.com` | 开启 IMAP 后生成的[授权码](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81) |
| 阿里邮箱 | `imap.qiye.aliyun.com` | `smtp.qiye.aliyun.com` | [客户端安全密码](https://help.aliyun.com/zh/document_detail/36576.html)；要管理员先放行客户端登录 |
| 飞书邮箱 | `imap.feishu.cn` | `smtp.feishu.cn` | 在桌面端生成的[专用密码](https://www.feishu.cn/hc/zh-CN/articles/902478147400)；要管理员先放行客户端登录 |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [应用专用密码](https://support.google.com/mail/answer/185833)，需要先开两步验证；中国大陆的服务器一般连不上 |
| iCloud 邮箱 | `imap.mail.me.com` | `smtp.mail.me.com`，端口 587 | [App 专用密码](https://support.apple.com/zh-cn/102525)；苹果可能只认 @ 前面的部分作登录名，目前不支持 |
| Outlook.com、Microsoft 365 | 不支持 | 不支持 | 它们的 IMAP 已不接受密码登录 |

自建邮箱填自己的服务器地址，证书必须有效。

### 企业微信邮箱怎么开启

1. 管理员在企业微信管理后台的「协作 → 邮件 → 安全管理 → 客户端访问权限」放行 IMAP。
2. 自己登录网页版 [exmail.qq.com](https://exmail.qq.com/)，在「设置 → 收发信设置」开启 IMAP。
3. 在「设置 → 邮箱绑定」绑定微信，开启「安全登录」，再点「生成新密码」，得到客户端专用密码。
4. 运行 `go-live` 或 `setup-mailbox` 时，邮箱密码填这个客户端专用密码。

第 3 步的图文说明见[企业微信帮助中心](https://open.work.weixin.qq.com/help2/pc/19902)。关闭「安全登录」会让所有客户端专用密码失效，之后要重新设置。

## 限制

- 登录名固定用完整的邮箱地址，要求其他登录名的服务器暂不支持。
- 超过 1 万封的文件夹，直接列邮件只看最近的；要看更早的，请指定时间范围。
- 有些邮件服务器（包括腾讯企业邮）会忽略搜索词，把所有邮件都返回。网关会识别这种情况，改为自己从新到旧比对主题和发件人。每次调用最多约 30 秒，能查几百封，并告诉 ChatGPT 查到了哪天、怎么继续；指定时间范围会快很多。在这类服务器上搜正文会直接拒绝，因为结果不可信。
- 在任何服务器上，中文搜索没有结果时也会这样再核对一遍，所以会慢一些。
- 每次调用都会启动一次 IMAP 引擎，约两秒；空闲时不占进程。
