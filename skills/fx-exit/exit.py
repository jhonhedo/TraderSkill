"""
fx-exit — Exit Planner for XAUUSD / BTCUSD (MetaTrader 5)
Usage:
    python exit.py plan  [options]
    python exit.py show
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import date, datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]          # d:\Development\SM
TRADER = ROOT / "trader"
ENTRY_FILE = TRADER / "entry.json"
PLAN_FILE = TRADER / "plan.json"
CONFIG_FILE = TRADER / "config.json"

# ---------------------------------------------------------------------------
# Pip tables (fallback if MT5 unavailable)
# ---------------------------------------------------------------------------
PIP_SIZE: dict[str, float] = {
    "XAUUSD": 0.01,
    "BTCUSD": 1.0,
}
PIP_VALUE_PER_LOT: dict[str, float] = {
    "XAUUSD": 1.0,      # 100 oz × $0.01 = $1.00/pip (0.01) per standard lot (1.0 lot)
    "BTCUSD": 1.0,      # 1 BTC × $1.00/pip (1.00) per standard lot
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open() as f:
        return json.load(f)


def round_down_to_pip(price: float, pip_size: float) -> float:
    """Round price DOWN to nearest pip."""
    factor = 1.0 / pip_size
    return math.floor(price * factor) / factor


def pips_between(a: float, b: float, pip_size: float) -> int:
    """Signed pip count: a → b."""
    return round((b - a) / pip_size)


def fmt_price(price: float, pip_size: float) -> str:
    decimals = max(0, -int(math.floor(math.log10(pip_size))))
    return f"{price:.{decimals}f}"


def refuse(reason: str) -> None:
    print(f"REFUSED: {reason}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# MT5 helpers (optional)
# ---------------------------------------------------------------------------

def try_connect_mt5(symbol: str) -> tuple[object | None, dict]:
    """Returns (mt5 module or None, symbol_info_dict)."""
    try:
        import MetaTrader5 as mt5  # type: ignore
        if not mt5.initialize(timeout=3000):
            return None, {}
        info = mt5.symbol_info(symbol)
        if info is None:
            return mt5, {}
        return mt5, info._asdict()
    except Exception:
        return None, {}


def fetch_atr14_m5(mt5, symbol: str) -> float | None:
    """Fetch today's M5 bars and compute ATR-14."""
    try:
        import MetaTrader5 as _mt5  # noqa: F401
        bars = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 200)
        if bars is None or len(bars) < 15:
            return None
        highs = [b[2] for b in bars]
        lows = [b[3] for b in bars]
        closes = [b[4] for b in bars]
        trs = []
        for i in range(1, len(bars)):
            tr = max(highs[i] - lows[i],
                     abs(highs[i] - closes[i - 1]),
                     abs(lows[i] - closes[i - 1]))
            trs.append(tr)
        return sum(trs[-14:]) / 14
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Sub-command: plan
# ---------------------------------------------------------------------------

def cmd_plan(args: argparse.Namespace) -> None:
    config = load_json(CONFIG_FILE)
    entry_data = load_json(ENTRY_FILE)

    # --- Resolve inputs ---
    symbol: str = (args.symbol or entry_data.get("symbol") or "XAUUSD").upper()
    entry: float | None = args.entry if args.entry is not None else entry_data.get("entry")
    or_high: float | None = args.or_high if args.or_high is not None else entry_data.get("or_high")
    or_low: float | None = args.or_low if args.or_low is not None else entry_data.get("or_low")
    session: str = args.session or entry_data.get("session") or config.get("session", "ny")
    flat_by: str = args.flat_by or config.get("flat_by", "17:00")

    if entry is None:
        refuse("No entry price. Pass --entry or run fx-entry first.")

    # --- Pip config ---
    pip_size = PIP_SIZE.get(symbol)
    pip_value = PIP_VALUE_PER_LOT.get(symbol)
    if pip_size is None:
        refuse(f"Unknown symbol '{symbol}'. Supported: {list(PIP_SIZE)}")

    # --- MT5 (optional) ---
    mt5, sym_info = try_connect_mt5(symbol)
    if sym_info.get("point"):
        # MT5 point = one digit (0.00001 for forex, 0.01 for gold, 1.0 for BTC)
        # pip is usually 10× point for forex; for metals/crypto it equals point
        # We trust our table unless MT5 explicitly overrides
        pass

    # --- Stop calculation ---
    stop_rule = args.stop or "or-mid"
    stop: float

    if stop_rule == "or-mid":
        if or_high is None or or_low is None:
            refuse("or-mid requires or_high and or_low. Pass --or-high and --or-low.")
        stop = round_down_to_pip((or_high + or_low) / 2.0, pip_size)
    elif stop_rule == "or-low":
        if or_low is None:
            refuse("or-low requires or_low. Pass --or-low.")
        stop = round_down_to_pip(or_low, pip_size)
    elif stop_rule.startswith("pips:"):
        n = float(stop_rule.split(":", 1)[1])
        stop = round_down_to_pip(entry - n * pip_size, pip_size)
    elif stop_rule.startswith("price:"):
        stop = float(stop_rule.split(":", 1)[1])
    elif stop_rule.startswith("atr:"):
        k = float(stop_rule.split(":", 1)[1])
        atr = fetch_atr14_m5(mt5, symbol) if mt5 else None
        if atr is None:
            refuse("atr stop requested but could not fetch ATR from MT5.")
        stop = round_down_to_pip(entry - k * atr, pip_size)
    else:
        refuse(f"Unknown --stop rule: '{stop_rule}'. "
               f"Use or-mid|or-low|pips:N|price:X|atr:K")

    # --- Validate stop ---
    if stop >= entry:
        refuse(f"Stop {stop} is at or above entry {entry}. Long trades require stop < entry.")

    risk_pips = pips_between(stop, entry, pip_size)
    if risk_pips < 2:
        refuse(f"Risk of {risk_pips} pip(s) is too tight for the spread. Minimum 2 pips.")

    # --- Target calculation ---
    target_rule = args.target or "2R"
    risk_price = entry - stop  # in price units
    target: float

    if target_rule in ("2R", "1R", "1.5R"):
        multiplier = float(target_rule[:-1])
        target = entry + multiplier * risk_price
    elif target_rule.startswith("rr:"):
        multiplier = float(target_rule.split(":", 1)[1])
        target = entry + multiplier * risk_price
    elif target_rule.startswith("price:"):
        target = float(target_rule.split(":", 1)[1])
    else:
        refuse(f"Unknown --target rule: '{target_rule}'. "
               f"Use 2R|1R|1.5R|rr:X|price:X")

    if target <= entry:
        refuse(f"Target {target} is at or below entry {entry}.")

    # --- Compute stats ---
    target_pips = pips_between(entry, target, pip_size)
    reward_risk = (target - entry) / (entry - stop)

    # --- Print plan ---
    p = fmt_price
    print(f"\n{'─'*50}")
    print(f"  TRADE PLAN — {symbol}  [{session.upper()} session]")
    print(f"{'─'*50}")
    print(f"  Entry  : {p(entry, pip_size)}")
    print(f"  Stop   : {p(stop, pip_size)}  ({risk_pips} pips)   [{stop_rule}]")
    print(f"  Target : {p(target, pip_size)}  ({target_pips} pips)  [{target_rule}]")
    print(f"  Risk   : {risk_pips} pips")
    print(f"  R:R    : 1 : {reward_risk:.2f}")
    print(f"  Flat by: {flat_by}")
    print(f"  Pip    : {pip_size}  |  Pip value/lot: ${pip_value:,.1f}")
    print(f"{'─'*50}\n")

    # --- Build plan dict ---
    plan = {
        "symbol": symbol,
        "session": session,
        "entry": entry,
        "stop": stop,
        "stop_pips": risk_pips,
        "stop_rule": stop_rule,
        "target": target,
        "target_pips": target_pips,
        "target_rule": target_rule,
        "pip_size": pip_size,
        "pip_value_per_lot": pip_value,
        "risk_pips": risk_pips,
        "reward_risk": round(reward_risk, 4),
        "flat_by": flat_by,
        "date": date.today().isoformat(),
        "setup": "orb",
    }

    if args.json:
        print(json.dumps(plan, indent=2))

    if args.write:
        TRADER.mkdir(parents=True, exist_ok=True)
        PLAN_FILE.write_text(json.dumps(plan, indent=2))
        print(f"  ✓ Wrote {PLAN_FILE}")


# ---------------------------------------------------------------------------
# Sub-command: show
# ---------------------------------------------------------------------------

def cmd_show(_args: argparse.Namespace) -> None:
    plan = load_json(PLAN_FILE)
    if not plan:
        print("No plan found. Run `exit.py plan --write` first.", file=sys.stderr)
        sys.exit(1)

    sym = plan.get("symbol", "?")
    pip_size = plan.get("pip_size", PIP_SIZE.get(sym, 0.01))
    p = lambda x: fmt_price(x, pip_size)  # noqa: E731

    print(f"\n{'─'*50}")
    print(f"  PLAN — {sym}  [{plan.get('session','?').upper()}]  {plan.get('date','')}")
    print(f"{'─'*50}")
    print(f"  Entry  : {p(plan['entry'])}")
    print(f"  Stop   : {p(plan['stop'])}  ({plan['stop_pips']} pips)   [{plan.get('stop_rule','')}]")
    print(f"  Target : {p(plan['target'])}  ({plan['target_pips']} pips)  [{plan.get('target_rule','')}]")
    print(f"  R:R    : 1 : {plan.get('reward_risk', 0):.2f}")
    print(f"  Flat by: {plan.get('flat_by', '?')}")
    print(f"{'─'*50}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="exit.py",
        description="fx-exit — Exit Planner for XAUUSD/BTCUSD",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # plan
    plan_p = sub.add_parser("plan", help="Calculate stop and target")
    plan_p.add_argument("--stop", default=None,
                        help="or-mid|or-low|pips:N|price:X|atr:K  (default: or-mid)")
    plan_p.add_argument("--target", default=None,
                        help="2R|1R|1.5R|rr:X|price:X  (default: 2R)")
    plan_p.add_argument("--flat-by", dest="flat_by", default=None,
                        help="HH:MM local flatten time")
    plan_p.add_argument("--symbol", default=None)
    plan_p.add_argument("--entry", type=float, default=None)
    plan_p.add_argument("--or-high", dest="or_high", type=float, default=None)
    plan_p.add_argument("--or-low", dest="or_low", type=float, default=None)
    plan_p.add_argument("--session", choices=["london", "ny", "asia"], default=None)
    plan_p.add_argument("--write", action="store_true",
                        help="Write trader/plan.json")
    plan_p.add_argument("--json", action="store_true",
                        help="Print JSON output")

    # show
    sub.add_parser("show", help="Print current trader/plan.json")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd == "plan":
        cmd_plan(args)
    elif args.cmd == "show":
        cmd_show(args)


if __name__ == "__main__":
    main()
