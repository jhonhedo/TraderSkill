---
name: fx-risk
description: >
  Risk Manager for FX/Crypto (XAUUSD, BTCUSD) via MetaTrader 5.
  Checks every order in trader/orders.json against 13 sequential rules before
  any order can reach the broker. Connects to MT5 for live spread, account info,
  and market-open status. Writes fingerprints of passed orders to
  trader/state/risk.json. Prints PASS or BLOCK with a reason for every check.
  Works offline (MT5 down) with reduced checks.

use_when:
  - "check my order"
  - "is this safe"
  - "risk check"
  - "does this break my rules"
  - "can I take this trade"
  - "how much have I risked today"
  - "run risk check"
  - "validate order"
---

# fx-risk — Risk Manager

## Overview

`check.py` is the gatekeeper that checks every order against your trading rules
before anything reaches the broker. It prints **PASS** or **BLOCK** for each of
13 sequential checks and writes fingerprints of approved orders so `fx-broker`
can confirm they were vetted.

## Usage

```
python skills/fx-risk/check.py [options]
```

### Flags

| Flag | Description |
|------|-------------|
| `--json` | Print output as JSON |
| `--no-write` | Skip writing trader/state/risk.json |
| `--now "YYYY-MM-DD HH:MM"` | Pin UTC time (for backtesting / debugging) |

## Checks (in order)

| # | Check | Blocks when |
|---|-------|-------------|
| 1 | format | Missing symbol / action / volume / sl / tp |
| 2 | asset | Symbol not in config["symbols"] |
| 3 | market_open | Forex weekend (Sat 22:00 – Sun 22:00 UTC); BTC never closed |
| 4 | session_window | Outside no_entries_before … no_entries_after (UTC) |
| 5 | require_stop | No SL while config require_stop=true |
| 6 | spread | Live spread > max_spread_pips[symbol] |
| 7 | stop_side | SL ≥ entry for buy; SL ≤ entry for sell |
| 8 | lot_size | Volume outside volume_min…volume_max or not a valid step |
| 9 | loss | volume × risk_pips × pip_value > max_loss_per_trade_usd |
| 10 | reward_risk | (tp−entry)/(entry−sl) < min_reward_risk (buy) |
| 11 | daily_loss | Today's placed losses + this one > max_daily_loss_usd |
| 12 | trades | Today's entry count ≥ max_trades_per_day |
| 13 | duplicate | Same symbol+action already placed today |

Exits are **never blocked** by daily limits (checks 11–13 skip closing orders).

## MT5 Offline Mode

When MT5 is not reachable, checks 3 (market_open) and 6 (spread) are skipped
with a printed warning: `"MT5 offline: spread check skipped"`.

## Output Files

- **trader/state/risk.json** — SHA-256 fingerprints of passed orders + date
