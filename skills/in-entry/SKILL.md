---
name: in-entry
description: >-
  Entry timer for the NIFTY / BANKNIFTY 09:15 IST opening-range breakout
  (paper trading, Upstox 5-minute bars, Yahoo fallback). Triggers BUY when a completed 5-minute
  bar closes above the range high, SELL when one closes below the range low
  (if allow_short). Reports WAITING with points to each side, TRIGGERED with
  time and price, or EXPIRED after 14:30 IST. Writes trader/india/entry.json for
  in-exit. Use when the user says "watch nifty for entry", "has nifty broken out",
  "banknifty entry signal", "time my nifty entry", or after in-scanner.
argument-hint: "[check|watch|watchlist] [NIFTY|BANKNIFTY] [--date YYYY-MM-DD] [--write]"
---

# in-entry

```bash
py "${SKILL_DIR}/entry.py" check NIFTY                    # status right now
py "${SKILL_DIR}/entry.py" check NIFTY --write            # on trigger, write entry.json
py "${SKILL_DIR}/entry.py" watch --write                  # NIFTY + BANKNIFTY, poll every 60s until 14:30
py "${SKILL_DIR}/entry.py" watch NIFTY --write --notify   # also send Telegram alerts (see in-alerts)
py "${SKILL_DIR}/entry.py" check NIFTY --date 2026-11-26  # replay a recent day
py "${SKILL_DIR}/entry.py" watchlist                      # every symbol in watchlist.json
```

## Rules (from trader/india/config.json)
- Opening range: the first `or_minutes` (15) of bars from 09:15 IST.
- Entries only between `no_entries_before` (09:30) and `no_entries_after` (14:30).
- Only completed bars count; the bar still forming is ignored.
- Exit code 0 on TRIGGERED, 1 otherwise. Then run /in-exit.
