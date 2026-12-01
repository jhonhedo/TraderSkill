---
name: fx-alerts
description: >-
  Price Alerts & Session Watcher for XAUUSD and BTCUSD via MetaTrader 5.
  Monitors price levels, stop loss, take profit, spread spikes, and flat-by
  times using live MT5 tick bids. Automatically adds plan alerts from
  trader/plan.json and rings once per trigger. Use when the user says
  "alert me when gold hits", "watch my trade", "watch my stop", "is forex open",
  "get gold quote", "check live spread", or right after fx-exit plans a trade.
argument-hint: "[clock | add | check | quote SYMBOL | list]"
---

# fx-alerts

Price, stop, target, and session watcher for XAUUSD and BTCUSD.
Fetches live bid/ask quotes and spread directly from MetaTrader 5 terminal.

```bash
py -3.12 "${SKILL_DIR}/alerts.py" clock                      # Forex open/closed status & session clocks
py -3.12 "${SKILL_DIR}/alerts.py" add --from-plan            # adds stop, target, flat-by from plan.json
py -3.12 "${SKILL_DIR}/alerts.py" quote XAUUSD --write       # write latest MT5 tick to trader/prices.json
py -3.12 "${SKILL_DIR}/alerts.py" check                      # check all active alerts
py -3.12 "${SKILL_DIR}/alerts.py" list                       # list active alerts
```

## Features
- Direct MT5 tick integration with fallback to Yahoo Finance (`GC=F` / `BTC-USD`).
- Automatically handles Forex weekend closures (Sat 22:00 to Sun 22:00 UTC).
- Rings each alert exactly once to prevent spam.
