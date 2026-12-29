[← README](../README.md) · [简体中文](security.zh-CN.md)

# Safety model

- **Optional folder limit.** By default every folder is readable. Set `readable_folders` to allow only some. The list
  lives in a root-owned file and cannot be changed through ChatGPT.
- **No way to delete.** There is no tool to delete or move mail, or to open attachments. Until you set up sending,
  the mail engine has draft permission only and no SMTP settings, so a bug in this layer still cannot send or delete.
- **One owner.** Login needs a password and a [verification code](#login-password-and-verification-code).
- **One connection.** Only ChatGPT can ask for access, and the first ChatGPT connection you log in to becomes the only
  one accepted. Anyone else who points their ChatGPT at your server is refused. Until that first login, do not log in
  through a link you did not start yourself.
- **Little to steal.** OAuth tokens are stored as hashes. The mail password is stored on your server, readable only
  by the service user. Use a client-specific password so you can revoke it separately.
- **Quiet logs.** The audit log records tool, folder, message ID and the recipients of drafts and sent mail. It never
  records subjects, bodies or search text. Subjects and senders fetched for a search are kept in memory to speed up
  the next one, and are not written to disk.

## What it does not protect against

- **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
- **Prompt injection.** A message can contain instructions aimed at the model. This server limits what it can do
  *here*, not what ChatGPT can do with its other tools. If your inbox receives sign-in codes or password resets,
  consider a folder limit. If you set up sending, such a message could also make ChatGPT send mail. To limit who it
  can write to, set `send_to`.
- **A dot that works alone.** With [instant notifications](new-mail.md#instant-notifications), any message can wake
  your dot while you are away, and its sender and subject go to OpenAI at once. Let it report to you rather than act.

## Login password and verification code

The login page asks for two things. Neither is your mail password.

| Field | Where it comes from |
| --- | --- |
| Login password | You chose it during installation. At least 12 characters |
| Verification code | The 6 digits in your authenticator app. They change every 30 seconds (TOTP) |

**Set up the app.** During installation, the line `Authenticator app key (time-based, 6 digits)` shows a key once. In
your authenticator app, add an account by hand, with any name, paste the key and choose *time-based*. Any app that
supports TOTP works. Do not paste the key into a chat.

**The code is refused?**

- Each code works only once. Wait for the next one.
- The clocks of your phone and your server must be right. `timedatectl` shows the one of the server.
- After 5 wrong attempts within 15 minutes, the login is locked until 15 minutes have passed since the first of them.

**Lost the password or the app?** Set both anew on the server:

```bash
sudo rm /var/lib/mail-mcp/credentials.json   # holds only the login password (hashed) and the key
sudo mail-mcp-admin init                     # asks for a new password and shows a new key
sudo systemctl restart mail-mcp
```

ChatGPT stays connected, and your mailbox settings stay as they are. If someone else may have seen the password or the
key, also run `sudo mail-mcp-admin revoke` and connect ChatGPT again.

## No independent audit

The login page and token storage are this project's own code, built on the MCP SDK. Automated tests cover them, but they
have had no independent audit.
