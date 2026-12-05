"""
in-entry/entry.py
-----------------
Entry timer for the NIFTY / BANKNIFTY 09:15 IST opening-range breakout.
Triggers when a completed 5-minute bar CLOSES above the range high (buy) or
below the range low (sell, if allow_short). Writes trader/india/entry.json.

Usage:
    py entry.py check NIFTY [--date YYYY-MM-DD] [--write]
    py entry.py watch NIFTY [--until 14:30] [--write]
    py entry.py watchlist
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402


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


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY ORB entry timer")
    ap.add_argument("cmd", choices=["check", "watch", "watchlist"])
    ap.add_argument("symbol", nargs="?")
    ap.add_argument("--date", help="replay a past day YYYY-MM-DD (last 5 trading days)")
    ap.add_argument("--now", help="pin IST time 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--until", help="watch until HH:MM IST (default no_entries_after)")
    ap.add_argument("--interval", type=int, default=60, help="watch poll seconds")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    cfg = nse.load_config()

    if a.cmd == "watchlist":
        wl = nse.load_json(nse.WATCHLIST_FILE, {}) or {}
        syms = [h["symbol"] for h in wl.get("hits", [])] or list(cfg["symbols"])
    else:
        if not a.symbol:
            ap.error("symbol required")
        syms = [a.symbol.upper()]

    if a.cmd == "watch":
        sym = syms[0]
        until = nse.parse_hhmm(a.until or cfg["no_entries_after"])
        print(f"Watching {sym} ORB until {until:%H:%M} IST (poll {a.interval}s). Ctrl+C to stop.")
        last_status = None
        while True:
            now = nse.now_ist()
            try:
                r = evaluate(sym, cfg, now)
            except Exception as e:
                print(f"{now:%H:%M:%S} data error: {e}")
                r = None
            if r and r["status"] != last_status:
                print(f"--- {now:%H:%M:%S} IST")
                nse.print_orb(r)
                last_status = r["status"]
            if r and r["status"] == "TRIGGERED":
                if a.write:
                    write_entry(r)
                return 0
            if r and r["status"] in ("EXPIRED", "NO_SESSION") or now.time() >= until:
                print("Stopped: no trigger.")
                return 1
            time.sleep(a.interval)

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
            if a.write:
                write_entry(r)
                break
    if a.json:
        print(json.dumps(results, indent=2, default=str))
    return rc


if __name__ == "__main__":
    sys.exit(main())
