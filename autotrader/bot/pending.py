"""Limit entries that rest on Binance until the price comes to them (perps).

Claude: {"type": "open", "order_type": "limit", "limit_price": 1960, "expires_minutes": 240, "stop": ..., ...}
  - placed as a post-only LIMIT order (GTX: it only ever adds liquidity, so it pays the lower maker fee and can never
    fill at a worse price than the limit); it must sit on the passive side (below the price for a long, above for a
    short), otherwise it would fill at once and Binance refuses it
  - the stop and target cannot be placed before there is a position, so `check()` (every ~10 s from the dashboard
    engine) watches each pending order: as soon as anything fills it places the stop and target (closePosition, so
    they also cover the rest if more fills later). If they cannot be placed, the position is closed again.
  - when the expiry passes, the unfilled part is cancelled (a partly filled position stays, protected)
  - {"type": "cancel", "symbol": "ETHUSDT"} cancels the pending entries of a coin

State: $TRADER_DIR/pending.json (open entries), pending_log.jsonl (what happened to each).
"""

import json
import os
import threading

from .skills import tc as load_tc

_LOCK = threading.RLock()


def _path(tc, name="pending.json"):
    return os.path.join(tc.tpath(), name)


def load(tc=None):
    tc = tc or load_tc()
    return tc.read_json(_path(tc), None) or []


def _save(tc, rows):
    tc.write_json(_path(tc), rows)


def _log(tc, row, what):
    with open(_path(tc, "pending_log.jsonl"), "a") as fh:
        fh.write(json.dumps({"ts": tc.now_ms(), "what": what, **row}, default=str) + "\n")


def symbols(tc=None):
    return {r["symbol"] for r in load(tc)}


def place(action, fu, broker, sym, f, price_now):
    """Place a post-only limit entry. Returns the executor's result dict (never raises for expected refusals)."""
    from .pro_exec import _cid, check_levels, fmt_px, fmt_qty
    tc = load_tc()
    side = action["side"]
    lp = float(action.get("limit_price") or 0)
    if lp <= 0:
        return {"ok": False, "why": "a limit order needs limit_price"}
    if (side == "long" and lp >= price_now) or (side == "short" and lp <= price_now):
        return {"ok": False, "why": f"limit {lp:g} would fill at once (price {price_now:g}): a {side} limit must be "
                                    f"{'below' if side == 'long' else 'above'} the price; use a market order instead"}
    lev = max(1, int(round(float(action.get("leverage") or 1))))
    bad = check_levels(side, lp, action.get("stop"), action.get("target"), lev, "perp")
    if bad:
        return {"ok": False, "why": "; ".join(bad) + " (checked against the limit price)"}
    if sym in symbols(tc):
        return {"ok": False, "why": f"there is already a pending {sym} entry: cancel it first (one per coin)"}
    try:
        fu.call("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"})
    except broker.BinanceError as e:
        if e.code != -4046:
            raise
    fu.call("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": lev})
    qty = float(action["margin_usdt"]) * lev / lp
    if qty * lp < f["min_notional"]:
        return {"ok": False, "why": f"order value {qty * lp:.2f} is under Binance's minimum {f['min_notional']}"}
    cid = _cid("lim")
    r = fu.call("POST", "/fapi/v1/order", {"symbol": sym, "side": "BUY" if side == "long" else "SELL", "type": "LIMIT",
                                           "timeInForce": "GTX", "quantity": fmt_qty(qty, f), "price": fmt_px(lp, f),
                                           "newClientOrderId": cid})
    if r.get("status") == "EXPIRED":                     # post-only refused because it would have matched
        return {"ok": False, "why": f"Binance refused the post-only limit at {lp:g}: it would have filled at once"}
    exp_min = min(max(int(action.get("expires_minutes") or 240), 5), 7 * 24 * 60)
    now = tc.now_ms()
    row = {"cid": cid, "order_id": r.get("orderId"), "symbol": sym, "side": side, "qty": fmt_qty(qty, f),
           "price": float(fmt_px(lp, f)), "stop": action.get("stop"), "target": action.get("target"), "leverage": lev,
           "margin_usdt": action.get("margin_usdt"), "placed_at": now, "expires_at": now + exp_min * 60_000,
           "filled_qty": 0.0, "protected": False,
           "action": {k: v for k, v in action.items() if k != "_idea"}, "idea": action.get("_idea") or {}}
    with _LOCK:
        rows = load(tc)
        rows.append(row)
        _save(tc, rows)
    _log(tc, row, "placed")
    return {"ok": True, "pending": True, "did": f"limit {side} {row['qty']} {sym} at {row['price']:g} x{lev}, "
                                                 f"good for {exp_min} min; stop/target are placed when it fills"}


def check(tc=None, event=None):
    """Follow every pending entry: protect fills at once, drop finished ones, cancel expired ones.
    Returns a list of short descriptions of what changed."""
    from .pro_exec import _flatten_perp, _place_perp_protection, clients, flt
    tc = tc or load_tc()
    say = event or (lambda kind, text: None)
    with _LOCK:
        rows = load(tc)
        if not rows:
            return []
        _, fu, broker = clients()
        now = tc.now_ms()
        keep, changes = [], []
        for row in rows:
            sym = row["symbol"]
            try:
                o = fu.call("GET", "/fapi/v1/order", {"symbol": sym, "origClientOrderId": row["cid"]})
            except Exception as e:  # noqa: BLE001
                keep.append(row)
                changes.append(f"{sym}: could not read the order ({e})")
                continue
            status, filled = o.get("status"), float(o.get("executedQty") or 0)
            if filled > 0 and not row["protected"]:
                f = flt(sym, "perp")
                try:
                    prot = _place_perp_protection(fu, sym, row["side"], row["stop"], row["target"], f)
                    row["protected"], row["filled_qty"] = True, filled
                    row["filled_at"] = int(o.get("updateTime") or now)
                    msg = (f"limit entry filled: {row['side']} {filled:g} {sym} at {o.get('avgPrice') or row['price']}; "
                           + "; ".join(prot))
                    say("order", msg)
                    changes.append(msg)
                    _record_trade(tc, row, o)
                except Exception as e:  # noqa: BLE001
                    try:
                        fu.call("DELETE", "/fapi/v1/order", {"symbol": sym, "origClientOrderId": row["cid"]})
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        _flatten_perp(fu, broker, sym, f)
                        msg = f"{sym}: limit entry filled but the stop could not be placed ({e}); closed it again"
                    except Exception as e2:  # noqa: BLE001
                        msg = f"UNPROTECTED {sym}: stop failed ({e}) and closing failed ({e2})"
                    say("error", msg)
                    changes.append(msg)
                    _log(tc, row, "fill_unprotectable")
                    continue
            row["filled_qty"] = filled
            if status in ("FILLED", "CANCELED", "EXPIRED", "REJECTED", "EXPIRED_IN_MATCH"):
                if status != "FILLED" and filled == 0:
                    say("order", f"limit entry {sym} {row['side']} at {row['price']:g} ended unfilled ({status.lower()})")
                _log(tc, row, status.lower())
                continue
            if now >= row["expires_at"]:
                try:
                    fu.call("DELETE", "/fapi/v1/order", {"symbol": sym, "origClientOrderId": row["cid"]})
                except broker.BinanceError:
                    pass
                msg = (f"limit entry {sym} {row['side']} at {row['price']:g} expired"
                       + (f" after a partial fill of {filled:g} (that part stays, protected)" if filled else " unfilled"))
                say("order", msg)
                changes.append(msg)
                _log(tc, row, "expired")
                continue
            keep.append(row)
        _save(tc, keep)
        return changes


def cancel(symbol, tc=None):
    """Cancel the pending entries of one coin ('*' = all). Returns how many were cancelled."""
    from .pro_exec import clients
    tc = tc or load_tc()
    with _LOCK:
        rows = load(tc)
        if not rows:
            return 0
        _, fu, broker = clients()
        keep, n = [], 0
        for row in rows:
            if symbol != "*" and row["symbol"] != symbol:
                keep.append(row)
                continue
            try:
                fu.call("DELETE", "/fapi/v1/order", {"symbol": row["symbol"], "origClientOrderId": row["cid"]})
            except broker.BinanceError:
                pass
            _log(tc, row, "cancelled")
            n += 1
        _save(tc, keep)
        return n


def _record_trade(tc, row, order):
    """Add the filled entry to the trade record (trades.jsonl), stamped with the fill time."""
    from . import pro
    a = dict(row["action"], symbol=row["symbol"], market="perp", side=row["side"])
    pro._log_trade(tc, a, {"did": f"limit filled at {order.get('avgPrice') or row['price']}"},
                   [row["idea"]] if row.get("idea") else [], ts=row.get("filled_at"))


def describe(rows, now_ms):
    return [{"symbol": r["symbol"], "side": r["side"], "limit": r["price"], "qty": r["qty"], "stop": r["stop"],
             "target": r["target"], "leverage": r["leverage"], "filled_qty": r.get("filled_qty", 0),
             "minutes_left": max(0, (r["expires_at"] - now_ms) // 60_000)} for r in rows]
