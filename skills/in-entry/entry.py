"""
in-entry/entry.py
-----------------
Entry timer for the NIFTY / BANKNIFTY 09:15 IST opening-range breakout.
Triggers when a completed 5-minute bar CLOSES above the range high (buy) or
below the range low (sell, if allow_short). Writes trader/india/entry.json.
With --notify, sends Telegram messages (see in-alerts).

Usage:
    py entry.py check NIFTY [--date YYYY-MM-DD] [--write]
    py entry.py watch NIFTY BANKNIFTY [--until 14:30] [--write] [--notify]
    py entry.py watchlist
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402
import telegram  # noqa: E402

SENT_FILE = nse.STATE / "alerts_sent.json"
FINAL = ("TRIGGERED", "EXPIRED", "NO_SESSION")


def evaluate(sym: str, cfg: dict, now, day=None) -> dict:
    info = nse.symbol_info(cfg, sym)
    bars = nse.fetch_bars(info["yahoo"], "5m", "5d")
    return nse.orb_state(sym.upper(), bars, cfg, now, day)


def write_entry(r: dict) -> None:
    nse.save_json(nse.ENTRY_FILE, {
        "symbol": r["symbol"], "setup": "orb", "side": r["side"],
        "status": "triggered", "date": r["date"], "time": r["trigger_time"],
        "price": r["trigger_price"], "or_high": r["or_high"], "or_low": r["or_low"],
        "or_minutes": r["or_minutes"],
    })
    print(f"Wrote {nse.ENTRY_FILE}  ->  next: in-exit plan")


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

def notify_once(key: str, text: str, day: str) -> None:
    """Send `text` unless `key` was already sent today (survives restarts)."""
    sent = nse.load_json(SENT_FILE, {}) or {}
    today = sent.get(day, [])
    if key in today:
        return
    if telegram.send(text):
        nse.save_json(SENT_FILE, {day: today + [key]})  # keep only today
        print(f"[telegram] sent: {key}")


def trigger_message(r: dict, cfg: dict) -> str:
    info = nse.symbol_info(cfg, r["symbol"])
    lot, tick = info["lot_size"], info["tick"]
    entry, buy = r["trigger_price"], r["side"] == "buy"
    stop = nse.round_tick((r["or_high"] + r["or_low"]) / 2, tick, "down" if buy else "up")
    risk = abs(entry - stop)
    target = nse.round_tick(entry + (2 if buy else -2) * risk, tick)
    lots = math.floor(cfg["max_loss_per_trade_inr"] / (risk * lot)) if risk else 0
    lots = min(lots, int(cfg["max_lots"]))
    t = datetime.fromisoformat(r["trigger_time"]).strftime("%H:%M")
    size = (f"{lots} lot(s), {nse.inr(lots * risk * lot)} risk" if lots >= 1
            else f"0 lots fit: 1 lot risks {nse.inr(risk * lot)} > limit {nse.inr(cfg['max_loss_per_trade_inr'])}")
    return (
        f"🔔 {r['symbol']} {r['side'].upper()} triggered {t} IST at {entry:,.2f}\n"
        f"Range {r['or_low']:,.2f} – {r['or_high']:,.2f}\n"
        f"Plan (or-mid / 2R): stop {stop:,.2f} · target {target:,.2f} · {risk:,.2f} pts\n"
        f"Size: {size}\n"
        f"Paper only. Nothing is placed until you approve it at your PC."
    )


def end_message(results: dict) -> str:
    lines = ["🔕 SM India ORB: watch finished"]
    for sym, r in results.items():
        if r is None:
            lines.append(f"{sym}: no data")
        elif r["status"] == "TRIGGERED":
            lines.append(f"{sym}: triggered {r['side'].upper()} at {r['trigger_price']:,.2f}")
        elif r["status"] == "NO_SESSION":
            lines.append(f"{sym}: no session today (holiday?)")
        else:
            lines.append(f"{sym}: no breakout (last {r['last_close'] or 0:,.2f})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def watch(syms: list[str], cfg: dict, a) -> int:
    until = nse.parse_hhmm(a.until or cfg["no_entries_after"])
    day = nse.now_ist().date().isoformat()
    print(f"Watching {', '.join(syms)} ORB until {until:%H:%M} IST (poll {a.interval}s). Ctrl+C to stop.")
    if a.notify:
        if not telegram.configured():
            print("[telegram] not configured; continuing without phone alerts.")
        notify_once("start", f"👀 SM India: watching {', '.join(syms)} ORB today until {until:%H:%M} IST.", day)

    status: dict[str, dict | None] = {s: None for s in syms}
    wrote = False
    while True:
        now = nse.now_ist()
        for sym in syms:
            if status[sym] and status[sym]["status"] in FINAL:
                continue
            try:
                r = evaluate(sym, cfg, now)
            except Exception as e:
                print(f"{now:%H:%M:%S} {sym} data error: {e}")
                continue
            if not status[sym] or r["status"] != status[sym]["status"]:
                print(f"--- {now:%H:%M:%S} IST")
                nse.print_orb(r)
            status[sym] = r
            if r["status"] == "TRIGGERED":
                if a.notify:
                    notify_once(f"trigger:{sym}", trigger_message(r, cfg), day)
                if a.write and not wrote:
                    write_entry(r)
                    wrote = True
        done = all(r and r["status"] in FINAL for r in status.values())
        if done or now.time() >= until:
            if a.notify:
                notify_once("end", end_message(status), day)
            print("Watch finished.")
            return 0 if any(r and r["status"] == "TRIGGERED" for r in status.values()) else 1
        time.sleep(a.interval)


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY ORB entry timer")
    ap.add_argument("cmd", choices=["check", "watch", "watchlist"])
    ap.add_argument("symbols", nargs="*", help="NIFTY BANKNIFTY (watch defaults to all configured)")
    ap.add_argument("--date", help="replay a past day YYYY-MM-DD (last 5 trading days)")
    ap.add_argument("--now", help="pin IST time 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--until", help="watch until HH:MM IST (default no_entries_after)")
    ap.add_argument("--interval", type=int, default=60, help="watch poll seconds")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--notify", action="store_true", help="send Telegram alerts")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = nse.load_config()
    syms = [s.upper() for s in a.symbols]

    if a.cmd == "watchlist":
        wl = nse.load_json(nse.WATCHLIST_FILE, {}) or {}
        syms = [h["symbol"] for h in wl.get("hits", [])] or list(cfg["symbols"])
    elif a.cmd == "watch":
        syms = syms or list(cfg["symbols"])
        for s in syms:
            nse.symbol_info(cfg, s)
        return watch(syms, cfg, a)
    elif not syms:
        ap.error("symbol required")

    rc = 1
    results = []
    for sym in syms:
        day = date.fromisoformat(a.date) if a.date else None
        now = nse.now_ist(a.now) if (a.now or not day) else nse.at(day, nse.MARKET_CLOSE)
        try:
            r = evaluate(sym, cfg, now, day)
        except Exception as e:
            print(f"{sym}: data error: {e}", file=sys.stderr)
            continue
        results.append(r)
        if not a.json:
            nse.print_orb(r)
            print()
        if r["status"] == "TRIGGERED":
            rc = 0
            if a.notify:
                notify_once(f"trigger:{sym}", trigger_message(r, cfg), r["date"])
            if a.write:
                write_entry(r)
                break
    if a.json:
        print(json.dumps(results, indent=2, default=str))
    return rc


if __name__ == "__main__":
    sys.exit(main())
