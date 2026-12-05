---
name: in-backtest
description: >-
  Backtests the NIFTY / BANKNIFTY 09:15 IST opening-range breakout on past
  5-minute bars with the same rules as the live in-* skills (entry, or-mid stop,
  2R target, 15:15 flat-by, lot sizing), and optionally compares 32 stop /
  target / direction variants. Saves downloaded bars so the history grows past
  Yahoo's ~60-day limit. Exports trades.json and grid.json for the dashboard.
  Use when the user says "backtest nifty", "test the strategy", "how did the
  ORB do", "try a 3R target", "compare stop rules", or "update the dashboard".
argument-hint: "[--stop or-mid|or-opposite|points:N] [--target 2R] [--long-only] [--grid] [--export-dir DIR]"
---

# in-backtest

```bash
py "${SKILL_DIR}/backtest.py"                          # live rules, both indexes
py "${SKILL_DIR}/backtest.py" --target 3R --long-only  # try a variant
py "${SKILL_DIR}/backtest.py" --grid                   # also rank 32 variants
py "${SKILL_DIR}/backtest.py" --grid --export-dir OUT  # files for the dashboard
py "${SKILL_DIR}/backtest.py" --offline                # saved history only
```

- R = profit or loss divided by the planned risk (entry to stop).
- 1 point of slippage on entry and on stop / flat-by exits. No brokerage or taxes.
- If a bar touches both stop and target, the stop counts first.
- History is saved in `trader/india/state/history/`. Run this every few weeks to keep growing it.
- Dashboard: "NIFTY / BANKNIFTY ORB backtest" artifact. To refresh it, export and replace its
  `trades.json` and `grid.json` files.
