[← README](../README.zh-CN.md) · [English](new-mail.md)

# 新邮件

## 现在能用的：每小时检查一次

给 dot 一个长期任务，把示例里的发件人换成你自己的，也可以直接[屏蔽](#屏蔽发件人)：

> 每小时检查一次我的收件箱，列出上次检查之后收到的邮件。忽略订阅、推广和自动通知，以及来自 news@example.com 和 example.net 的所有邮件。来自 boss@example.com 的一定要告诉我。其余的告诉我发件人、主题，以及要不要回复。只有从主题看不出来时才打开邮件。如果没有需要告诉我的，就不要发消息。

过滤是 ChatGPT 自己做的，所以它仍会看到每封新邮件的发件人和主题。

## 屏蔽发件人

完全不想被打扰的发件人，可以加到 `/etc/mail-mcp/config.toml` 里对应的邮箱下面，再运行 `sudo systemctl restart mail-mcp`：

```toml
quiet_senders = ["noreply@example.com", "example.net"]   # 邮箱地址或整个域名
```

之后像每小时检查这样直接列邮件时，会跳过它们，只说明跳过了几封；如果最新一页全是它们，会自动接着往前找。邮件都还在：按发件人、主题或正文里的词去查，照样能查到。

## 还不能用的：实时通知

ChatGPT 可以通过 [MCP Events](https://developers.openai.com/plugins/build/mcp-events) 订阅服务器的事件。网关已经提供 `mail.received` 事件，但目前只有 `sudo mail-mcp-admin test-event` 会发送，内容是一封假邮件的信息。盯邮箱和按发件人过滤都还没做，因为要先能送达：

| 环节 | 2026 年 12 月的实测结果 |
| --- | --- |
| ChatGPT Plus 看到事件并申请订阅 | 可以 |
| 中国大陆的服务器连接 ChatGPT 的回调地址 | 失败。`connectors.api.openai.com` 在当地被解析成错误的地址，订阅无法完成 |
| 同一台服务器经过 Cloudflare 上位于美国的[中转程序](../relay/README.md) | 失败。OpenAI 返回 `unsupported_country_region_territory` 或拦截页 |
| 中国大陆以外的服务器 | 还没试过真实订阅。从美国访问回调地址，应答正常 |

如果你的服务器在中国大陆以外，可以试试：

1. 在 `/etc/mail-mcp/config.toml` 里、`[accounts.main]` 上方加一行 `events = true`，已有这一行就直接改，再运行 `sudo systemctl restart mail-mcp`。
2. 在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 打开这个连接，点 **Refresh**，工具旁边应该出现事件 `mail.received`。
3. 让 dot 订阅 `mail.received`，并在触发时告诉你。
4. 运行 `sudo mail-mcp-admin test-event`，dot 应该会对测试邮件作出反应。

哪一步不通，可以用 `sudo journalctl -u mail-mcp | grep mcp_events` 看走到了哪里。订阅存在期间，回调地址和签名密钥会存在你的服务器上，`sudo mail-mcp-admin revoke` 会删掉它们。
