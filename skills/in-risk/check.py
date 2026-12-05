"""
in-risk/check.py
----------------
Risk gate for NIFTY / BANKNIFTY paper orders. Runs every order in
trader/india/orders.json through 14 checks and prints PASS or BLOCK with a
reason. Fingerprints of passing orders go to trader/india/state/risk.json;
in-broker refuses anything without a matching PASS from today.

Usage:
    py check.py [--json] [--no-write] [--now "YYYY-MM-DD HH:MM"]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402


def fingerprint(order: dict) -> str:
    core = {k: order[k] for k in sorted(order) if k not in ("why", "plan")}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def check(order: dict, cfg: dict, pf: dict, broker: dict, now) -> list[tuple[str, bool, str]]:
    res: list[tuple[str, bool, str]] = []

    def add(name, ok, why=""):
        res.append((name, ok, why))

    day = now.date().isoformat()
    need = ["symbol", "side", "lots", "qty", "sl", "tp", "entry_ref"]
    missing = [k for k in need if order.get(k) in (None, "")]
    add("format", not missing, f"missing {missing}" if missing else "")
    if missing:
        return res

    sym, side = order["symbol"].upper(), order["side"]
    lots, entry, sl, tp = int(order["lots"]), float(order["entry_ref"]), float(order["sl"]), float(order["tp"])
    info = cfg["symbols"].get(sym)
    add("asset", info is not None and sym not in cfg.get("blocked", []),
        "" if info and sym not in cfg.get("blocked", []) else f"{sym} not tradable")
    if not info:
        return res
    lot = info["lot_size"]

    is_open, why = nse.market_status(now, cfg)
    add("market_open", is_open, "" if is_open else why)

    t = now.time()
    lo, hi = nse.parse_hhmm(cfg["no_entries_before"]), nse.parse_hhmm(cfg["no_entries_after"])
    add("session_window", lo <= t <= hi,
        "" if lo <= t <= hi else f"{t:%H:%M} IST outside {lo:%H:%M}-{hi:%H:%M}")

    add("require_stop", bool(sl) or not cfg["require_stop"], "" if sl else "no stop loss")
    add("short_allowed", side == "buy" or cfg["allow_short"], "" if side == "buy" or cfg["allow_short"] else "shorts disabled")

    sgn = 1 if side == "buy" else -1
    ok_sides = (entry - sl) * sgn > 0 and (tp - entry) * sgn > 0
    add("stop_side", ok_sides, "" if ok_sides else f"sl {sl} / tp {tp} wrong side of {entry} for {side}")

    ok_lots = 1 <= lots <= cfg["max_lots"] and order["qty"] == lots * lot
    add("lots", ok_lots, "" if ok_lots else f"{lots} lots / qty {order['qty']} (max {cfg['max_lots']}, lot {lot})")

    risk_pts = abs(entry - sl)
    loss = risk_pts * lot * lots
    add("loss", loss <= cfg["max_loss_per_trade_inr"],
        f"{nse.inr(loss)} > {nse.inr(cfg['max_loss_per_trade_inr'])}" if loss > cfg["max_loss_per_trade_inr"] else f"{nse.inr(loss)} at stop")

    rr = abs(tp - entry) / risk_pts if risk_pts else 0
    add("reward_risk", rr >= cfg["min_reward_risk"],
        f"{rr:.2f}R < {cfg['min_reward_risk']}R" if rr < cfg["min_reward_risk"] else f"{rr:.2f}R")

    closed_today = [p for p in pf.get("positions", [])
                    if p.get("status") == "closed" and str(p.get("closed_at", ""))[:10] == day]
    realized = sum(min(p.get("pnl_inr", 0), 0) for p in closed_today)
    worst = -realized + loss
    add("daily_loss", worst <= cfg["max_daily_loss_inr"],
        f"today's losses {nse.inr(-realized)} + {nse.inr(loss)} > {nse.inr(cfg['max_daily_loss_inr'])}"
        if worst > cfg["max_daily_loss_inr"] else "")

    fills_today = [x for x in broker.get("trades", []) if x.get("status") == "filled" and x.get("date") == day]
    add("trades", len(fills_today) < cfg["max_trades_per_day"],
        f"{len(fills_today)} trades today (max {cfg['max_trades_per_day']})"
        if len(fills_today) >= cfg["max_trades_per_day"] else "")

    dup = any(x.get("symbol") == sym and x.get("side") == side for x in fills_today)
    add("duplicate", not dup, f"already traded {sym} {side} today" if dup else "")

    holding = any(p.get("symbol") == sym and p.get("status") == "open" for p in pf.get("positions", []))
    add("open_position", not holding, f"{sym} position already open" if holding else "")
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY risk gate")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--now", help="pin IST time 'YYYY-MM-DD HH:MM' (testing only; not written)")
    a = ap.parse_args()
    cfg = nse.load_config()
    orders = nse.load_json(nse.ORDERS_FILE, []) or []
    if not orders:
        print("No orders in trader/india/orders.json; run in-budget --write first.")
        return 1
    pf = nse.load_json(nse.PORTFOLIO_FILE, {"positions": []}) or {"positions": []}
    broker = nse.load_json(nse.BROKER_FILE, {"trades": []}) or {"trades": []}
    now = nse.now_ist(a.now)
    day = now.date().isoformat()

    verdicts, all_pass = [], True
    for i, o in enumerate(orders, 1):
        res = check(o, cfg, pf, broker, now)
        ok = all(r[1] for r in res)
        all_pass &= ok
        fp = fingerprint(o)
        verdicts.append({"index": i, "fingerprint": fp, "symbol": o.get("symbol"), "side": o.get("side"),
                         "lots": o.get("lots"), "verdict": "PASS" if ok else "BLOCK",
                         "reasons": [f"{n}: {w}" for n, k, w in res if not k]})
        if not a.json:
            print(f"Order {i}: {o.get('symbol')} {str(o.get('side')).upper()} {o.get('lots')} lot(s)  "
                  f"sl {o.get('sl')} tp {o.get('tp')}   @ {now:%Y-%m-%d %H:%M} IST")
            for n, k, w in res:
                print(f"  {'PASS ' if k else 'BLOCK'} {n:<15} {w}")
            print(f"  => {'PASS' if ok else 'BLOCK'}  fingerprint {fp}\n")

    if a.json:
        print(json.dumps(verdicts, indent=2))
    if not a.no_write and (not a.now or os.environ.get("SM_INDIA_DIR")):
        state = nse.load_json(nse.RISK_FILE, {}) or {}
        passes = [p for p in state.get("passes", []) if p.get("date") == day]
        passes += [{"date": day, "fingerprint": v["fingerprint"], "symbol": v["symbol"]}
                   for v in verdicts if v["verdict"] == "PASS"]
        nse.save_json(nse.RISK_FILE, {"date": day, "as_of": now.isoformat(),
                                      "verdicts": verdicts, "passes": passes})
    elif a.now and not a.no_write:
        print("(--now given: verdicts not saved, so they cannot unlock in-broker)")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
