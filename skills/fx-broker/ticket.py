"""
fx-broker / ticket.py
Order execution manager for XAUUSD / BTCUSD on MT5 demo.

Subcommands
-----------
  show                           Print pending orders with READY / NOT READY
  approve --index N --reply TEXT Record explicit yes for order N
  result  --index N --status placed|denied|failed
          [--broker-id ID] [--filled-price P] [--filled-volume V]
  fill    --symbol SYM --side buy|sell --volume V --price P
  flatten --symbol SYM --volume V
  log                            Print today's trades from broker.json

IMPORTANT: This script NEVER calls mt5.order_send() itself.
           Run mt5_order.py to actually send the order after approving here.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ── path helpers ──────────────────────────────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
TRADER_DIR   = os.path.join(_ROOT, "trader")
STATE_DIR    = os.path.join(TRADER_DIR, "state")
ORDERS_FILE  = os.path.join(TRADER_DIR, "orders.json")
RISK_FILE    = os.path.join(STATE_DIR, "risk.json")
BROKER_FILE  = os.path.join(STATE_DIR, "broker.json")
PORTFOLIO    = os.path.join(TRADER_DIR, "portfolio.json")


def _ensure_dirs():
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(TRADER_DIR, exist_ok=True)


def _today() -> str:
    return date.today().isoformat()


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── JSON helpers ──────────────────────────────────────────────────────────────
def _load_json(path: str, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _save_json(path: str, data):
    _ensure_dirs()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


# ── risk check ────────────────────────────────────────────────────────────────
def _risk_pass_today(fingerprint: str) -> bool:
    """Return True if risk.json has a PASS for this fingerprint today."""
    risk = _load_json(RISK_FILE, {})
    passes = risk.get("passes", [])
    today = _today()
    for p in passes:
        if p.get("date") == today and p.get("fingerprint") == fingerprint and p.get("verdict") == "PASS":
            return True
    return False


def _order_fingerprint(order: dict) -> str:
    """Stable string key for an order used to look up the risk PASS."""
    side = order.get("action", order.get("side", ""))
    return f"{order.get('symbol','')}-{side}-{order.get('volume','')}"


# ── pip / R calculations ──────────────────────────────────────────────────────
_PIP_SIZES = {
    "XAUUSD": 0.1,   # gold: 1 pip = $0.10 per 0.01 lot (convention varies)
    "BTCUSD": 1.0,
}

def _pip_size(symbol: str) -> float:
    for k, v in _PIP_SIZES.items():
        if k.upper() in symbol.upper():
            return v
    return 0.0001  # default forex


def _pips(entry: float, level: float, symbol: str) -> str:
    ps = _pip_size(symbol)
    if ps == 0:
        return "—"
    return str(round(abs(entry - level) / ps))


def _calc_r(entry: float, sl: float, tp: float) -> str:
    risk = abs(entry - sl)
    if risk == 0:
        return "?"
    reward = abs(tp - entry)
    return f"{reward / risk:.2f}"


# ── SHOW ──────────────────────────────────────────────────────────────────────
def cmd_show():
    orders = _load_json(ORDERS_FILE, [])
    if not orders:
        print("No orders in trader/orders.json")
        return

    total = len(orders)
    for i, order in enumerate(orders, 1):
        fp      = _order_fingerprint(order)
        ready   = _risk_pass_today(fp)
        symbol  = order.get("symbol", "UNKNOWN")
        side    = order.get("side", "buy").upper()
        volume  = order.get("volume", 0)
        entry   = order.get("entry", order.get("price", 0))
        sl      = order.get("sl", 0)
        tp      = order.get("tp", 0)
        max_loss = order.get("max_loss_usd", 0)
        reason  = order.get("reason", order.get("why", ""))
        limit   = order.get("max_loss_limit_usd", max_loss)

        sl_pips = _pips(entry, sl, symbol)
        tp_pips = _pips(entry, tp, symbol)
        r_val   = _calc_r(entry, sl, tp)

        status_line = (
            f"  READY — fx-risk PASS, waiting for your yes"
            if ready else
            f"  NOT READY — no fx-risk PASS found for today. Run fx-risk first."
        )

        # Build MT5 request dict
        action_type = 1   # TRADE_ACTION_DEAL
        order_type  = 0 if side == "BUY" else 1  # ORDER_TYPE_BUY / SELL
        mt5_req = {
            "symbol":       symbol,
            "action":       action_type,
            "type":         order_type,
            "volume":       volume,
            "sl":           sl,
            "tp":           tp,
            "type_time":    0,   # ORDER_TIME_GTC
            "type_filling": 2,   # ORDER_FILLING_IOC
        }
        if entry:
            mt5_req["price"] = entry

        print(f"\nORDER {i} of {total}  [PAPER account, MT5 demo]")
        print(f"  {side}  {volume} lots  {symbol}  market  good for session")
        if sl:
            print(f"  stop-loss   {sl:.2f}  ({sl_pips} pips)")
        if tp:
            print(f"  take-profit {tp:.2f}  ({tp_pips} pips, {r_val}R)")
        if max_loss:
            print(f"  max loss ~${max_loss:.2f} if stop fills at {sl:.2f} (can fill worse in fast market)")
        if reason:
            print(f"  why: {reason}")
        print(status_line)
        print(f"  MT5 order_send request:")
        print(f"    {json.dumps(mt5_req)}")
        print()


# ── APPROVE ───────────────────────────────────────────────────────────────────
def cmd_approve(index: int, reply: str):
    orders = _load_json(ORDERS_FILE, [])
    if index < 1 or index > len(orders):
        print(f"ERROR: order index {index} out of range (have {len(orders)} orders)")
        sys.exit(1)

    order = orders[index - 1]
    symbol = order.get("symbol", "").upper()
    volume = str(order.get("volume", ""))
    reply_lower = reply.lower()

    # Must contain "yes"
    has_yes = "yes" in reply_lower
    # Must reference symbol or lot size
    has_context = (
        symbol.lower() in reply_lower
        or volume in reply_lower
        or "lot" in reply_lower
    )

    if not has_yes:
        print('Not recorded — please reply yes to place this order.')
        print('Example: --reply "yes place it XAUUSD 0.02 lots"')
        sys.exit(1)

    if not has_context:
        print('Not recorded — reply should mention the symbol or lot size for confirmation.')
        print(f'Example: --reply "yes place it {symbol} {volume} lots"')
        sys.exit(1)

    # Record in broker.json
    broker = _load_json(BROKER_FILE, {"trades": []})
    entry = {
        "date":       _today(),
        "symbol":     symbol,
        "side":       order.get("side", "buy"),
        "volume":     order.get("volume"),
        "entry":      order.get("entry", order.get("price")),
        "sl":         order.get("sl"),
        "tp":         order.get("tp"),
        "max_loss_usd": order.get("max_loss_usd"),
        "status":     "approved",
        "reply":      reply,
        "placed_at":  _now_utc(),
        "_order_index": index - 1,
    }
    broker["trades"].append(entry)
    _save_json(BROKER_FILE, broker)

    print(f"✓ Recorded your yes: \"{reply}\"")
    print()
    print("Call mt5.order_send() with the request above to place on your MT5 demo account.")
    print("  → Run:  py -3.12 skills/fx-broker/mt5_order.py")
    print()
    print("⚠️  REMINDER 1: MT5 must have 'Allow automated trading' ENABLED (green robot icon).")
    print("⚠️  REMINDER 2: This is a PAPER / DEMO account. No real money at risk.")


# ── RESULT ────────────────────────────────────────────────────────────────────
def cmd_result(index: int, status: str, broker_id=None, filled_price=None, filled_volume=None):
    orders = _load_json(ORDERS_FILE, [])
    broker = _load_json(BROKER_FILE, {"trades": []})

    # Find the matching approved trade
    target = None
    for trade in reversed(broker["trades"]):
        if trade.get("_order_index") == index - 1 and trade.get("status") == "approved":
            target = trade
            break

    if target is None:
        # Create a new entry if none found
        if index < 1 or index > len(orders):
            print(f"ERROR: order index {index} out of range")
            sys.exit(1)
        order = orders[index - 1]
        target = {
            "date":   _today(),
            "symbol": order.get("symbol"),
            "side":   order.get("side"),
            "volume": order.get("volume"),
            "entry":  order.get("entry", order.get("price")),
            "sl":     order.get("sl"),
            "tp":     order.get("tp"),
            "max_loss_usd": order.get("max_loss_usd"),
            "_order_index": index - 1,
        }
        broker["trades"].append(target)

    target["status"] = status
    if broker_id:
        target["broker_id"] = broker_id
    if filled_price is not None:
        target["filled_price"] = filled_price
    if filled_volume is not None:
        target["filled_volume"] = filled_volume
    target["result_at"] = _now_utc()

    _save_json(BROKER_FILE, broker)

    # Update portfolio if placed
    if status == "placed":
        _update_portfolio(target)

    print(f"Result recorded: order {index} → {status}")
    if broker_id:
        print(f"  broker_id: {broker_id}")
    if filled_price is not None:
        print(f"  filled at: {filled_price}")


def _update_portfolio(trade: dict):
    portfolio = _load_json(PORTFOLIO, {"positions": []})
    positions = portfolio.get("positions", [])
    positions.append({
        "date":         trade.get("date"),
        "symbol":       trade.get("symbol"),
        "side":         trade.get("side"),
        "volume":       trade.get("volume"),
        "entry":        trade.get("filled_price", trade.get("entry")),
        "sl":           trade.get("sl"),
        "tp":           trade.get("tp"),
        "broker_id":    trade.get("broker_id"),
        "status":       "open",
    })
    portfolio["positions"] = positions
    _save_json(PORTFOLIO, portfolio)
    print(f"Portfolio updated: +1 open position {trade.get('symbol')}")


# ── FILL ──────────────────────────────────────────────────────────────────────
def cmd_fill(symbol: str, side: str, volume: float, price: float):
    broker = _load_json(BROKER_FILE, {"trades": []})
    entry = {
        "date":         _today(),
        "symbol":       symbol.upper(),
        "side":         side,
        "volume":       volume,
        "filled_price": price,
        "status":       "filled",
        "filled_at":    _now_utc(),
    }
    broker["trades"].append(entry)
    _save_json(BROKER_FILE, broker)
    print(f"Fill recorded: {side.upper()} {volume} {symbol.upper()} @ {price}")

    # Close matching open position in portfolio
    portfolio = _load_json(PORTFOLIO, {"positions": []})
    for pos in portfolio.get("positions", []):
        if (pos.get("symbol", "").upper() == symbol.upper()
                and pos.get("status") == "open"):
            pos["status"] = "closed"
            pos["exit_price"] = price
            pos["closed_at"] = _now_utc()
            # P&L rough calc
            if pos.get("entry"):
                direction = 1 if pos.get("side") == "buy" else -1
                pnl = direction * (price - pos["entry"]) * volume
                pos["pnl_usd"] = round(pnl, 2)
                print(f"Position closed. P&L ≈ ${pnl:.2f}")
            break
    _save_json(PORTFOLIO, portfolio)


# ── FLATTEN ───────────────────────────────────────────────────────────────────
def cmd_flatten(symbol: str, volume: float):
    """Build a market sell order and write to orders.json for fx-risk to check."""
    orders = _load_json(ORDERS_FILE, [])
    flatten_order = {
        "symbol":  symbol.upper(),
        "side":    "sell",
        "volume":  volume,
        "type":    "market",
        "reason":  f"flatten {symbol.upper()} {volume} lots",
        "flatten": True,
        "created_at": _now_utc(),
    }
    orders.append(flatten_order)
    _save_json(ORDERS_FILE, orders)
    print(f"Flatten order queued: SELL {volume} {symbol.upper()} (market)")
    print("Run fx-risk to check, then fx-broker show to review, then approve.")


# ── LOG ───────────────────────────────────────────────────────────────────────
def cmd_log():
    broker = _load_json(BROKER_FILE, {"trades": []})
    today = _today()
    todays = [t for t in broker.get("trades", []) if t.get("date") == today]

    if not todays:
        print(f"No trades recorded today ({today}).")
        return

    print(f"Trades for {today}:")
    for i, t in enumerate(todays, 1):
        sym    = t.get("symbol", "?")
        side   = t.get("side", "?").upper()
        vol    = t.get("volume", "?")
        status = t.get("status", "?")
        entry  = t.get("filled_price", t.get("entry", "?"))
        pnl    = t.get("pnl_usd")
        bid    = t.get("broker_id", "")
        line   = f"  {i}. {side} {vol} {sym} @ {entry}  status={status}"
        if bid:
            line += f"  broker_id={bid}"
        if pnl is not None:
            line += f"  P&L=${pnl:.2f}"
        print(line)


# ── CLI ───────────────────────────────────────────────────────────────────────
def main():
    _ensure_dirs()
    parser = argparse.ArgumentParser(
        description="fx-broker: MT5 demo order management for XAUUSD / BTCUSD",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # show
    sub.add_parser("show", help="Show pending orders with risk status")

    # approve
    p_app = sub.add_parser("approve", help="Record explicit yes for an order")
    p_app.add_argument("--index", type=int, required=True, help="Order number (1-based)")
    p_app.add_argument("--reply", required=True, help='Explicit yes text, e.g. "yes place it XAUUSD"')

    # result
    p_res = sub.add_parser("result", help="Record the outcome of an order")
    p_res.add_argument("--index", type=int, required=True)
    p_res.add_argument("--status", required=True, choices=["placed", "denied", "failed"])
    p_res.add_argument("--broker-id", default=None)
    p_res.add_argument("--filled-price", type=float, default=None)
    p_res.add_argument("--filled-volume", type=float, default=None)

    # fill
    p_fill = sub.add_parser("fill", help="Record a fill (stop or target hit)")
    p_fill.add_argument("--symbol", required=True)
    p_fill.add_argument("--side", required=True, choices=["buy", "sell"])
    p_fill.add_argument("--volume", type=float, required=True)
    p_fill.add_argument("--price", type=float, required=True)

    # flatten
    p_flat = sub.add_parser("flatten", help="Queue a market sell to close a position")
    p_flat.add_argument("--symbol", required=True)
    p_flat.add_argument("--volume", type=float, required=True)

    # log
    sub.add_parser("log", help="Show today's trades")

    args = parser.parse_args()

    if args.cmd == "show":
        cmd_show()
    elif args.cmd == "approve":
        cmd_approve(args.index, args.reply)
    elif args.cmd == "result":
        cmd_result(
            args.index,
            args.status,
            broker_id=args.broker_id,
            filled_price=args.filled_price,
            filled_volume=args.filled_volume,
        )
    elif args.cmd == "fill":
        cmd_fill(args.symbol, args.side, args.volume, args.price)
    elif args.cmd == "flatten":
        cmd_flatten(args.symbol, args.volume)
    elif args.cmd == "log":
        cmd_log()


if __name__ == "__main__":
    main()
