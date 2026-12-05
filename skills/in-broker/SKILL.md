---
name: in-broker
description: >-
  Paper broker for NIFTY / BANKNIFTY. Never sends a real order. Three gates
  before a simulated fill: (1) an in-risk PASS for this exact order today,
  (2) the user's explicit "yes" in chat, recorded with approve, (3) the market
  is open and the live price is still between stop and target. Fills at the
  latest 1-minute Upstox price (Yahoo fallback) plus slippage; `mark` then closes positions at stop, target
  or flat-by time and records rupee P&L in trader/india/portfolio.json. Use when
  the user says "place the nifty trade", "buy nifty", "paper trade banknifty",
  "close my nifty position", "nifty P&L", or after in-risk passes.
argument-hint: "[show | approve | fill | mark | close | positions | log]"
---

# in-broker

```bash
py "${SKILL_DIR}/paper.py" show                              # pending orders and gate status
py "${SKILL_DIR}/paper.py" approve --index 1 --reply "yes"   # ONLY with the user's own reply
py "${SKILL_DIR}/paper.py" fill                              # simulated fill
py "${SKILL_DIR}/paper.py" fill --dry-run
py "${SKILL_DIR}/paper.py" mark                              # stop / target / flat-by check
py "${SKILL_DIR}/paper.py" close --symbol NIFTY              # manual exit at last price
py "${SKILL_DIR}/paper.py" positions                         # positions and realised P&L
py "${SKILL_DIR}/paper.py" log
```

## Rules
- Never run `approve` unless the user typed a yes for that order in chat.
- If a stop and a target are both touched inside one 5-minute bar, `mark`
  assumes the stop was hit first.
- Run `mark` during the session and once after `flat_by` (15:15 IST).
- Fills use today's 1-minute bars, so `--now` replays only work for the current day.
