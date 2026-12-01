---
name: fx-entry
description: >-
  FX Entry Timer for XAUUSD and BTCUSD. Watches 5-minute bars bar by bar via
  MetaTrader 5 and triggers the entry the moment a 5-minute bar CLOSES above
  the session opening-range high. Reports WAITING with pip distance, TRIGGERED
  with exact time and price, or EXPIRED. Writes trader/entry.json for fx-exit.
  Use when the user says "watch gold for entry", "entry signal", "time my entry",
  "has gold broken out", "watch XAUUSD", "watch BTCUSD", or after fx-scanner.
argument-hint: "[SYMBOL] [--session london|ny|asia] [--until HH:MM]"
---

# fx-entry

Entry Timer for XAUUSD and BTCUSD using MetaTrader 5 history and live bars.
Watches the opening range of London (08:00 UTC), NY (13:00 UTC), or Asia (00:00 UTC) sessions.

```bash
py -3.12 "${SKILL_DIR}/entry.py" check XAUUSD --session ny
py -3.12 "${SKILL_DIR}/entry.py" check XAUUSD --session ny --write
py -3.12 "${SKILL_DIR}/entry.py" watch XAUUSD --session ny --until 17:00 --write
py -3.12 "${SKILL_DIR}/entry.py" watchlist
```

## How it works
1. **Opening Range**: First 15 minutes of session bars (e.g. 13:00, 13:05, 13:10 for NY).
2. **Trigger**: First completed 5-minute bar to CLOSE strictly above range high.
3. On trigger with `--write`: writes `trader/entry.json` and hands off to `/fx-exit`.
