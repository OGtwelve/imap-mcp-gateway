<div align="center">

# 📬 imap-mcp-gateway

<p><img src="docs/images/banner.zh-CN.png" width="860" alt="让 ChatGPT 用上你的邮箱：读邮件、搜邮件、写草稿、发邮件"></p>

**让 ChatGPT 帮你读邮件、搜邮件、写草稿、发邮件。<br>任意 IMAP 邮箱，跑在你自己的服务器上。**

[![CI](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/OGtwelve/imap-mcp-gateway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/OGtwelve/imap-mcp-gateway?color=1d4fd7)](https://github.com/OGtwelve/imap-mcp-gateway/releases/latest)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache--2.0-1d4fd7)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-1d4fd7?logo=python&logoColor=white)
![MCP server](https://img.shields.io/badge/MCP-server-1d4fd7)

[English](README.md) · [快速开始](#-快速开始) · [目前能用什么](#-目前能用什么) · [文档](#-文档)

</div>

## 💬 直接说就行

- 📥 「今天收到的邮件里，有哪些需要我回复？」
- 🔎 「找一下示例公司十月份发来的发票。」
- 📝 「写一封礼貌的回复草稿，说我们要到周五才能给。」
- 📎 「把这个表格做成 CSV 文件，发给 colleague@example.com。」
- ⚡ 「客户一来信就告诉我，订阅邮件不用管。」（配合 [dots](https://learn.chatgpt.com/docs/dots)）

## ✨ 为什么用它

- ⚡ **来了新邮件，立刻叫醒 dot**：服务器先过滤，垃圾通知吵不到它。服务器要在中国大陆以外
- 🏠 **服务器和密码都是你的**：邮箱密码只存在你的服务器上，ChatGPT 看不到，也没有每月次数限制
- 🌏 **摸清了国内邮箱的脾气**：企业微信邮箱（腾讯企业邮）、QQ 邮箱、网易 163 都有详细步骤
- 🔐 **只有你能用**：登录要密码加动态验证码（TOTP），而且只接受一个 ChatGPT 连接
- 🧯 **删不了、也移动不了邮件**：根本没有这样的工具
- 🔕 **屏蔽吵闹的发件人**：不打扰你，但照样搜得到
- 🧪 **先用假邮件试**，没问题再换成真实邮箱

## 🚦 目前能用什么

截至 2026 年 12 月，项目还很新。

| | 状态 |
| --- | --- |
| 📥 列出、读取、搜索邮件 | ✅ 已在腾讯企业邮和 ChatGPT Plus 上使用 |
| 📝 保存草稿 | ✅ 已在腾讯企业邮和 ChatGPT Plus 上测试过 |
| 📤 [发送邮件](docs/sending.zh-CN.md) | ✅ 已在腾讯企业邮和 ChatGPT Plus 上使用 |
| 📎 [附件](docs/sending.zh-CN.md#附件) | ✅ 已在腾讯企业邮和 ChatGPT Plus 上测试过；PDF、Office 文件和图片需要服务器能连上 OpenAI 的文件地址 |
| ⏰ [每小时检查新邮件](docs/new-mail.zh-CN.md#每小时检查一次) | ✅ 已在 dot 上使用 |
| ⚡ [实时通知](docs/new-mail.zh-CN.md#实时通知) | 🆕 已在 dot 和测试邮箱上跑通；中国大陆的服务器用不了 |

**支持的邮箱**

[![腾讯企业邮：已在用](https://img.shields.io/badge/腾讯企业邮-已在用-2ea44f)](docs/mail-servers.zh-CN.md#企业微信邮箱怎么开启)
[![QQ 邮箱：应该可用](https://img.shields.io/badge/QQ_邮箱-应该可用-dbab09)](docs/mail-servers.zh-CN.md#qq-邮箱怎么开启)
[![163 和 126：应该可用](https://img.shields.io/badge/网易_163_·_126-应该可用-dbab09)](docs/mail-servers.zh-CN.md#网易邮箱怎么开启)
[![阿里邮箱：应该可用](https://img.shields.io/badge/阿里邮箱-应该可用-dbab09)](docs/mail-servers.zh-CN.md#常见邮箱)
[![飞书邮箱：应该可用](https://img.shields.io/badge/飞书邮箱-应该可用-dbab09)](docs/mail-servers.zh-CN.md#常见邮箱)
[![自建邮箱：应该可用](https://img.shields.io/badge/自建邮箱-应该可用-dbab09)](docs/mail-servers.zh-CN.md#自建邮箱)
[![Gmail：有官方插件](https://img.shields.io/badge/Gmail-有官方插件-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_1p_95d39881713c8191931482a62d6edff9)
[![Outlook：有官方插件](https://img.shields.io/badge/Outlook-有官方插件-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_1p_6bcb5879c73c819196abc70016166099)
[![iCloud 邮箱：有官方插件](https://img.shields.io/badge/iCloud_邮箱-有官方插件-1d4fd7)](https://chatgpt.com/plugins/plugin_connector_6a99cb6846448190875813bf1e8e5504)

**用的是 Gmail、Outlook 或 iCloud？** 点上面的标签，直接打开 ChatGPT 官方插件，也可以在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 里找；不需要服务器。其他标签会跳到开启步骤。

**没有服务器？** 同一个页面里也有别的公司做的托管插件，支持任意 IMAP 邮箱，但邮箱密码要存在他们那里。

「应该可用」是指服务器能连上，但还没有人用真实邮箱反馈过。试过的话，欢迎[提个 issue](https://github.com/OGtwelve/imap-mcp-gateway/issues)。各家的地址和密码填法见[邮箱服务器](docs/mail-servers.zh-CN.md#常见邮箱)。

## 🚀 快速开始

**需要准备**：装有 nginx 的 Ubuntu 24.04、指向它的域名，以及在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 能看到 **Add custom MCP server** 的 ChatGPT 账号。OpenAI 写明支持 Business 和 Enterprise，部分 Plus 账号也有，请先确认。

**1. 安装**

```bash
curl -fLO https://github.com/OGtwelve/imap-mcp-gateway/releases/latest/download/mail-mcp.tar.gz
tar xzf mail-mcp.tar.gz && cd mail-mcp

export DOMAIN=mail-mcp.example.com MAILBOX=you@example.com IMAP_HOST=imap.exmail.qq.com
export PIP_INDEX=https://mirrors.cloud.tencent.com/pypi/simple/   # 国内服务器用
sudo -E bash install.sh preflight   # 只检查，不改动
sudo -E bash install.sh install
```

只会新增一个系统用户、一个服务和一个 nginx 站点，不动你已有的站点。

> 🔑 **先准备好一个身份验证器 App**，例如 Google Authenticator、Microsoft Authenticator 或 1Password。安装时会让你设置登录密码，然后显示一串密钥，**只显示这一次**。在 App 里手动输入这串密钥，类型选「基于时间」（TOTP）。以后连接 ChatGPT 时，要填这个密码和 App 里的 6 位数字。[丢了怎么办？](docs/security.zh-CN.md#登录密码和动态验证码)

**2. 连接 ChatGPT**

在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 点 **+**，选 **Add custom MCP server**，填 `https://<你的域名>/mcp`，认证选 **OAuth**，然后登录。让 ChatGPT 列出收件箱，应该能看到两封假邮件。

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/login.zh-CN.dark.png">
  <img src="docs/images/login.zh-CN.png" width="300" alt="登录页：允许 ChatGPT 读取邮件、保存草稿、发送邮件">
</picture></p>

**3. 换成真实邮箱**

```bash
sudo -E bash install.sh go-live
```

它会先测试邮箱登录，失败就什么都不改。

**4. 还想让它发信？** 填上 `smtp_host` 就行，[看这里](docs/sending.zh-CN.md)。

<details>
<summary>安装时可能用得上</summary>

- 企业微信邮箱要先由管理员放行 IMAP，再生成客户端专用密码，[步骤在这里](docs/mail-servers.zh-CN.md#企业微信邮箱怎么开启)。
- 邮箱服务器的端口不是 993 时，再设置 `IMAP_PORT`。
- 从国内镜像下载的安装包都会校验哈希。
- 缺少 `python3-venv` 或 `certbot` 时会自动安装，后者的定时器负责续期证书。
- ChatGPT 桌面应用里的「设置 → MCP servers」是另一个功能，只管那台电脑上的本地任务。
- 出问题时，`sudo journalctl -u mail-mcp` 里有原因。
- 升级：下载新的安装包，用同样的设置再运行一次 `install`。

</details>

## 🔒 接入真实邮箱之前

> [!IMPORTANT]
> - **ChatGPT 读到的内容都会发给 OpenAI。** 个人套餐请先检查 "Improve the model for everyone" 开关。
> - **邮件里可能藏着写给 AI 的指令**，可能让 ChatGPT 替你发信或泄露内容。可以限制能读的文件夹（`readable_folders`）和收件人（`send_to`）。

登录页和令牌存储没有经过独立审计。详见[安全设计](docs/security.zh-CN.md)。

## 🧩 工作原理

```mermaid
flowchart LR
    A["💬 ChatGPT"] -- "HTTPS + OAuth" --> B["🏠 你的服务器<br>imap-mcp-gateway"] -- "IMAP + SMTP" --> C["📬 你的邮箱"]
```

| 工具 | 作用 |
| --- | --- |
| `list_accounts` | 列出邮箱和可读的文件夹 |
| `search_messages` | 按日期、主题、发件人或正文，列出或搜索一个文件夹 |
| `read_message` | 读一封邮件，不会标为已读 |
| `save_draft` | 保存草稿，由你自己发送 |
| `send_message` | 发送邮件，填了 `smtp_host` 才有 |

收发邮件由 [mcp-email-server](https://github.com/Wh1isper/mcp-email-server) 处理，本项目负责把它安全地放到公网上，只给你一个人用。

## 🧰 常用命令

| 目的 | 命令 |
| --- | --- |
| 检查是否一切正常 | `sudo mail-mcp-admin check` |
| 发一封测试邮件 | `sudo mail-mcp-admin test-send <地址>` |
| 修改设置 | `sudo nano /etc/mail-mcp/config.toml`，再运行 `sudo systemctl restart mail-mcp` |
| 让 ChatGPT 退出登录，或换成新连接 | `sudo mail-mcp-admin revoke` |
| 重设登录密码和验证器密钥 | [三条命令](docs/security.zh-CN.md#登录密码和动态验证码) |
| 看 ChatGPT 做了什么 | `sudo journalctl -u mail-mcp` |
| 卸载 | `sudo bash install.sh uninstall` |

## 📚 文档

- 📮 [邮箱服务器](docs/mail-servers.zh-CN.md)：常见邮箱的地址、换邮箱、同时用多个、已知限制
- 📤 [发送邮件](docs/sending.zh-CN.md)：开启发信、附件、已发送副本
- 🔔 [新邮件](docs/new-mail.zh-CN.md)：实时通知、每小时检查、屏蔽发件人
- 🔒 [安全设计](docs/security.zh-CN.md)：登录密码和动态验证码（TOTP）、防得住什么、防不住什么

[Apache 2.0](LICENSE)：可以自由使用、修改和商用。分发本项目或基于它的作品时，请保留注明出处的 [NOTICE](NOTICE)。0.10.0 及更早的版本以 MIT 发布。

与 OpenAI、腾讯无关联 · 欢迎提 issue 和 PR
