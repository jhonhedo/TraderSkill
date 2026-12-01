---
name: fx-scanner
description: >-
  FX/Crypto Chart Scanner. Scans XAUUSD and BTCUSD for setups using live
  MetaTrader 5 bars: 20-day closing-high breakout, bull flag, reclaimed MA20,
  oversold (RSI<30), oversold bounce, and session opening-range breakout (ORB).
  Writes trader/watchlist.json for fx-news and fx-entry. Use when the user says
  "scan gold", "scan bitcoin", "find setups", "opening range breakout XAUUSD",
  "what is breaking out", "scan for the session", or at the start of a trade day.
argument-hint: "[daily | orb] [--symbols XAUUSD,BTCUSD] [--session london|ny|asia]"
---

# fx-scanner

Scans XAUUSD and BTCUSD for chart setups using MetaTrader 5 history bars.
MT5 terminal must be running and logged into your demo account.

SKILL_DIR is the folder containing this file.

```bash
py -3.12 "${SKILL_DIR}/scan.py" daily                      # D1 setups -> trader/watchlist.json
py -3.12 "${SKILL_DIR}/scan.py" daily --symbols XAUUSD     # gold only
py -3.12 "${SKILL_DIR}/scan.py" orb --session ny           # NY open ORB (13:00 UTC)
py -3.12 "${SKILL_DIR}/scan.py" orb --session london       # London open ORB (08:00 UTC)
```

Setups (daily): breakout_20d, bull_flag, reclaim_ma20, oversold, oversold_bounce
Setups (orb): first M5 bar closing above the session opening-range high

## Steps
1. Run `scan.py daily` before the session open.
2. Run `scan.py orb --session ny` at 13:15 UTC (after 15-min range forms).
3. Pick a symbol. Hand to /fx-news then /fx-entry.
