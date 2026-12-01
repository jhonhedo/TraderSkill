---
name: fx-exit
description: >
  Exit Planner for FX/Crypto (XAUUSD, BTCUSD) via MetaTrader 5.
  Sets your stop-loss and take-profit before you enter so you know exactly
  when to get out. Reads the entry from fx-entry (trader/entry.json) or
  flags you supply, places the stop at the opening-range midpoint by default
  (or range-low, a pip count, a fixed price, or a multiple of ATR14 fetched
  from MT5 M5 bars), rounds to the pip, and sets the target at 2R.
  Refuses a stop at or above entry, a target at or below entry, or a risk
  tighter than 2 pips. Writes trader/plan.json for fx-budget and fx-risk.
  Long side only. Works with XAUUSD (pip=0.01, $1000/lot) and BTCUSD
  (pip=1.0, $1/lot). Connects to MT5 for ATR and live pip-value when available.

use_when:
  - "set my stop"
  - "where's my stop"
  - "plan the exit"
  - "stop loss gold"
  - "what's my R"
  - "set stop and target"
  - "exit plan"
  - "stop loss XAUUSD"
  - "stop loss BTCUSD"
  - "plan the trade"
---

# fx-exit — Exit Planner

## Overview

`exit.py` is a command-line exit planner for **XAUUSD** and **BTCUSD** day trades.
It reads the active entry from `trader/entry.json` (written by `fx-entry`),
calculates stop and target, validates the trade, and optionally writes
`trader/plan.json` for downstream sizing and risk tools.

## Usage

```
python skills/fx-exit/exit.py plan  [options]
python skills/fx-exit/exit.py show
```

### `plan` flags

| Flag | Default | Description |
|------|---------|-------------|
| `--stop or-mid\|or-low\|pips:N\|price:X\|atr:K` | `or-mid` | Stop rule |
| `--target 2R\|1R\|1.5R\|rr:X\|price:X` | `2R` | Target rule |
| `--flat-by HH:MM` | config or `17:00` | Flatten time (local) |
| `--symbol SYM` | from entry.json | Symbol override |
| `--entry PRICE` | from entry.json | Entry price override |
| `--or-high PRICE` | from entry.json | Opening-range high override |
| `--or-low PRICE` | from entry.json | Opening-range low override |
| `--session london\|ny\|asia` | from entry.json | Session override |
| `--write` | off | Write trader/plan.json |
| `--json` | off | Print output as JSON |

### `show`

Prints the current `trader/plan.json` in human-readable form.

## Stop Rules

- **or-mid** — `(or_high + or_low) / 2` rounded down to pip
- **or-low** — `or_low` rounded down to pip
- **pips:N** — `entry − N × pip_size`
- **price:X** — fixed price (must be below entry)
- **atr:K** — `entry − K × ATR14` (fetches M5 bars from MT5)

## Refusal Conditions

The script exits with code 1 if:
- Stop ≥ entry
- Target ≤ entry
- Risk < 2 pips (too tight for spread)
- Short trade detected

## Pip Sizes

| Symbol | Pip Size | Pip Value / Lot |
|--------|----------|-----------------|
| XAUUSD | 0.01 | \$1000 |
| BTCUSD | 1.0 | \$1.00 |

## Output Files

- **trader/plan.json** — written when `--write` is passed
