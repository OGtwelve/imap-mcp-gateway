[← README](../README.md) · [简体中文](new-mail.zh-CN.md)

# New mail

| | Instant notifications | A check every hour |
| --- | --- | --- |
| When you hear about a message | Usually within seconds | Up to an hour later |
| Your server | Outside mainland China | Anywhere |
| Who filters | Your server, before your dot wakes up | ChatGPT, after reading every sender and subject |

## Instant notifications

New since version 0.10. Your server watches the folder and wakes your dot when a message arrives. This uses
[MCP Events](https://developers.openai.com/plugins/build/mcp-events).

**Turn it on**

1. Check that your server may talk to ChatGPT:

   ```bash
   curl -sS -m 15 -w '\nhttp=%{http_code}\n' -X POST -H 'content-type: application/json' -d '{}' https://connectors.api.openai.com/
   ```

   `Invalid URL` with `http=404` is good. `unsupported_country_region_territory`, a block page or a timeout means that
   it does not work from this server.
2. In `/etc/mail-mcp/config.toml`, set `events = true` above `[accounts.main]`. Then run
   `sudo systemctl restart mail-mcp`.
3. Already connected? Open the connection at [chatgpt.com/plugins](https://chatgpt.com/plugins) and select **Refresh**.
4. Tell your dot what you want to hear about:

> Subscribe to the event mail.received. Leave out newsletters and automatic mail, and everything from example.net. When
> something arrives, tell me the sender, the subject and whether I need to answer. Do not answer it yourself.

**Filters**

Your dot turns your words into these filters. Your server applies them, so mail that you left out wakes nobody.

| Filter | What it does |
| --- | --- |
| `ignore_from` | Leaves out addresses or whole domains |
| `only_from` | Notifies about these addresses or domains only |
| `people_only` | Leaves out newsletters, notifications and other mail that programs send. Login codes and receipts often count as such |
| `folder` | Another folder than the inbox |

[Muted senders](#mute-senders) are always left out.

**Good to know**

- Mail that arrives shortly after a notification is collected and sent as one, at most every 30 seconds.
- If your server was off, it catches up when it starts again. It repeats a failed notification until ChatGPT accepts it.
- Your server also looks by itself every 20 to 25 seconds, because some mail servers report new mail late or not at all.
- Your server stores how far it has got, not the messages. It also stores ChatGPT's callback address and signing key
  until the subscription ends. `sudo mail-mcp-admin revoke` deletes them.
- A dot that is woken by mail works without you watching. Read about
  [instructions hidden in mail](security.md#what-it-does-not-protect-against) before you let it answer by itself.

**What has been tested**

| Step | Result in December 2026 |
| --- | --- |
| A server in the United States, ChatGPT Plus and a dot | Works. A test event reached the dot about a second after it was sent |
| Watching a mailbox | Works with a test mail server (Dovecot), up to the dot: it heard about a message within a second or two, and not about a muted one. Imitations of NetEase and of a server without push work too. No reports from real providers yet |
| The daily renewal of a subscription by ChatGPT | Works, seen once so far. ChatGPT renewed after 17 of the 24 hours, and a message sent after the first 24 hours still reached the dot. If yours stop after a day, ask your dot to subscribe again and please [open an issue](https://github.com/OGtwelve/imap-mcp-gateway/issues) |
| A server in mainland China | Does not work. `connectors.api.openai.com` resolves to a wrong address there |
| The same server through a [relay](../relay/README.md) on Cloudflare | Does not work. OpenAI answers `unsupported_country_region_territory` or a block page |

**If nothing arrives**

- `sudo mail-mcp-admin test-event` sends an invented message to every subscriber.
- `sudo journalctl -u mail-mcp | grep -E '"(watch|mcp_events)"'` shows whether the folder is watched, what was sent or
  left out, and what ChatGPT answered.

## A check every hour

This works everywhere, also in mainland China.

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

They never cause a notification. A plain listing, such as the hourly check, leaves them out and only says how many
messages that were. If the newest page holds nothing else, it goes on to older mail by itself. Nothing is lost: ask for
the sender, the subject or a word in the text, and ChatGPT finds them as before.
