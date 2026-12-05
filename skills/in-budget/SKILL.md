---
name: in-budget
description: >-
  Position sizer for NIFTY / BANKNIFTY paper trades, sized in F&O lots
  (lot_size from trader/india/config.json). Picks the largest whole number of
  lots inside four limits: max rupee loss per trade, max lots, margin on free
  capital (margin_pct of notional, keeping cash_buffer_pct), and what is left of
  today's max daily loss. Zero lots is a refusal. Writes trader/india/orders.json
  for in-risk. Use when the user says "how many nifty lots", "size this nifty
  trade", "position size banknifty", "I want to risk 3000 rupees", or after in-exit.
argument-hint: "[--write] [--json]"
---

# in-budget

```bash
py "${SKILL_DIR}/size.py"            # show sizing and which limit binds
py "${SKILL_DIR}/size.py" --write    # write trader/india/orders.json
```

Rupee risk = risk points x lot_size x lots. Change the limits in
trader/india/config.json (`capital_inr`, `max_loss_per_trade_inr`, `max_lots`,
`margin_pct`, `cash_buffer_pct`, `max_daily_loss_inr`).

NSE revises F&O lot sizes from time to time. Check the NIFTY and BANKNIFTY
`lot_size` values against nseindia.com before trusting the rupee figures.
