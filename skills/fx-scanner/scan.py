"""
fx-scanner/scan.py
------------------
FX/Crypto Chart Scanner using MetaTrader 5 bars.
Scans XAUUSD and BTCUSD for daily setups and session opening-range breakouts.

Usage:
    py -3.12 scan.py daily [--symbols XAUUSD,BTCUSD] [--json] [--no-write]
    py -3.12 scan.py orb   [--symbols XAUUSD,BTCUSD] [--session london|ny|asia]
                           [--or-minutes 15] [--json] [--no-write]
"""

import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# 1. Guard: MetaTrader5 package
# ---------------------------------------------------------------------------
try:
    import MetaTrader5 as mt5
except ImportError:
    print("MetaTrader5 package not installed.")
    print("Run: py -3.12 -m pip install MetaTrader5")
    sys.exit(1)

import argparse
import json
import os
from datetime import datetime, timezone, timedelta

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
TRADER_DIR = os.path.join(REPO_ROOT, "trader")
WATCHLIST_PATH = os.path.join(TRADER_DIR, "watchlist.json")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_SYMBOLS = ["XAUUSD", "BTCUSD"]
SESSION_OPENS_UTC = {
    "london": 8,
    "ny": 13,
    "asia": 0,
}

# ---------------------------------------------------------------------------
# MT5 helpers
# ---------------------------------------------------------------------------

def connect_mt5():
    """Initialise MT5. Exit 1 with a clear message if not available."""
    if not mt5.initialize(timeout=3000):
        print("MT5 terminal is not running. Please open MetaTrader 5 and log into your demo account.")
        mt5.shutdown()
        sys.exit(1)


def fetch_d1_bars(symbol: str, count: int = 30):
    """Return D1 OHLCV numpy array (newest last) or None."""
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_D1, 0, count)
    if rates is None or len(rates) == 0:
        print(f"  [WARN] No D1 data for {symbol}: {mt5.last_error()}")
        return None
    return rates


def fetch_m5_bars(symbol: str, count: int = 100):
    """Return M5 OHLCV numpy array (newest last) or None."""
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, count)
    if rates is None or len(rates) == 0:
        print(f"  [WARN] No M5 data for {symbol}: {mt5.last_error()}")
        return None
    return rates


# ---------------------------------------------------------------------------
# Technical helpers
# ---------------------------------------------------------------------------

def rsi14(closes) -> list[float]:
    """Compute RSI-14 using Wilder smoothing. Returns list same length as closes."""
    period = 14
    rsi = [float("nan")] * len(closes)
    if len(closes) < period + 1:
        return rsi

    gains, losses = [], []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        rsi[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        rsi[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        if avg_loss == 0:
            rsi[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi[i] = 100.0 - (100.0 / (1.0 + rs))

    return rsi


# ---------------------------------------------------------------------------
# Setup detectors
# ---------------------------------------------------------------------------

def detect_daily_setups(symbol: str, bars) -> list[str]:
    """Return list of setup names that fired on the most recent bar."""
    closes = [float(b["close"]) for b in bars]
    setups = []

    n = len(closes)
    if n < 25:
        print(f"  [WARN] {symbol}: not enough D1 bars ({n}), need 25+")
        return setups

    last = closes[-1]
    prev_19 = closes[-20:-1]
    prev_close = closes[-2]

    # breakout_20d
    if last > max(prev_19):
        setups.append("breakout_20d")

    # bull_flag: up >10% over bars[-25:-5], then last 5 closes within 5% range
    if n >= 25:
        base = closes[-25]
        peak_window = closes[-25:-5]
        if peak_window and base > 0:
            pct_move = (max(peak_window) - base) / base * 100
            flag_closes = closes[-5:]
            flag_range_pct = (max(flag_closes) - min(flag_closes)) / min(flag_closes) * 100 if min(flag_closes) > 0 else 999
            if pct_move > 10 and flag_range_pct <= 5:
                setups.append("bull_flag")

    # reclaim_ma20
    if n >= 20:
        ma20 = sum(closes[-20:]) / 20
        if prev_close < ma20 and last >= ma20:
            setups.append("reclaim_ma20")

    # RSI setups
    rsi_vals = rsi14(closes)
    if not any(v != v for v in rsi_vals[-2:]):  # not NaN
        rsi_last = rsi_vals[-1]
        rsi_prev = rsi_vals[-2]
        if rsi_last < 30:
            setups.append("oversold")
        if rsi_prev < 30 and last > prev_close:
            setups.append("oversold_bounce")

    return setups


def detect_orb(symbol: str, bars, session: str, or_minutes: int):
    """
    Detect ORB trigger.
    Returns dict: {"triggered": bool, "trigger_time": str|None, "trigger_price": float|None,
                   "or_high": float, "or_low": float, "status": str}
    """
    session_hour_utc = SESSION_OPENS_UTC[session]
    today = datetime.now(timezone.utc).date()

    # Filter bars: only bars whose open time is today
    session_open_ts = datetime(today.year, today.month, today.day,
                               session_hour_utc, 0, 0, tzinfo=timezone.utc).timestamp()
    session_close_ts = session_open_ts + 8 * 3600  # 8-hour session window

    range_end_ts = session_open_ts + or_minutes * 60

    range_bars = [b for b in bars if session_open_ts <= b["time"] < range_end_ts]
    post_range_bars = [b for b in bars if b["time"] >= range_end_ts]

    if not range_bars:
        return {"triggered": False, "status": "NOT_OPEN_YET",
                "or_high": 0.0, "or_low": 0.0,
                "trigger_time": None, "trigger_price": None}

    or_high = max(float(b["high"]) for b in range_bars)
    or_low = min(float(b["low"]) for b in range_bars)

    now_ts = datetime.now(timezone.utc).timestamp()

    if not post_range_bars:
        if now_ts < range_end_ts:
            return {"triggered": False, "status": "RANGE_FORMING",
                    "or_high": or_high, "or_low": or_low,
                    "trigger_time": None, "trigger_price": None}
        return {"triggered": False, "status": "WAITING",
                "or_high": or_high, "or_low": or_low,
                "trigger_time": None, "trigger_price": None}

    for b in post_range_bars:
        if float(b["close"]) > or_high:
            t = datetime.fromtimestamp(b["time"], tz=timezone.utc).isoformat()
            return {"triggered": True, "status": "TRIGGERED",
                    "or_high": or_high, "or_low": or_low,
                    "trigger_time": t, "trigger_price": float(b["close"])}

    if now_ts > session_close_ts:
        return {"triggered": False, "status": "EXPIRED",
                "or_high": or_high, "or_low": or_low,
                "trigger_time": None, "trigger_price": None}

    return {"triggered": False, "status": "WAITING",
            "or_high": or_high, "or_low": or_low,
            "trigger_time": None, "trigger_price": None}


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------

def cmd_daily(symbols: list[str], write: bool, as_json: bool) -> list[dict]:
    """Run daily setup scan."""
    hits = []
    print(f"\n=== Daily Scan  [{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC] ===")
    for sym in symbols:
        bars = fetch_d1_bars(sym, 30)
        if bars is None:
            continue
        setups = detect_daily_setups(sym, bars)
        last_price = float(bars[-1]["close"])
        if setups:
            print(f"  {sym}  ${last_price:,.2f}  =>  {', '.join(setups)}")
            hits.append({"symbol": sym, "setups": setups, "price": last_price})
        else:
            print(f"  {sym}  ${last_price:,.2f}  =>  (no setups)")

    payload = {
        "mode": "daily",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "hits": hits,
    }

    if write:
        _write_watchlist(payload)

    if as_json:
        print(json.dumps(payload, indent=2))

    _print_summary(symbols, hits, mode="daily")
    return hits


def cmd_orb(symbols: list[str], session: str, or_minutes: int,
            write: bool, as_json: bool) -> list[dict]:
    """Run ORB scan."""
    hits = []
    print(f"\n=== ORB Scan  session={session}  or_minutes={or_minutes}"
          f"  [{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC] ===")

    for sym in symbols:
        bars = fetch_m5_bars(sym, 100)
        if bars is None:
            continue
        result = detect_orb(sym, bars, session, or_minutes)
        or_high = result["or_high"]
        or_low = result["or_low"]
        status = result["status"]
        last_price = float(bars[-1]["close"])

        if result["triggered"]:
            print(f"  {sym}  TRIGGERED  time={result['trigger_time']}  "
                  f"price=${result['trigger_price']:,.2f}  "
                  f"OR=[{or_low:,.2f}–{or_high:,.2f}]")
            hits.append({"symbol": sym, "setups": ["orb"], "price": result["trigger_price"],
                         "or_high": or_high, "or_low": or_low,
                         "trigger_time": result["trigger_time"]})
        else:
            print(f"  {sym}  {status}  last=${last_price:,.2f}  "
                  f"OR_HIGH={or_high:,.2f}  OR_LOW={or_low:,.2f}")

    payload = {
        "mode": "orb",
        "session": session,
        "or_minutes": or_minutes,
        "as_of": datetime.now(timezone.utc).isoformat(),
        "hits": hits,
    }

    if write:
        _write_watchlist(payload)

    if as_json:
        print(json.dumps(payload, indent=2))

    _print_summary(symbols, hits, mode="orb")
    return hits


# ---------------------------------------------------------------------------
# IO helpers
# ---------------------------------------------------------------------------

def _write_watchlist(payload: dict):
    os.makedirs(TRADER_DIR, exist_ok=True)
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"\n  Wrote {WATCHLIST_PATH}")


def _print_summary(symbols: list[str], hits: list[dict], mode: str):
    n_hits = len(hits)
    print(f"\nSummary: scanned {len(symbols)} symbol(s) | "
          f"{n_hits} hit(s) | mode={mode} | "
          f"time={datetime.now(timezone.utc).strftime('%H:%M:%S')} UTC")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan.py",
        description="FX/Crypto Chart Scanner (MetaTrader 5)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # -- daily --
    p_daily = sub.add_parser("daily", help="Daily setup scan (D1 bars)")
    p_daily.add_argument("--symbols", default="XAUUSD,BTCUSD",
                         help="Comma-separated symbols (default: XAUUSD,BTCUSD)")
    p_daily.add_argument("--json", dest="as_json", action="store_true",
                         help="Print JSON output")
    p_daily.add_argument("--no-write", dest="write", action="store_false",
                         help="Skip writing watchlist.json")
    p_daily.set_defaults(write=True)

    # -- orb --
    p_orb = sub.add_parser("orb", help="Session opening-range breakout scan (M5 bars)")
    p_orb.add_argument("--symbols", default="XAUUSD,BTCUSD",
                       help="Comma-separated symbols (default: XAUUSD,BTCUSD)")
    p_orb.add_argument("--session", choices=["london", "ny", "asia"], default="ny",
                       help="Session: london (08:00 UTC), ny (13:00 UTC), asia (00:00 UTC)")
    p_orb.add_argument("--or-minutes", type=int, default=15,
                       help="Opening-range duration in minutes (default: 15)")
    p_orb.add_argument("--json", dest="as_json", action="store_true",
                       help="Print JSON output")
    p_orb.add_argument("--no-write", dest="write", action="store_false",
                       help="Skip writing watchlist.json")
    p_orb.set_defaults(write=True)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    connect_mt5()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        print("No symbols specified.")
        sys.exit(1)

    try:
        if args.command == "daily":
            cmd_daily(symbols, write=args.write, as_json=args.as_json)
        elif args.command == "orb":
            cmd_orb(symbols, session=args.session, or_minutes=args.or_minutes,
                    write=args.write, as_json=args.as_json)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
