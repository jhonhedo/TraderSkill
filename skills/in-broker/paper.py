"""
in-broker/paper.py
------------------
Paper broker for NIFTY / BANKNIFTY. No real orders are ever sent anywhere.

Three gates before a simulated fill:
  1. in-risk wrote a PASS for this exact order (fingerprint) today
  2. the user said "yes" in chat, recorded with `approve`
  3. `fill` re-checks the market is open and the live price is still
     between stop and target, then fills at last price +/- slippage

Usage:
    py paper.py show
    py paper.py approve --index 1 --reply "yes"
    py paper.py fill [--index 1] [--dry-run]
    py paper.py mark              # hit stop/target/flat-by? close it
    py paper.py close --symbol NIFTY
    py paper.py positions
    py paper.py log
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-risk"))
import nse  # noqa: E402
from check import fingerprint  # noqa: E402


def load_all():
    cfg = nse.load_config()
    orders = nse.load_json(nse.ORDERS_FILE, []) or []
    risk = nse.load_json(nse.RISK_FILE, {}) or {}
    broker = nse.load_json(nse.BROKER_FILE, {"trades": []}) or {"trades": []}
    pf = nse.load_json(nse.PORTFOLIO_FILE, {"positions": []}) or {"positions": []}
    return cfg, orders, risk, broker, pf


def passed(risk: dict, fp: str, day: str) -> bool:
    return any(p.get("fingerprint") == fp and p.get("date") == day for p in risk.get("passes", []))


def approval(broker: dict, fp: str, day: str):
    """'filled', 'approved' or None for this order fingerprint today."""
    mine = [t for t in broker["trades"] if t.get("fingerprint") == fp and t.get("date") == day]
    if any(t["status"] == "filled" for t in mine):
        return "filled"
    if any(t["status"] == "approved" for t in mine):
        return "approved"
    return None


def pick(orders, index):
    if not 1 <= index <= len(orders):
        raise SystemExit(f"No order #{index} (have {len(orders)})")
    return orders[index - 1]


def close_position(p: dict, price: float, reason: str, when: datetime) -> None:
    sgn = 1 if p["side"] == "buy" else -1
    p.update(status="closed", exit_price=round(price, 2), exit_reason=reason,
             closed_at=when.isoformat(),
             pnl_points=round((price - p["entry"]) * sgn, 2),
             pnl_inr=round((price - p["entry"]) * sgn * p["qty"], 2))
    print(f"CLOSED {p['symbol']} {p['side'].upper()} {p['lots']} lot(s) at {price:,.2f} ({reason})  "
          f"P&L {p['pnl_points']:+,.2f} pts = {nse.inr(p['pnl_inr'])}")


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY paper broker")
    ap.add_argument("cmd", choices=["show", "approve", "fill", "mark", "close", "positions", "log"])
    ap.add_argument("--index", type=int, default=1)
    ap.add_argument("--reply", help="the user's exact chat reply (must contain 'yes')")
    ap.add_argument("--symbol")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", help="pin IST time 'YYYY-MM-DD HH:MM' (replay/testing)")
    a = ap.parse_args()
    cfg, orders, risk, broker, pf = load_all()
    now = nse.now_ist(a.now)
    day = now.date().isoformat()

    if a.cmd == "show":
        if not orders:
            print("No pending orders.")
        for i, o in enumerate(orders, 1):
            fp = fingerprint(o)
            appr = approval(broker, fp, day)
            print(f"#{i} {o['symbol']} {o['side'].upper()} {o['lots']} lot(s) = {o['qty']} qty  "
                  f"ref {o['entry_ref']:,.2f}  SL {o['sl']:,.2f}  TP {o['tp']:,.2f}  flat by {o['flat_by']}")
            print(f"   {o.get('why', '')}")
            print(f"   gate 1 risk PASS: {'yes' if passed(risk, fp, day) else 'NO - run in-risk'}   "
                  f"gate 2 approval: {appr or 'NO - needs your yes'}")
        return 0

    if a.cmd == "approve":
        o = pick(orders, a.index)
        fp = fingerprint(o)
        if not passed(risk, fp, day):
            print("REFUSED: no in-risk PASS for this order today. Run in-risk first.")
            return 1
        if not a.reply or "yes" not in a.reply.lower():
            print("REFUSED: approval needs the user's own reply containing 'yes'.")
            return 1
        broker["trades"].append({"date": day, "fingerprint": fp, "symbol": o["symbol"], "side": o["side"],
                                 "lots": o["lots"], "status": "approved", "reply": a.reply,
                                 "at": now.isoformat()})
        nse.save_json(nse.BROKER_FILE, broker)
        print(f"Approved order #{a.index} ({o['symbol']} {o['side']} {o['lots']} lot(s)). Next: paper.py fill")
        return 0

    if a.cmd == "fill":
        o = pick(orders, a.index)
        fp = fingerprint(o)
        if not passed(risk, fp, day):
            print("REFUSED gate 1: no in-risk PASS for this order today.")
            return 1
        appr = approval(broker, fp, day)
        if not appr:
            print("REFUSED gate 2: not approved. Ask the user, then run `approve --reply`.")
            return 1
        if appr == "filled":
            print("REFUSED: this order was already filled today.")
            return 1
        is_open, why = nse.market_status(now, cfg)
        if not is_open:
            print(f"REFUSED gate 3: market {why}.")
            return 1
        price, px_time = nse.last_price(cfg["symbols"][o["symbol"]]["yahoo"], now)
        sgn = 1 if o["side"] == "buy" else -1
        fill = round(price + sgn * cfg["slippage_points"], 2)
        if not ((fill - o["sl"]) * sgn > 0 and (o["tp"] - fill) * sgn > 0):
            print(f"REFUSED gate 3: price {fill:,.2f} is no longer between SL {o['sl']} and TP {o['tp']}.")
            return 1
        drift = (fill - o["entry_ref"]) * sgn
        pos = {"id": f"{o['symbol']}-{now:%Y%m%d%H%M%S}", "symbol": o["symbol"], "side": o["side"],
               "lots": o["lots"], "qty": o["qty"], "entry": fill, "sl": o["sl"], "tp": o["tp"],
               "flat_by": o["flat_by"], "opened_at": now.isoformat(), "status": "open",
               "fingerprint": fp}
        print(f"{'DRY RUN - ' if a.dry_run else ''}PAPER FILL {o['symbol']} {o['side'].upper()} "
              f"{o['lots']} lot(s) = {o['qty']} qty at {fill:,.2f} "
              f"(last {price:,.2f} @ {px_time:%H:%M} IST, slippage {cfg['slippage_points']})")
        print(f"  {drift:+,.2f} pts vs plan entry {o['entry_ref']:,.2f}; "
              f"risk now {nse.inr(abs(fill - o['sl']) * o['qty'])}")
        if a.dry_run:
            return 0
        pf["positions"].append(pos)
        broker["trades"].append({"date": day, "fingerprint": fp, "symbol": o["symbol"], "side": o["side"],
                                 "lots": o["lots"], "status": "filled", "price": fill, "at": now.isoformat()})
        nse.save_json(nse.PORTFOLIO_FILE, pf)
        nse.save_json(nse.BROKER_FILE, broker)
        nse.save_json(nse.ORDERS_FILE, [x for j, x in enumerate(orders, 1) if j != a.index])
        print("  Position recorded. Run `paper.py mark` to manage stop / target / flat-by.")
        return 0

    if a.cmd == "mark":
        open_pos = [p for p in pf["positions"] if p.get("status") == "open"]
        if not open_pos:
            print("No open paper positions.")
            return 0
        for p in open_pos:
            opened = datetime.fromisoformat(p["opened_at"])
            flat_dt = nse.at(opened.date(), nse.parse_hhmm(p["flat_by"]))
            bars = nse.fetch_bars(cfg["symbols"][p["symbol"]]["yahoo"], "5m", "5d")
            bars = [b for b in nse.session_bars(bars, opened.date(), now)
                    if b["dt"] + timedelta(seconds=nse.BAR_SECONDS) > opened and b["dt"] < flat_dt]
            done = False
            for b in bars:
                if p["side"] == "buy":
                    hit_sl, hit_tp = b["l"] <= p["sl"], b["h"] >= p["tp"]
                else:
                    hit_sl, hit_tp = b["h"] >= p["sl"], b["l"] <= p["tp"]
                close_dt = b["dt"] + timedelta(seconds=nse.BAR_SECONDS)
                if hit_sl:  # stop first when both touch in one bar (conservative)
                    close_position(p, p["sl"], "stop", close_dt)
                    done = True
                    break
                if hit_tp:
                    close_position(p, p["tp"], "target", close_dt)
                    done = True
                    break
            if not done and now >= flat_dt:
                px = bars[-1]["c"] if bars else nse.last_price(cfg["symbols"][p["symbol"]]["yahoo"], now)[0]
                close_position(p, px, "flat-by", flat_dt)
                done = True
            if not done:
                last = bars[-1]["c"] if bars else p["entry"]
                sgn = 1 if p["side"] == "buy" else -1
                print(f"OPEN {p['symbol']} {p['side'].upper()} {p['lots']} lot(s) @ {p['entry']:,.2f}  "
                      f"last {last:,.2f}  unrealised {nse.inr((last - p['entry']) * sgn * p['qty'])}  "
                      f"SL {p['sl']:,.2f}  TP {p['tp']:,.2f}  flat by {p['flat_by']}")
        nse.save_json(nse.PORTFOLIO_FILE, pf)
        return 0

    if a.cmd == "close":
        targets = [p for p in pf["positions"] if p.get("status") == "open"
                   and (not a.symbol or p["symbol"] == a.symbol.upper())]
        if not targets:
            print("Nothing open to close.")
            return 1
        for p in targets:
            px, _ = nse.last_price(cfg["symbols"][p["symbol"]]["yahoo"], now)
            sgn = 1 if p["side"] == "buy" else -1
            close_position(p, px - sgn * cfg["slippage_points"], "manual", now)
        nse.save_json(nse.PORTFOLIO_FILE, pf)
        return 0

    if a.cmd == "positions":
        ps = pf["positions"]
        if not ps:
            print("No paper positions yet.")
        total = 0.0
        for p in ps:
            line = (f"{p['opened_at'][:16]}  {p['symbol']:<10} {p['side']:<4} {p['lots']} lot(s) "
                    f"@ {p['entry']:,.2f}  {p['status']}")
            if p["status"] == "closed":
                total += p["pnl_inr"]
                line += f" -> {p['exit_price']:,.2f} ({p['exit_reason']})  {nse.inr(p['pnl_inr'])}"
            print(line)
        print(f"Realised P&L: {nse.inr(total)}")
        return 0

    if a.cmd == "log":
        for t in broker["trades"]:
            print(f"{t.get('at', '')[:16]}  {t['status']:<9} {t['symbol']} {t['side']} {t['lots']} lot(s)"
                  + (f" @ {t['price']:,.2f}" if t.get("price") else "")
                  + (f"  reply: {t['reply']}" if t.get("reply") else ""))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
