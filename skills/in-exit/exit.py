"""
in-exit/exit.py
---------------
Exit planner for NIFTY / BANKNIFTY ORB trades. Sets the stop and target
before entry and writes trader/india/plan.json for in-budget and in-risk.

Usage:
    py exit.py plan [--stop or-mid|or-opposite|points:N|price:X]
                    [--target 2R|rr:X|price:X] [--flat-by HH:MM] [--write]
    py exit.py show
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402


def fail(msg: str) -> int:
    print(f"REFUSED: {msg}")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY exit planner")
    ap.add_argument("cmd", choices=["plan", "show"])
    ap.add_argument("--stop", default="or-mid")
    ap.add_argument("--target", default="2R")
    ap.add_argument("--flat-by")
    ap.add_argument("--symbol")
    ap.add_argument("--side", choices=["buy", "sell"])
    ap.add_argument("--entry", type=float)
    ap.add_argument("--or-high", type=float)
    ap.add_argument("--or-low", type=float)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = nse.load_config()

    if a.cmd == "show":
        p = nse.load_json(nse.PLAN_FILE)
        if not p:
            return fail("no plan.json yet; run `exit.py plan --write`")
        print(json.dumps(p, indent=2))
        return 0

    e = nse.load_json(nse.ENTRY_FILE, {}) or {}
    sym = (a.symbol or e.get("symbol") or "").upper()
    if not sym:
        return fail("no symbol: run in-entry first or pass --symbol")
    info = nse.symbol_info(cfg, sym)
    tick, lot = info["tick"], info["lot_size"]
    side = a.side or e.get("side") or "buy"
    entry = a.entry if a.entry is not None else e.get("price")
    or_hi = a.or_high if a.or_high is not None else e.get("or_high")
    or_lo = a.or_low if a.or_low is not None else e.get("or_low")
    if entry is None:
        return fail("no entry price: run in-entry or pass --entry")
    if side == "sell" and not cfg["allow_short"]:
        return fail("shorts disabled (allow_short=false)")
    long = side == "buy"
    sgn = 1 if long else -1

    # ---- stop
    rule = a.stop
    if rule in ("or-mid", "or-opposite"):
        if or_hi is None or or_lo is None:
            return fail(f"{rule} needs the opening range (run in-entry or pass --or-high/--or-low)")
        raw = (or_hi + or_lo) / 2 if rule == "or-mid" else (or_lo if long else or_hi)
    elif rule.startswith("points:"):
        raw = entry - sgn * float(rule.split(":", 1)[1])
    elif rule.startswith("price:"):
        raw = float(rule.split(":", 1)[1])
    else:
        return fail(f"unknown stop rule {rule}")
    stop = nse.round_tick(raw, tick, "down" if long else "up")
    risk = round((entry - stop) * sgn, 2)
    if risk <= 0:
        return fail(f"stop {stop} is on the wrong side of entry {entry} for a {side}")
    if risk < cfg["min_risk_points"]:
        return fail(f"risk {risk} pts is tighter than min_risk_points {cfg['min_risk_points']}")

    # ---- target
    t = a.target
    if t.upper().endswith("R") and t[:-1].replace(".", "", 1).isdigit():
        rr = float(t[:-1])
        target = entry + sgn * rr * risk
    elif t.startswith("rr:"):
        rr = float(t[3:])
        target = entry + sgn * rr * risk
    elif t.startswith("price:"):
        target = float(t[6:])
    else:
        return fail(f"unknown target rule {t}")
    target = nse.round_tick(target, tick, "nearest")
    reward = round((target - entry) * sgn, 2)
    if reward <= 0:
        return fail(f"target {target} is on the wrong side of entry {entry}")

    plan = {
        "symbol": sym, "side": side, "setup": e.get("setup", "orb"),
        "date": e.get("date") or nse.now_ist().date().isoformat(),
        "entry": round(entry, 2), "stop": stop, "stop_rule": rule,
        "target": target, "target_rule": t,
        "risk_points": risk, "reward_points": reward,
        "reward_risk": round(reward / risk, 2),
        "lot_size": lot, "risk_inr_per_lot": round(risk * lot, 2),
        "or_high": or_hi, "or_low": or_lo,
        "flat_by": a.flat_by or cfg["flat_by"],
    }
    if a.json:
        print(json.dumps(plan, indent=2))
    else:
        print(f"{sym} {side.upper()}  entry {entry:,.2f}")
        print(f"  Stop   {stop:,.2f}  ({rule})  risk {risk:,.2f} pts = {nse.inr(risk * lot)}/lot")
        print(f"  Target {target:,.2f}  ({t})  reward {reward:,.2f} pts  = {plan['reward_risk']}R")
        print(f"  Flat by {plan['flat_by']} IST")
    if a.write:
        nse.save_json(nse.PLAN_FILE, plan)
        print(f"Wrote {nse.PLAN_FILE}  ->  next: in-budget")
    return 0


if __name__ == "__main__":
    sys.exit(main())
