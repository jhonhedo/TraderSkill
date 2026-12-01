"""
fx-timemachine — Backtest the current XAUUSD/BTCUSD plan on real MT5 history.

Reads trader/plan.json (written by fx-exit) and replays every matching
session over the last N days of M5 bars, then runs 10,000 Monte Carlo
simulations drawn from the actual bar-by-bar return distribution.

Usage:
    py -3.12 timemachine.py [--from-plan] [--sessions N] [--json] [--no-monte-carlo]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent          # d:\Development\SM
PLAN_PATH = REPO_ROOT / "trader" / "plan.json"

# ---------------------------------------------------------------------------
# Session windows (UTC hour of session open)
# ---------------------------------------------------------------------------

SESSION_OPEN_UTC: dict[str, int] = {
    "NY":     13,   # 13:00 UTC = 09:00 ET (summer) / 14:00 UTC = 09:00 ET (winter)
    "LONDON": 8,    # 08:00 UTC
    "ASIA":   0,    # 00:00 UTC (Tokyo)
    "SYDNEY": 22,   # 22:00 UTC previous day
}

SESSION_CLOSE_OFFSET_HOURS: dict[str, int] = {
    "NY":     7,    # close at 20:00 UTC
    "LONDON": 8,    # close at 16:00 UTC
    "ASIA":   8,    # close at 08:00 UTC
    "SYDNEY": 6,    # close at 04:00 UTC
}


# ---------------------------------------------------------------------------
# MT5 helpers
# ---------------------------------------------------------------------------

def require_mt5() -> Any:
    """Import MetaTrader5, connect, return module or exit."""
    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError:
        print("ERROR: MetaTrader5 package not installed. Run: pip install MetaTrader5")
        sys.exit(1)

    if not mt5.initialize(timeout=3000):
        print("MT5 required for historical data")
        sys.exit(1)

    return mt5


def fetch_m5_bars(mt5: Any, symbol: str, count: int) -> list[dict]:
    """Return list of bar dicts with keys: time, open, high, low, close."""
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, count)
    if rates is None or len(rates) == 0:
        print(f"ERROR: No M5 data returned for {symbol}. Is the symbol in Market Watch?")
        mt5.shutdown()
        sys.exit(1)

    bars = []
    for r in rates:
        bars.append({
            "time":  datetime.fromtimestamp(r["time"], tz=timezone.utc),
            "open":  float(r["open"]),
            "high":  float(r["high"]),
            "low":   float(r["low"]),
            "close": float(r["close"]),
        })
    return bars


# ---------------------------------------------------------------------------
# Session identification
# ---------------------------------------------------------------------------

def session_open_hour(session: str) -> int:
    """Return UTC hour of session open (fallback to NY)."""
    return SESSION_OPEN_UTC.get(session.upper(), SESSION_OPEN_UTC["NY"])


def session_close_hour(session: str) -> int:
    open_h = session_open_hour(session)
    return (open_h + SESSION_CLOSE_OFFSET_HOURS.get(session.upper(), 7)) % 24


def bars_for_session(bars: list[dict], date: datetime.date, session: str) -> list[dict]:
    """Return all M5 bars belonging to the given date+session window."""
    open_h = session_open_hour(session)
    close_h = session_close_hour(session)

    result = []
    for b in bars:
        bt = b["time"]
        bar_date = bt.date()

        if close_h > open_h:
            # Same-day window
            if bar_date == date and open_h <= bt.hour < close_h:
                result.append(b)
        else:
            # Crosses midnight (e.g. SYDNEY)
            next_date = date + timedelta(days=1)
            if (bar_date == date and bt.hour >= open_h) or \
               (bar_date == next_date and bt.hour < close_h):
                result.append(b)

    return result


# ---------------------------------------------------------------------------
# ORB simulation
# ---------------------------------------------------------------------------

def simulate_session(
    session_bars: list[dict],
    or_minutes: int,
    entry: float,
    stop: float,
    target: float,
) -> dict:
    """
    Given M5 bars for one session, simulate an ORB trade.

    Returns dict with keys:
        triggered (bool), result ('target'|'stop'|'flat'|None), r_multiple (float)
    """
    or_bars_needed = or_minutes // 5
    if len(session_bars) < or_bars_needed + 1:
        return {"triggered": False, "result": None, "r_multiple": 0.0}

    or_bars = session_bars[:or_bars_needed]
    range_high = max(b["high"] for b in or_bars)

    # Determine pip distance for entry / stop / target
    risk = abs(entry - stop)
    reward = abs(target - entry)

    # Check if entry triggered: first post-OR bar that closes above range_high
    triggered = False
    trade_bars: list[dict] = []
    for i, b in enumerate(session_bars[or_bars_needed:], start=or_bars_needed):
        if b["close"] > range_high:
            triggered = True
            trade_bars = session_bars[i + 1:]  # bars after entry bar
            break

    if not triggered:
        return {"triggered": False, "result": None, "r_multiple": 0.0}

    # Walk forward; first to hit stop or target wins
    for b in trade_bars:
        # Check stop (low touches stop level)
        if b["low"] <= stop:
            return {"triggered": True, "result": "stop", "r_multiple": -1.0}
        # Check target (high touches target level)
        if b["high"] >= target:
            r = reward / risk if risk > 0 else 0.0
            return {"triggered": True, "result": "target", "r_multiple": r}

    # Session ended without hitting either
    if len(trade_bars) > 0:
        last_close = trade_bars[-1]["close"]
    else:
        last_close = entry
    r = (last_close - entry) / risk if risk > 0 else 0.0
    return {"triggered": True, "result": "flat", "r_multiple": r}


# ---------------------------------------------------------------------------
# Historical replay
# ---------------------------------------------------------------------------

def replay_history(
    bars: list[dict],
    session: str,
    or_minutes: int,
    entry: float,
    stop: float,
    target: float,
    days: int = 60,
) -> list[dict]:
    """Replay ORB on every session day in the last `days` calendar days."""
    now = datetime.now(tz=timezone.utc)
    cutoff = now - timedelta(days=days)

    # Collect unique session dates (only those within range)
    seen_dates: set[datetime.date] = set()
    for b in bars:
        if b["time"] >= cutoff:
            seen_dates.add(b["time"].date())

    results = []
    for date in sorted(seen_dates):
        sb = bars_for_session(bars, date, session)
        if len(sb) < 6:   # need at least the OR + one bar
            continue
        r = simulate_session(sb, or_minutes, entry, stop, target)
        r["date"] = date.isoformat()
        results.append(r)

    return results


# ---------------------------------------------------------------------------
# Monte Carlo
# ---------------------------------------------------------------------------

def compute_bar_returns(bars: list[dict]) -> list[float]:
    """Compute bar-by-bar returns (close/open - 1) across all bars."""
    returns = []
    for b in bars:
        if b["open"] != 0:
            returns.append(b["close"] / b["open"] - 1.0)
    return returns if returns else [0.0]


def monte_carlo(
    bars: list[dict],
    entry: float,
    stop: float,
    target: float,
    or_minutes: int,
    n: int = 10_000,
    seed: int = 42,
) -> dict:
    """
    Run `n` Monte Carlo simulations by drawing random bar sequences.
    Each sim constructs a synthetic price path and checks stop/target.
    """
    rng = random.Random(seed)
    returns = compute_bar_returns(bars)

    risk = abs(entry - stop)
    reward = abs(target - entry)

    target_count = 0
    stop_count = 0
    flat_count = 0
    r_sum = 0.0

    # Number of bars to simulate per session (288 M5 bars = 1 day)
    sim_bars = 288

    for _ in range(n):
        price = entry
        hit_target = False
        hit_stop = False

        # Skip the OR period (or_minutes // 5 bars) — assume entry triggered
        for _ in range(sim_bars):
            ret = rng.choice(returns)
            # Simulate bar: price moves by ret
            bar_low = price * (1 + min(ret, 0) * 2)   # simple approximation
            bar_high = price * (1 + max(ret, 0) * 2)
            price = price * (1 + ret)

            if bar_low <= stop:
                hit_stop = True
                break
            if bar_high >= target:
                hit_target = True
                break

        if hit_target:
            target_count += 1
            r_sum += reward / risk if risk > 0 else 0.0
        elif hit_stop:
            stop_count += 1
            r_sum -= 1.0
        else:
            flat_count += 1
            # Flat: closed at current price
            r_flat = (price - entry) / risk if risk > 0 else 0.0
            r_sum += r_flat

    total = n
    return {
        "n": n,
        "target_pct": target_count / total * 100,
        "stop_pct":   stop_count   / total * 100,
        "flat_pct":   flat_count   / total * 100,
        "avg_r":      r_sum / total,
    }


# ---------------------------------------------------------------------------
# Streak analysis
# ---------------------------------------------------------------------------

def compute_streaks(results: list[dict]) -> tuple[int, int]:
    """Return (worst_stop_streak, best_target_streak)."""
    triggered = [r for r in results if r["triggered"]]

    worst_stop = 0
    best_target = 0
    cur_stop = 0
    cur_target = 0

    for r in triggered:
        if r["result"] == "stop":
            cur_stop += 1
            cur_target = 0
        elif r["result"] == "target":
            cur_target += 1
            cur_stop = 0
        else:
            cur_stop = 0
            cur_target = 0

        worst_stop = max(worst_stop, cur_stop)
        best_target = max(best_target, cur_target)

    return worst_stop, best_target


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

def verdict(target_rate: float, stop_rate: float, r_multiple: float) -> str:
    """Generate EV verdict string."""
    ev = target_rate * r_multiple - stop_rate * 1.0
    threshold_pass = 1.0 / (1.0 + r_multiple) if r_multiple > 0 else 0.5
    threshold_pct = threshold_pass * 100

    if ev > 0.3:
        return (
            f"POSITIVE EV — expected value {ev:+.2f}R at this R:R. "
            f"At {r_multiple:.2f}R you need >{threshold_pct:.0f}% win rate to break even."
        )
    elif ev < 0:
        return (
            f"NEGATIVE EV ({ev:+.2f}R) — skip this setup. "
            f"Need >{threshold_pct:.0f}% to break even; historical rate is too low."
        )
    else:
        return (
            f"MARGINAL EV ({ev:+.2f}R) — watch for additional confirmation before entry. "
            f"Need >{threshold_pct:.0f}% win rate to break even."
        )


def coin_flip_note(target_pct: float, r_multiple: float) -> str:
    threshold = 100.0 / (1.0 + r_multiple) if r_multiple > 0 else 50.0
    if abs(target_pct - 50.0) < 10:
        return f"COIN FLIP — this setup triggers often but wins ~half the time."
    return f"At {r_multiple:.2f}R the expected value is positive if target rate > {threshold:.0f}%."


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def print_report(
    plan: dict,
    hist: list[dict],
    mc: dict | None,
    worst_stop: int,
    best_target: int,
) -> None:
    symbol = plan.get("symbol", "???")
    session = plan.get("session", "NY")
    entry = plan.get("entry", 0.0)
    stop = plan.get("stop", 0.0)
    target = plan.get("target", 0.0)
    stop_pips = plan.get("stop_pips", abs(entry - stop))
    rr = plan.get("reward_risk", 0.0)
    setup = plan.get("setup", "ORB")

    print(f"\nTime Machine — {symbol} {session} session {setup}")
    print(f"Plan: entry {entry:.2f}, stop {stop:.2f} ({stop_pips:.0f} pips), "
          f"target {target:.2f} ({abs(target-entry):.0f} pips), {rr:.2f}R\n")

    # Historical
    triggered = [r for r in hist if r["triggered"]]
    total_sessions = len(hist)
    trig_count = len(triggered)
    tgt_count = sum(1 for r in triggered if r["result"] == "target")
    stp_count = sum(1 for r in triggered if r["result"] == "stop")
    flt_count = sum(1 for r in triggered if r["result"] == "flat")
    avg_r = (sum(r["r_multiple"] for r in triggered) / trig_count) if trig_count else 0.0

    trig_pct   = trig_count / total_sessions * 100 if total_sessions else 0
    tgt_rate   = tgt_count / trig_count if trig_count else 0
    stp_rate   = stp_count / trig_count if trig_count else 0

    print(f"Historical replay (last 60 days, {session} sessions):")
    print(f"  Sessions scanned:  {total_sessions}")
    print(f"  ORB triggered:     {trig_count} of {total_sessions} ({trig_pct:.1f}%)")
    print(f"  Of triggered sessions:")
    print(f"    Target hit first: {tgt_count} of {trig_count} ({tgt_rate*100:.1f}%)")
    print(f"    Stop hit first:   {stp_count} of {trig_count} ({stp_rate*100:.1f}%)")
    print(f"    Neither (flat):    {flt_count} of {trig_count} ({flt_count/trig_count*100:.1f}%)" if trig_count else "    Neither (flat):    0 of 0 (0.0%)")
    print(f"  Average R (triggered): {avg_r:+.2f}R")

    # Monte Carlo
    if mc:
        print(f"\nMonte Carlo ({mc['n']:,} simulations):")
        print(f"  Target first: {mc['target_pct']:.1f}%")
        print(f"  Stop first:   {mc['stop_pct']:.1f}%")
        print(f"  Neither:      {mc['flat_pct']:.1f}%")
        print(f"  Average R: {mc['avg_r']:+.2f}R")
        note = coin_flip_note(mc["target_pct"], rr)
        verd = verdict(mc["target_pct"] / 100, mc["stop_pct"] / 100, rr)
        print(f"  Verdict: {note}")
        print(f"  {verd}")

    print(f"\nWorst streak: {worst_stop} consecutive stops.")
    print(f"Best streak:  {best_target} consecutive targets.\n")


def print_json(
    plan: dict,
    hist: list[dict],
    mc: dict | None,
    worst_stop: int,
    best_target: int,
) -> None:
    triggered = [r for r in hist if r["triggered"]]
    trig_count = len(triggered)
    tgt_count = sum(1 for r in triggered if r["result"] == "target")
    stp_count = sum(1 for r in triggered if r["result"] == "stop")
    flt_count = sum(1 for r in triggered if r["result"] == "flat")
    avg_r = (sum(r["r_multiple"] for r in triggered) / trig_count) if trig_count else 0.0

    output = {
        "plan": plan,
        "historical": {
            "sessions_scanned": len(hist),
            "triggered": trig_count,
            "target_count": tgt_count,
            "stop_count": stp_count,
            "flat_count": flt_count,
            "avg_r": round(avg_r, 4),
            "sessions": hist,
        },
        "monte_carlo": mc,
        "streaks": {
            "worst_stop": worst_stop,
            "best_target": best_target,
        },
    }
    print(json.dumps(output, indent=2, default=str))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="fx-timemachine: backtest ORB plan on MT5 history")
    p.add_argument("--from-plan", action="store_true", default=True,
                   help="Read trader/plan.json (default)")
    p.add_argument("--sessions", type=int, default=60, metavar="N",
                   help="Number of calendar days to look back (default 60)")
    p.add_argument("--json", action="store_true", dest="as_json",
                   help="Output machine-readable JSON")
    p.add_argument("--no-monte-carlo", action="store_true",
                   help="Skip Monte Carlo simulations")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    # 1. Read plan
    if not PLAN_PATH.exists():
        print(f"ERROR: {PLAN_PATH} not found. Run fx-exit first to create a plan.")
        sys.exit(1)

    with open(PLAN_PATH, encoding="utf-8") as f:
        plan = json.load(f)

    symbol    = plan.get("symbol", "XAUUSD")
    entry     = float(plan.get("entry", 0))
    stop      = float(plan.get("stop", 0))
    target    = float(plan.get("target", 0))
    or_mins   = int(plan.get("or_minutes", 15))
    session   = plan.get("session", "NY").upper()

    if entry == 0 or stop == 0 or target == 0:
        print("ERROR: plan.json missing entry/stop/target values.")
        sys.exit(1)

    # 2. Connect to MT5 and fetch bars
    mt5 = require_mt5()

    bars_per_day = 288   # 24 h × 12 five-minute bars
    total_bars = args.sessions * bars_per_day + bars_per_day  # +1 day buffer
    bars = fetch_m5_bars(mt5, symbol, total_bars)
    mt5.shutdown()

    # 3. Historical replay
    hist = replay_history(bars, session, or_mins, entry, stop, target, days=args.sessions)

    # 4. Monte Carlo
    mc: dict | None = None
    if not args.no_monte_carlo:
        mc = monte_carlo(bars, entry, stop, target, or_mins, n=10_000)

    # 5. Streak analysis
    worst_stop, best_target = compute_streaks(hist)

    # 6. Output
    if args.as_json:
        print_json(plan, hist, mc, worst_stop, best_target)
    else:
        print_report(plan, hist, mc, worst_stop, best_target)


if __name__ == "__main__":
    main()
