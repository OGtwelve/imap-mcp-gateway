[← README](../README.zh-CN.md) · [English](sending.md)

# 发送邮件

填好发信服务器之后，ChatGPT 就可以用你的名义发送邮件和回复，不需要你点发送。

1. 在 `/etc/mail-mcp/config.toml` 里对应的邮箱下面（例如 `[accounts.main]`）加上：

   ```toml
   smtp_host = "smtp.example.com"
   smtp_port = 465                  # STARTTLS 用 587,目前还没实测过
   ```

2. 运行 `sudo mail-mcp-admin setup-mailbox`。它会用同一个密码再登录一次发信服务器，不会发出邮件。然后运行 `sudo systemctl restart mail-mcp`。
3. 运行 `sudo mail-mcp-admin test-send you@example.net`。这会真的发一封带小附件的测试邮件，并在已发送文件夹里找副本，可能要等一分钟。
4. 在 [chatgpt.com/plugins](https://chatgpt.com/plugins) 打开这个连接，点 **Refresh**，让 ChatGPT 看到 `send_message`。不用重新登录。

默认可以发给任何人，不限封数。下面这些都是可选的：

```toml
sender_name = "你的名字"           # 收件人看到的名字,不写就显示邮箱地址
send_to = ["example.net", "colleague@example.com"]   # 只允许发给这些域名和地址
send_limit = 50                   # 24 小时内最多几封
sent_folder = "Sent Messages"     # setup-mailbox 找不到已发送文件夹时才需要
save_sent_copy = false            # test-send 提示时才需要
```

正文是纯文本。不支持密送，也不支持换发件地址或回复地址。

应答太慢时，ChatGPT 有时会重复调用，所以同一封邮件 10 分钟内不会发第二次。如果连接恰好在关键时刻断开，会告诉 ChatGPT 结果不确定、不要重发。

发送前会不会先问你，由 ChatGPT 决定。想逐封确认的话，就不要填 `smtp_host`，自己发送草稿。要关闭发信，删掉 `smtp_host`，再做一次第 2 步。

## 附件

直接用你自己的话说就行，例如「把这个表格做成 CSV 文件，发给 colleague@example.com」或「把我刚上传的 PDF 附上」。邮件和草稿都支持，全部附件加起来不超过 10 MB。

| 文件类型 | 怎么拿到 |
| --- | --- |
| `.txt`、`.csv`、`.tsv`、`.md`、`.json`、`.xml`、`.yaml`、`.ics` | ChatGPT 直接把内容写在请求里 |
| PDF、Word、Excel、PowerPoint、OpenDocument、图片、音频、`.mp4`、`.zip` | ChatGPT 给出链接，由你的服务器从 OpenAI 下载 |

有文件没拿到，就不会发信。邮件发出或草稿存好之后，服务器上的文件就会删除。

第二类取决于你的服务器的网络。2026 年 12 月在中国大陆的一台服务器上实测：

| OpenAI 的文件地址 | 连接成功次数 |
| --- | --- |
| `files.oaiusercontent.com` | 8 次成功 0 次 |
| `sdmntpr….oaiusercontent.com` | 8 次成功 4 次，网关最多会试 12 次 |
| `oaisdmntpr….blob.core.windows.net` | 16 次成功 16 次 |

用哪个地址由 ChatGPT 决定。试过之后，`sudo journalctl -u mail-mcp | grep '"event": "file"'` 会显示用的是哪个。

## 已发送邮件的副本

网关会把每封已发邮件存一份到已发送文件夹。腾讯企业邮不允许这样做，会返回 `Mail has saved by smtp!`，据反映 QQ 邮箱也一样。所以用它们的服务器发信时，网关不再存副本。至少有一次测试里，腾讯企业邮自己存了一份，但可能要一分钟以上才出现。
