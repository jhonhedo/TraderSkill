"""
in-alerts/telegram_setup.py
---------------------------
Helpers to connect the in-* skills to your Telegram.

Usage:
    py telegram_setup.py chat-id    # after you message your bot: prints your chat id
    py telegram_setup.py test       # sends a test message
    py telegram_setup.py status     # shows whether both variables are set
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402,F401  (UTF-8 console setup)
import telegram  # noqa: E402


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        tok, chat = telegram._env("TELEGRAM_BOT_TOKEN"), telegram._env("TELEGRAM_CHAT_ID")
        print(f"TELEGRAM_BOT_TOKEN: {'set' if tok else 'MISSING'}")
        print(f"TELEGRAM_CHAT_ID:   {chat or 'MISSING'}")
        return 0 if tok and chat else 1
    if cmd == "chat-id":
        try:
            res = telegram.call("getUpdates")
        except Exception as e:
            print(f"Could not reach Telegram: {e}")
            return 1
        if not res.get("ok"):
            print(f"Telegram error: {res.get('description')}")
            return 1
        chats = {}
        for u in res.get("result", []):
            msg = u.get("message") or u.get("edited_message") or {}
            c = msg.get("chat") or {}
            if c.get("id"):
                chats[c["id"]] = c.get("first_name") or c.get("title") or c.get("username") or ""
        if not chats:
            print("No messages found. Open your bot in Telegram, press Start or send 'hi', then run this again.")
            return 1
        for cid, name in chats.items():
            print(f"chat id {cid}  ({name})")
        print("\nSave it with:  setx TELEGRAM_CHAT_ID <chat id>")
        return 0
    if cmd == "test":
        ok = telegram.send("✅ SM India alerts connected. You'll get NIFTY / BANKNIFTY ORB entries here.")
        print("Sent. Check Telegram." if ok else "Not sent.")
        return 0 if ok else 1
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
