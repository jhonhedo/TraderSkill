---
name: in-exit
description: >-
  Exit planner for NIFTY / BANKNIFTY ORB paper trades. Sets the stop and target
  before entry: stop at the opening-range midpoint by default (or the opposite
  side of the range, N points, or a fixed price), target at 2R, rounded to the
  0.05 tick. Works for buys and sells. Refuses a stop or target on the wrong
  side, or a risk under min_risk_points. Shows rupee risk per lot. Writes
  trader/india/plan.json for in-budget. Use when the user says "set my nifty stop",
  "plan the banknifty exit", "stop loss nifty", "nifty risk reward", or after in-entry.
argument-hint: "[plan|show] [--stop or-mid|or-opposite|points:N|price:X] [--target 2R|rr:X|price:X] [--write]"
---

# in-exit

```bash
py "${SKILL_DIR}/exit.py" plan --write                    # or-mid stop, 2R target
py "${SKILL_DIR}/exit.py" plan --stop points:40 --write   # 40-point stop
py "${SKILL_DIR}/exit.py" plan --stop or-opposite --target rr:1.5 --write
py "${SKILL_DIR}/exit.py" plan --symbol NIFTY --side buy --entry 26050 --stop price:26000
py "${SKILL_DIR}/exit.py" show
```

Reads the symbol, side, entry and opening range from trader/india/entry.json; any
flag overrides them. Exits 1 with `REFUSED:` when the plan is invalid.
