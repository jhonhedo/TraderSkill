"""
in-common/telegram.py
---------------------
Send Telegram messages for the in-* skills.

Reads two environment variables (never stored in the repo):
    TELEGRAM_BOT_TOKEN   from @BotFather
    TELEGRAM_CHAT_ID     your chat with the bot (see `in-alerts/telegram_setup.py chat-id`)

TELEGRAM_API_BASE can point at another server for testing.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

API = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org")


def _env(name: str) -> str | None:
    v = os.environ.get(name)
    if v:
        return v.strip()
    if os.name == "nt":  # pick up `setx` values without reopening the terminal
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return str(winreg.QueryValueEx(k, name)[0]).strip()
        except OSError:
            return None
    return None


def configured() -> bool:
    return bool(_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID"))


def call(method: str, params: dict | None = None, token: str | None = None) -> dict:
    token = token or _env("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(f"{API}/bot{token}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def send(text: str) -> bool:
    """Send a message. Returns False (and prints why) instead of raising."""
    chat = _env("TELEGRAM_CHAT_ID")
    if not configured():
        print("[telegram] not configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return False
    try:
        res = call("sendMessage", {"chat_id": chat, "text": text, "disable_web_page_preview": "true"})
        if not res.get("ok"):
            print(f"[telegram] error: {res.get('description')}")
            return False
        return True
    except Exception as e:  # network, bad token, etc.
        print(f"[telegram] send failed: {e}")
        return False
