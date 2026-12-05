---
name: in-alerts
description: >-
  Telegram phone alerts for the NIFTY / BANKNIFTY opening-range breakout, run
  from this PC by Windows Task Scheduler every weekday. Sends a "watching"
  message at the start, a trigger alert with the or-mid stop, 2R target and lot
  size, and a summary at 14:30 IST. Alerts only: nothing is approved or placed.
  Use when the user says "telegram alert", "phone alert for nifty", "alert me
  when nifty triggers", "set up nifty notifications", "test telegram", or
  "stop the alerts".
argument-hint: "[status | chat-id | test]"
---

# in-alerts

Phone alerts for in-entry through a Telegram bot. The bot token and chat id
live in Windows user environment variables, never in the repo.

## One-time setup (the user does steps 1-3; never handle the token yourself)
1. In Telegram, message **@BotFather**, send `/newbot`, copy the token.
2. Open the new bot, press **Start**, send "hi".
3. In a terminal: `setx TELEGRAM_BOT_TOKEN "<token>"`
4. `py "${SKILL_DIR}/telegram_setup.py" chat-id`, then `setx TELEGRAM_CHAT_ID <id>`
5. `py "${SKILL_DIR}/telegram_setup.py" test` (a message should arrive)
6. Schedule it: `powershell -ExecutionPolicy Bypass -File "${SKILL_DIR}/install_task.ps1"`

```bash
py "${SKILL_DIR}/telegram_setup.py" status     # are both variables set?
py "${SKILL_DIR}/telegram_setup.py" test       # send a test message
powershell -ExecutionPolicy Bypass -File "${SKILL_DIR}/install_task.ps1" -Remove   # stop alerts
```

## How it runs
- Task "SM India ORB alerts" starts `run_watch.cmd` Mon-Fri at 09:12 (PC time, IST).
- That runs `in-entry/entry.py watch --notify --write` until 14:30 IST.
- Each message is sent once per day, even if the watch is restarted.
- Log: `trader/india/state/watch.log`.
- The PC must be on (sleep is OK: the task wakes it) and you must be signed in to Windows.
