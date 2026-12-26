[← README](../README.md) · [简体中文](sending.zh-CN.md)

# Send mail

Once you name a server for it, ChatGPT can send messages and replies in your name, without you pressing send.

1. Add the server to the mailbox in `/etc/mail-mcp/config.toml`, for example under `[accounts.main]`:

   ```toml
   smtp_host = "smtp.example.com"
   smtp_port = 465                  # or 587 for STARTTLS, which is untested so far
   ```

2. Run `sudo mail-mcp-admin setup-mailbox`. It also logs in to this server, with the same password, and sends nothing.
   Then run `sudo systemctl restart mail-mcp`.
3. Run `sudo mail-mcp-admin test-send you@example.net`. This sends a real test message with a small attachment, and
   looks for a copy in the folder for sent mail, which can take a minute.
4. Open the connection at [chatgpt.com/plugins](https://chatgpt.com/plugins) and select **Refresh**, so that ChatGPT
   learns about `send_message`. You do not have to log in again.

By default it can write to anyone, as often as you ask. These lines are optional:

```toml
sender_name = "Your Name"         # what recipients see; the address if left out
send_to = ["example.net", "colleague@example.com"]   # only these domains and addresses
send_limit = 50                   # messages in 24 hours
sent_folder = "Sent Messages"     # only if setup-mailbox cannot find it
save_sent_copy = false            # only if test-send says so
```

The text of a message is plain text. Hidden copies, another sender address and another reply address are not supported.

ChatGPT sometimes repeats a call when an answer takes long. The same message is therefore not sent twice within 10
minutes. If the connection breaks at the wrong moment, ChatGPT is told that the result is unknown and not to send again.

Whether ChatGPT asks you before it sends is up to ChatGPT. If you want to approve every message, leave `smtp_host` out
and send the drafts yourself. To turn sending off again, remove `smtp_host`, then repeat step 2.

## Attachments

Ask for it in your own words, such as "Send this table to colleague@example.com as a CSV file" or "Attach the PDF I just
uploaded". It works for messages and drafts, up to 10 MB together.

| Kind of file | How it gets here |
| --- | --- |
| `.txt`, `.csv`, `.tsv`, `.md`, `.json`, `.xml`, `.yaml`, `.ics` | ChatGPT writes the content into the request |
| PDF, Word, Excel, PowerPoint, OpenDocument, images, audio, `.mp4`, `.zip` | ChatGPT passes a link, and your server downloads the file from OpenAI |

If a file does not arrive, nothing is sent. Files are deleted from your server once the message is sent or saved.

The second kind depends on the network of your server. From one in mainland China, in December 2026:

| File host of OpenAI | Connections that worked |
| --- | --- |
| `files.oaiusercontent.com` | 0 of 8 |
| `sdmntpr….oaiusercontent.com` | 4 of 8. The gateway tries up to 12 times |
| `oaisdmntpr….blob.core.windows.net` | 16 of 16 |

ChatGPT chooses the host. After a try, `sudo journalctl -u mail-mcp | grep '"event": "file"'` shows which one it was.

## Copies of sent mail

The gateway saves a copy of each sent message in your folder for sent mail. Tencent Exmail does not allow this and
answers `Mail has saved by smtp!`. QQ Mail is reported to do the same. For their servers, the gateway therefore saves
none. Exmail kept a copy of its own in at least one test, but it can take longer than a minute to appear.
