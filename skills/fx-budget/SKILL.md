---
name: fx-budget
description: >
  Budget Manager / Position Sizer for FX/Crypto (XAUUSD, BTCUSD) via MetaTrader 5.
  Reads trader/plan.json (from fx-exit) and trader/config.json, connects to MT5
  for live account balance, equity, margin, and symbol volume constraints, then
  calculates the correct lot size bounded by four limits: max loss per trade,
  position cap, max order size, and free margin. Falls back to config budget
  when MT5 is offline. Writes trader/orders.json for fx-risk and fx-broker.

use_when:
  - "how many lots"
  - "size this trade"
  - "how much should I buy"
  - "position size"
  - "how many lots XAUUSD"
  - "lot size gold"
  - "what lot size"
  - "I have $5000"
  - "I only want to risk $50"
  - "set my rules"
  - "keep 10% cash"
---

# fx-budget — Position Sizer

## Overview

`size.py` sizes every position to your budget and your max loss per trade.
It reads the trade plan from `fx-exit` (entry, stop, target), connects to MT5
for live account data and symbol volume limits, finds the **largest lot size**
that fits inside all four limits, states which limit decided, and writes one
bracket order to `trader/orders.json`.

A stop too far away for your max loss is a plain **refusal**, not a smaller order.
Nothing is placed by this script.

## Usage

```
python skills/fx-budget/size.py [options]
```

### Flags

| Flag | Description |
|------|-------------|
| `--write` | Write trader/orders.json |
| `--json` | Print output as JSON |
| `--no-mt5` | Force fallback mode (use config budget, no margin check) |

## Sizing Limits

All four are evaluated; the smallest result wins:

1. **max_loss** — `max_loss_per_trade_usd / (risk_pips × pip_value_per_lot)`
2. **position_cap** — bounded by `account.balance × max_position_pct / 100`
3. **max_order** — `max_order_usd / (entry × lot_unit)`
4. **margin** — `account.margin_free × 0.9 / margin_per_lot` (via `mt5.order_calc_margin`)

Volume is rounded **down** to `volume_step` precision and clamped to
`volume_min … volume_max`.

## MT5 Fallback

When MT5 is not running (`--no-mt5` or connection failure), sizing uses
`config["budget"]` as the available capital. Spread and margin checks are
skipped. A warning is printed.

## Output Files

- **trader/orders.json** — written when `--write` is passed
