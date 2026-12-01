---
name: fx-timemachine
description: >
  Backtests an XAUUSD or BTCUSD Opening Range Breakout (ORB) plan on 60 days
  of real MetaTrader5 M5 history, then runs 10,000 Monte Carlo simulations
  drawn from the actual bar-by-bar return distribution to estimate the
  probability of hitting target vs stop. Reads trader/plan.json written by
  fx-exit. Use when the user says "run the time machine", "what are the odds",
  "backtest this setup", "simulate", "monte carlo", "how often does gold hit
  the target", or after fx-exit writes a plan and before fx-budget sizes the
  position.
triggers:
  - run the time machine
  - what are the odds
  - backtest
  - simulate
  - monte carlo
  - how often does gold hit the target
  - replay this trade
  - historical win rate
  - how often does it work
---

# fx-timemachine

Backtests the current XAUUSD/BTCUSD trade plan on real MetaTrader5 history
and runs 10,000 Monte Carlo simulations to estimate your actual edge.

## What it does

1. **Reads** `trader/plan.json` (written by `fx-exit`): symbol, entry, stop,
   target, stop_pips, risk_pips, reward_risk, session, or_minutes, setup.

2. **Connects to MetaTrader5** and fetches 60 days of M5 (5-minute) bars
   via `mt5.copy_rates_from_pos()`.

3. **Historical replay** — for each past session (same session type as the
   plan, e.g. NY open = 13:00 UTC):
   - Builds the Opening Range from the first `or_minutes` of M5 bars.
   - Checks if any post-range bar closed above the range high (entry trigger).
   - If triggered, walks bars forward: first to touch stop or target wins.
   - Records: target hit, stop hit, or flat at session close.

4. **Monte Carlo** — 10,000 simulations drawing randomly from the actual
   bar-by-bar return distribution. Reports target %, stop %, flat %, avg R.

5. **Verdict** logic:
   - EV > 0.3R → *Positive EV*
   - EV < 0 → *Negative EV — skip*
   - Otherwise → *Marginal — seek confirmation*

6. **Streak analysis** — worst consecutive stop streak, best target streak.

## Requirements

- MetaTrader5 terminal must be running and logged in.
- `pip install MetaTrader5`
- Symbol must be in Market Watch.
- `trader/plan.json` must exist (run `fx-exit` first).

## Usage

```bash
# Default: read plan.json, 60-day lookback, with Monte Carlo
py -3.12 skills/fx-timemachine/timemachine.py

# JSON output (for piping to fx-budget)
py -3.12 skills/fx-timemachine/timemachine.py --json

# Custom lookback, skip Monte Carlo
py -3.12 skills/fx-timemachine/timemachine.py --sessions 30 --no-monte-carlo
```

## Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--from-plan` | yes | Read `trader/plan.json` |
| `--sessions N` | 60 | Calendar days to look back |
| `--json` | off | Machine-readable JSON output |
| `--no-monte-carlo` | off | Skip 10,000 simulations |

## Output example

```
Time Machine — XAUUSD NY session ORB
Plan: entry 3921.50, stop 3910.15 (135 pips), target 3944.20 (227 pips), 2.00R

Historical replay (last 60 days, NY sessions):
  Sessions scanned:  43
  ORB triggered:     28 of 43 (65.1%)
  Of triggered sessions:
    Target hit first: 14 of 28 (50.0%)
    Stop hit first:   11 of 28 (39.3%)
    Neither (flat):    3 of 28 (10.7%)
  Average R (triggered): +0.61R

Monte Carlo (10,000 simulations):
  Target first: 48.2%
  Stop first:   41.5%
  Neither:      10.3%
  Average R: +0.58R
  Verdict: COIN FLIP — this setup triggers often but wins ~half the time.
  At 2.00R the expected value is positive if target rate > 33%.

Worst streak: 5 consecutive stops.
Best streak:  4 consecutive targets.
```

## Integration

- **Before**: run `fx-exit` to write `trader/plan.json`.
- **After**: run `fx-budget` (or `fx-risk`) to size the position.
- Use `--json` to pipe results into downstream skills.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | MT5 not running, plan.json missing, or no data |
