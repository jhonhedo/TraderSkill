#!/usr/bin/env python3
"""
fx-risk — Risk Manager for FX/Crypto (XAUUSD / BTCUSD) via MetaTrader 5
Runs 13 sequential safety checks on proposed orders before anything reaches MT5.

Usage:
    py -3.12 check.py [options]
    py -3.12 check.py --json
    py -3.12 check.py --no-write
    py -3.12 check.py --now "2026-11-02 13:45"
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]  # d:\Development\SM
TRADER = ROOT / "trader"
ORDERS_FILE = TRADER / "orders.json"
CONFIG_FILE = TRADER / "config.json"
PLAN_FILE = TRADER / "plan.json"
STATE_DIR = TRADER / "state"
RISK_FILE = STATE_DIR / "risk.json"
BROKER_FILE = STATE_DIR / "broker.json"

DEFAULT_CONFIG = {
    "paper": True,
    "broker": "mt5",
    "symbols": ["XAUUSD", "BTCUSD"],
    "budget": 10000,
    "cash_buffer_pct": 10,
    "max_loss_per_trade_usd": 50,
    "max_daily_loss_usd": 150,
    "max_trades_per_day": 3,
    "min_reward_risk": 1.5,
    "require_stop": True,
    "max_spread_pips": {"XAUUSD": 5, "BTCUSD": 50},
    "session": "ny",
    "no_entries_before": "13:00",
    "no_entries_after": "17:00",
    "flat_by": "16:45",
    "or_minutes": 15,
    "allow_short": False,
    "blocked": [],
}

PIP_SIZES = {
    "XAUUSD": 0.01,
    "BTCUSD": 1.0,
}

PIP_VALUES = {
    "XAUUSD": 1.0,
    "BTCUSD": 1.0,
}


def load_json(path: Path, default=None):
    if not path.exists():
        return default if default is not None else {}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def sha256_fp(order: dict) -> str:
    s = json.dumps({k: order[k] for k in sorted(order) if k not in ("why", "plan")})
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def str_fp(order: dict) -> str:
    side = order.get("action", order.get("side", ""))
    return f"{order.get('symbol','')}-{side}-{order.get('volume','')}"


def is_forex_open_utc(dt: _dt.datetime) -> bool:
    """Forex closed from Friday 22:00 UTC to Sunday 22:00 UTC."""
    wday = dt.weekday()  # Mon=0, Fri=4, Sat=5, Sun=6
    h = dt.hour
    if wday == 5:  # Saturday: closed
        return False
    if wday == 4 and h >= 22:  # Friday after 22:00 UTC: closed
        return False
    if wday == 6 and h < 22:  # Sunday before 22:00 UTC: closed
        return False
    return True


def check_order(order: dict, config: dict, broker_state: dict, now_utc: _dt.datetime, mt5_data: dict) -> tuple[bool, list[str]]:
    """Runs 13 sequential checks on order. Returns (is_pass, list_of_reasons)."""
    blocks = []
    warnings = []
    symbol = order.get("symbol", "")
    action = order.get("action", order.get("side", "")).lower()
    volume = float(order.get("volume", 0))
    sl = float(order.get("sl", 0))
    tp = float(order.get("tp", 0))
    is_exit = order.get("is_exit", False) or "flatten" in order.get("comment", "")

    # Plan details
    plan = order.get("plan", {})
    entry = float(plan.get("entry", 0)) if plan else 0.0

    # 1. Format
    if not symbol or action not in ("buy", "sell") or volume <= 0:
        blocks.append("format: missing required fields or invalid volume/action")
        return False, blocks

    # 2. Asset
    allowed_symbols = config.get("symbols", ["XAUUSD", "BTCUSD"])
    if symbol not in allowed_symbols:
        blocks.append(f"asset: symbol {symbol} not in config symbols {allowed_symbols}")
    if symbol in config.get("blocked", []):
        blocks.append(f"blocked: symbol {symbol} is in blocked list")

    # 3. Market Open
    if symbol != "BTCUSD":
        if not is_forex_open_utc(now_utc):
            blocks.append("market_open: Forex market is closed for the weekend (reopens Sun 22:00 UTC)")

    # 4. Session window (UTC)
    no_before = config.get("no_entries_before")
    no_after = config.get("no_entries_after")
    if not is_exit and no_before and no_after:
        cur_time_str = now_utc.strftime("%H:%M")
        if cur_time_str < no_before or cur_time_str > no_after:
            blocks.append(f"session_window: current UTC time {cur_time_str} is outside entry window [{no_before} - {no_after}]")

    # 5. Require Stop
    if config.get("require_stop", True) and not is_exit:
        if sl <= 0:
            blocks.append("require_stop: stop loss is required by config but missing")

    # 6. Live Spread (from MT5 if available)
    max_spread = config.get("max_spread_pips", {}).get(symbol, 999)
    if symbol in mt5_data.get("spreads", {}):
        actual_spread = mt5_data["spreads"][symbol]
        if actual_spread > max_spread:
            blocks.append(f"spread: live spread ({actual_spread:.1f} pips) exceeds maximum allowed {max_spread} pips")

    # 7. Stop Side
    if sl > 0 and entry > 0 and not is_exit:
        if action == "buy" and sl >= entry:
            blocks.append(f"stop_side: stop loss ({sl}) must be strictly below entry ({entry}) for buy")
        elif action == "sell" and sl <= entry:
            blocks.append(f"stop_side: stop loss ({sl}) must be strictly above entry ({entry}) for sell")

    # 8. Lot Size Constraints
    sym_limits = mt5_data.get("symbol_limits", {}).get(symbol, {})
    vol_min = sym_limits.get("vol_min", 0.01)
    vol_max = sym_limits.get("vol_max", 100.0)
    vol_step = sym_limits.get("vol_step", 0.01)
    if volume < vol_min:
        blocks.append(f"lot_size: volume {volume} is below broker minimum {vol_min}")
    if volume > vol_max:
        blocks.append(f"lot_size: volume {volume} exceeds broker maximum {vol_max}")

    # 9. Max Loss per trade
    risk_pips = float(plan.get("risk_pips", 0)) if plan else (abs(entry - sl) / PIP_SIZES.get(symbol, 0.01) if entry and sl else 0)
    pip_val = float(plan.get("pip_value_per_lot", PIP_VALUES.get(symbol, 1000.0)))
    trade_max_loss = volume * risk_pips * pip_val
    allowed_loss = float(config.get("max_loss_per_trade_usd", 50.0))

    if not is_exit and risk_pips > 0:
        if trade_max_loss > allowed_loss + 0.05:  # small float epsilon
            blocks.append(f"loss: trade risk ${trade_max_loss:.2f} exceeds max loss limit ${allowed_loss:.2f}")

    # 10. Reward to Risk
    min_rr = float(config.get("min_reward_risk", 1.0))
    if not is_exit and entry > 0 and sl > 0 and tp > 0:
        risk_dist = abs(entry - sl)
        reward_dist = abs(tp - entry)
        if risk_dist > 0:
            rr = reward_dist / risk_dist
            if rr < min_rr - 0.01:
                blocks.append(f"reward_risk: R:R ratio {rr:.2f} is under required minimum {min_rr:.2f}")

    # Today's trades history from broker_state
    today_str = now_utc.strftime("%Y-%m-%d")
    today_trades = [t for t in broker_state.get("trades", []) if t.get("date") == today_str]

    if not is_exit:
        # 11. Daily Loss limit
        daily_loss_used = sum(float(t.get("max_loss_usd", 0)) for t in today_trades if t.get("status") in ("placed", "yes_recorded"))
        max_daily_loss = float(config.get("max_daily_loss_usd", 150.0))
        if daily_loss_used + trade_max_loss > max_daily_loss + 0.05:
            blocks.append(f"daily_loss: today's risk (${daily_loss_used:.2f} + ${trade_max_loss:.2f} = ${daily_loss_used + trade_max_loss:.2f}) exceeds daily loss limit ${max_daily_loss:.2f}")

        # 12. Max Trades per day
        max_trades = int(config.get("max_trades_per_day", 3))
        today_entry_count = len([t for t in today_trades if t.get("status") in ("placed", "yes_recorded") and not t.get("is_exit")])
        if today_entry_count >= max_trades:
            blocks.append(f"trades: {today_entry_count} entries placed today reaches daily limit of {max_trades}")

        # 13. Duplicate order
        for t in today_trades:
            if t.get("symbol") == symbol and t.get("side") == action and t.get("status") in ("placed", "yes_recorded"):
                blocks.append(f"duplicate: {action.upper()} order for {symbol} already placed today")
                break

    is_pass = len(blocks) == 0
    return is_pass, blocks


def main():
    parser = argparse.ArgumentParser(
        prog="check.py",
        description="fx-risk — Risk Manager for FX/Crypto (XAUUSD/BTCUSD)"
    )
    parser.add_argument("--json", action="store_true", help="Print output as JSON")
    parser.add_argument("--no-write", action="store_true", help="Do not write trader/state/risk.json")
    parser.add_argument("--now", type=str, help='Pin UTC time e.g. "2026-11-02 13:45"')
    args = parser.parse_args()

    # Determine time
    if args.now:
        try:
            now_utc = _dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M")
        except ValueError:
            now_utc = _dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M:%S")
    else:
        now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)

    today_str = now_utc.strftime("%Y-%m-%d")

    # Load orders
    if not ORDERS_FILE.exists():
        print(f"REFUSED: No orders file at {ORDERS_FILE}. Run fx-budget first.", file=sys.stderr)
        sys.exit(1)

    raw_orders = load_json(ORDERS_FILE, [])
    if isinstance(raw_orders, dict):
        orders = [raw_orders]
    else:
        orders = raw_orders

    if not orders:
        print("No orders to check.", file=sys.stderr)
        sys.exit(0)

    # Load config and state
    config = load_json(CONFIG_FILE, DEFAULT_CONFIG)
    broker_state = load_json(BROKER_FILE, {"trades": []})

    # Try MT5 connection for spread and volume constraints
    mt5_data = {"spreads": {}, "symbol_limits": {}}
    try:
        import MetaTrader5 as mt5
        if mt5.initialize(timeout=3000):
            for sym in config.get("symbols", ["XAUUSD", "BTCUSD"]):
                s = mt5.symbol_info(sym)
                if s:
                    # spread in pips
                    pip_factor = s.point * 10 if s.digits in (3, 5) else s.point
                    spread_pips = (s.spread * s.point) / pip_factor if pip_factor > 0 else s.spread
                    mt5_data["spreads"][sym] = spread_pips
                    mt5_data["symbol_limits"][sym] = {
                        "vol_min": s.volume_min,
                        "vol_max": s.volume_max,
                        "vol_step": s.volume_step,
                    }
            mt5.shutdown()
        else:
            if not args.json:
                print("  ⚠️  MT5 offline: spread check skipped.")
    except Exception:
        if not args.json:
            print("  ⚠️  MT5 offline: spread check skipped.")

    # Run checks
    verdicts = []
    passes = []
    all_passed = True

    if not args.json:
        print(f"\n{'='*55}")
        print(f"  FX RISK CHECK — {now_utc.strftime('%Y-%m-%d %H:%M')} UTC")
        print(f"{'='*55}")

    for idx, order in enumerate(orders, 1):
        fp_sha = sha256_fp(order)
        fp_s = str_fp(order)
        is_pass, reasons = check_order(order, config, broker_state, now_utc, mt5_data)

        if not is_pass:
            all_passed = False

        sym = order.get("symbol", "?")
        act = order.get("action", order.get("side", "?")).upper()
        vol = order.get("volume", 0)

        v_record = {
            "fingerprint": fp_sha,
            "symbol": sym,
            "action": act.lower(),
            "volume": vol,
            "verdict": "PASS" if is_pass else "BLOCK",
            "reasons": reasons,
        }
        verdicts.append(v_record)

        if is_pass:
            passes.append({
                "date": today_str,
                "fingerprint": fp_s,
                "sha256": fp_sha,
                "verdict": "PASS",
            })
            if not args.json:
                print(f"\n  ✅ PASS  #{idx} {act} {vol} lots {sym}")
                print(f"           SL: {order.get('sl')} | TP: {order.get('tp')}")
                if "why" in order:
                    print(f"           {order['why']}")
        else:
            if not args.json:
                print(f"\n  ❌ BLOCK #{idx} {act} {vol} lots {sym}")
                for r in reasons:
                    print(f"         - {r}")

    pass_count = sum(1 for v in verdicts if v["verdict"] == "PASS")
    block_count = len(verdicts) - pass_count

    if not args.json:
        print(f"\n{'─'*55}")
        print(f"  Verdict: {pass_count} passed, {block_count} blocked at {now_utc.strftime('%Y-%m-%d %H:%M')} UTC.")
        print(f"{'='*55}\n")

    # Save to trader/state/risk.json
    if not args.no_write:
        risk_data = {
            "date": today_str,
            "as_of": now_utc.isoformat() + "Z",
            "verdicts": verdicts,
            "passes": passes,
        }
        save_json(RISK_FILE, risk_data)
        if not args.json:
            print(f"  ✓ Saved verdicts to {RISK_FILE}")
            if all_passed:
                print("  Next step: py -3.12 skills/fx-broker/ticket.py show")

    if args.json:
        out = {
            "date": today_str,
            "all_passed": all_passed,
            "passed": pass_count,
            "blocked": block_count,
            "verdicts": verdicts,
        }
        print(json.dumps(out, indent=2))

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
