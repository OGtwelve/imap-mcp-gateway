[← README](../README.zh-CN.md) · [English](mail-servers.md)

# 邮箱服务器

网关不绑定某一家邮箱。邮箱地址、服务器和端口都在 `/etc/mail-mcp/config.toml` 里，只有 root 能改：

```toml
[accounts.main]
address = "you@example.com"
imap_host = "imap.example.com"
imap_port = 993
# drafts_folder = "Drafts"       # setup-mailbox 找不到草稿箱时才需要
# readable_folders = ["INBOX"]   # 不写就是所有文件夹都可读
# imap_user = "you"              # 登录名不是完整邮箱地址时才需要
# smtp_user = "you"              # 发信的登录名，同上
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

## 先试一个邮箱，不影响正在用的

ChatGPT 看不到这个试用的邮箱；正在用的设置不会变，也不用重启。最后一行会真的发出一封测试邮件。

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

不用了就删掉 `/etc/mail-mcp/trial.toml` 和 `/var/lib/mail-mcp-trial`，后者保存着密码。

## 常见邮箱

下面这些地址在 2026 年 12 月都能连上，证书有效，除非表里另有说明，收信用 993 端口，发信用 465 端口。真正用真实邮箱跑过的只有腾讯企业邮。试过其他邮箱的话，欢迎提 issue 附上 `check` 的输出。

Gmail、Outlook 和 iCloud 邮箱有 ChatGPT 官方插件，不需要服务器，建议直接用；列在这里只是供参考。

截至 2026 年 12 月，其他几家没有找到 ChatGPT 官方插件。其中两家有官方接口，给别的 AI 工具用：[阿里邮箱](https://help.aliyun.com/zh/document_detail/2925708.html)（仅限 AI 尊享版）和[飞书](https://open.feishu.cn/document/mcp_open_tools/feishu-cli-let-ai-actually-do-your-work-in-feishu)（命令行工具）。

| 邮箱 | `imap_host` | `smtp_host` | 填什么密码 |
| --- | --- | --- | --- |
| 腾讯企业邮（企业微信邮箱） | `imap.exmail.qq.com` | `smtp.exmail.qq.com` | 开了安全登录的用客户端专用密码，见[步骤](#企业微信邮箱怎么开启)；可能要管理员先放行 IMAP |
| QQ 邮箱、Foxmail | `imap.qq.com` | `smtp.qq.com` | 授权码，见[步骤](#qq-邮箱怎么开启)和 [QQ 官方帮助](https://service.mail.qq.com/detail?search=imap) |
| 网易 163、126、yeah.net、188 | `imap.163.com`、`imap.126.com`、`imap.yeah.net`、`imap.188.com` | 把 `imap` 换成 `smtp` | 授权码，见[步骤](#网易邮箱怎么开启)和[网易官方帮助](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81) |
| 网易 VIP 邮箱 | `imap.vip.163.com`、`imap.vip.126.com` | 把 `imap` 换成 `smtp` | 同上 |
| 网易企业邮箱 | `imap.qiye.163.com` | `smtp.qiye.163.com` | [客户端授权密码](https://office.163.com/helpCenter/mail/d/1967865131602903042.html)；可能要管理员先放行 IMAP |
| 阿里邮箱 | `imap.qiye.aliyun.com`；个人邮箱 `imap.aliyun.com` | 把 `imap` 换成 `smtp` | [客户端安全密码](https://help.aliyun.com/zh/document_detail/36576.html)；企业邮箱要管理员先放行客户端登录 |
| 飞书邮箱、Lark 邮箱 | `imap.feishu.cn`、`imap.larksuite.com` | 把 `imap` 换成 `smtp` | 在桌面端生成的[专用密码](https://www.feishu.cn/hc/zh-CN/articles/902478147400)；要管理员先放行客户端登录 |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [应用专用密码](https://support.google.com/mail/answer/185833)，需要先开两步验证；中国大陆的服务器一般连不上 |
| iCloud 邮箱 | `imap.mail.me.com` | `smtp.mail.me.com`，端口 587 | [App 专用密码](https://support.apple.com/zh-cn/102525)；登录失败时，把 `imap_user` 设成 @ 前面的部分 |
| Outlook.com、Microsoft 365 | 不支持 | 不支持 | 它们的 IMAP 已不接受密码登录 |

### 自建邮箱

填自己的服务器地址，证书必须有效。登录名不是完整邮箱地址的，再填 `imap_user` 和 `smtp_user`。自动测试用的是 Dovecot。

### QQ 邮箱怎么开启

1. 登录网页版 [mail.qq.com](https://mail.qq.com/)，打开「设置 → 账号与安全 → 安全设置」；旧版界面在「设置 → 账号」（也叫「账户」）。
2. 开启 IMAP/SMTP 服务，点「生成授权码」。授权码只显示一次。
3. 如果页面上有「收取选项」，选「全部」，否则可能看不到较早的邮件。
4. 收信填 `imap.qq.com`，端口 993；发信填 `smtp.qq.com`，端口 465。邮箱密码填授权码，不是 QQ 密码。

### 网易邮箱怎么开启

适用于 163、126、yeah.net、188 和 VIP 邮箱。

1. 登录网页版，打开「设置 → POP3/SMTP/IMAP」。
2. 开启 IMAP/SMTP 服务，新增一个授权码。以后在这里删掉它，网关会立刻登录不上。
3. 在同一页把「收取选项」改成「全部」。选「最近 30 天」的话，任何客户端都看不到更早的邮件。`setup-mailbox` 会显示能看到的最早一封是哪天。
4. 服务器地址见上表，发信用 465 端口，587 在网易不通。邮箱密码填授权码。

网易的服务器和别家不太一样，下面这些网关已经处理好了，其中大部分是 [netease-mail-mcp](https://github.com/SeraFxy/netease-mail-mcp) 发现的：

- 客户端不先报上名字，就不让打开文件夹，提示「Unsafe Login」。
- 按关键词搜索总是查不到。网关不会让它搜，而是自己比对主题和发件人；所以搜不了正文。
- 发出的邮件它会自己存一份，网关不再重复保存。

### 企业微信邮箱怎么开启

1. 管理员在企业微信管理后台的「协作 → 邮件 → 安全管理 → 客户端访问权限」放行 IMAP。
2. 自己登录网页版 [exmail.qq.com](https://exmail.qq.com/)，在「设置 → 收发信设置」开启 IMAP。
3. 在「设置 → 邮箱绑定」绑定微信，开启「安全登录」，再点「生成新密码」，得到客户端专用密码。
4. 运行 `go-live` 或 `setup-mailbox` 时，邮箱密码填这个客户端专用密码。

第 3 步的图文说明见[企业微信帮助中心](https://open.work.weixin.qq.com/help2/pc/19902)。关闭「安全登录」会让所有客户端专用密码失效，之后要重新设置。

## 限制

- 超过 1 万封的文件夹，直接列邮件只看最近的；要看更早的，请指定时间范围。
- 有些邮件服务器的搜索结果是错的：腾讯企业邮会忽略搜索词，把所有邮件都返回；网易则什么都查不到。网关会先测试服务器，两种情况都能识别，然后改为自己从新到旧比对主题和发件人。每次调用最多约 30 秒，能查几百封，并告诉 ChatGPT 查到了哪天、怎么继续；指定时间范围会快很多。在这类服务器上搜正文会直接拒绝，因为结果不可信。
- 在任何服务器上，中文搜索没有结果时也会这样再核对一遍，所以会慢一些。
- 每次调用都会启动一次 IMAP 引擎，约两秒；空闲时不占进程。
