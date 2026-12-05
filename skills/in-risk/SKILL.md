---
name: in-risk
description: >-
  Risk gate for NIFTY / BANKNIFTY paper orders. Runs every order in
  trader/india/orders.json through 14 checks (format, asset, NSE market open,
  entry window, stop required, shorts allowed, stop/target side, lots, rupee
  loss, reward:risk, daily loss, trades per day, duplicate, already holding) and
  prints PASS or BLOCK with reasons. Saves PASS fingerprints to
  trader/india/state/risk.json; in-broker will not fill without one. Use when the
  user says "check my nifty order", "risk check banknifty", "can I take this
  nifty trade", or after in-budget.
argument-hint: "[--json] [--no-write] [--now 'YYYY-MM-DD HH:MM']"
---

# in-risk

```bash
py "${SKILL_DIR}/check.py"                           # check, save PASS fingerprints
py "${SKILL_DIR}/check.py" --no-write --json
py "${SKILL_DIR}/check.py" --now "2026-12-01 10:00"  # what-if at a pinned IST time (not saved)
```

Market hours: Mon-Fri 09:15-15:30 IST, minus the dates in config `holidays`
(add NSE holidays there as YYYY-MM-DD). Exit code 0 only if every order passes.
