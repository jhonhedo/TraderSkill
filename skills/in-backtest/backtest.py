"""
in-backtest/backtest.py
-----------------------
Replays the NIFTY / BANKNIFTY 09:15 IST opening-range breakout on past
5-minute bars, using the same rules as the live in-* skills:

  entry   first completed 5m bar closing beyond the 15-min range, 09:30-14:30
          (in-entry / nse.orb_state), filled at that close + slippage
  stop    or-mid (default) or other rules, like in-exit
  target  2R (default), like in-exit
  exit    stop / target / flat-by 15:15; if one bar touches both, stop first
  size    lots from max_loss_per_trade_inr and max_lots, like in-budget

Yahoo keeps only ~60 days of 5m bars, so every run also saves the bars it
downloads to trader/india/state/history/ and merges them: the sample grows
each time you run it.

Usage:
    py backtest.py                       # default rules, both symbols
    py backtest.py --stop or-opposite --target 1.5R --long-only
    py backtest.py --grid --out results.json   # also test rule variants
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "in-common"))
import nse  # noqa: E402

HIST = nse.STATE / "history"
STOPS = ["or-mid", "or-opposite", "points:30", "points:50"]
TARGETS = ["1R", "1.5R", "2R", "3R"]


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def _slim(b: dict) -> dict:
    return {k: b[k] for k in ("t", "o", "h", "l", "c", "v")}


def load_history(sym: str, yahoo: str, offline: bool) -> list[dict]:
    """Yahoo: last ~60 days, merged into a growing local file."""
    path = HIST / f"{sym}_5m.json"
    stored = {b["t"]: b for b in (nse.load_json(path, []) or [])}
    if not offline:
        try:
            for b in nse.fetch_bars(yahoo, "5m", "60d"):
                stored[b["t"]] = _slim(b)
            nse.save_json(path, [stored[t] for t in sorted(stored)])
        except Exception as e:
            print(f"{sym}: download failed ({e}); using saved history only", file=sys.stderr)
    bars = [dict(b, dt=datetime.fromtimestamp(b["t"], nse.IST)) for _, b in sorted(stored.items())]
    return bars


def load_upstox(sym: str, key: str, start: date, end: date, offline: bool) -> list[dict]:
    """Upstox: 5m bars month by month from `start`, cached per month.
    Finished months are downloaded once; the current month is refreshed."""
    import upstox
    this_month = nse.now_ist().date().replace(day=1)
    bars: list[dict] = []
    m = start.replace(day=1)
    while m <= end:
        nxt = (m + timedelta(days=32)).replace(day=1)
        path = HIST / "upstox" / f"{sym}_{m:%Y-%m}.json"
        cached = nse.load_json(path)
        if cached is None or (m >= this_month and not offline):
            if offline:
                cached = []
            else:
                try:
                    got = upstox.history(key, max(m, start), min(nxt - timedelta(days=1), end), 5, pause=0.2)
                    cached = [_slim(b) for b in got]
                    nse.save_json(path, cached)
                    print(f"  {sym} {m:%Y-%m}: {len(cached)} bars", file=sys.stderr)
                except Exception as e:
                    print(f"{sym} {m:%Y-%m}: download failed ({e})", file=sys.stderr)
                    cached = []
        bars += cached
        m = nxt
    lo, hi = nse.at(start, nse.MARKET_OPEN).timestamp(), nse.at(end, nse.MARKET_CLOSE).timestamp()
    return [dict(b, dt=datetime.fromtimestamp(b["t"], nse.IST)) for b in sorted(bars, key=lambda b: b["t"])
            if lo <= b["t"] < hi]


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

def stop_price(rule: str, side: str, entry: float, hi: float, lo: float, tick: float) -> float:
    buy = side == "buy"
    if rule == "or-mid":
        raw = (hi + lo) / 2
    elif rule == "or-opposite":
        raw = lo if buy else hi
    elif rule.startswith("points:"):
        raw = entry - (1 if buy else -1) * float(rule.split(":")[1])
    else:
        raise ValueError(rule)
    return nse.round_tick(raw, tick, "down" if buy else "up")


def simulate_day(sym: str, day_bars: list[dict], day: date, cfg: dict, stop_rule: str,
                 rr: float, allow_short: bool) -> dict | None:
    c = dict(cfg, allow_short=allow_short)
    end = nse.at(day, nse.MARKET_CLOSE) + timedelta(minutes=5)
    r = nse.orb_state(sym, day_bars, c, end, day)
    base = {"symbol": sym, "date": day.isoformat(), "weekday": day.strftime("%a"),
            "or_high": r["or_high"], "or_low": r["or_low"],
            "range_pts": round(r["or_high"] - r["or_low"], 2) if r["or_high"] else None}
    if r["status"] != "TRIGGERED":
        return dict(base, status="no_trigger" if r["status"] == "EXPIRED" else "no_data")

    info = nse.symbol_info(cfg, sym)
    lot, tick, slip = info["lot_size"], info["tick"], float(cfg["slippage_points"])
    side = r["side"]
    sgn = 1 if side == "buy" else -1
    trig_close = datetime.fromisoformat(r["trigger_time"])
    entry = round(r["trigger_price"] + sgn * slip, 2)
    stop = stop_price(stop_rule, side, entry, r["or_high"], r["or_low"], tick)
    risk = round((entry - stop) * sgn, 2)
    if risk < cfg["min_risk_points"]:
        return dict(base, status="skipped", why=f"risk {risk} < min {cfg['min_risk_points']}",
                    side=side, entry=entry, entry_time=trig_close.strftime("%H:%M"))
    target = nse.round_tick(entry + sgn * rr * risk, tick)

    flat_dt = nse.at(day, nse.parse_hhmm(cfg["flat_by"]))
    after = [b for b in day_bars if b["dt"] >= trig_close and b["dt"] < flat_dt]
    exit_px, reason, exit_dt = None, None, None
    mfe = mae = 0.0
    for b in after:
        fav = (b["h"] - entry) if sgn > 0 else (entry - b["l"])
        adv = (entry - b["l"]) if sgn > 0 else (b["h"] - entry)
        hit_sl = (b["l"] <= stop) if sgn > 0 else (b["h"] >= stop)
        hit_tp = (b["h"] >= target) if sgn > 0 else (b["l"] <= target)
        if hit_sl:
            exit_px, reason = stop - sgn * slip, "stop"
            mae = max(mae, adv)
        elif hit_tp:
            exit_px, reason = target, "target"
            mfe = max(mfe, fav)
        else:
            mfe, mae = max(mfe, fav), max(mae, adv)
        if reason:
            exit_dt = b["dt"] + timedelta(minutes=5)
            break
    if reason is None:
        last = after[-1] if after else None
        exit_px = (last["c"] if last else entry) - sgn * slip
        reason, exit_dt = "flat-by", flat_dt

    pts = round((exit_px - entry) * sgn, 2)
    lots = min(math.floor(cfg["max_loss_per_trade_inr"] / (risk * lot)), int(cfg["max_lots"]))
    return dict(base, status="trade", side=side, entry_time=trig_close.strftime("%H:%M"),
                exit_time=exit_dt.strftime("%H:%M"), entry=entry, stop=stop, target=target,
                exit=round(exit_px, 2), reason=reason, risk_pts=risk, pnl_pts=pts,
                r=round(pts / risk, 2), lots=lots, pnl_inr=round(pts * lot * lots, 0),
                pnl_inr_1lot=round(pts * lot, 0), risk_inr_1lot=round(risk * lot, 0),
                mfe_r=round(mfe / risk, 2), mae_r=round(mae / risk, 2))


def run(bars_by_sym: dict, cfg: dict, stop_rule: str, rr: float, allow_short: bool) -> list[dict]:
    rows = []
    for sym, bars in bars_by_sym.items():
        by_day = defaultdict(list)
        for b in bars:
            by_day[b["dt"].date()].append(b)
        for day in sorted(by_day):
            if day.weekday() >= 5:
                continue
            row = simulate_day(sym, by_day[day], day, cfg, stop_rule, rr, allow_short)
            if row:
                rows.append(row)
    return sorted(rows, key=lambda x: (x["date"], x["symbol"]))


def summarize(rows: list[dict]) -> dict:
    trades = [t for t in rows if t["status"] == "trade"]
    n = len(trades)
    wins = [t for t in trades if t["pnl_pts"] > 0]
    eq = peak = dd = 0.0
    for t in trades:
        eq += t["r"]
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    gross_w = sum(t["r"] for t in wins)
    gross_l = -sum(t["r"] for t in trades if t["pnl_pts"] <= 0)
    sized = [t for t in trades if t["lots"] >= 1]
    return {
        "sessions": len({(t["symbol"], t["date"]) for t in rows if t["status"] != "no_data"}),
        "trades": n,
        "no_trigger": sum(t["status"] == "no_trigger" for t in rows),
        "win_rate": round(len(wins) / n * 100, 1) if n else 0,
        "total_r": round(sum(t["r"] for t in trades), 2),
        "avg_r": round(sum(t["r"] for t in trades) / n, 3) if n else 0,
        "profit_factor": round(gross_w / gross_l, 2) if gross_l else None,
        "max_dd_r": round(dd, 2),
        "targets": sum(t["reason"] == "target" for t in trades),
        "stops": sum(t["reason"] == "stop" for t in trades),
        "flat": sum(t["reason"] == "flat-by" for t in trades),
        "pnl_inr": round(sum(t["pnl_inr"] for t in trades)),
        "pnl_inr_1lot": round(sum(t["pnl_inr_1lot"] for t in trades)),
        "sized_trades": len(sized),
        "too_big": n - len(sized),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="NIFTY / BANKNIFTY ORB backtest")
    ap.add_argument("--symbols", help="comma list, default all configured")
    ap.add_argument("--stop", default="or-mid", help="or-mid | or-opposite | points:N")
    ap.add_argument("--target", default="2R", help="e.g. 1R, 1.5R, 2R, 3R")
    ap.add_argument("--long-only", action="store_true")
    ap.add_argument("--grid", action="store_true", help="also test stop x target variants")
    ap.add_argument("--offline", action="store_true", help="use saved history only")
    ap.add_argument("--source", choices=["upstox", "yahoo"], help="default: config data_source")
    ap.add_argument("--from", dest="start", default="2022-01-01", help="Upstox start date (from 2022-01-01)")
    ap.add_argument("--to", dest="end", help="Upstox end date (default: yesterday)")
    ap.add_argument("--out", help="write full results JSON here")
    ap.add_argument("--export-dir", help="write trades.json and grid.json ({rows, meta}) for the dashboard")
    a = ap.parse_args()
    cfg = nse.load_config()
    syms = [s.upper() for s in a.symbols.split(",")] if a.symbols else list(cfg["symbols"])
    source = a.source or cfg.get("data_source", "upstox")
    if source == "upstox":
        start = date.fromisoformat(a.start)
        end = date.fromisoformat(a.end) if a.end else nse.now_ist().date() - timedelta(days=1)
        bars = {s: load_upstox(s, nse.symbol_info(cfg, s)["upstox"], start, end, a.offline) for s in syms}
    else:
        bars = {s: load_history(s, nse.symbol_info(cfg, s)["yahoo"], a.offline) for s in syms}
    rr = float(a.target.rstrip("Rr"))
    short = cfg["allow_short"] and not a.long_only

    rows = run(bars, cfg, a.stop, rr, short)
    summary = {"ALL": summarize(rows), **{s: summarize([r for r in rows if r["symbol"] == s]) for s in syms}}
    first = min((b["dt"] for v in bars.values() for b in v), default=None)
    last = max((b["dt"] for v in bars.values() for b in v), default=None)

    print(f"ORB backtest {first:%Y-%m-%d} -> {last:%Y-%m-%d}   stop {a.stop}, target {a.target}, "
          f"{'long only' if not short else 'long + short'}\n")
    print(f"{'':<10} {'trades':>6} {'win%':>6} {'avgR':>7} {'totalR':>7} {'maxDD':>7} {'PF':>5}  "
          f"{'T/S/F':>9} {'P&L (sized)':>12} {'P&L 1 lot':>11}")
    for k, s in summary.items():
        print(f"{k:<10} {s['trades']:>6} {s['win_rate']:>6} {s['avg_r']:>7} {s['total_r']:>7} "
              f"{s['max_dd_r']:>7} {str(s['profit_factor']):>5}  "
              f"{s['targets']:>3}/{s['stops']}/{s['flat']:<3} {nse.inr(s['pnl_inr']):>12} {nse.inr(s['pnl_inr_1lot']):>11}")
    if summary["ALL"]["too_big"]:
        print(f"\n{summary['ALL']['too_big']} trade(s) were too big for max_loss_per_trade_inr (0 lots): "
              f"counted in R and 1-lot P&L, not in sized P&L.")

    grid = []
    if a.grid:
        print("\nRule variants (all symbols):")
        for sr in STOPS:
            for tg in TARGETS:
                for ls in ([False, True] if cfg["allow_short"] else [True]):
                    s = summarize(run(bars, cfg, sr, float(tg.rstrip("R")), not ls))
                    grid.append({"stop": sr, "target": tg, "long_only": ls, **s})
        for g in sorted(grid, key=lambda g: -g["total_r"])[:8]:
            print(f"  {g['stop']:<12} {g['target']:<5} {'long' if g['long_only'] else 'both':<5} "
                  f"trades {g['trades']:>3}  win {g['win_rate']:>5}%  avgR {g['avg_r']:>6}  totalR {g['total_r']:>6}")

    if a.out:
        nse.save_json(nse.Path(a.out), {
            "generated": nse.now_ist().isoformat(timespec="minutes"),
            "period": {"from": first.date().isoformat(), "to": last.date().isoformat()},
            "rules": {"stop": a.stop, "target": a.target, "long_short": "both" if short else "long",
                      "or_minutes": cfg["or_minutes"], "entry_window": f"{cfg['no_entries_before']}-{cfg['no_entries_after']}",
                      "flat_by": cfg["flat_by"], "slippage_points": cfg["slippage_points"],
                      "max_loss_per_trade_inr": cfg["max_loss_per_trade_inr"], "max_lots": cfg["max_lots"],
                      "lot_sizes": {s: cfg["symbols"][s]["lot_size"] for s in syms}},
            "summary": summary, "rows": rows, "grid": grid,
        })
        print(f"\nWrote {a.out}")

    if a.export_dir:
        out = nse.Path(a.export_dir)
        code = nse.Path(__file__).read_text(encoding="utf-8")
        rules = (f"stop {a.stop}, target {a.target}, {'long + short' if short else 'long only'}, "
                 f"OR {cfg['or_minutes']}m, entries {cfg['no_entries_before']}-{cfg['no_entries_after']} IST, "
                 f"flat by {cfg['flat_by']}, slippage {cfg['slippage_points']} pt, "
                 f"max loss {nse.inr(cfg['max_loss_per_trade_inr'])}/trade, max {cfg['max_lots']} lots, "
                 + ", ".join(f"{s} lot {cfg['symbols'][s]['lot_size']}" for s in syms))
        meta = [
            {"label": "backtest.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Command", "value": "py skills/in-backtest/backtest.py"
                + (f" --stop {a.stop}" if a.stop != "or-mid" else "")
                + (f" --target {a.target}" if a.target != "2R" else "")
                + (" --long-only" if a.long_only else "") + (" --grid" if a.grid else "")
                + (f" --source {source}" + (f" --from {a.start}" if source == "upstox" else ""))},
            {"label": "Input", "value": ("Upstox" if source == "upstox" else "Yahoo Finance") + " 5-minute bars, " + ", ".join(
                f"{s} ({cfg['symbols'][s][source]})" for s in syms)
                + f", {first:%Y-%m-%d} to {last:%Y-%m-%d}"},
            {"label": "Rules", "value": rules},
        ]
        trades = [dict(id=f"{t['date']} {t['symbol']}", **t) for t in rows if t["status"] == "trade"]
        nse.save_json(out / "trades.json", {"rows": trades, "meta": meta})
        g_rows = [{"id": f"{g['stop']}|{g['target']}|{'long' if g['long_only'] else 'both'}",
                   "stop": g["stop"], "target": g["target"],
                   "mode": "long only" if g["long_only"] else "long + short",
                   **{k: g[k] for k in ("trades", "win_rate", "total_r", "avg_r", "max_dd_r", "profit_factor")}}
                  for g in grid]
        nse.save_json(out / "grid.json", {"rows": g_rows, "meta": meta})
        print(f"Wrote {out / 'trades.json'} ({len(trades)} trades) and grid.json ({len(g_rows)} variants)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
