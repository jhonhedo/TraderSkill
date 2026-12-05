---
name: in-scanner
description: >-
  Indian market chart scanner for NIFTY 50 and BANKNIFTY (paper trading,
  Upstox intraday and Yahoo daily data). Daily setups: 20-day closing-high breakout, bull flag,
  reclaimed MA20, oversold (RSI<30), oversold bounce, plus gap %. ORB mode
  checks the 09:15 IST opening-range breakout. Writes trader/india/watchlist.json
  for in-entry. Use when the user says "scan nifty", "scan banknifty",
  "indian market setups", "nifty ORB", "what is nifty doing", or at the start
  of an Indian trading day.
argument-hint: "[daily | orb] [--symbols NIFTY,BANKNIFTY] [--date YYYY-MM-DD] [--write]"
---

# in-scanner

ORB mode uses Upstox 5-minute candles (no login needed) with Yahoo as a fallback; daily mode
uses Yahoo daily bars for NIFTY (`^NSEI`) and BANKNIFTY (`^NSEBANK`).
No broker or API key needed. All times are IST.

```bash
py "${SKILL_DIR}/scan.py" daily --write          # D1 setups -> trader/india/watchlist.json
py "${SKILL_DIR}/scan.py" orb                    # today's 09:15 opening-range breakout
py "${SKILL_DIR}/scan.py" orb --date 2026-11-30  # replay a recent day (last 5 sessions)
```

## Steps
1. Run `scan.py daily` before 09:15 IST.
2. Run `scan.py orb` after 09:30 IST, once the 15-minute range (09:15-09:30) has formed.
3. Hand the symbol to /in-entry.
