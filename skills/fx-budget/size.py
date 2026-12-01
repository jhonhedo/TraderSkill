#!/usr/bin/env python3
"""
fx-budget — Position Sizer for FX/Crypto (XAUUSD / BTCUSD) via MetaTrader 5
Sizes every position to your budget and max loss per trade.

Usage:
    py -3.12 size.py [options]
    py -3.12 size.py --write
    py -3.12 size.py --write --json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]  # d:\Development\SM
TRADER = ROOT / "trader"
PLAN_FILE = TRADER / "plan.json"
CONFIG_FILE = TRADER / "config.json"
ORDERS_FILE = TRADER / "orders.json"

DEFAULT_CONFIG = {
    "paper": True,
    "broker": "mt5",
    "symbols": ["XAUUSD", "BTCUSD"],
    "budget": 10000,
    "cash_buffer_pct": 10,
    "max_loss_per_trade_usd": 50,
    "max_daily_loss_usd": 150,
    "max_trades_per_day": 3,
    "max_position_pct": 75,
    "max_order_usd": 100000,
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

CONTRACT_SIZES = {
    "XAUUSD": 100.0,  # 100 troy oz
    "BTCUSD": 1.0,    # 1 BTC
}

PIP_SIZES = {
    "XAUUSD": 0.01,
    "BTCUSD": 1.0,
}

PIP_VALUES = {
    "XAUUSD": 1.0,     # 100 oz * $0.01 = $1.00/pip (0.01) per standard lot (1.0 lot)
    "BTCUSD": 1.0,     # $1/pip per 1 BTC at 1.0 pip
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


def refuse(msg: str):
    print(f"REFUSED: {msg}", file=sys.stderr)
    sys.exit(1)


def floor_step(val: float, step: float) -> float:
    """Round down to multiple of step."""
    if step <= 0:
        return val
    decimals = max(0, -int(math.floor(math.log10(step))))
    precision_factor = 10 ** decimals
    units = math.floor((val + 1e-9) / step)
    res = units * step
    return round(res, decimals)


def get_account_and_symbol_data(symbol: str, no_mt5: bool, config: dict):
    """Retrieve account and symbol specs from MT5 or fallback."""
    if not no_mt5:
        try:
            import MetaTrader5 as mt5
            if mt5.initialize(timeout=3000):
                acc = mt5.account_info()
                sym_info = mt5.symbol_info(symbol)
                if acc is not None and sym_info is not None:
                    # try to calculate margin
                    entry_est = sym_info.ask if sym_info.ask > 0 else sym_info.bid
                    margin_per_lot = mt5.order_calc_margin(
                        mt5.ORDER_TYPE_BUY, symbol, 1.0, entry_est
                    )
                    if margin_per_lot is None or margin_per_lot <= 0:
                        margin_per_lot = (entry_est * sym_info.trade_contract_size) / (acc.leverage or 100)

                    # pip value
                    pip_size = sym_info.point * 10 if sym_info.digits in (3, 5) else sym_info.point
                    contract_size = sym_info.trade_contract_size or CONTRACT_SIZES.get(symbol, 100.0)

                    return {
                        "mode": "mt5",
                        "balance": acc.balance,
                        "equity": acc.equity,
                        "margin_free": acc.margin_free,
                        "currency": acc.currency,
                        "leverage": acc.leverage,
                        "volume_min": sym_info.volume_min,
                        "volume_max": sym_info.volume_max,
                        "volume_step": sym_info.volume_step,
                        "margin_per_lot": margin_per_lot,
                        "contract_size": contract_size,
                        "trade_mode": "DEMO" if acc.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "LIVE",
                    }
        except Exception as e:
            pass

    # Fallback mode
    budget = float(config.get("budget", 10000))
    buffer_pct = float(config.get("cash_buffer_pct", 10))
    free_cash = budget * (1.0 - buffer_pct / 100.0)
    contract_size = CONTRACT_SIZES.get(symbol, 100.0)
    # estimate margin with standard 1:100 leverage
    est_price = 3900.0 if symbol == "XAUUSD" else 95000.0
    est_margin = (est_price * contract_size) / 100.0

    return {
        "mode": "fallback",
        "balance": budget,
        "equity": budget,
        "margin_free": free_cash,
        "currency": "USD",
        "leverage": 100,
        "volume_min": 0.01,
        "volume_max": 100.0,
        "volume_step": 0.01,
        "margin_per_lot": est_margin,
        "contract_size": contract_size,
        "trade_mode": "PAPER",
    }


def main():
    parser = argparse.ArgumentParser(
        prog="size.py",
        description="fx-budget — Position Sizer for FX/Crypto (XAUUSD/BTCUSD)"
    )
    parser.add_argument("--write", action="store_true", help="Write to trader/orders.json")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    parser.add_argument("--no-mt5", action="store_true", help="Force fallback mode (no live MT5)")
    args = parser.parse_args()

    # Load plan
    if not PLAN_FILE.exists():
        refuse(f"No trade plan found at {PLAN_FILE}. Run fx-exit first.")
    plan = load_json(PLAN_FILE)
    if not plan or "symbol" not in plan:
        refuse("Invalid plan file.")

    symbol = plan["symbol"]
    entry = float(plan["entry"])
    stop = float(plan["stop"])
    target = float(plan["target"])
    risk_pips = float(plan.get("risk_pips", plan.get("stop_pips", 0)))
    reward_risk = float(plan.get("reward_risk", 0))

    if risk_pips <= 0:
        refuse(f"Invalid risk_pips in plan: {risk_pips}")

    # Load config
    config = load_json(CONFIG_FILE, DEFAULT_CONFIG)

    # Sanity checks
    if symbol in config.get("blocked", []):
        refuse(f"Symbol {symbol} is on your blocked list.")
    if config.get("require_stop", True) and stop <= 0:
        refuse("Stop loss is required by config but missing in plan.")
    if reward_risk < config.get("min_reward_risk", 1.0):
        refuse(f"Reward:risk ratio ({reward_risk:.2f}) is below minimum {config.get('min_reward_risk', 1.0)}")

    # Pip value
    pip_value_per_lot = float(plan.get("pip_value_per_lot", PIP_VALUES.get(symbol, 1000.0)))
    max_loss_usd = float(config.get("max_loss_per_trade_usd", 50.0))
    contract_size = CONTRACT_SIZES.get(symbol, 100.0)

    # Account info
    acc = get_account_and_symbol_data(symbol, args.no_mt5, config)

    # -------------------------------------------------------------
    # 4 Sizing limits
    # -------------------------------------------------------------
    # 1. Max loss limit:
    # max_loss = lots * risk_pips * pip_value_per_lot
    # lots = max_loss / (risk_pips * pip_value_per_lot)
    loss_per_lot = risk_pips * pip_value_per_lot
    lots_max_loss = max_loss_usd / loss_per_lot if loss_per_lot > 0 else 0.0

    # 2. Position cap:
    max_pos_pct = float(config.get("max_position_pct", 75))
    cap_usd = acc["balance"] * (max_pos_pct / 100.0)
    notional_per_lot = entry * acc["contract_size"]
    lots_position_cap = cap_usd / notional_per_lot if notional_per_lot > 0 else 0.0

    # 3. Max order USD:
    max_order_usd = float(config.get("max_order_usd", 100000.0))
    lots_max_order = max_order_usd / notional_per_lot if notional_per_lot > 0 else 0.0

    # 4. Free margin limit:
    margin_free_usable = acc["margin_free"] * 0.90  # 10% safety cushion
    margin_per_lot = acc["margin_per_lot"]
    lots_margin = margin_free_usable / margin_per_lot if margin_per_lot > 0 else 0.0

    limits = {
        "max_loss": lots_max_loss,
        "position_cap": lots_position_cap,
        "max_order": lots_max_order,
        "margin": lots_margin,
    }

    winning_limit = min(limits, key=limits.get)
    raw_lots = limits[winning_limit]

    # Floor to volume_step
    vol_step = acc["volume_step"]
    vol_min = acc["volume_min"]
    vol_max = acc["volume_max"]

    lots = floor_step(raw_lots, vol_step)

    # Refuse if too small
    if lots < vol_min:
        refuse(
            f"Calculated size {raw_lots:.4f} lots is below broker minimum {vol_min} lots. "
            f"Stop distance ({risk_pips} pips) risks more than your ${max_loss_usd:.2f} max loss at 1 minimum lot."
        )

    # Clamp to max
    lots = min(lots, vol_max)

    actual_max_loss = lots * loss_per_lot
    notional_total = lots * notional_per_lot

    order = {
        "symbol": symbol,
        "action": "buy",
        "volume": lots,
        "type": "market",
        "sl": stop,
        "tp": target,
        "comment": f"fx-orb session:{plan.get('session', 'ny')}",
        "why": f"orb {symbol}: {lots} lots, max loss ${actual_max_loss:.2f} at stop (limit ${max_loss_usd:.2f}) bound by {winning_limit}",
        "plan": plan,
    }

    orders = [order]

    if args.json:
        print(json.dumps(orders if args.write else order, indent=2))

    if not args.json:
        print(f"\n{'='*55}")
        print(f"  FX POSITION SIZER — {symbol}")
        print(f"{'='*55}")
        if acc["mode"] == "fallback":
            print("  ⚠️  MT5 offline: sized using config budget fallback.")
        else:
            print(f"  MT5 Account: {acc['trade_mode']} (Balance: {acc['balance']:,.2f} {acc['currency']})")

        print(f"\n  Plan:")
        print(f"    Entry      : {entry}")
        print(f"    Stop       : {stop} ({risk_pips:.0f} pips)")
        print(f"    Target     : {target} (R:R {reward_risk:.2f})")
        print(f"    Max Loss   : ${max_loss_usd:.2f}")

        print(f"\n  Evaluated Limits:")
        print(f"    max_loss     : {lots_max_loss:.4f} lots")
        print(f"    position_cap : {lots_position_cap:.4f} lots (75% balance)")
        print(f"    max_order    : {lots_max_order:.4f} lots (${max_order_usd:,.0f})")
        print(f"    margin       : {lots_margin:.4f} lots (free margin buffer)")

        print(f"\n  Result:")
        print(f"    Selected lot size : {lots} lots  [Bound by: {winning_limit}]")
        print(f"    Position Notional : ${notional_total:,.2f}")
        print(f"    Est. Max Loss     : ${actual_max_loss:.2f} at stop")
        print(f"{'='*55}\n")

    if args.write:
        save_json(ORDERS_FILE, orders)
        print(f"  ✓ Wrote proposed order to {ORDERS_FILE}")
        print("  Next step: py -3.12 skills/fx-risk/check.py")


if __name__ == "__main__":
    main()
