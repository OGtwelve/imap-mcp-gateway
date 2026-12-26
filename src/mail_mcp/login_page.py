"""The page where the owner logs in and sees what ChatGPT may do. One file: no scripts, images or outside fonts."""

import html

from .config import Account, Config

_TEXT = {
    "en": {
        "title": "Connect your mailbox to ChatGPT",
        "ask": "Let ChatGPT use your mailbox?",
        "can": "If you allow it, ChatGPT can:",
        "read": "Read the mail in every folder",
        "read_some": "Read the mail in {folders}",
        "draft": "Save drafts",
        "send": "Send mail in your name",
        "send_some": "Send mail in your name to {people}",
        "cannot": "It cannot delete or move mail.",
        "cannot_send": "It cannot send, delete or move mail.",
        "openai": "The mail it reads is sent to OpenAI.",
        "password": "Login password",
        "password_hint": "The one you chose during installation, not your mail password",
        "code": "Verification code",
        "code_hint": "The 6 digits in your authenticator app",
        "allow": "Log in and allow",
        "stranger": "Not started by you in ChatGPT? Close this page.",
        "wrong": "The password or the code is not correct. Each code works once, so wait for the next one.",
        "locked_title": "Too many attempts",
        "locked": "Wait 15 minutes, then start again from ChatGPT.",
        "expired_title": "This link has expired",
        "expired": "Go back to ChatGPT and connect again.",
        "and": ", ",
        "gap": " ",
    },
    "zh-CN": {
        "title": "把邮箱连接到 ChatGPT",
        "ask": "允许 ChatGPT 使用你的邮箱？",
        "can": "允许后，ChatGPT 可以：",
        "read": "读取所有文件夹里的邮件",
        "read_some": "读取这些文件夹里的邮件：{folders}",
        "draft": "保存草稿",
        "send": "用你的名义发送邮件",
        "send_some": "用你的名义发送邮件，只能发给：{people}",
        "cannot": "它不能删除或移动邮件。",
        "cannot_send": "它不能发送、删除或移动邮件。",
        "openai": "它读到的邮件内容会发送给 OpenAI。",
        "password": "登录密码",
        "password_hint": "安装时设置的密码，不是邮箱密码",
        "code": "动态验证码",
        "code_hint": "身份验证器 App 里的 6 位数字",
        "allow": "登录并允许",
        "stranger": "不是你自己在 ChatGPT 里发起的？请关闭此页。",
        "wrong": "密码或验证码不正确。每个验证码只能用一次，请等下一个再试。",
        "locked_title": "尝试次数过多",
        "locked": "请等 15 分钟，再回到 ChatGPT 重新连接。",
        "expired_title": "链接已失效",
        "expired": "请回到 ChatGPT 重新连接。",
        "and": "、",
        "gap": "",
    },
}

_STYLE = """
:root{color-scheme:light dark;--page:#e9edf3;--panel:#f3f6fa;--card:#fff;--ink:#15202e;--soft:#566173;--line:#858fa0;
--accent:#1d4fd7;--on-accent:#fff;--bad:#b3261e;--bad-bg:#fdeeec}
@media (prefers-color-scheme:dark){:root{--page:#10141b;--panel:#232b37;--card:#1a202a;--ink:#e8ecf2;--soft:#a3adbc;
--line:#707b8c;--accent:#8fb0ff;--on-accent:#0d1a38;--bad:#ffb4ab;--bad-bg:#3b1d1b}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:1.5rem 1rem;background:var(--page);
color:var(--ink);font:1rem/1.6 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",
"Noto Sans CJK SC",sans-serif}
main{width:100%;max-width:27rem;padding:2rem;background:var(--card);border-radius:14px;
box-shadow:0 1px 2px #0f172a1a,0 12px 32px #0f172a14}
svg{display:block;width:2.25rem;height:2.25rem;color:var(--accent)}
h1{margin:.9rem 0 0;font-size:1.375rem;line-height:1.35;font-weight:650;text-wrap:balance}
p{margin:.5rem 0 0}
.soft{color:var(--soft);font-size:.875rem}
section{margin-top:.75rem;padding:.85rem 1rem;background:var(--panel);border-radius:10px}
h2{margin:0;font-size:1rem;font-weight:600;overflow-wrap:anywhere}
ul{margin:.35rem 0 0;padding:0;list-style:none}
li{position:relative;padding:.15rem 0 .15rem 1.6rem;overflow-wrap:anywhere}
li::before{content:"";position:absolute;left:.3rem;top:.5rem;width:.35rem;height:.7rem;
border:solid var(--accent);border-width:0 2px 2px 0;transform:rotate(45deg)}
label{display:block;margin-top:1.15rem;font-weight:600}
input{display:block;width:100%;height:2.875rem;margin-top:.35rem;padding:0 .8rem;font:inherit;color:inherit;
background:transparent;border:1px solid var(--line);border-radius:8px}
input[name=code]{font-variant-numeric:tabular-nums;letter-spacing:.25em}
input[aria-invalid]{border-color:var(--bad)}
.hint{margin-top:.3rem}
.notes{margin-top:.85rem}
.close{margin-top:.85rem;text-align:center}
button{width:100%;height:2.875rem;margin-top:1.5rem;font:inherit;font-weight:600;color:var(--on-accent);
background:var(--accent);border:0;border-radius:8px;cursor:pointer}
button:hover{filter:brightness(1.08)}
:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.error{margin-top:1.25rem;padding:.65rem .8rem;color:var(--bad);background:var(--bad-bg);border-radius:8px}
@media (max-width:30rem){body{padding:0;place-items:start stretch;background:var(--card)}
main{max-width:none;padding:1.5rem 1.25rem;border-radius:0;box-shadow:none}}
"""
_MARK = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" '
    'stroke-linecap="round" aria-hidden="true"><rect x="2.5" y="4.5" width="19" height="15" rx="2.5"/>'
    '<path d="m3.5 6.5 8.5 6.5 8.5-6.5"/></svg>'
)


def language(accept_language: str) -> str:
    return "zh-CN" if accept_language.lower().startswith("zh") else "en"


def render(config: Config, lang: str, request_id: str | None, error: str | None) -> str:
    """The login form, or only a message if there is no login to continue."""
    t = _TEXT[lang]
    if request_id is None:
        reason = error if error in {"locked", "expired"} else "expired"
        body = f"<h1>{t[f'{reason}_title']}</h1><p>{t[reason]}</p>"
    else:
        body = _form(config, t, request_id, error)
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>{t['title']}</title><style>{_STYLE}</style></head><body><main>{_MARK}{body}</main></body></html>"
    )


def _form(config: Config, t: dict[str, str], request_id: str, error: str | None) -> str:
    accounts = config.accounts.values()
    mailboxes = "".join(
        f"<section><h2>{html.escape(a.address)}</h2><ul>"
        + "".join(f"<li>{html.escape(right)}</li>" for right in _rights(a, t))
        + "</ul></section>"
        for a in accounts
    )
    cannot = t["cannot" if any(a.can_send for a in accounts) else "cannot_send"]
    problem = f'<p class="error" role="alert" id="problem">{t[error]}</p>' if error else ""
    state = 'aria-invalid="true" ' if error else ""
    return f"""<h1>{t["ask"]}</h1><p class="soft">{t["can"]}</p>
{mailboxes}
<p class="soft notes">{cannot}{t["gap"]}{t["openai"]}</p>
<form method="post" action="/login?req={html.escape(request_id, quote=True)}">{problem}
<label for="password">{t["password"]}</label>
<input id="password" name="password" type="password" autocomplete="current-password" required autofocus {state}
aria-describedby="password-hint"><p class="soft hint" id="password-hint">{t["password_hint"]}</p>
<label for="code">{t["code"]}</label>
<input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{{6}}" maxlength="6"
required {state}aria-describedby="code-hint"><p class="soft hint" id="code-hint">{t["code_hint"]}</p>
<button>{t["allow"]}</button></form>
<p class="soft close">{t["stranger"]}</p>"""


def _rights(account: Account, t: dict[str, str]) -> list[str]:
    folders, people = account.readable_folders, account.send_to
    rights = [t["read_some"].format(folders=t["and"].join(folders)) if folders else t["read"], t["draft"]]
    if account.can_send:
        rights.append(t["send_some"].format(people=t["and"].join(people)) if people else t["send"])
    return rights
