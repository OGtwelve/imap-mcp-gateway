# imap-mcp-gateway

[English](README.md)

让 ChatGPT(包括 [dots](https://learn.chatgpt.com/docs/dots))使用任意 IMAP 邮箱,同时由你自己的服务器决定它能看到哪些文件夹。

适合没有 ChatGPT 官方插件的邮箱,例如企业微信邮箱(腾讯企业邮)、QQ 邮箱、网易 163 或自建邮箱。

```
ChatGPT ──HTTPS + OAuth──> nginx ──> mail-mcp ──> mcp-email-server ──IMAP──> 你的邮箱
                                       │
                    文件夹白名单 · 4 个工具 · 登录页 · 审计日志
```

IMAP 部分由 [mcp-email-server](https://github.com/Wh1isper/mcp-email-server) 处理。本项目补上的是:把它安全地放到公网上,只给你一个人用。

> **状态:早期。** 自动测试覆盖了登录流程、访问规则、安装脚本和真实的 IMAP 服务器(Dovecot)。还没有在真实的 ChatGPT 连接和商业邮箱上确认过。登录页和令牌存储是本项目基于 MCP SDK 自己写的,没有经过独立审计。

## ChatGPT 能做什么

| 工具 | 作用 |
| --- | --- |
| `list_accounts` | 列出邮箱和可读的文件夹 |
| `search_messages` | 搜索一个允许的文件夹 |
| `read_message` | 读一封信,不会标为已读 |
| `save_draft` | 保存草稿,由你自己检查并发送 |

没有发送、删除、移动邮件或下载附件的工具。IMAP 引擎本身也只有存草稿的权限,没有配置发信服务器,所以这一层即使有漏洞,也发不出、删不掉邮件。

## 安全设计

- **文件夹白名单。** 默认只能读名为 `AI` 的文件夹,放什么进去由你决定,手动移或用收信规则都行。名单在 root 才能改的文件里,ChatGPT 改不了。
- **只认一个人。** 登录需要密码加动态码。只有一个 OAuth 客户端,不开放注册,只接受 ChatGPT 的回调地址。
- **可偷的东西少。** OAuth 令牌只存哈希。邮箱密码存在你的服务器上,只有服务用户能读。请使用客户端专用密码,方便单独作废。
- **日志不含内容。** 审计日志只记工具、文件夹、邮件编号和草稿收件人,不记主题、正文和搜索词。

它**防不住**的:

- **ChatGPT 读到的内容都会发给 OpenAI。** 个人套餐请先检查 "Improve the model for everyone" 开关。
- **提示词注入。** 邮件里可能藏着写给模型的指令。本项目只能限制它在**这里**能做什么,管不了 ChatGPT 的其他工具。请只把合适的邮件放进允许的文件夹。

## 安装

需要:装有 nginx 的 Ubuntu 24.04、指向该服务器的域名,以及在 Plugins 里能看到 **Add custom MCP server** 的 ChatGPT 账号。

```bash
curl -fLO https://github.com/OGtwelve/imap-mcp-gateway/releases/latest/download/mail-mcp.tar.gz
tar xzf mail-mcp.tar.gz && cd mail-mcp

export DOMAIN=mail-mcp.example.com MAILBOX=you@example.com IMAP_HOST=imap.exmail.qq.com
export PIP_INDEX=https://mirrors.cloud.tencent.com/pypi/simple/   # 国内服务器用,安装包会校验哈希
sudo -E bash install.sh preflight   # 只检查,不改动
sudo -E bash install.sh install
```

安装脚本只新增一个系统用户、一个 systemd 服务和一个 nginx 站点,不修改已有站点。如果缺少 `python3-venv` 和 `certbot` 会一并安装,后者的定时器负责续期证书。

装好后先提供**假邮件**,方便你先测连接:

1. 打开 [chatgpt.com/plugins](https://chatgpt.com/plugins),点 **+**,选 **Add custom MCP server**。
2. Server URL 填 `https://<你的域名>/mcp`,认证选 **OAuth**,填入安装时打印的 client ID 和 secret。
3. 在弹出的页面登录,然后让 ChatGPT 列出 `AI` 文件夹里的邮件,应该看到两封测试邮件。

然后在邮箱里新建 `AI` 文件夹,切换到真实邮件:

```bash
sudo -E bash install.sh go-live
```

它会先检查邮箱登录、文件夹和草稿箱,任何一项失败都继续提供假邮件。切换后请让 ChatGPT 再列一次邮件,如果失败,看 `sudo journalctl -u mail-mcp`。

企业微信邮箱需要先由管理员在「协作 → 邮件 → 安全管理 → 客户端访问权限」放行 IMAP,再由成员在网页版「设置 → 收发信设置」开启;开了安全登录的,还要生成客户端专用密码。

## 日常操作

| 目的 | 命令 |
| --- | --- |
| 检查邮箱登录、草稿箱和中文搜索 | `sudo mail-mcp-admin check` |
| 让所有 ChatGPT 连接退出登录 | `sudo mail-mcp-admin revoke` |
| 修改可读文件夹 | 编辑 `/etc/mail-mcp/config.toml`,再 `sudo systemctl restart mail-mcp` |
| 更换邮箱密码 | `sudo mail-mcp-admin setup-mailbox`,再 `sudo systemctl restart mail-mcp` |
| 审计日志 | `sudo journalctl -u mail-mcp` |
| 卸载 | `sudo bash install.sh uninstall` |

## 限制

- 新邮件不会主动通知 ChatGPT,可以让 dot 定时查看。
- 不支持 Outlook.com 和 Microsoft 365,它们的 IMAP 已不接受密码登录。
- 每次调用都会启动一次 IMAP 引擎,约两秒;空闲时不占进程。

MIT 许可。与 OpenAI、腾讯无关联。
