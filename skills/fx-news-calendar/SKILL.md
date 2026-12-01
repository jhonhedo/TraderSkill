---
name: fx-news-calendar
description: >-
  Economic Calendar Monitor for Gold (XAUUSD) and Bitcoin (BTCUSD).
  Pulls live events from ForexFactory calendar, filters for high-impact USD
  catalysts (NFP, CPI, FOMC, Fed interest rate decisions, Powell speeches)
  and crypto-specific regulatory events. Warns if an event is within 4 hours.
  Use when the user says "economic calendar", "any news events today",
  "NFP today", "Fed rate decision", "check calendar", or before entering XAUUSD.
argument-hint: "[--hours-ahead 4] [--symbol XAUUSD|BTCUSD]"
---

# fx-news-calendar

Economic calendar catalyst tracker for XAUUSD and BTCUSD.
Fetches ForexFactory weekly calendar feed and flags high-volatility events before entering trades.

```bash
py -3.12 "${SKILL_DIR}/calendar.py"                     # next 4h window for Gold & BTC
py -3.12 "${SKILL_DIR}/calendar.py" --hours-ahead 2     # next 2h window
py -3.12 "${SKILL_DIR}/calendar.py" --symbol XAUUSD     # gold only
py -3.12 "${SKILL_DIR}/calendar.py" --json
```

## Flags Checked
- **XAUUSD**: USD high-impact events (NFP, CPI, FOMC, Rate decisions, GDP, Retail Sales, Powell)
- **BTCUSD**: High-impact macro events and crypto-regulatory keywords

## Rules
- Exit code 1 when a high-impact event is inside the warning window.
- Exit code 0 when the window is clear for trading.
