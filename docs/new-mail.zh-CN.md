[← README](../README.zh-CN.md) · [English](new-mail.md)

# 新邮件

| | 实时通知 | 每小时检查一次 |
| --- | --- | --- |
| 多久知道 | 一般几秒内 | 最多晚一小时 |
| 服务器在哪 | 必须在中国大陆以外 | 哪里都行 |
| 谁来过滤 | 你的服务器，过滤完才叫醒 dot | ChatGPT，要先看完每封的发件人和主题 |

## 实时通知

0.10 版新增。服务器盯着文件夹，来了新邮件就叫醒你的 dot，用的是 ChatGPT 的 [MCP Events](https://developers.openai.com/plugins/build/mcp-events)。

**怎么开启**

1. 先看服务器能不能连上 ChatGPT：

   ```bash
   curl -sS -m 15 -w '\nhttp=%{http_code}\n' -X POST -H 'content-type: application/json' -d '{}' https://connectors.api.openai.com/
   ```

   出现 `Invalid URL` 和 `http=404` 就是正常。出现 `unsupported_country_region_territory`、拦截页或超时，说明这台服务器用不了。
2. 在 `/etc/mail-mcp/config.toml` 里、`[accounts.main]` 上方，把 `events` 设为 `true`，再运行 `sudo systemctl restart mail-mcp`。
3. 之前已经连过 ChatGPT 的，在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 打开这个连接，点 **Refresh**。
4. 告诉 dot 你想知道什么：

> 订阅 mail.received 事件。订阅邮件、自动通知，还有 example.net 发来的都不用管。来了新邮件就告诉我发件人、主题，以及要不要回复。不要自己回复。

**过滤**

dot 会把你说的话变成下面这些条件，由你的服务器执行，所以被排除的邮件不会叫醒它。

| 条件 | 作用 |
| --- | --- |
| `ignore_from` | 忽略这些邮箱地址或整个域名 |
| `only_from` | 只通知这些邮箱地址或域名 |
| `people_only` | 忽略订阅、通知等程序自动发的邮件；登录验证码和收据往往也算 |
| `folder` | 盯收件箱以外的文件夹 |

[屏蔽的发件人](#屏蔽发件人)永远不会触发通知。

**你可能想知道**

- 刚通知过又来的邮件会合并成一条，最多每 30 秒一条。
- 服务器停过机的话，启动后会补上。没送到的通知会一直重试，直到 ChatGPT 收下。
- 有些邮件服务器报告新邮件会晚，或者根本不报告，所以你的服务器每 20 到 25 秒也会自己查一次。
- 服务器只记进度，不存邮件。订阅期间还会存 ChatGPT 的回调地址和签名密钥，`sudo mail-mcp-admin revoke` 会删掉它们。
- 被邮件叫醒的 dot 干活时你不在旁边。让它自动回信之前，请先看[邮件里可能藏着指令](security.zh-CN.md#它防不住什么)。

**测试到什么程度**

| 环节 | 2026 年 12 月的结果 |
| --- | --- |
| 美国的服务器 + ChatGPT Plus + dot | 可以。测试通知发出约 1 秒后，dot 就收到了 |
| 盯邮箱 | 用测试邮件服务器（Dovecot）一直走到了 dot：一两秒内就收到，被屏蔽的那封没有通知。也模拟过网易和不支持推送的服务器；还没有真实邮箱的反馈 |
| ChatGPT 每天自动续订 | 可以，目前观察到一次。订阅有效期 24 小时，ChatGPT 在第 17 小时续订；过了最初的 24 小时再发邮件，dot 照样收到。如果你的通知一天后停了，让 dot 重新订阅一次，也欢迎[提个 issue](https://github.com/OGtwelve/imap-mcp-gateway/issues) |
| 中国大陆的服务器 | 不行。`connectors.api.openai.com` 在当地被解析成错误的地址 |
| 同一台服务器经过 Cloudflare 上的[中转程序](../relay/README.md) | 不行。OpenAI 返回 `unsupported_country_region_territory` 或拦截页 |

**收不到怎么办**

- `sudo mail-mcp-admin test-event` 会给每个订阅发一封假邮件的通知。
- `sudo journalctl -u mail-mcp | grep -E '"(watch|mcp_events)"'` 能看到有没有在盯、发了几封、忽略了几封，以及 ChatGPT 怎么回应的。

## 每小时检查一次

在哪里都能用，包括中国大陆的服务器。

给 dot 一个长期任务，把示例里的发件人换成你自己的，也可以直接[屏蔽](#屏蔽发件人)：

> 每小时检查一次我的收件箱，列出上次检查之后收到的邮件。忽略订阅、推广和自动通知，以及来自 news@example.com 和 example.net 的所有邮件。来自 boss@example.com 的一定要告诉我。其余的告诉我发件人、主题，以及要不要回复。只有从主题看不出来时才打开邮件。如果没有需要告诉我的，就不要发消息。

过滤是 ChatGPT 自己做的，所以它仍会看到每封新邮件的发件人和主题。

## 屏蔽发件人

完全不想被打扰的发件人，可以加到 `/etc/mail-mcp/config.toml` 里对应的邮箱下面，再运行 `sudo systemctl restart mail-mcp`：

```toml
quiet_senders = ["noreply@example.com", "example.net"]   # 邮箱地址或整个域名
```

之后它们不会触发实时通知。像每小时检查这样直接列邮件时，也会跳过它们，只说明跳过了几封；如果最新一页全是它们，会自动接着往前找。邮件都还在：按发件人、主题或正文里的词去查，照样能查到。
