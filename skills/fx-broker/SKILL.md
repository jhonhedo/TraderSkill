---
name: fx-broker
description: >-
  Order Executor for XAUUSD and BTCUSD on MetaTrader 5 demo accounts.
  Manages the three-gate safety process: (1) fx-risk PASS confirmation,
  (2) explicit user approval in chat, and (3) order submission to MT5 demo.
  Renders tickets with bracket SL/TP, logs fills, updates portfolio, and
  handles flatten / market closes. Use when the user says "place the order",
  "buy gold", "execute trade", "send to MT5", "close position", "flatten",
  or after fx-risk passes.
argument-hint: "[show | approve | flatten | log]"
---

# fx-broker

Order Executor for MetaTrader 5 demo trading.
Ensures no order reaches MT5 without passing risk rules and explicit user confirmation.

```bash
py -3.12 "${SKILL_DIR}/ticket.py" show                              # inspect pending tickets
py -3.12 "${SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"   # record user confirmation
py -3.12 "${SKILL_DIR}/mt5_order.py"                                # actually send order to MT5 demo
py -3.12 "${SKILL_DIR}/mt5_order.py" --dry-run                      # simulate without sending
py -3.12 "${SKILL_DIR}/ticket.py" flatten --symbol XAUUSD --volume 0.02
py -3.12 "${SKILL_DIR}/ticket.py" log                               # view trade log
```

## Three-Gate Safety Architecture
1. **Gate 1**: `fx-risk` must have issued a PASS fingerprint for today.
2. **Gate 2**: User must explicitly reply "yes" in chat (recorded by `ticket.py approve`).
3. **Gate 3**: Order is dispatched via `mt5_order.py` with terminal-level confirmation.
