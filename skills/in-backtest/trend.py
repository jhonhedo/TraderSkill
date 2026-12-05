"""
in-backtest/trend.py
--------------------
Daily trend breakout ("channel breakout") on NIFTY / BANKNIFTY, tested honestly:

  Entry  buy when the day CLOSES above the highest high of the previous N days
         (sell short when it closes below the lowest low, if --both)
  Exit   when the day closes below the lowest low of the previous M days
         (for a short: above the highest high of the previous M days)
  Fills  at the signal day's close plus slippage (act in the last minutes before 15:30)
  R      initial risk = entry minus the exit level on the entry day

Thresholds (N, M, direction) are chosen on the IN-SAMPLE years only and then
checked once on the OUT-OF-SAMPLE years. Results are before and after costs:
  * the same per-order charges as filters.py (brokerage, STT, fees, stamp, GST)
  * one extra round trip for every monthly expiry the trade is held through (rolling)
  * cost of carry: the backtest uses the index, but futures trade at a premium,
    so a long pays about carry_pct a year on the notional and a short earns it

Data: Upstox daily index candles (no login), cached in
trader/india/state/history/upstox_daily/.

Usage:
    py trend.py                                  # grid, in-sample 2005-2015, out-of-sample 2016+
    py trend.py --entry 20 --exit 10 --both      # one rule, with trades
    py trend.py --split 2016-01-01 --export-dir OUT
"""

from __future__ import annotations

import argparse
import calendar
import json
import math
import os
import statistics
import sys
import urllib.parse
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "in-common"))
sys.path.insert(0, HERE)
import nse  # noqa: E402
import upstox  # noqa: E402
from filters import cost_inr  # noqa: E402

CACHE = nse.STATE / "history" / "upstox_daily"
SLIP_PCT = 0.02        # % of price per side
CARRY_PCT = 5.5        # % a year: futures premium over the index (interest minus dividends), approx.
RISK_PCT = 1.0         # equity curve: risk this % of equity per trade
ENTRIES = [20, 50, 100]
EXITS = [10, 20, 50]


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def load_daily(sym: str, key: str, offline: bool = False) -> list[dict]:
    path = CACHE / f"{sym}.json"
    cached = nse.load_json(path, None)
    yesterday = nse.now_ist().date() - timedelta(days=1)
    if cached and (offline or cached["to"] >= yesterday.isoformat()):
        rows = cached["bars"]
    else:
        if offline:
            return []
        rows, start = [], date(2000, 1, 1)
        while start <= yesterday:
            end = min(date(start.year + 9, 12, 31), yesterday)
            path_ = (f"/v3/historical-candle/{urllib.parse.quote(key, safe='')}/days/1/"
                     f"{end.isoformat()}/{start.isoformat()}")
            for c in upstox._get(path_):
                rows.append([c[0][:10], float(c[1]), float(c[2]), float(c[3]), float(c[4])])
            start = date(end.year + 1, 1, 1)
        rows = sorted({r[0]: r for r in rows}.values())
        nse.save_json(path, {"to": yesterday.isoformat(), "bars": rows})
    # drop placeholder days (no range) from the index's back-filled early history
    return [{"d": r[0], "o": r[1], "h": r[2], "l": r[3], "c": r[4]} for r in rows if r[2] > r[3]]


def expiries_between(d0: str, d1: str) -> int:
    """Monthly expiries (last Thursday, approx.) strictly after d0 and on/before d1."""
    a, b = date.fromisoformat(d0), date.fromisoformat(d1)
    n, y, m = 0, a.year, a.month
    while (y, m) <= (b.year, b.month):
        last = date(y, m, calendar.monthrange(y, m)[1])
        exp = last - timedelta(days=(last.weekday() - 3) % 7)
        if a < exp <= b:
            n += 1
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return n


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

def simulate(sym: str, bars: list[dict], n_entry: int, n_exit: int, both: bool,
             lot: int, start: str = "2005-01-01") -> list[dict]:
    trades, pos = [], None
    first = max(n_entry, n_exit)
    for i in range(first, len(bars)):
        b = bars[i]
        if b["d"] < start:
            continue
        hi_in = max(x["h"] for x in bars[i - n_entry:i])
        lo_in = min(x["l"] for x in bars[i - n_entry:i])
        hi_out = max(x["h"] for x in bars[i - n_exit:i])
        lo_out = min(x["l"] for x in bars[i - n_exit:i])
        c = b["c"]
        slip = c * SLIP_PCT / 100

        if pos:
            long_ = pos["side"] == "buy"
            if (long_ and c < lo_out) or (not long_ and c > hi_out):
                px = c - slip if long_ else c + slip
                trades.append(close_trade(sym, pos, b["d"], px, lot))
                pos = None
        if not pos:
            side = "buy" if c > hi_in else ("sell" if both and c < lo_in else None)
            if side:
                px = c + slip if side == "buy" else c - slip
                level = lo_out if side == "buy" else hi_out
                risk = abs(px - level)
                if risk > 0:
                    pos = {"side": side, "entry": px, "date": b["d"], "risk": risk, "level": level}
    if pos:  # still open at the end: mark at the last close
        b = bars[-1]
        t = close_trade(sym, pos, b["d"], b["c"], lot)
        t["open"] = True
        trades.append(t)
    return trades


def close_trade(sym: str, pos: dict, d: str, px: float, lot: int) -> dict:
    sign = 1 if pos["side"] == "buy" else -1
    pts = (px - pos["entry"]) * sign
    days = (date.fromisoformat(d) - date.fromisoformat(pos["date"])).days
    rolls = expiries_between(pos["date"], d)
    charges = cost_inr(pos["entry"], px, lot) * (1 + rolls)
    carry = sign * pos["entry"] * lot * CARRY_PCT / 100 * days / 365
    r = pts / pos["risk"]
    cost_r = (charges + carry) / (pos["risk"] * lot)
    return {"symbol": sym, "side": pos["side"], "entry_date": pos["date"], "exit_date": d,
            "entry": round(pos["entry"], 2), "exit": round(px, 2), "days": days, "rolls": rolls,
            "risk_pts": round(pos["risk"], 2), "points": round(pts, 2),
            "r": round(r, 3), "cost_r": round(cost_r, 3), "net_r": round(r - cost_r, 3),
            "net_inr_per_lot": round(pts * lot - charges - carry)}


def stats(ts: list[dict]) -> dict:
    n = len(ts)
    if not n:
        return {"trades": 0, "win_rate": 0, "avg_r": 0, "avg_cost_r": 0, "avg_net_r": 0,
                "total_net_r": 0, "t_net": 0, "cagr": 0, "max_dd": 0}
    net = [t["net_r"] for t in ts]
    sd = statistics.pstdev(net) if n > 1 else 0
    cagr, dd = equity(ts)
    return {
        "trades": n,
        "win_rate": round(sum(t["r"] > 0 for t in ts) / n * 100, 1),
        "avg_r": round(sum(t["r"] for t in ts) / n, 3),
        "avg_cost_r": round(sum(t["cost_r"] for t in ts) / n, 3),
        "avg_net_r": round(sum(net) / n, 3),
        "total_net_r": round(sum(net), 1),
        "t_net": round((sum(net) / n) / (sd / math.sqrt(n)), 2) if sd else 0,
        "cagr": cagr, "max_dd": dd,
    }


def equity(ts: list[dict]) -> tuple[float, float]:
    """Compound RISK_PCT of equity per trade (net R), in exit order. Returns (CAGR %, max drawdown %)."""
    ts = sorted(ts, key=lambda t: t["exit_date"])
    eq, peak, dd = 1.0, 1.0, 0.0
    for t in ts:
        eq *= max(1 + RISK_PCT / 100 * t["net_r"], 0.01)
        peak = max(peak, eq)
        dd = max(dd, 1 - eq / peak)
    years = (date.fromisoformat(ts[-1]["exit_date"]) - date.fromisoformat(ts[0]["entry_date"])).days / 365.25
    cagr = (eq ** (1 / years) - 1) * 100 if years > 0.5 else 0
    return round(cagr, 2), round(dd * 100, 1)


def buy_hold(bars: list[dict], d0: str, d1: str) -> float:
    xs = [b for b in bars if d0 <= b["d"] < d1]
    if len(xs) < 2:
        return 0
    yrs = (date.fromisoformat(xs[-1]["d"]) - date.fromisoformat(xs[0]["d"])).days / 365.25
    return round(((xs[-1]["c"] / xs[0]["c"]) ** (1 / yrs) - 1) * 100, 2)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Daily trend breakout with an out-of-sample check")
    ap.add_argument("--entry", type=int, help="entry channel N days (default: grid)")
    ap.add_argument("--exit", type=int, help="exit channel M days")
    ap.add_argument("--both", action="store_true", help="also take shorts")
    ap.add_argument("--from", dest="start", default="2005-01-01")
    ap.add_argument("--split", default="2016-01-01", help="first out-of-sample day")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--export-dir", help="write trend_grid.json and trend_trades.json here")
    a = ap.parse_args()
    cfg = nse.load_config()
    syms = list(cfg["symbols"])
    bars = {s: load_daily(s, cfg["symbols"][s]["upstox"], a.offline) for s in syms}
    if not all(bars.values()):
        print("No daily history (run once without --offline).")
        return 1
    split = a.split
    ins = lambda ts: [t for t in ts if t["entry_date"] < split]  # noqa: E731
    outs = lambda ts: [t for t in ts if t["entry_date"] >= split]  # noqa: E731

    def run(n, m, both):
        return [t for s in syms
                for t in simulate(s, bars[s], n, m, both, cfg["symbols"][s]["lot_size"], a.start)]

    combos = ([(a.entry, a.exit or 10, a.both)] if a.entry
              else [(n, m, both) for n in ENTRIES for m in EXITS if m <= n for both in (False, True)])
    rows, all_trades = [], {}
    for n, m, both in combos:
        ts = run(n, m, both)
        key = f"{n}/{m}/{'both' if both else 'long'}"
        all_trades[key] = ts
        i, o = stats(ins(ts)), stats(outs(ts))
        rows.append({"id": key, "entry_n": n, "exit_n": m, "direction": "long + short" if both else "long only",
                     **{f"is_{k}": v for k, v in i.items()}, **{f"oos_{k}": v for k, v in o.items()}})

    best = max(rows, key=lambda r: r["is_t_net"])
    for r in rows:
        r["picked"] = r["id"] == best["id"]

    bh = {s: (buy_hold(bars[s], a.start, split), buy_hold(bars[s], split, "9999")) for s in syms}
    print(f"Daily trend breakout   in-sample {a.start} to {split} (exclusive), out-of-sample {split} onward")
    print(f"Costs: charges per round trip + a roll per expiry held + carry {CARRY_PCT}%/yr. "
          f"Equity: {RISK_PCT}% risk per trade.")
    print("Buy and hold CAGR (index): " + ", ".join(f"{s} IS {v[0]}% / OOS {v[1]}%" for s, v in bh.items()) + "\n")
    print(f"{'rule':<16} {'IS n':>5} {'avgR':>6} {'net':>6} {'t':>5} {'CAGR':>6} {'DD':>5} | "
          f"{'OOS n':>5} {'avgR':>6} {'net':>6} {'t':>5} {'CAGR':>6} {'DD':>5}")
    for r in rows:
        mark = " <- picked in-sample" if r["picked"] else ""
        print(f"{r['id']:<16} {r['is_trades']:>5} {r['is_avg_r']:>6} {r['is_avg_net_r']:>6} {r['is_t_net']:>5} "
              f"{r['is_cagr']:>6} {r['is_max_dd']:>5} | {r['oos_trades']:>5} {r['oos_avg_r']:>6} "
              f"{r['oos_avg_net_r']:>6} {r['oos_t_net']:>5} {r['oos_cagr']:>6} {r['oos_max_dd']:>5}{mark}")

    ts = all_trades[best["id"]]
    print(f"\nPicked {best['id']}: per symbol, out-of-sample net R")
    for s in syms:
        st = stats(outs([t for t in ts if t["symbol"] == s]))
        print(f"  {s:<10} {st['trades']:>3} trades  avg net {st['avg_net_r']:+.3f}R  win {st['win_rate']}%")
    open_ = [t for t in ts if t.get("open")]
    for t in open_:
        print(f"  open now: {t['symbol']} {t['side']} since {t['entry_date']} at {t['entry']:,.2f}")

    if a.export_dir:
        out = nse.Path(a.export_dir)
        code = open(os.path.abspath(__file__), encoding="utf-8").read()
        meta = [
            {"label": "trend.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Command", "value": f"py skills/in-backtest/trend.py --from {a.start} --split {split}"},
            {"label": "Input", "value": f"Upstox daily index candles, {', '.join(syms)}"},
            {"label": "Split", "value": f"in-sample {a.start} to {split}; out-of-sample from {split}. "
                                        f"Rule picked by in-sample t-statistic only: {best['id']}."},
            {"label": "Buy and hold CAGR", "value": "; ".join(f"{s}: IS {v[0]}%, OOS {v[1]}%" for s, v in bh.items())},
        ]
        nse.save_json(out / "trend_grid.json", {"rows": rows, "meta": meta})
        tr = [{"id": f"{t['symbol']}|{t['entry_date']}|{t['side']}", **t,
               "period": "in-sample" if t["entry_date"] < split else "out-of-sample"} for t in ts]
        nse.save_json(out / "trend_trades.json", {"rows": tr, "meta": meta[1:] + [
            {"label": "Rule", "value": best["id"]}]})
        print(f"\nWrote {out / 'trend_grid.json'} and {out / 'trend_trades.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
