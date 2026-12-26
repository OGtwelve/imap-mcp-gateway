# imap-mcp-gateway

[English](README.md)

让 ChatGPT(包括 [dots](https://learn.chatgpt.com/docs/dots))通过你自己的服务器使用任意 IMAP 邮箱。它删不了邮件;只有你主动开启并列出收件人之后,它才能发信。

适合没有 ChatGPT 官方插件的邮箱,例如企业微信邮箱(腾讯企业邮)、QQ 邮箱、网易 163 或自建邮箱。

```
ChatGPT ──HTTPS + OAuth──> nginx ──> mail-mcp ──> mcp-email-server ──IMAP──> 你的邮箱
                                       │
                    邮件工具 · 登录页 · 文件夹和收件人限制 · 审计日志
```

IMAP 部分由 [mcp-email-server](https://github.com/Wh1isper/mcp-email-server) 处理。本项目补上的是:把它安全地放到公网上,只给你一个人用。

## 现状

还在早期,但已经用腾讯企业邮和 ChatGPT Plus 账号实际跑起来了。截至 2026 年 12 月:

| 部分 | 状态 |
| --- | --- |
| 在 ChatGPT 里登录和连接 | 可用 |
| 列出和读取邮件 | 可用,其中列出邮件已在腾讯企业邮上确认 |
| 按主题或发件人搜索 | 可用,其中主题搜索已在腾讯企业邮上确认 |
| 保存草稿 | 可用。腾讯企业邮接受邮件引擎存的草稿,但从 ChatGPT 存草稿还没在上面确认过 |
| 其他邮箱 | 走标准 IMAP,应该可用,但还没测过,见[更换邮箱服务器](#更换邮箱服务器) |
| 得知有新邮件 | 让 dot 每小时检查一次;实时通知[还不可用](#新邮件) |
| [发送邮件](#发送邮件) | 默认关闭。用腾讯企业邮发出的测试邮件已经收到,还没确认过从 ChatGPT 发信 |
| 给邮件或草稿加附件 | 支持由 ChatGPT 写内容的文本文件,例如 .txt 和 .csv;PDF、Office 文件和图片[还不行](#附件) |
| 删除、移动邮件,打开附件 | 不提供 |

自动测试覆盖了登录流程、访问规则、安装脚本和真实的 IMAP 服务器(Dovecot)。登录页和令牌存储是本项目基于 MCP SDK 自己写的,没有经过独立审计。

## ChatGPT 能做什么

| 工具 | 作用 |
| --- | --- |
| `list_accounts` | 列出邮箱和可读的文件夹 |
| `search_messages` | 按日期、主题、发件人或正文列出或搜索一个文件夹,默认是收件箱 |
| `read_message` | 读一封信,不会标为已读 |
| `save_draft` | 保存草稿,由你自己检查并发送 |
| `send_message` | 直接发出一封邮件,[开启发信](#发送邮件)后才有 |

没有删除、移动邮件或打开附件的工具。没开启发信时,邮件引擎本身也只有存草稿的权限,没有配置发信服务器,所以这一层即使有漏洞,也发不出、删不掉邮件。

## 安全设计

- **可选的文件夹限制。** 默认所有文件夹都可读。设置 `readable_folders` 可以只开放其中几个。名单在 root 才能改的文件里,ChatGPT 改不了。
- **只认一个人。** 登录需要密码加动态码。
- **只认一个连接。** 只有 ChatGPT 能申请访问,你第一次登录成功的那个 ChatGPT 连接会成为唯一被接受的连接,别人把自己的 ChatGPT 指向你的服务器会被拒绝。首次登录之前,不要在不是你自己发起的链接里登录。
- **可偷的东西少。** OAuth 令牌只存哈希。邮箱密码存在你的服务器上,只有服务用户能读。请使用客户端专用密码,方便单独作废。
- **日志不含内容。** 审计日志只记工具、文件夹、邮件编号,以及草稿和已发邮件的收件人,不记主题、正文和搜索词。搜索时取回的主题和发件人只留在内存里,供下次搜索加速,不写入磁盘。

它**防不住**的:

- **ChatGPT 读到的内容都会发给 OpenAI。** 个人套餐请先检查 "Improve the model for everyone" 开关。
- **提示词注入。** 邮件里可能藏着写给模型的指令。本项目只能限制它在**这里**能做什么,管不了 ChatGPT 的其他工具。如果收件箱会收到登录验证码或重置密码的邮件,建议限制文件夹。开启发信后,这种邮件还可能让 ChatGPT 写信给名单里的人,所以名单要尽量短。

## 安装

需要:装有 nginx 的 Ubuntu 24.04、指向该服务器的域名,以及在浏览器打开 [chatgpt.com/plugins](https://chatgpt.com/plugins) 能看到 **Add custom MCP server** 的 ChatGPT 账号。OpenAI 帮助页只列了 Business 和 Enterprise。Plus 账号上也出现过,但不是人人都有,请先确认再安装。

> 桌面应用的「设置 → MCP servers」(STDIO 或 Streamable HTTP)是另一个功能,只配置那台电脑上的本地任务,网页版 ChatGPT 读不到。

```bash
curl -fLO https://github.com/OGtwelve/imap-mcp-gateway/releases/latest/download/mail-mcp.tar.gz
tar xzf mail-mcp.tar.gz && cd mail-mcp

export DOMAIN=mail-mcp.example.com MAILBOX=you@example.com IMAP_HOST=imap.exmail.qq.com
export PIP_INDEX=https://mirrors.cloud.tencent.com/pypi/simple/   # 国内服务器用,安装包会校验哈希
sudo -E bash install.sh preflight   # 只检查,不改动
sudo -E bash install.sh install
```

各家邮箱的 `IMAP_HOST` 见[常见邮箱](#常见邮箱)。如果端口不是 993,再设置 `IMAP_PORT`。

安装脚本只新增一个系统用户、一个 systemd 服务和一个 nginx 站点,不修改已有站点。如果缺少 `python3-venv` 和 `certbot` 会一并安装,后者的定时器负责续期证书。

装好后先提供**假邮件**,方便你先测连接:

1. 打开 [chatgpt.com/plugins](https://chatgpt.com/plugins),点 **+**,选 **Add custom MCP server**。
2. Server URL 填 `https://<你的域名>/mcp`,认证选 **OAuth**,其他不用填。
3. 在弹出的页面登录,然后让 ChatGPT 列出收件箱里的邮件,应该看到两封测试邮件。

然后切换到真实邮件:

```bash
sudo -E bash install.sh go-live
```

它会先检查邮箱登录、文件夹和草稿箱,任何一项失败都继续提供假邮件。切换后请让 ChatGPT 再列一次邮件,如果这一步或登录失败,`sudo journalctl -u mail-mcp` 里有原因。

企业微信邮箱需要先由管理员在「协作 → 邮件 → 安全管理 → 客户端访问权限」放行 IMAP,再由成员在网页版「设置 → 收发信设置」开启;开了安全登录的,还要生成客户端专用密码。

## 更换邮箱服务器

网关不绑定某一家邮箱。邮箱地址、服务器和端口都在 `/etc/mail-mcp/config.toml` 里,只有 root 能改:

```toml
[accounts.main]
address = "you@example.com"      # 同时用作登录名
imap_host = "imap.example.com"
imap_port = 993
# drafts_folder = "Drafts"       # setup-mailbox 找不到草稿箱时才需要
# readable_folders = ["INBOX"]   # 不写就是所有文件夹都可读
```

端口必须一开始就加密(TLS),一般是 993,不支持 143 端口的 STARTTLS。发信的设置见[发送邮件](#发送邮件)。

### 改服务器、端口或邮箱

1. 编辑文件:`sudo nano /etc/mail-mcp/config.toml`
2. 运行 `sudo mail-mcp-admin setup-mailbox`,输入邮件客户端用的密码。它会先登录新服务器,失败的话继续用原来的邮箱。
3. 运行 `sudo mail-mcp-admin check`,检查草稿箱、列表和搜索,不会显示邮件内容。
4. 运行 `sudo systemctl restart mail-mcp`。

ChatGPT 的连接不受影响,不用重新添加。重新运行 `install.sh install` 不会改这些设置。如果现在还是假邮件,第 2 到 4 步换成 `sudo -E bash install.sh go-live`。

### 同时用多个邮箱

每个邮箱加一段配置,例如 `[accounts.work]`,再做第 2 到 4 步。`setup-mailbox` 会把每个邮箱的密码都重新问一遍。ChatGPT 能看到所有邮箱,你可以告诉它用哪一个。

### 常见邮箱

下面这些地址在 2026 年 12 月都能连上,证书有效,除非表里另有说明,收信用 993 端口,发信用 465 端口。真正用真实邮箱跑过的只有腾讯企业邮。试过其他邮箱的话,欢迎提 issue 附上 `check` 的输出。

| 邮箱 | `imap_host` | `smtp_host` | 填什么密码 |
| --- | --- | --- | --- |
| 腾讯企业邮(企业微信邮箱) | `imap.exmail.qq.com` | `smtp.exmail.qq.com` | 开了安全登录的用客户端专用密码;可能要管理员先放行 IMAP |
| QQ 邮箱 | `imap.qq.com` | `smtp.qq.com` | 开启 IMAP 后生成的[授权码](https://service.mail.qq.com/detail?search=imap) |
| 网易 163、126 | `imap.163.com`、`imap.126.com` | `smtp.163.com`、`smtp.126.com` | 开启 IMAP 后生成的[授权码](https://help.mail.163.com/searchFAQ.do?m=search&word=%E6%8E%88%E6%9D%83%E7%A0%81) |
| 阿里邮箱 | `imap.qiye.aliyun.com` | `smtp.qiye.aliyun.com` | [客户端安全密码](https://help.aliyun.com/zh/document_detail/36576.html);要管理员先放行客户端登录 |
| 飞书邮箱 | `imap.feishu.cn` | `smtp.feishu.cn` | 在桌面端生成的[专用密码](https://www.feishu.cn/hc/zh-CN/articles/902478147400);要管理员先放行客户端登录 |
| Gmail | `imap.gmail.com` | `smtp.gmail.com` | [应用专用密码](https://support.google.com/mail/answer/185833),需要先开两步验证;中国大陆的服务器一般连不上 |
| iCloud 邮箱 | `imap.mail.me.com` | `smtp.mail.me.com`,端口 587 | [App 专用密码](https://support.apple.com/zh-cn/102525);苹果可能只认 @ 前面的部分作登录名,目前不支持 |
| Outlook.com、Microsoft 365 | 不支持 | 不支持 | 它们的 IMAP 已不接受密码登录 |

自建邮箱填自己的服务器地址,证书必须有效。

## 发送邮件

默认关闭。开启后,ChatGPT 可以用你的名义发送纯文本邮件和回复,不需要你点发送。开启步骤:

1. 在 `/etc/mail-mcp/config.toml` 里对应的邮箱下面(例如 `[accounts.main]`)加上:

   ```toml
   smtp_host = "smtp.example.com"
   smtp_port = 465                  # STARTTLS 用 587,目前还没实测过
   send_to = ["colleague@example.com", "example.net"]
   # sender_name = "你的名字"        # 收件人看到的名字,不写就显示邮箱地址
   # send_limit = 20                # 24 小时内最多几封
   # sent_folder = "Sent Messages"  # setup-mailbox 找不到已发送文件夹时才需要
   # save_sent_copy = false         # test-send 提示时才需要;smtp.exmail.qq.com 和 smtp.qq.com 会自动关闭
   ```

   `send_to` 可以写邮箱地址,也可以写整个域名。`"*"` 表示任何人,不建议用。
2. 运行 `sudo mail-mcp-admin setup-mailbox`。它会用同一个密码再登录一次发信服务器,不会发出邮件。然后运行 `sudo systemctl restart mail-mcp`。
3. 运行 `sudo mail-mcp-admin test-send colleague@example.com`。这会真的发一封带小附件的测试邮件,并在已发送文件夹里找副本,可能要等一分钟。
4. 运行 `sudo mail-mcp-admin revoke`,再到 ChatGPT 里重新连接并登录。开启发信之前的登录不能发信。登录页必须列出 ChatGPT 能写信给谁;如果没有列出,或者没看到 `send_message` 工具,在连接页点 **Refresh**,还不行就删掉连接重新添加。

不管 ChatGPT 怎么要求,网关都会执行这些规则:

- 只能发给 `send_to` 里的人,其他人会让 ChatGPT 改存草稿。
- 24 小时内最多 `send_limit` 封,一小时内不会重复发同一封。
- 正文只有纯文本,可以附上[文本文件](#附件);不能密送,不能改发件人名字和回复地址。
- 如果连接恰好在关键时刻断开,会告诉 ChatGPT 结果不确定、不要重发。

网关无法判断某封邮件是不是你要求发的,这取决于 ChatGPT,它不一定会先问你。想逐封确认的话,就不要开启发信,自己发送草稿。

增减收件人:改 `send_to` 后重启。关闭发信:删掉 `smtp_host` 和 `send_to`,再做一次第 2 步。

### 附件

由 ChatGPT 自己写内容的文件可以作为附件,邮件和草稿都行,最多五个,每个不超过 10 万字符:`.txt`、`.csv`、`.tsv`、`.md`、`.json`、`.xml`、`.yaml` 和 `.ics`。例如:「把这个表格做成 CSV 文件,发给 colleague@example.com。」邮件发出或草稿存好之后,服务器上的文件就会删除。

PDF、Word、Excel 和图片还不能作为附件,不管是你上传的还是 ChatGPT 生成的。这类文件 ChatGPT 会以下载链接的形式交出来,而中国大陆的服务器能不能稳定访问这些链接,还没有结论。

### 已发送邮件的副本

网关会把每封已发邮件存一份到已发送文件夹。腾讯企业邮不允许这样做:它会返回 `Mail has saved by smtp!`,并自己存一份,可能要过一会儿才出现。据反映 QQ 邮箱也一样。所以用它们的服务器发信时,网关不再存副本。

## 日常操作

| 目的 | 命令 |
| --- | --- |
| 检查邮箱登录、草稿箱、搜索和发信登录 | `sudo mail-mcp-admin check` |
| 发一封测试邮件 | `sudo mail-mcp-admin test-send <地址>` |
| 更换邮箱服务器、端口、邮箱或密码 | 见[改服务器、端口或邮箱](#改服务器端口或邮箱) |
| 让 ChatGPT 退出登录,或重新添加后换成新连接 | `sudo mail-mcp-admin revoke` |
| 限制可读文件夹 | 编辑 `/etc/mail-mcp/config.toml`,再 `sudo systemctl restart mail-mcp` |
| 审计日志 | `sudo journalctl -u mail-mcp` |
| 卸载 | `sudo bash install.sh uninstall` |

## 新邮件

### 现在能用的:每小时检查一次

给 dot 一个长期任务,把示例里的发件人换成你自己的:

> 每小时检查一次我的收件箱,列出上次检查之后收到的邮件。忽略订阅、推广和自动通知,以及来自 news@example.com 和 example.net 的所有邮件。来自 boss@example.com 的一定要告诉我。其余的告诉我发件人、主题,以及要不要回复。只有从主题看不出来时才打开邮件。如果没有需要告诉我的,就不要发消息。

过滤是 ChatGPT 自己做的,所以它仍会看到每封新邮件的发件人和主题。

### 还不能用的:实时通知

ChatGPT 可以通过 [MCP Events](https://developers.openai.com/plugins/build/mcp-events) 订阅服务器的事件。网关已经提供 `mail.received` 事件,但目前只有 `sudo mail-mcp-admin test-event` 会发送,内容是一封假邮件的信息。盯邮箱和按发件人过滤都还没做,因为要先能送达:

| 环节 | 2026 年 12 月的实测结果 |
| --- | --- |
| ChatGPT Plus 看到事件并申请订阅 | 可以 |
| 中国大陆的服务器连接 ChatGPT 的回调地址 | 失败。`connectors.api.openai.com` 在当地被解析成错误的地址,订阅无法完成 |
| 同一台服务器经过 Cloudflare 上位于美国的[中转程序](relay/README.md) | 失败。OpenAI 返回 `unsupported_country_region_territory` 或拦截页 |
| 中国大陆以外的服务器 | 还没试过真实订阅。从美国访问回调地址,应答正常 |

如果你的服务器在中国大陆以外,可以试试:

1. 在 `/etc/mail-mcp/config.toml` 里、`[accounts.main]` 上方加一行 `events = true`,已有这一行就直接改,再运行 `sudo systemctl restart mail-mcp`。
2. 在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 打开这个连接,点 **Refresh**,工具旁边应该出现事件 `mail.received`。
3. 让 dot 订阅 `mail.received`,并在触发时告诉你。
4. 运行 `sudo mail-mcp-admin test-event`,dot 应该会对测试邮件作出反应。

哪一步不通,可以用 `sudo journalctl -u mail-mcp | grep mcp_events` 看走到了哪里。订阅存在期间,回调地址和签名密钥会存在你的服务器上,`sudo mail-mcp-admin revoke` 会删掉它们。

## 限制

- 登录名固定用完整的邮箱地址,要求其他登录名的服务器暂不支持。
- 超过 1 万封的文件夹,直接列邮件只看最近的;要看更早的,请指定时间范围。
- 有些邮件服务器(包括腾讯企业邮)会忽略搜索词,把所有邮件都返回。网关会识别这种情况,改为自己从新到旧比对主题和发件人。每次调用最多约 30 秒,能查几百封,并告诉 ChatGPT 查到了哪天、怎么继续;指定时间范围会快很多。在这类服务器上搜正文会直接拒绝,因为结果不可信。
- 在任何服务器上,中文搜索没有结果时也会这样再核对一遍,所以会慢一些。
- 每次调用都会启动一次 IMAP 引擎,约两秒;空闲时不占进程。

MIT 许可。与 OpenAI、腾讯无关联。
