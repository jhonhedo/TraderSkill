"""
in-scanner/scan.py
------------------
Chart scanner for NIFTY and BANKNIFTY (Yahoo Finance data, paper trading).

Usage:
    py scan.py daily [--symbols NIFTY,BANKNIFTY] [--write]
    py scan.py orb   [--symbols NIFTY,BANKNIFTY] [--date YYYY-MM-DD] [--write]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def daily_setups(bars: list[dict]) -> tuple[list[str], dict]:
    closes = [b["c"] for b in bars]
    if len(closes) < 30:
        return [], {}
    last, prev = closes[-1], closes[-2]
    ma20, ma20_prev = sma(closes, 20), sma(closes[:-1], 20)
    r_now = rsi(closes)
    r_recent = [rsi(closes[: len(closes) - k]) for k in range(1, 4)]
    setups = []
    if last > max(closes[-21:-1]):
        setups.append("breakout_20d")
    if prev < ma20_prev and last > ma20:
        setups.append("reclaim_ma20")
    if r_now is not None and r_now < 30:
        setups.append("oversold")
    if any(r is not None and r < 30 for r in r_recent) and last > prev and (r_now or 0) >= 30:
        setups.append("oversold_bounce")
    pole = (closes[-6] - closes[-11]) / closes[-11] * 100
    flag_hi, flag_lo = max(b["h"] for b in bars[-5:]), min(b["l"] for b in bars[-5:])
    if pole > 3 and (flag_hi - flag_lo) / flag_lo * 100 < 2 and last >= closes[-6] * 0.99:
        setups.append("bull_flag")
    gap = (bars[-1]["o"] - prev) / prev * 100
    stats = {
        "price": round(last, 2),
        "change_pct": round((last - prev) / prev * 100, 2),
        "gap_pct": round(gap, 2),
        "ma20": round(ma20, 2),
        "rsi14": round(r_now, 1) if r_now is not None else None,
        "high_20d": round(max(closes[-21:-1]), 2),
    }
    return setups, stats


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY setup scanner")
    ap.add_argument("mode", choices=["daily", "orb"])
    ap.add_argument("--symbols", help="comma list, default: all configured")
    ap.add_argument("--date", help="replay ORB for YYYY-MM-DD (within the last 5 trading days)")
    ap.add_argument("--now", help="pin IST time 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--write", action="store_true", help="write trader/india/watchlist.json")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    cfg = nse.load_config()
    syms = [s.strip().upper() for s in a.symbols.split(",")] if a.symbols else list(cfg["symbols"])
    now = nse.now_ist(a.now)
    hits, report = [], []

    for sym in syms:
        info = nse.symbol_info(cfg, sym)
        try:
            if a.mode == "daily":
                bars = nse.fetch_bars(info["yahoo"], "1d", "6mo")
                # drop today's still-forming daily bar while the market is open
                if bars and bars[-1]["dt"].date() == now.date() and nse.market_status(now, cfg)[0]:
                    bars = bars[:-1]
                setups, stats = daily_setups(bars)
                row = {"symbol": sym, "setups": setups, **stats}
            else:
                day = date.fromisoformat(a.date) if a.date else now.date()
                pin = now if not a.date else nse.at(day, nse.MARKET_CLOSE)
                if a.now:
                    pin = now
                r = nse.orb_state(sym, nse.fetch_bars(info["yahoo"], "5m", "5d"), cfg, pin, day)
                setups = ["orb_" + r["side"]] if r["status"] == "TRIGGERED" else []
                row = {"symbol": sym, "setups": setups, **r}
        except Exception as e:  # network / data problems
            print(f"{sym}: data error: {e}", file=sys.stderr)
            continue
        report.append(row)
        if setups:
            hits.append({"symbol": sym, "setups": setups, "price": row.get("price") or row.get("last_close")})

    if a.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(f"in-scanner {a.mode}  as of {now:%Y-%m-%d %H:%M} IST\n")
        for r in report:
            if a.mode == "daily":
                print(f"{r['symbol']:<10} {r['price']:>12,.2f}  {r['change_pct']:+.2f}%  "
                      f"gap {r['gap_pct']:+.2f}%  RSI {r['rsi14']}  MA20 {r['ma20']:,.2f}")
                print(f"           setups: {', '.join(r['setups']) or 'none'}")
            else:
                nse.print_orb(r)
            print()

    if a.write:
        nse.save_json(nse.WATCHLIST_FILE, {"mode": a.mode, "as_of": now.isoformat(), "hits": hits})
        print(f"Wrote {nse.WATCHLIST_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
