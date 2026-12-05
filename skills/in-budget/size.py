"""
in-budget/size.py
-----------------
Position sizer for NIFTY / BANKNIFTY paper trades (sized in futures lots).
Reads trader/india/plan.json + config.json + portfolio.json and picks the
largest whole number of lots inside four limits:

  1. max_loss  - floor(max_loss_per_trade_inr / (risk_points * lot_size))
  2. max_lots  - config cap
  3. margin    - free capital * (1 - cash_buffer) / (entry * lot_size * margin_pct)
  4. daily     - what is left of max_daily_loss_inr today

Zero lots is a refusal, not a smaller order. Writes trader/india/orders.json.

Usage:
    py size.py [--write] [--json]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402


def today_realized(portfolio: dict, day: str) -> float:
    return sum(p.get("pnl_inr", 0) for p in portfolio.get("positions", [])
               if p.get("status") == "closed" and str(p.get("closed_at", ""))[:10] == day)


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY lot sizer")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = nse.load_config()
    plan = nse.load_json(nse.PLAN_FILE)
    if not plan:
        print("REFUSED: no plan.json; run in-exit plan --write first")
        return 1
    pf = nse.load_json(nse.PORTFOLIO_FILE, {"positions": []}) or {"positions": []}
    lot = plan["lot_size"]
    entry, risk = plan["entry"], plan["risk_points"]
    day = nse.now_ist().date().isoformat()

    open_pos = [p for p in pf["positions"] if p.get("status") == "open"]
    used_margin = sum(p["entry"] * p["qty"] * cfg["margin_pct"] / 100 for p in open_pos)
    capital = cfg["capital_inr"] + sum(p.get("pnl_inr", 0) for p in pf["positions"]
                                       if p.get("status") == "closed")
    free = capital - used_margin
    margin_per_lot = entry * lot * cfg["margin_pct"] / 100
    loss_per_lot = risk * lot
    daily_left = cfg["max_daily_loss_inr"] + min(0.0, today_realized(pf, day))

    limits = {
        "max_loss": math.floor(cfg["max_loss_per_trade_inr"] / loss_per_lot),
        "max_lots": int(cfg["max_lots"]),
        "margin": math.floor(free * (1 - cfg["cash_buffer_pct"] / 100) / margin_per_lot),
        "daily": math.floor(max(daily_left, 0) / loss_per_lot),
    }
    binding = min(limits, key=limits.get)
    lots = max(limits[binding], 0)

    print(f"{plan['symbol']} {plan['side'].upper()}  entry {entry:,.2f}  stop {plan['stop']:,.2f}  "
          f"risk {risk:,.2f} pts x {lot} = {nse.inr(loss_per_lot)}/lot")
    for k, v in limits.items():
        print(f"  {k:<9} {v:>4} lots" + ("   <- binding" if k == binding else ""))
    print(f"  capital {nse.inr(capital)}, margin in use {nse.inr(used_margin)}, "
          f"margin/lot {nse.inr(margin_per_lot)}")

    if lots < 1:
        print(f"REFUSED: 0 lots fit ({binding}). One lot would lose {nse.inr(loss_per_lot)} at the stop; "
              f"tighten the stop or raise the limit. No order written.")
        return 1

    order = {
        "symbol": plan["symbol"], "side": plan["side"], "lots": lots,
        "qty": lots * lot, "type": "market", "entry_ref": entry,
        "sl": plan["stop"], "tp": plan["target"], "flat_by": plan["flat_by"],
        "comment": f"in-{plan['setup']}",
        "why": (f"{plan['setup']} {plan['symbol']}: {lots} lot(s) = {lots * lot} qty, "
                f"max loss {nse.inr(lots * loss_per_lot)} at stop "
                f"(limit {nse.inr(cfg['max_loss_per_trade_inr'])}), bound by {binding}"),
        "plan": plan,
    }
    print(f"ORDER: {order['why']}")
    if a.json:
        print(json.dumps(order, indent=2))
    if a.write:
        nse.save_json(nse.ORDERS_FILE, [order])
        print(f"Wrote {nse.ORDERS_FILE}  ->  next: in-risk")
    return 0


if __name__ == "__main__":
    sys.exit(main())
