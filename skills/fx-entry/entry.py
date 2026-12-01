"""
fx-entry/entry.py
-----------------
FX Entry Timer using MetaTrader 5 bars.
Watches XAUUSD or BTCUSD bar by bar and calls the entry the moment a
5-minute bar CLOSES above the session opening-range high.

Usage:
    py -3.12 entry.py check XAUUSD [--session ny] [--or-minutes 15]
    py -3.12 entry.py watch XAUUSD --until 17:00 [--session ny] [--write]
    py -3.12 entry.py watchlist [--session ny]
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
import time
from datetime import datetime, timezone, timedelta

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))
TRADER_DIR = os.path.join(REPO_ROOT, "trader")
ENTRY_PATH = os.path.join(TRADER_DIR, "entry.json")
WATCHLIST_PATH = os.path.join(TRADER_DIR, "watchlist.json")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SESSION_OPENS_UTC = {
    "london": 8,
    "ny": 13,
    "asia": 0,
}

# pip size per symbol: XAUUSD pip = $0.01/oz (0.01), BTCUSD pip = $1.00
PIP_SIZE = {
    "XAUUSD": 0.01,
    "BTCUSD": 1.0,
}

DEFAULT_PIP_SIZE = 0.01

# ---------------------------------------------------------------------------
# MT5 helpers
# ---------------------------------------------------------------------------

def connect_mt5():
    """Initialise MT5. Exit 1 with a clear message if not available."""
    if not mt5.initialize(timeout=3000):
        print("MT5 terminal is not running. Please open MetaTrader 5 and log into your demo account.")
        mt5.shutdown()
        sys.exit(1)


def fetch_m5_bars(symbol: str, count: int = 200):
    """Return M5 OHLCV numpy array (oldest-first by time) or None."""
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, count)
    if rates is None or len(rates) == 0:
        print(f"  [WARN] No M5 data for {symbol}: {mt5.last_error()}")
        return None
    # copy_rates_from_pos returns newest first in some versions — sort by time
    rates_sorted = sorted(rates, key=lambda b: b["time"])
    return rates_sorted


# ---------------------------------------------------------------------------
# Core ORB logic
# ---------------------------------------------------------------------------

def pip_size(symbol: str) -> float:
    return PIP_SIZE.get(symbol.upper(), DEFAULT_PIP_SIZE)


def build_orb_result(symbol: str, bars, session: str, or_minutes: int) -> dict:
    """
    Build an ORB result dict for the current session.

    Returns:
        {
            "status": "TRIGGERED"|"WAITING"|"EXPIRED"|"NOT_OPEN_YET"|"RANGE_FORMING",
            "symbol": str,
            "session": str,
            "or_high": float,
            "or_low": float,
            "or_minutes": int,
            "trigger_time": str|None,
            "trigger_price": float|None,
            "last_close": float,
            "pips_over": int|None,
            "pips_away": int|None,
        }
    """
    session_hour = SESSION_OPENS_UTC[session]
    today = datetime.now(timezone.utc).date()
    session_open_ts = datetime(today.year, today.month, today.day,
                               session_hour, 0, 0, tzinfo=timezone.utc).timestamp()
    range_end_ts = session_open_ts + or_minutes * 60
    session_close_ts = session_open_ts + 8 * 3600  # 8-hour session

    now_ts = datetime.now(timezone.utc).timestamp()
    ps = pip_size(symbol)

    range_bars = [b for b in bars if session_open_ts <= b["time"] < range_end_ts]
    post_range_bars = [b for b in bars if b["time"] >= range_end_ts]
    last_close = float(bars[-1]["close"]) if bars else 0.0

    base = {
        "symbol": symbol,
        "session": session,
        "or_minutes": or_minutes,
        "last_close": last_close,
        "trigger_time": None,
        "trigger_price": None,
        "pips_over": None,
        "pips_away": None,
        "or_high": 0.0,
        "or_low": 0.0,
    }

    if not range_bars:
        if now_ts < session_open_ts:
            return {**base, "status": "NOT_OPEN_YET"}
        return {**base, "status": "RANGE_FORMING"}

    or_high = max(float(b["high"]) for b in range_bars)
    or_low = min(float(b["low"]) for b in range_bars)
    base["or_high"] = or_high
    base["or_low"] = or_low

    # Check for trigger in post-range bars
    for b in post_range_bars:
        close = float(b["close"])
        if close > or_high:
            t = datetime.fromtimestamp(b["time"], tz=timezone.utc).isoformat()
            pips_over = int(round((close - or_high) / ps))
            return {**base, "status": "TRIGGERED",
                    "trigger_time": t, "trigger_price": close,
                    "pips_over": pips_over}

    # No trigger yet
    if now_ts > session_close_ts:
        return {**base, "status": "EXPIRED"}

    if now_ts < range_end_ts:
        return {**base, "status": "RANGE_FORMING"}

    pips_away = int(round((or_high - last_close) / ps))
    return {**base, "status": "WAITING", "pips_away": max(pips_away, 0)}


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def print_result(result: dict):
    status = result["status"]
    sym = result["symbol"]
    ps = pip_size(sym)

    if status == "TRIGGERED":
        print(
            f"  {sym}  TRIGGERED  time={result['trigger_time']}  "
            f"price=${result['trigger_price']:,.2f}  "
            f"OR=[{result['or_low']:,.2f}–{result['or_high']:,.2f}]  "
            f"pips_over={result['pips_over']}"
        )
    elif status == "WAITING":
        print(
            f"  {sym}  WAITING  last=${result['last_close']:,.2f}  "
            f"OR_HIGH={result['or_high']:,.2f}  "
            f"pips_away={result['pips_away']}"
        )
    elif status == "EXPIRED":
        print(
            f"  {sym}  EXPIRED  OR=[{result['or_low']:,.2f}–{result['or_high']:,.2f}]  "
            f"last=${result['last_close']:,.2f}"
        )
    elif status == "NOT_OPEN_YET":
        print(f"  {sym}  NOT OPEN YET  (session={result['session']})")
    elif status == "RANGE_FORMING":
        print(
            f"  {sym}  RANGE FORMING  "
            f"partial OR=[{result['or_low']:,.2f}–{result['or_high']:,.2f}]"
        )
    else:
        print(f"  {sym}  {status}")


def write_entry(result: dict):
    os.makedirs(TRADER_DIR, exist_ok=True)
    payload = {
        "symbol": result["symbol"],
        "setup": "orb",
        "session": result["session"],
        "status": result["status"].lower(),
        "time": result["trigger_time"],
        "price": result["trigger_price"],
        "or_high": result["or_high"],
        "or_low": result["or_low"],
        "or_minutes": result["or_minutes"],
        "pips_over": result["pips_over"],
    }
    with open(ENTRY_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"\n  Wrote {ENTRY_PATH}")


# ---------------------------------------------------------------------------
# Subcommand: check
# ---------------------------------------------------------------------------

def cmd_check(symbol: str, session: str, or_minutes: int,
              write: bool, as_json: bool):
    """Single-shot ORB check for one symbol."""
    print(f"\n=== ORB Check  {symbol}  session={session}  "
          f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC] ===")

    bars = fetch_m5_bars(symbol, 200)
    if bars is None:
        sys.exit(1)

    result = build_orb_result(symbol, bars, session, or_minutes)
    print_result(result)

    if as_json:
        print(json.dumps(result, indent=2, default=str))

    if write and result["status"] == "TRIGGERED":
        write_entry(result)

    return result


# ---------------------------------------------------------------------------
# Subcommand: watch
# ---------------------------------------------------------------------------

def cmd_watch(symbol: str, session: str, or_minutes: int,
              until_str: str, write: bool, as_json: bool):
    """Poll every 60 s until trigger or expiry."""
    # Parse --until HH:MM as UTC today
    today = datetime.now(timezone.utc).date()
    try:
        hh, mm = map(int, until_str.split(":"))
    except ValueError:
        print(f"Invalid --until value '{until_str}', expected HH:MM")
        sys.exit(1)

    until_dt = datetime(today.year, today.month, today.day, hh, mm, 0, tzinfo=timezone.utc)
    last_bar_time = None

    print(f"\n=== ORB Watch  {symbol}  session={session}  until={until_str} UTC ===")

    while True:
        now_utc = datetime.now(timezone.utc)
        if now_utc > until_dt:
            print(f"  {now_utc.strftime('%H:%M:%S')} UTC — past --until {until_str}, exiting.")
            sys.exit(1)

        bars = fetch_m5_bars(symbol, 200)
        if bars is None:
            time.sleep(60)
            continue

        # Only print when a new bar has closed
        latest_bar_time = bars[-1]["time"]
        if latest_bar_time != last_bar_time:
            last_bar_time = latest_bar_time
            result = build_orb_result(symbol, bars, session, or_minutes)
            ts = now_utc.strftime("%H:%M:%S")
            print(f"  {ts} UTC  ", end="")
            print_result(result)

            if result["status"] == "TRIGGERED":
                if write:
                    write_entry(result)
                if as_json:
                    print(json.dumps(result, indent=2, default=str))
                sys.exit(0)

            if result["status"] == "EXPIRED":
                sys.exit(1)

        time.sleep(60)


# ---------------------------------------------------------------------------
# Subcommand: watchlist
# ---------------------------------------------------------------------------

def cmd_watchlist(session: str, or_minutes: int, write: bool, as_json: bool):
    """Run check on each symbol found in trader/watchlist.json."""
    if not os.path.exists(WATCHLIST_PATH):
        print(f"watchlist.json not found at {WATCHLIST_PATH}. Run fx-scanner first.")
        sys.exit(1)

    with open(WATCHLIST_PATH, "r", encoding="utf-8") as f:
        wl = json.load(f)

    hits = wl.get("hits", [])
    if not hits:
        print("Watchlist is empty. Run fx-scanner first.")
        return

    symbols = [h["symbol"] for h in hits]
    print(f"\n=== Watchlist ORB Check  session={session}  "
          f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC] ===")
    print(f"  Symbols: {', '.join(symbols)}")

    for sym in symbols:
        bars = fetch_m5_bars(sym, 200)
        if bars is None:
            continue
        result = build_orb_result(sym, bars, session, or_minutes)
        print_result(result)
        if write and result["status"] == "TRIGGERED":
            write_entry(result)
        if as_json:
            print(json.dumps(result, indent=2, default=str))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="entry.py",
        description="FX Entry Timer (MetaTrader 5)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # shared flags factory
    def add_common(p):
        p.add_argument("--session", choices=["london", "ny", "asia"], default="ny",
                       help="Session: london=08:00, ny=13:00, asia=00:00 UTC")
        p.add_argument("--or-minutes", type=int, default=15,
                       help="Opening-range duration in minutes (default 15)")
        p.add_argument("--interval", choices=["5m", "1m"], default="5m",
                       help="Bar interval (5m default; 1m for scalping)")
        p.add_argument("--json", dest="as_json", action="store_true",
                       help="Print JSON output")
        p.add_argument("--no-write", dest="write", action="store_false",
                       help="Skip writing entry.json")
        p.set_defaults(write=True)

    # -- check --
    p_check = sub.add_parser("check", help="Single-shot ORB status check")
    p_check.add_argument("symbol", help="Symbol to check, e.g. XAUUSD")
    add_common(p_check)

    # -- watch --
    p_watch = sub.add_parser("watch", help="Live watch: poll every 60 s for trigger")
    p_watch.add_argument("symbol", help="Symbol to watch, e.g. XAUUSD")
    p_watch.add_argument("--until", default="21:00", metavar="HH:MM",
                         help="Stop watching at this UTC time (default 21:00)")
    add_common(p_watch)

    # -- watchlist --
    p_wl = sub.add_parser("watchlist", help="Run check on all symbols in watchlist.json")
    add_common(p_wl)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    connect_mt5()

    try:
        if args.command == "check":
            cmd_check(
                symbol=args.symbol.upper(),
                session=args.session,
                or_minutes=args.or_minutes,
                write=args.write,
                as_json=args.as_json,
            )
        elif args.command == "watch":
            cmd_watch(
                symbol=args.symbol.upper(),
                session=args.session,
                or_minutes=args.or_minutes,
                until_str=args.until,
                write=args.write,
                as_json=args.as_json,
            )
        elif args.command == "watchlist":
            cmd_watchlist(
                session=args.session,
                or_minutes=args.or_minutes,
                write=args.write,
                as_json=args.as_json,
            )
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
