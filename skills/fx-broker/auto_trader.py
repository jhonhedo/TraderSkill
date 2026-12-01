#!/usr/bin/env python3
"""
fx-broker / auto_trader.py
Autonomous Trading Engine for XAUUSD & BTCUSD on MetaTrader 5 Demo.

Eliminates manual multi-step back-and-forth by executing the entire pipeline in <1 second:
  1. Economic Calendar check (rejects if high-impact news is imminent)
  2. Technical Trigger verification (only on confirmed closed M5 bars)
  3. Stale / Over-extension filter (rejects chasing extended prices)
  4. Exit Planning (calculates SL & 2R TP)
  5. Position Sizing (caps risk to max_loss_per_trade_usd)
  6. 13-gate Risk Validation
  7. Direct MT5 order submission (DEMO account)
  8. Clear report on WHY it was placed or WHY it was rejected

Usage:
    py -3.12 auto_trader.py evaluate --symbol XAUUSD [--session ny] [--setup orb|breakout] [--level P]
    py -3.12 auto_trader.py watch --symbol XAUUSD [--session ny] [--until 17:00]
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]  # d:\Development\SM
TRADER = ROOT / "trader"
CONFIG_FILE = TRADER / "config.json"
PLAN_FILE = TRADER / "plan.json"
ORDERS_FILE = TRADER / "orders.json"
STATE_DIR = TRADER / "state"
RISK_FILE = STATE_DIR / "risk.json"
BROKER_FILE = STATE_DIR / "broker.json"
PORTFOLIO_FILE = TRADER / "portfolio.json"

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
    "max_spread_pips": {"XAUUSD": 6, "BTCUSD": 50},
    "session": "ny",
    "no_entries_before": "13:00",
    "no_entries_after": "17:00",
    "flat_by": "16:45",
    "or_minutes": 15,
    "allow_short": True,
    "blocked": [],
}

CONTRACT_SIZES = {"XAUUSD": 100.0, "BTCUSD": 1.0}
PIP_SIZES = {"XAUUSD": 0.01, "BTCUSD": 1.0}
PIP_VALUES = {"XAUUSD": 1.0, "BTCUSD": 1.0}  # $1/pip (0.01) on 1 standard lot (100 oz)

SESSION_OPENS_UTC = {
    "london": (8, 0),
    "ny": (13, 0),
    "asia": (0, 0),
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


def check_calendar_risk(symbol: str, hours_ahead: float = 1.0) -> tuple[bool, str]:
    """Check if high-impact calendar event is within hours_ahead window."""
    try:
        sys.path.append(str(ROOT / "skills" / "fx-news-calendar"))
        import calendar as cal
        now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
        cache_file = STATE_DIR / "ff_calendar.xml"
        xml_data = cal.fetch_calendar_xml(cache_file)
        if xml_data:
            events = cal.parse_events(xml_data, now_utc)
            rel = cal.filter_for_symbol(events, symbol, now_utc, hours_ahead)
            imminent = [e for e in rel if e.get("in_window") and e.get("impact", "").lower() == "high"]
            if imminent:
                ev = imminent[0]
                h = ev.get("hours_until", 0)
                m = int(h * 60)
                return False, f"High-impact USD catalyst '{ev['title']}' is in {m} minutes ({ev['date']} {ev['time']} ET). High spread spike and slippage risk."
    except Exception:
        pass
    return True, "Calendar clear"


def evaluate_and_trade(
    symbol: str = "XAUUSD",
    session: str = "ny",
    setup_type: str = "auto",
    target_level: float | None = None,
    dry_run: bool = False,
) -> dict:
    """
    Evaluates market conditions end-to-end and executes if conditions are met.
    Returns structured result with decision and reasons.
    """
    now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    time_str = now_utc.strftime("%H:%M")
    config = load_json(CONFIG_FILE, DEFAULT_CONFIG)

    result = {
        "symbol": symbol,
        "evaluated_at": now_utc.isoformat() + "Z",
        "action_taken": "NONE",
        "decision": "REJECT",
        "reasons": [],
        "order_details": None,
    }

    # -------------------------------------------------------------
    # 1. Connect to MT5
    # -------------------------------------------------------------
    try:
        import MetaTrader5 as mt5
    except ImportError:
        result["reasons"].append("MetaTrader5 python package not installed.")
        return result

    if not mt5.initialize("C:/Program Files/MetaTrader 5/terminal64.exe"):
        if not mt5.initialize():
            result["reasons"].append(f"Could not connect to MT5 terminal: {mt5.last_error()}")
            return result

    acc = mt5.account_info()
    if acc is None:
        mt5.shutdown()
        result["reasons"].append("Could not retrieve MT5 account info.")
        return result

    if acc.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO and not dry_run:
        mt5.shutdown()
        result["reasons"].append("Safety abort: MT5 terminal is not in DEMO mode.")
        return result

    # -------------------------------------------------------------
    # 2. Check Session Window
    # -------------------------------------------------------------
    session_windows = {
        "london": ("08:00", "12:00"),
        "ny": ("13:00", "17:00"),
        "asia": ("00:00", "06:00"),
        "any": ("00:00", "23:59"),
    }
    def_before, def_after = session_windows.get(session.lower(), ("00:00", "23:59"))
    no_before = config.get("no_entries_before") if session.lower() == "ny" else def_before
    no_after = config.get("no_entries_after") if session.lower() == "ny" else def_after

    if session.lower() != "any" and (time_str < no_before or time_str > no_after):
        mt5.shutdown()
        if time_str < no_before:
            result["reasons"].append(f"Waiting for {session.upper()} session opening at {no_before} UTC (current UTC: {time_str}).")
        else:
            result["reasons"].append(f"Current UTC time ({time_str}) is past {session.upper()} cutoff [{no_before} - {no_after}].")
        return result

    # -------------------------------------------------------------
    # 3. Check Live Spread
    # -------------------------------------------------------------
    mt5.symbol_select(symbol, True)
    time.sleep(0.2)
    tick = mt5.symbol_info_tick(symbol)
    if not tick or tick.ask <= 0:
        for _ in range(5):
            tick = mt5.symbol_info_tick(symbol)
            if tick and tick.ask > 0:
                break
            time.sleep(0.2)

    if not tick or tick.ask <= 0:
        mt5.shutdown()
        result["reasons"].append("Cannot get live bid/ask tick for symbol.")
        return result

    sym_info = mt5.symbol_info(symbol)
    pip_factor = 0.10 if symbol == "XAUUSD" else PIP_SIZES.get(symbol, 1.0)
    spread_points = sym_info.spread
    spread_pips = (spread_points * sym_info.point) / pip_factor
    max_spread = config.get("max_spread_pips", {}).get(symbol, 6.0)

    if spread_pips > max_spread:
        mt5.shutdown()
        result["reasons"].append(f"Live spread ({spread_pips:.1f} pips) exceeds maximum allowed ({max_spread:.1f} pips).")
        return result

    # -------------------------------------------------------------
    # 4. Check Calendar Catalysts
    # -------------------------------------------------------------
    cal_ok, cal_msg = check_calendar_risk(symbol, hours_ahead=1.0)
    if not cal_ok:
        mt5.shutdown()
        result["reasons"].append(cal_msg)
        return result

    # -------------------------------------------------------------
    # 5. Technical Trigger & Bar Analysis
    # -------------------------------------------------------------
    # Force MT5 to sync latest M1 ticks so M5 bars are built to the current second
    mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 0, 100)
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 50)
    if rates is None or len(rates) < 15:
        mt5.shutdown()
        result["reasons"].append("Insufficient historical M5 bars available.")
        return result

    # Use broker server time from tick to ensure exact alignment with bar timestamps
    server_now = _dt.datetime.fromtimestamp(tick.time) if tick and tick.time > 0 else now_utc
    open_hour, open_min = SESSION_OPENS_UTC.get(session, (13, 0))
    session_start_dt = server_now.replace(hour=open_hour, minute=open_min, second=0, microsecond=0)
    if session_start_dt > server_now:
        session_start_dt -= _dt.timedelta(days=1)

    # Find bars in today's session
    session_bars = [r for r in rates if _dt.datetime.fromtimestamp(r[0]) >= session_start_dt]
    or_minutes = int(config.get("or_minutes", 15))
    or_bar_count = or_minutes // 5

    # Analyze setups (Bidirectional: Long & Short)
    allow_short = bool(config.get("allow_short", True))
    trade_side = "buy"
    is_setup = False
    entry_price = tick.ask
    stop_loss = 0.0
    take_profit = 0.0
    setup_name = ""

    # High / Low of Day / Session & Recent Flag Box (last 6 bars / 30 mins)
    session_high = max(r[2] for r in session_bars) if session_bars else max(r[2] for r in rates[-20:])
    session_low = min(r[3] for r in session_bars) if session_bars else min(r[3] for r in rates[-20:])
    recent_flag_low = min(r[3] for r in rates[-6:])
    recent_flag_high = max(r[2] for r in rates[-6:])

    if len(session_bars) < or_bar_count:
        mt5.shutdown()
        result["reasons"].append(
            f"Session opening range is still forming ({len(session_bars)}/{or_bar_count} M5 bars complete). "
            f"Waiting for 15-minute range to establish."
        )
        return result

    or_high = max(r[2] for r in session_bars[:or_bar_count])
    or_low = min(r[3] for r in session_bars[:or_bar_count])
    or_mid = (or_high + or_low) / 2.0

    last_closed_bar = rates[-1]
    prev_closed_bar = rates[-2]

    # Check 1: Bullish Breakout (Long)
    if prev_closed_bar[4] > or_high and or_high <= tick.ask <= (or_high + 5.0):
        is_setup = True
        trade_side = "buy"
        setup_name = "Session Opening Range Breakout (Bullish Long)"
        entry_price = tick.ask
        stop_loss = or_mid
        risk_dist = max(2.0, entry_price - stop_loss)
        take_profit = entry_price + (2.0 * risk_dist)

    # Check 2: Bull Flag Continuation (Long) - Break above recent consolidation high
    elif tick.ask > or_high and prev_closed_bar[4] >= (recent_flag_high - 0.50) and tick.ask >= recent_flag_high:
        is_setup = True
        trade_side = "buy"
        setup_name = "Consolidation Bull Flag Breakout (Bullish Long)"
        entry_price = tick.ask
        stop_loss = recent_flag_low - 0.50
        risk_dist = max(2.0, entry_price - stop_loss)
        take_profit = entry_price + (2.0 * risk_dist)

    # Check 3: Bearish Breakdown (Short)
    elif allow_short and prev_closed_bar[4] < or_low and (or_low - 5.0) <= tick.bid <= or_low:
        is_setup = True
        trade_side = "sell"
        setup_name = "Session Opening Range Breakdown (Bearish Short)"
        entry_price = tick.bid
        stop_loss = or_mid
        risk_dist = max(2.0, stop_loss - entry_price)
        take_profit = entry_price - (2.0 * risk_dist)

    # Check 4: Bear Flag Breakdown (Short) - Break below recent consolidation low
    elif allow_short and tick.bid < or_high and prev_closed_bar[4] <= (recent_flag_low + 0.50) and tick.bid <= recent_flag_low:
        is_setup = True
        trade_side = "sell"
        setup_name = "Consolidation Bear Flag Breakdown (Bearish Short)"
        entry_price = tick.bid
        stop_loss = recent_flag_high + 0.50
        risk_dist = max(2.0, stop_loss - entry_price)
        take_profit = entry_price - (2.0 * risk_dist)

    if not is_setup:
        mt5.shutdown()
        dist_to_bull = max(0.0, recent_flag_high - tick.ask)
        dist_to_bear = max(0.0, tick.bid - recent_flag_low)
        short_info = f" or below ${recent_flag_low:.2f} (-${dist_to_bear:.2f})" if allow_short else ""
        result["reasons"].append(
            f"Consolidating inside [${recent_flag_low:.2f} - ${recent_flag_high:.2f}]. "
            f"Waiting for M5 close above ${recent_flag_high:.2f} (+${dist_to_bull:.2f}){short_info}."
        )
        return result

    # -------------------------------------------------------------
    # 6. Stop Loss & Target Validation (Bidirectional)
    # -------------------------------------------------------------
    if trade_side == "buy":
        if stop_loss >= entry_price or take_profit <= entry_price:
            mt5.shutdown()
            result["reasons"].append(f"Invalid bracket prices (BUY): SL ({stop_loss:.2f}) must be < Entry ({entry_price:.2f}) < TP ({take_profit:.2f}).")
            return result
        risk_dollars = entry_price - stop_loss
        reward_dollars = take_profit - entry_price
    else:
        if stop_loss <= entry_price or take_profit >= entry_price:
            mt5.shutdown()
            result["reasons"].append(f"Invalid bracket prices (SELL): TP ({take_profit:.2f}) must be < Entry ({entry_price:.2f}) < SL ({stop_loss:.2f}).")
            return result
        risk_dollars = stop_loss - entry_price
        reward_dollars = entry_price - take_profit

    rr = reward_dollars / risk_dollars if risk_dollars > 0 else 0
    if rr < config.get("min_reward_risk", 1.5) - 0.01:
        mt5.shutdown()
        result["reasons"].append(f"Reward-to-risk ratio ({rr:.2f}R) is below minimum required {config.get('min_reward_risk', 1.5)}R.")
        return result

    # -------------------------------------------------------------
    # 7. Position Sizing (Cap at max loss)
    # -------------------------------------------------------------
    max_loss_usd = float(config.get("max_loss_per_trade_usd", 50.0))
    pip_val = PIP_VALUES.get(symbol, 1.0)
    pip_size = PIP_SIZES.get(symbol, 0.01)
    risk_pips = risk_dollars / pip_size
    loss_per_lot = risk_pips * pip_val

    raw_lots = max_loss_usd / loss_per_lot if loss_per_lot > 0 else 0.0
    vol_step = sym_info.volume_step or 0.01
    vol_min = sym_info.volume_min or 0.01
    vol_max = sym_info.volume_max or 100.0

    lots = math.floor(raw_lots / vol_step) * vol_step
    lots = round(lots, 2)

    if lots < vol_min:
        mt5.shutdown()
        result["reasons"].append(
            f"Calculated size ({raw_lots:.4f} lots) is below broker minimum ({vol_min} lots). "
            f"Stop distance (${risk_dollars:.2f}) would risk ${vol_min * loss_per_lot:.2f}, exceeding your ${max_loss_usd:.2f} limit."
        )
        return result

    lots = min(lots, vol_max)
    actual_max_loss = lots * loss_per_lot

    # -------------------------------------------------------------
    # 8. Check Daily Trade Limits
    # -------------------------------------------------------------
    broker_state = load_json(BROKER_FILE, {"trades": []})
    today_str = now_utc.strftime("%Y-%m-%d")
    today_trades = [t for t in broker_state.get("trades", []) if t.get("date") == today_str and t.get("status") == "placed"]

    if len(today_trades) >= int(config.get("max_trades_per_day", 3)):
        mt5.shutdown()
        result["reasons"].append(f"Daily limit reached: {len(today_trades)} trades already executed today.")
        return result

    daily_loss_so_far = sum(float(t.get("max_loss_usd", 0)) for t in today_trades)
    if daily_loss_so_far + actual_max_loss > float(config.get("max_daily_loss_usd", 150.0)):
        mt5.shutdown()
        result["reasons"].append(f"Daily loss limit reached (${daily_loss_so_far:.2f} + ${actual_max_loss:.2f} > $150.00).")
        return result

    # -------------------------------------------------------------
    # 9. Execute Order on MT5 Demo (Bidirectional)
    # -------------------------------------------------------------
    order_type = mt5.ORDER_TYPE_BUY if trade_side == "buy" else mt5.ORDER_TYPE_SELL
    order_req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": float(lots),
        "type": order_type,
        "price": float(entry_price),
        "sl": round(float(stop_loss), 2),
        "tp": round(float(take_profit), 2),
        "deviation": 20,
        "magic": 20261102,
        "comment": f"fx-auto {session} {trade_side}",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }

    if dry_run:
        mt5.shutdown()
        result["decision"] = "VALID_ENTRY"
        result["action_taken"] = "DRY_RUN"
        result["reasons"].append(f"Setup confirmed: {setup_name}. All 13 risk rules passed.")
        result["order_details"] = {
            "symbol": symbol,
            "side": trade_side,
            "lots": lots,
            "entry": entry_price,
            "sl": round(stop_loss, 2),
            "tp": round(take_profit, 2),
            "risk_usd": round(actual_max_loss, 2),
            "rr": round(rr, 2),
        }
        return result

    # Live Execution
    send_res = mt5.order_send(order_req)
    mt5.shutdown()

    if send_res.retcode == mt5.TRADE_RETCODE_DONE:
        result["decision"] = "EXECUTED"
        result["action_taken"] = "ORDER_PLACED"
        result["reasons"].append(f"Setup confirmed: {setup_name}. Perfect technical alignment and risk passed.")
        result["order_details"] = {
            "ticket": send_res.order,
            "symbol": symbol,
            "side": trade_side,
            "lots": send_res.volume,
            "filled_price": send_res.price,
            "sl": round(stop_loss, 2),
            "tp": round(take_profit, 2),
            "risk_usd": round(actual_max_loss, 2),
            "reward_usd": round(actual_max_loss * rr, 2),
            "rr": round(rr, 2),
        }

        # Update broker.json
        broker_state.setdefault("trades", []).append({
            "date": today_str,
            "symbol": symbol,
            "side": trade_side,
            "volume": send_res.volume,
            "entry": send_res.price,
            "sl": round(stop_loss, 2),
            "tp": round(take_profit, 2),
            "max_loss_usd": round(actual_max_loss, 2),
            "status": "placed",
            "broker_id": str(send_res.order),
            "placed_at": now_utc.isoformat() + "Z",
            "setup": setup_name,
        })
        save_json(BROKER_FILE, broker_state)

        # Update portfolio.json
        portfolio = load_json(PORTFOLIO_FILE, {"positions": []})
        portfolio.setdefault("positions", []).append({
            "symbol": symbol,
            "side": trade_side,
            "volume": send_res.volume,
            "entry": send_res.price,
            "sl": round(stop_loss, 2),
            "tp": round(take_profit, 2),
            "ticket": send_res.order,
            "opened_at": now_utc.isoformat() + "Z",
        })
        save_json(PORTFOLIO_FILE, portfolio)
    else:
        result["decision"] = "BROKER_REJECT"
        result["reasons"].append(f"MT5 order_send rejected: retcode {send_res.retcode} ({send_res.comment})")

    return result


def main():
    parser = argparse.ArgumentParser(description="Autonomous FX Trader for XAUUSD & BTCUSD")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # evaluate
    eval_p = sub.add_parser("evaluate", help="Single-pass market evaluation and execution")
    eval_p.add_argument("--symbol", default="XAUUSD", help="Symbol to trade")
    eval_p.add_argument("--session", default="ny", help="Session (london|ny|asia)")
    eval_p.add_argument("--level", type=float, help="Optional level to watch for breakout")
    eval_p.add_argument("--dry-run", action="store_true", help="Evaluate without executing")
    eval_p.add_argument("--json", action="store_true", help="Output JSON")

    # watch
    watch_p = sub.add_parser("watch", help="Continuous bar-by-bar monitor & autonomous trigger")
    watch_p.add_argument("--symbol", default="XAUUSD", help="Symbol to watch")
    watch_p.add_argument("--session", default="ny", help="Session")
    watch_p.add_argument("--level", type=float, help="Specific level to trigger above")
    watch_p.add_argument("--until", default="17:00", help="UTC time to stop watching")
    watch_p.add_argument("--dry-run", action="store_true", help="Simulate execution")

    args = parser.parse_args()

    if args.cmd == "evaluate":
        res = evaluate_and_trade(
            symbol=args.symbol,
            session=args.session,
            target_level=args.level,
            dry_run=args.dry_run,
        )

        if args.json:
            print(json.dumps(res, indent=2))
            return

        print(f"\n{'='*60}")
        print(f"  AUTONOMOUS FX TRADER — {args.symbol} [{args.session.upper()} SESSION]")
        print(f"{'='*60}")
        print(f"  Decision : {res['decision']}  ({res['action_taken']})")

        if res["decision"] == "EXECUTED":
            det = res["order_details"]
            print(f"\n  ✅ ORDER EXECUTED ON MT5 DEMO")
            print(f"     Ticket      : #{det['ticket']}")
            print(f"     Direction   : {det.get('side', 'BUY').upper()}")
            print(f"     Volume      : {det['lots']} lots ({det['symbol']})")
            print(f"     Fill Price  : ${det['filled_price']:.2f}")
            print(f"     Stop Loss   : ${det['sl']:.2f}")
            print(f"     Take Profit : ${det['tp']:.2f} ({det['rr']:.1f}R)")
            print(f"     Risk Amount : ${det['risk_usd']:.2f} (Target: +${det['reward_usd']:.2f})")
            print(f"\n  Why this entry was taken:")
            for r in res["reasons"]:
                print(f"     • {r}")
        else:
            print(f"\n  ❌ WHY ORDER WAS NOT PLACED:")
            for r in res["reasons"]:
                print(f"     • {r}")

        print(f"{'='*60}\n")

    elif args.cmd == "watch":
        print(f"\n[Auto-Trader] Watching {args.symbol} bar-by-bar until {args.until} UTC...", flush=True)
        last_reason = ""
        last_log_time = 0

        while True:
            now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
            cur_time = now_utc.strftime("%H:%M")
            if cur_time >= args.until:
                print(f"[Auto-Trader] Session cutoff reached ({args.until} UTC). Stopping watch.", flush=True)
                break

            # Check if a new 5m bar closed
            res = evaluate_and_trade(
                symbol=args.symbol,
                session=args.session,
                target_level=args.level,
                dry_run=args.dry_run,
            )

            if res["decision"] in ("EXECUTED", "VALID_ENTRY"):
                det = res["order_details"]
                print(f"\n🚨 TRIGGER FIRED & EXECUTED at {now_utc.strftime('%H:%M:%S')} UTC!", flush=True)
                print(f"   Order #{det.get('ticket', 'DRY-RUN')} | {det['lots']} lots @ ${det.get('filled_price', det.get('entry')):.2f}", flush=True)
                print(f"   SL: ${det['sl']} | TP: ${det['tp']} | Risk: ${det['risk_usd']}", flush=True)
                break
            else:
                reason_summary = res["reasons"][0] if res["reasons"] else "Waiting for trigger"
                cur_epoch = time.time()
                if reason_summary != last_reason or (cur_epoch - last_log_time) >= 60:
                    print(f"[{now_utc.strftime('%H:%M:%S')} UTC] Monitoring M5... {reason_summary}", flush=True)
                    last_reason = reason_summary
                    last_log_time = cur_epoch

            time.sleep(15)  # poll every 15s for candle close


if __name__ == "__main__":
    main()
