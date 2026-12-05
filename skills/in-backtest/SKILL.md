---
name: in-backtest
description: >-
  Backtests the NIFTY / BANKNIFTY 09:15 IST opening-range breakout on past
  5-minute bars with the same rules as the live in-* skills (entry, or-mid stop,
  2R target, 15:15 flat-by, lot sizing), and optionally compares 32 stop /
  target / direction variants. Uses Upstox 5-minute history from January 2022
  (cached per month, no login), or Yahoo's last ~60 days with --source yahoo.
  Exports trades.json and grid.json for the dashboard.
  Use when the user says "backtest nifty", "test the strategy", "how did the
  ORB do", "try a 3R target", "compare stop rules", or "update the dashboard".
argument-hint: "[--source upstox|yahoo] [--from YYYY-MM-DD] [--stop or-mid|or-opposite|points:N] [--target 2R] [--long-only] [--grid] [--export-dir DIR]"
---

# in-backtest

```bash
py "${SKILL_DIR}/backtest.py"                          # live rules, both indexes, since 2022
py "${SKILL_DIR}/backtest.py" --from 2025-01-01        # a shorter window
py "${SKILL_DIR}/backtest.py" --target 3R --long-only  # try a variant
py "${SKILL_DIR}/backtest.py" --grid                   # also rank 32 variants
py "${SKILL_DIR}/backtest.py" --grid --export-dir OUT  # files for the dashboard
py "${SKILL_DIR}/backtest.py" --offline                # saved history only
```

- R = profit or loss divided by the planned risk (entry to stop).
- 1 point of slippage on entry and on stop / flat-by exits. No brokerage or taxes.
- If a bar touches both stop and target, the stop counts first.
- Upstox months are saved in `trader/india/state/history/upstox/`; only the current month is re-downloaded.
- The first full run downloads about 120 month-files and takes about 2 minutes.
- Dashboard: "NIFTY / BANKNIFTY ORB backtest" artifact. To refresh it, export and replace its
  `trades.json` and `grid.json` files.

## Filter study (`filters.py`)

```bash
py "${SKILL_DIR}/filters.py"                                   # or-mid stop, 2R
py "${SKILL_DIR}/filters.py" --stop or-opposite --target 2R
py "${SKILL_DIR}/filters.py" --split 2025-01-01 --export filters.json
```

- Uses the saved Upstox history only (run `backtest.py` once first).
- Tests narrow / wide opening range, with-the-trend (20-day average), entries by 10:30 / 11:00,
  skip gaps over 0.5%, and combinations. Thresholds come from the in-sample years only
  (before `--split`); results are reported in-sample and out-of-sample.
- Results are shown before and after modelled costs (brokerage, STT, exchange, SEBI, stamp, GST;
  rates in `COSTS`, check them against your broker). With the or-mid stop, costs average about
  0.125R per trade.
- Result on 2022 – Dec 2026 data: no filter is positive after costs in either period.
- `allow_long: false` in config turns off long breakouts (used by the trend filter).

## Daily trend breakout (`trend.py`)

```bash
py "${SKILL_DIR}/trend.py"                                # 16 rules, in-sample 2005-2015, out-of-sample 2016+
py "${SKILL_DIR}/trend.py" --entry 20 --exit 10           # one rule
py "${SKILL_DIR}/trend.py" --entry 20 --exit 10 --both    # with shorts
py "${SKILL_DIR}/trend.py" --export-dir OUT               # trend_grid.json, trend_trades.json for the dashboard
```

- Buy on a daily close above the highest high of the previous N days; exit on a close below the
  lowest low of the previous M days (shorts mirror this with `--both`). Fills at the close plus 0.02%.
- R = entry minus the exit level on the entry day.
- Costs: the filters.py charges per round trip, plus one more round trip per monthly expiry held
  (rolling), plus 5.5% a year carry (longs pay, shorts earn), because the test uses the index, not futures.
- The rule with the best in-sample t-statistic is marked; its out-of-sample result is the honest one.
- Upstox daily candles from 2000 are cached in `trader/india/state/history/upstox_daily/`.
