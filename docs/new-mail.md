[← README](../README.md) · [简体中文](new-mail.zh-CN.md)

# New mail

## What works: a check every hour

Give your dot a standing task. Replace the example senders with your own, or [mute](#mute-senders) them:

> Every hour, list the messages that arrived in my inbox since your last check. Ignore newsletters, promotions and
> automatic notifications, and everything from news@example.com and example.net. Always tell me about mail from
> boss@example.com. For the rest, give me the sender, the subject and whether I need to answer. Open a message only if
> you cannot tell from its subject. If nothing is left, do not message me.

ChatGPT applies this filter itself, so it still sees the sender and subject of every new message.

## Mute senders

For senders you never want to hear about, add them to the mailbox in `/etc/mail-mcp/config.toml`, then run
`sudo systemctl restart mail-mcp`:

```toml
quiet_senders = ["noreply@example.com", "example.net"]   # addresses or whole domains
```

A plain listing, such as the hourly check, then leaves them out and only says how many messages that were. If the
newest page holds nothing else, it goes on to older mail by itself. Nothing is lost: ask for the sender, the subject or a word in the text, and ChatGPT finds them as before.

## What does not work yet: instant notifications

ChatGPT can subscribe to a server through [MCP Events](https://developers.openai.com/plugins/build/mcp-events). The
gateway offers the event `mail.received`, but so far only `sudo mail-mcp-admin test-event` sends one, with an invented
message. Watching the mailbox and filtering senders are not built, because delivery has to work first:

| Step | Result in December 2026 |
| --- | --- |
| ChatGPT Plus finds the event and asks to subscribe | Works |
| A server in mainland China contacts ChatGPT's callback address | Fails. `connectors.api.openai.com` resolves to a wrong address there, so the subscription is never completed |
| The same server goes through a [relay](../relay/README.md) on Cloudflare in the United States | Fails. OpenAI answers `unsupported_country_region_territory` or a block page |
| A server outside mainland China | Not tried with a real subscription. The callback address answers normally from the United States |

If your server is outside mainland China, you can try it:

1. Add `events = true` to `/etc/mail-mcp/config.toml`, above `[accounts.main]`, or change the existing line. Then run
   `sudo systemctl restart mail-mcp`.
2. Open the connection at [chatgpt.com/plugins](https://chatgpt.com/plugins) and select **Refresh**. The event
   `mail.received` should appear next to the tools.
3. Ask your dot to subscribe to `mail.received` and to tell you when it fires.
4. Run `sudo mail-mcp-admin test-event`. Your dot should react to a test message.

If a step fails, `sudo journalctl -u mail-mcp | grep mcp_events` shows how far it got. While a subscription exists, its
callback address and signing key are stored on your server. `sudo mail-mcp-admin revoke` deletes them.
