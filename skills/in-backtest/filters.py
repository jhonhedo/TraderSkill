"""
in-backtest/filters.py
----------------------
Tests filters on the NIFTY / BANKNIFTY opening-range breakout, honestly:

  * thresholds are chosen on the IN-SAMPLE years only (default 2022-2024)
  * each filter is then checked once on the OUT-OF-SAMPLE years (2025 onward)
  * results are shown before and after trading costs

Filters (each one alone, then the promising pairs):
  narrow     opening range narrower than usual (vs the median of the previous 20 sessions)
  trend      trade only with the trend: buy above the 20-day average close, sell below
  early      only breakouts that trigger by 10:30 (or 11:00)
  no-gap     skip days that open with a gap bigger than X%
  weekday    report only (no filter), to spot a bad day

Costs are a model of index-futures charges per lot, round trip: brokerage,
STT on the sell side, exchange and SEBI fees, stamp duty on the buy side and
GST. Check the rates in COSTS against your broker; they change.

Usage:
    py filters.py                         # or-mid stop, 2R target
    py filters.py --stop points:30 --target 3R
    py filters.py --split 2025-01-01 --export results.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "in-common"))
sys.path.insert(0, HERE)
import nse  # noqa: E402
import backtest as bt  # noqa: E402

COSTS = {
    "brokerage_per_order": 20.0,     # flat ₹ per executed order (2 per round trip)
    "stt_sell_pct": 0.02,            # % of sell-side notional (index futures)
    "exchange_pct": 0.00173,         # % of notional, each side (NSE futures)
    "sebi_pct": 0.0001,              # % of notional, each side
    "stamp_buy_pct": 0.002,          # % of buy-side notional
    "gst_pct": 18.0,                 # % on brokerage + exchange + SEBI fees
}


def cost_inr(entry: float, exit_: float, qty: int) -> float:
    c = COSTS
    buy, sell = entry * qty, exit_ * qty  # same either direction: one buy, one sell
    brokerage = 2 * c["brokerage_per_order"]
    exch = (buy + sell) * c["exchange_pct"] / 100
    sebi = (buy + sell) * c["sebi_pct"] / 100
    stt = sell * c["stt_sell_pct"] / 100
    stamp = buy * c["stamp_buy_pct"] / 100
    gst = (brokerage + exch + sebi) * c["gst_pct"] / 100
    return brokerage + exch + sebi + stt + stamp + gst


# ---------------------------------------------------------------------------
# Per-day features, using only information known at the moment of entry
# ---------------------------------------------------------------------------

def day_features(bars: list[dict], cfg: dict) -> dict:
    by_day = defaultdict(list)
    for b in bars:
        if nse.MARKET_OPEN <= b["dt"].time() < nse.MARKET_CLOSE:
            by_day[b["dt"].date()].append(b)
    days = sorted(d for d in by_day if d.weekday() < 5)
    or_n = int(cfg["or_minutes"]) // 5
    feats, closes, ranges = {}, [], []
    for d in days:
        bs = by_day[d]
        rng = bs[:or_n]
        or_range = (max(b["h"] for b in rng) - min(b["l"] for b in rng)) if len(rng) == or_n else None
        f = {"weekday": d.strftime("%a")}
        if closes:
            prev = closes[-1]
            f["gap_pct"] = round((bs[0]["o"] - prev) / prev * 100, 3)
            f["above_ma20"] = (prev > sum(closes[-20:]) / len(closes[-20:])) if len(closes) >= 20 else None
        if or_range is not None and len(ranges) >= 20:
            med = statistics.median(ranges[-20:])
            f["range_ratio"] = round(or_range / med, 3) if med else None
        feats[d] = f
        closes.append(bs[-1]["c"])
        if or_range is not None:
            ranges.append(or_range)
    return feats


# ---------------------------------------------------------------------------
# Simulation with per-day direction / time limits
# ---------------------------------------------------------------------------

def simulate(bars_by_sym: dict, feats: dict, cfg: dict, stop: str, rr: float,
             trend: bool = False, cutoff: str | None = None) -> list[dict]:
    rows = []
    for sym, bars in bars_by_sym.items():
        lot = cfg["symbols"][sym]["lot_size"]
        by_day = defaultdict(list)
        for b in bars:
            by_day[b["dt"].date()].append(b)
        for d in sorted(by_day):
            if d.weekday() >= 5:
                continue
            f = feats[sym].get(d, {})
            c = dict(cfg)
            if cutoff:
                c["no_entries_after"] = cutoff
            if trend:
                up = f.get("above_ma20")
                if up is None:
                    continue
                c["allow_long"], c["allow_short"] = up, (not up)
            t = bt.simulate_day(sym, by_day[d], d, c, stop, rr, c["allow_short"])
            if not t or t["status"] != "trade":
                continue
            cost = cost_inr(t["entry"], t["exit"], lot)
            t["cost_r"] = round(cost / (t["risk_pts"] * lot), 4)
            t["net_r"] = round(t["r"] - t["cost_r"], 4)
            t.update({k: f.get(k) for k in ("gap_pct", "range_ratio", "above_ma20")})
            rows.append(t)
    return rows


def stats(ts: list[dict]) -> dict:
    n = len(ts)
    if not n:
        return {"trades": 0, "win_rate": 0, "avg_r": 0, "avg_net_r": 0, "total_net_r": 0, "t_net": 0}
    net = [t["net_r"] for t in ts]
    sd = statistics.pstdev(net) if n > 1 else 0
    return {
        "trades": n,
        "win_rate": round(sum(t["r"] > 0 for t in ts) / n * 100, 1),
        "avg_r": round(sum(t["r"] for t in ts) / n, 3),
        "avg_cost_r": round(sum(t["cost_r"] for t in ts) / n, 3),
        "avg_net_r": round(sum(net) / n, 3),
        "total_net_r": round(sum(net), 1),
        "t_net": round((sum(net) / n) / (sd / math.sqrt(n)), 2) if sd else 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ORB filter study with an out-of-sample check")
    ap.add_argument("--stop", default="or-mid")
    ap.add_argument("--target", default="2R")
    ap.add_argument("--from", dest="start", default="2022-01-01")
    ap.add_argument("--split", default="2025-01-01", help="first out-of-sample day")
    ap.add_argument("--export", help="write results JSON ({rows, meta}) here")
    a = ap.parse_args()
    cfg = nse.load_config()
    rr = float(a.target.rstrip("Rr"))
    split = a.split
    end = nse.now_ist().date() - timedelta(days=1)
    syms = list(cfg["symbols"])
    bars = {s: bt.load_upstox(s, cfg["symbols"][s]["upstox"], date.fromisoformat(a.start), end, offline=True)
            for s in syms}
    if not all(bars.values()):
        print("No saved Upstox history: run backtest.py once first.")
        return 1
    feats = {s: day_features(bars[s], cfg) for s in syms}

    base = simulate(bars, feats, cfg, a.stop, rr)
    trend = simulate(bars, feats, cfg, a.stop, rr, trend=True)
    early1030 = simulate(bars, feats, cfg, a.stop, rr, cutoff="10:30")
    early1100 = simulate(bars, feats, cfg, a.stop, rr, cutoff="11:00")
    trend_early = simulate(bars, feats, cfg, a.stop, rr, trend=True, cutoff="10:30")

    ins = lambda ts: [t for t in ts if t["date"] < split]  # noqa: E731
    outs = lambda ts: [t for t in ts if t["date"] >= split]  # noqa: E731

    # thresholds from in-sample data only
    is_ratios = sorted(t["range_ratio"] for t in ins(base) if t["range_ratio"] is not None)
    narrow_cut = round(is_ratios[len(is_ratios) // 3], 3)  # narrowest third
    gap_cut = 0.5

    narrow = lambda ts: [t for t in ts if t["range_ratio"] is not None and t["range_ratio"] <= narrow_cut]  # noqa: E731
    wide = lambda ts: [t for t in ts if t["range_ratio"] is not None and t["range_ratio"] > narrow_cut]  # noqa: E731
    nogap = lambda ts: [t for t in ts if t["gap_pct"] is not None and abs(t["gap_pct"]) <= gap_cut]  # noqa: E731

    tests = [
        ("base", "All breakouts (current rules)", base),
        ("narrow", f"Narrow opening range (≤ {narrow_cut}× the 20-day median)", narrow(base)),
        ("wide", "Wide opening range (the rest)", wide(base)),
        ("trend", "With the trend (20-day average)", trend),
        ("early1030", "Entries by 10:30 only", early1030),
        ("early1100", "Entries by 11:00 only", early1100),
        ("nogap", f"Skip gaps over {gap_cut}%", nogap(base)),
        ("narrow+trend", "Narrow range + with the trend", narrow(trend)),
        ("trend+early", "With the trend + by 10:30", trend_early),
        ("narrow+early", "Narrow range + by 10:30", narrow(early1030)),
        ("narrow+trend+early", "Narrow + trend + by 10:30", narrow(trend_early)),
    ]
    out_rows = []
    for key, label, ts in tests:
        for sym in syms + ["All"]:
            sub = ts if sym == "All" else [t for t in ts if t["symbol"] == sym]
            i, o = stats(ins(sub)), stats(outs(sub))
            out_rows.append({"id": f"{key}|{sym}", "filter": key, "label": label, "symbol": sym,
                             **{f"is_{k}": v for k, v in i.items()},
                             **{f"oos_{k}": v for k, v in o.items()}})

    print(f"ORB filter study  stop {a.stop}, target {a.target}   in-sample {a.start} to {split} (exclusive), "
          f"out-of-sample {split} onward")
    print(f"Costs: about {stats(base)['avg_cost_r']}R per trade on average "
          f"(STT {COSTS['stt_sell_pct']}% sell side, ₹{COSTS['brokerage_per_order']:.0f}/order + fees)\n")
    print(f"{'filter':<20} {'IS trades':>9} {'IS avgR':>8} {'IS net':>7} {'t':>5} | "
          f"{'OOS trades':>10} {'OOS avgR':>8} {'OOS net':>8} {'t':>5}")
    for r in out_rows:
        if r["symbol"] != "All":
            continue
        print(f"{r['filter']:<20} {r['is_trades']:>9} {r['is_avg_r']:>8} {r['is_avg_net_r']:>7} {r['is_t_net']:>5} | "
              f"{r['oos_trades']:>10} {r['oos_avg_r']:>8} {r['oos_avg_net_r']:>8} {r['oos_t_net']:>5}")

    wd = defaultdict(list)
    for t in base:
        wd[t["weekday"]].append(t)
    print("\nWeekday (all years, before costs): " + ", ".join(
        f"{d} {stats(wd[d])['avg_r']:+.3f}R" for d in ("Mon", "Tue", "Wed", "Thu", "Fri") if wd[d]))

    if a.export:
        code = open(os.path.abspath(__file__), encoding="utf-8").read()
        meta = [
            {"label": "filters.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Command", "value": f"py skills/in-backtest/filters.py --stop {a.stop} --target {a.target} "
                                          f"--from {a.start} --split {split}"},
            {"label": "Input", "value": f"Upstox 5-minute index candles, NIFTY and BANKNIFTY, {a.start} to {end}"},
            {"label": "Split", "value": f"in-sample before {split}; out-of-sample from {split}. "
                                        f"Narrow-range cut {narrow_cut} taken from in-sample trades only."},
        ]
        nse.save_json(nse.Path(a.export), {"rows": out_rows, "meta": meta})
        print(f"\nWrote {a.export}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
