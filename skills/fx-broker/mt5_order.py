#!/usr/bin/env python3
"""
MT5 Order Executor — the ONLY script that actually sends orders to MT5.

This script is run MANUALLY by the user after:
  1. fx-risk passed the order  (trader/state/risk.json has a PASS fingerprint)
  2. The user said yes in chat  (ticket.py recorded the yes)

It reads trader/orders.json, confirms details, then calls mt5.order_send().

Usage:
    py -3.12 mt5_order.py           # sends the order in trader/orders.json
    py -3.12 mt5_order.py --dry-run # shows what would be sent, does NOT send
    py -3.12 mt5_order.py --close XAUUSD  # close open position for symbol
"""

import sys
import json
import argparse
import datetime
import hashlib
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

try:
    import MetaTrader5 as mt5
except ImportError:
    print("ERROR: MetaTrader5 not installed. Run: py -3.12 -m pip install MetaTrader5")
    sys.exit(1)

BASE = Path(__file__).parent.parent.parent / "trader"


def load_json(path, default=None):
    p = Path(path)
    if p.exists():
        return json.loads(p.read_text())
    return default


def save_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2))


def fingerprint(order):
    s = json.dumps({k: order[k] for k in sorted(order) if k not in ("why", "plan")})
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def check_risk_pass(order):
    risk = load_json(BASE / "state" / "risk.json", {})
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")
    if risk.get("date") != today:
        return False, "fx-risk verdict is from a different day — re-run fx-risk"
    fp = fingerprint(order)
    verdicts = risk.get("verdicts", [])
    for v in verdicts:
        if v.get("fingerprint") == fp and v.get("verdict") == "PASS":
            return True, "OK"
    return False, "No PASS fingerprint found — run fx-risk first"


def check_yes_recorded(order):
    broker = load_json(BASE / "state" / "broker.json", {"trades": []})
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")
    sym = order.get("symbol", "")
    for t in broker.get("trades", []):
        if (t.get("date") == today
                and t.get("symbol") == sym
                and t.get("status") in ("approved", "yes_recorded")):
            return True, t.get("reply", "")
    return False, "No yes recorded — run: py -3.12 skills/fx-broker/ticket.py approve --index 1 --reply \"yes\""


def build_mt5_request(order, sym_info):
    """Build the MT5 order_send request dict from our order JSON."""
    action_map = {"buy": mt5.ORDER_TYPE_BUY, "sell": mt5.ORDER_TYPE_SELL}
    order_type = action_map.get(order["action"].lower(), mt5.ORDER_TYPE_BUY)

    # Ensure symbol is selected in Market Watch and wait for live tick
    mt5.symbol_select(order["symbol"], True)
    import time
    tick = None
    for _ in range(10):
        tick = mt5.symbol_info_tick(order["symbol"])
        if tick and tick.ask > 0 and tick.bid > 0:
            break
        time.sleep(0.2)

    if tick is None or tick.ask <= 0:
        raise RuntimeError(f"Cannot get valid live tick for {order['symbol']}")

    price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid

    request = {
        "action":       mt5.TRADE_ACTION_DEAL,
        "symbol":       order["symbol"],
        "volume":       float(order["volume"]),
        "type":         order_type,
        "price":        price,
        "sl":           float(order["sl"]),
        "tp":           float(order["tp"]),
        "deviation":    20,          # max price deviation in points
        "magic":        20261102,    # EA magic number
        "comment":      order.get("comment", "fx-trader"),
        "type_time":    mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    return request, price


def record_result(order, result, status, note=""):
    broker = load_json(BASE / "state" / "broker.json", {"trades": []})
    today = datetime.datetime.utcnow().strftime("%Y-%m-%d")
    sym = order.get("symbol", "")

    # Update the yes_recorded entry to placed/failed
    for t in broker.get("trades", []):
        if t.get("date") == today and t.get("symbol") == sym and t.get("status") == "yes_recorded":
            t["status"] = status
            if result:
                t["broker_id"] = result.order
                t["filled_price"] = result.price
                t["filled_volume"] = result.volume
                t["retcode"] = result.retcode
                t["comment_broker"] = result.comment
            t["placed_at"] = datetime.datetime.utcnow().isoformat() + "Z"
            if note:
                t["note"] = note
            break
    else:
        broker["trades"].append({
            "date": today,
            "symbol": sym,
            "side": order.get("action"),
            "volume": order.get("volume"),
            "status": status,
            "placed_at": datetime.datetime.utcnow().isoformat() + "Z",
            "note": note,
        })

    save_json(BASE / "state" / "broker.json", broker)

    # Update portfolio
    if status == "placed" and result:
        portfolio = load_json(BASE / "portfolio.json", {"positions": []})
        portfolio.setdefault("positions", []).append({
            "symbol": sym,
            "side": order.get("action"),
            "volume": result.volume,
            "entry": result.price,
            "sl": order.get("sl"),
            "tp": order.get("tp"),
            "ticket": result.order,
            "opened_at": datetime.datetime.utcnow().isoformat() + "Z",
        })
        save_json(BASE / "portfolio.json", portfolio)


def close_position(symbol, dry_run=False):
    """Close all open positions for a symbol."""
    if not mt5.initialize():
        print(f"❌ MT5 not connected: {mt5.last_error()}")
        sys.exit(1)

    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        print(f"No open positions for {symbol}")
        mt5.shutdown()
        return

    for pos in positions:
        close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        tick = mt5.symbol_info_tick(symbol)
        price = tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask

        request = {
            "action":       mt5.TRADE_ACTION_DEAL,
            "symbol":       symbol,
            "volume":       pos.volume,
            "type":         close_type,
            "position":     pos.ticket,
            "price":        price,
            "deviation":    20,
            "magic":        20261102,
            "comment":      "fx-broker flatten",
            "type_time":    mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        print(f"  Closing position #{pos.ticket}: {pos.volume} lots {symbol} at {price:.5f}")
        if dry_run:
            print("  [DRY RUN — not sent]")
            print(f"  Request: {json.dumps(request, indent=4)}")
        else:
            result = mt5.order_send(request)
            if result.retcode == mt5.TRADE_RETCODE_DONE:
                print(f"  ✅ Closed at {result.price:.5f}  ticket={result.order}")
            else:
                print(f"  ❌ Failed: retcode={result.retcode}  comment={result.comment}")

    mt5.shutdown()


def main():
    parser = argparse.ArgumentParser(description="Send approved order to MT5 demo")
    parser.add_argument("--dry-run", action="store_true", help="Show request, do NOT send")
    parser.add_argument("--confirm", action="store_true", help="Confirm execution without interactive prompt")
    parser.add_argument("--close",   metavar="SYMBOL",   help="Close all open positions for symbol")
    parser.add_argument("--skip-checks", action="store_true", help="Skip risk/yes checks (dangerous)")
    args = parser.parse_args()

    if args.close:
        close_position(args.close, dry_run=args.dry_run)
        return

    # Load order
    orders_path = BASE / "orders.json"
    if not orders_path.exists():
        print("❌ No order found at trader/orders.json")
        print("   Run: py -3.12 skills/fx-budget/size.py --write")
        sys.exit(1)

    order = load_json(orders_path)
    if isinstance(order, list):
        order = order[0]  # take first order

    print("=" * 55)
    print("  MT5 Order Executor")
    print("=" * 55)
    print(f"\n  Symbol  : {order.get('symbol')}")
    print(f"  Action  : {order.get('action', '').upper()}")
    print(f"  Volume  : {order.get('volume')} lots")
    print(f"  Stop    : {order.get('sl')}")
    print(f"  Target  : {order.get('tp')}")
    print(f"  Comment : {order.get('comment', '')}")
    print(f"  Why     : {order.get('why', '')}")

    # Gate 1: fx-risk pass
    if not args.skip_checks:
        passed, msg = check_risk_pass(order)
        if not passed:
            print(f"\n❌ GATE 1 FAILED — fx-risk: {msg}")
            print("   Run: py -3.12 skills/fx-risk/check.py")
            sys.exit(1)
        print(f"\n  ✅ Gate 1: fx-risk PASS")

        # Gate 2: user yes recorded
        yes_ok, reply = check_yes_recorded(order)
        if not yes_ok:
            print(f"\n❌ GATE 2 FAILED — no yes: {reply}")
            sys.exit(1)
        print(f"  ✅ Gate 2: yes recorded (\"{reply}\")")

    # Connect MT5
    if not mt5.initialize():
        print(f"\n❌ MT5 not connected: {mt5.last_error()}")
        print("   Open MetaTrader 5 and log into your demo account.")
        sys.exit(1)

    account = mt5.account_info()
    demo_flag = "DEMO" if account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO else "⚠️  LIVE"
    print(f"\n  MT5 account: {account.login} ({demo_flag})  balance={account.balance:.2f} {account.currency}")

    sym_info = mt5.symbol_info(order["symbol"])
    if sym_info is None:
        print(f"❌ Symbol {order['symbol']} not found in MT5")
        mt5.shutdown()
        sys.exit(1)

    try:
        request, fill_price = build_mt5_request(order, sym_info)
    except RuntimeError as e:
        print(f"❌ {e}")
        mt5.shutdown()
        sys.exit(1)

    print(f"\n  MT5 order_send request:")
    print(f"  {json.dumps({k: v for k, v in request.items() if k != 'action'}, indent=4)}")

    if args.dry_run:
        print("\n  [DRY RUN — order NOT sent]")
        mt5.shutdown()
        return

    # Final confirmation prompt (Gate 3 — local, since no MCP card)
    if not args.confirm:
        print()
        confirm = input("  ⚠️  Send this order to MT5 DEMO account? Type 'SEND' to confirm: ").strip()
        if confirm != "SEND":
            print("  Cancelled.")
            mt5.shutdown()
            record_result(order, None, "denied", note="user typed: " + confirm)
            sys.exit(0)

    # Send order
    result = mt5.order_send(request)

    if result.retcode == mt5.TRADE_RETCODE_DONE:
        print(f"\n  ✅ ORDER PLACED")
        print(f"     Ticket      : {result.order}")
        print(f"     Filled at   : {result.price:.5f}")
        print(f"     Volume      : {result.volume} lots")
        print(f"     Comment     : {result.comment}")
        record_result(order, result, "placed")
        print("\n  trader/portfolio.json updated.")
        print("  Next: py -3.12 skills/fx-alerts/alerts.py add --from-plan")
    else:
        print(f"\n  ❌ ORDER FAILED")
        print(f"     retcode : {result.retcode}")
        print(f"     comment : {result.comment}")
        print(f"     See MT5 retcode reference:")
        print(f"     https://www.mql5.com/en/docs/constants/errorswarnings/enum_trade_return_codes")
        record_result(order, result, "failed", note=f"retcode={result.retcode} {result.comment}")

    mt5.shutdown()


if __name__ == "__main__":
    main()

