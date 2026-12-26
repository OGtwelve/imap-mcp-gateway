[← README](../README.md) · [简体中文](security.zh-CN.md)

# Safety model

- **Optional folder limit.** By default every folder is readable. Set `readable_folders` to allow only some. The list
  lives in a root-owned file and cannot be changed through ChatGPT.
- **No way to delete.** There is no tool to delete or move mail, or to open attachments. Until you set up sending,
  the mail engine has draft permission only and no SMTP settings, so a bug in this layer still cannot send or delete.
- **One owner.** Login needs a password and an authenticator code.
- **One connection.** Only ChatGPT can ask for access, and the first ChatGPT connection you log in to becomes the only
  one accepted. Anyone else who points their ChatGPT at your server is refused. Until that first login, do not log in
  through a link you did not start yourself.
- **Little to steal.** OAuth tokens are stored as hashes. The mail password is stored on your server, readable only
  by the service user. Use a client-specific password so you can revoke it separately.
- **Quiet logs.** The audit log records tool, folder, message ID and the recipients of drafts and sent mail. It never
  records subjects, bodies or search text. Subjects and senders fetched for a search are kept in memory to speed up
  the next one, and are not written to disk.

What it does **not** protect against:

- **Everything ChatGPT reads is sent to OpenAI.** On personal plans, check "Improve the model for everyone" first.
- **Prompt injection.** A message can contain instructions aimed at the model. This server limits what it can do
  *here*, not what ChatGPT can do with its other tools. If your inbox receives sign-in codes or password resets,
  consider a folder limit. If you set up sending, such a message could also make ChatGPT send mail. To limit who it
  can write to, set `send_to`.

The login page and token storage are this project's own code, built on the MCP SDK. Automated tests cover them, but they
have had no independent audit.
