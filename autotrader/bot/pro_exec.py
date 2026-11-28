"""Exchange side of the Claude trader: read the account, and carry out Claude's
actions on Binance (demo) for spot and USD-M perps.

  python -m autotrader.bot.pro_exec positions      # read-only account view (a tool Claude may run)

Actions (from Claude's structured answer):
  open    {symbol, market spot|perp, side long|short, margin_usdt, leverage, stop?, target?}
  close   {symbol, market}                       (whole position; cancels its stop/target)
  modify  {symbol, market, stop?, target?}       (replace the stop/target)
Every order carries a client id; if a request fails in transit the order is
looked up by that id before anything else (no double orders). Perps always use
ISOLATED margin. Stops/targets live on Binance (spot: STOP_LOSS / OCO; perps:
STOP_MARKET / TAKE_PROFIT_MARKET algo orders, closePosition, mark price).
"""

import json
import sys
import threading
import time

from .skills import skill, tc as load_tc

_FILTERS = {}
_CRYPTO = {"at": 0, "set": set()}

# One execution boundary for every money-moving action in this process (Claude's sessions, the strategy runner,
# limit-entry protection, the stop watchdog, the emergency stop). The emergency stop holds it while it halts new
# risk and flattens, so an order already on its way cannot slip in after it.
EXEC_LOCK = threading.RLock()
_HALT = threading.Event()


def halt_new_risk():
    """No new positions (market or limit) until resume_new_risk(); closes and stop changes still work."""
    _HALT.set()


def resume_new_risk():
    _HALT.clear()


def halted():
    return _HALT.is_set()


def crypto_perps():
    """USDT perpetuals whose underlying is a crypto coin. Binance also lists TradFi perps (stocks, gold, oil, FX:
    contractType TRADIFI_PERPETUAL) which need a separate agreement and are not crypto. Refreshed every 6 hours."""
    if time.time() - _CRYPTO["at"] > 6 * 3600 or not _CRYPTO["set"]:
        info = load_tc().get(load_tc()._api("perp", "exchangeInfo"))
        _CRYPTO["set"] = {s["symbol"] for s in info["symbols"] if s.get("status") == "TRADING"
                          and s.get("contractType") == "PERPETUAL" and s.get("underlyingType") == "COIN"}
        _CRYPTO["at"] = time.time()
    return _CRYPTO["set"]


def is_crypto_perp(sym):
    try:
        return sym in crypto_perps()
    except Exception:  # noqa: BLE001
        return True                       # cannot check right now: let Binance decide


class ExecError(RuntimeError):
    pass


def clients():
    tc = load_tc()
    broker = skill("broker")
    cfg = tc.load_config()
    if cfg["mode"] != "demo":
        raise ExecError(f"the Claude trader runs on demo only (config mode is {cfg['mode']!r})")
    return broker.Binance(cfg, "spot"), broker.Binance(cfg, "perp"), broker


def flt(sym, market):
    key = (sym, market)
    if key not in _FILTERS:
        _FILTERS[key] = load_tc().filters(sym, market)
    return _FILTERS[key]


def fmt_qty(q, f):
    return f"{load_tc().round_step(q, f['step'], 'down'):.{load_tc()._dec(f['step'])}f}"


def fmt_px(p, f):
    return f"{load_tc().round_step(p, f['tick'], 'nearest'):.{load_tc()._dec(f['tick'])}f}"


# ---------------------------------------------------------------- reading the account

def snapshot(retries=3):
    """Everything Claude needs to know about its account, from Binance itself. A part that fails (a timeout, say)
    is read again a few times: a half-read account would show half the equity."""
    out = None
    for attempt in range(retries):
        out = _snapshot_once()
        if not out["errors"]:
            return out
        time.sleep(1.5 * (attempt + 1))
    return out


def _snapshot_once():
    tc = load_tc()
    sp, fu, _ = clients()
    out = {"spot": {}, "perp": {}, "errors": []}
    try:
        acct = sp.call("GET", "/api/v3/account", {})
        bals = {b["asset"]: float(b["free"]) + float(b["locked"]) for b in acct["balances"]
                if float(b["free"]) + float(b["locked"]) > 0}
        holdings, value = [], bals.get("USDT", 0.0)
        for a, q in bals.items():
            if a in ("USDT", "USDC", "FDUSD"):
                continue
            try:
                p = tc.price(a + "USDT", "spot")
            except Exception:  # noqa: BLE001
                continue
            if q * p >= 1:
                holdings.append({"asset": a, "qty": q, "price": p, "value_usdt": round(q * p, 2)})
                value += q * p
        oo = sp.call("GET", "/api/v3/openOrders", {})
        out["spot"] = {"usdt": round(bals.get("USDT", 0.0), 2), "holdings": holdings, "value_usdt": round(value, 2),
                       "open_orders": [{"symbol": o["symbol"], "side": o["side"], "type": o["type"], "qty": o["origQty"],
                                        "price": o["price"], "stop": o.get("stopPrice")} for o in oo]}
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"spot: {e}")
    try:
        bal = fu.call("GET", "/fapi/v2/balance", {})
        usdt = next((b for b in bal if b["asset"] == "USDT"), {})
        pos = [p for p in fu.call("GET", "/fapi/v2/positionRisk", {}) if float(p["positionAmt"]) != 0]
        algo = fu.call("GET", "/fapi/v1/openAlgoOrders", {})
        algo = algo.get("orders", algo) if isinstance(algo, dict) else algo
        upnl = sum(float(p["unRealizedProfit"]) for p in pos)
        out["perp"] = {
            "wallet_usdt": round(float(usdt.get("balance", 0)), 2),
            "available_usdt": round(float(usdt.get("availableBalance", 0)), 2),
            "unrealized_pnl": round(upnl, 2),
            "positions": [{"symbol": p["symbol"], "side": "long" if float(p["positionAmt"]) > 0 else "short",
                           "qty": abs(float(p["positionAmt"])), "entry": float(p["entryPrice"]),
                           "mark": float(p["markPrice"]), "pnl_usdt": round(float(p["unRealizedProfit"]), 2),
                           "leverage": int(float(p.get("leverage", 1))), "liquidation": float(p["liquidationPrice"]),
                           "margin_type": p.get("marginType")} for p in pos],
            "stops_and_targets": [{"symbol": o.get("symbol"), "type": o.get("orderType", o.get("type")),
                                   "side": o.get("side"), "trigger": o.get("triggerPrice"), "algoId": o.get("algoId")}
                                  for o in algo],
        }
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"perp: {e}")
    out["equity_usdt"] = round(out["spot"].get("value_usdt", 0) + out["perp"].get("wallet_usdt", 0)
                               + out["perp"].get("unrealized_pnl", 0), 2)
    return out


# ---------------------------------------------------------------- order plumbing

def _post(bx, broker, path, params, lookup):
    """POST with recovery by client id after a transport failure."""
    try:
        return bx.call("POST", path, params)
    except Exception as e:  # noqa: BLE001
        if isinstance(e, broker.BinanceError):
            raise
        try:
            r = bx.call("GET", lookup, {"symbol": params["symbol"], "origClientOrderId": params["newClientOrderId"]})
            r["_recovered"] = True
            return r
        except Exception:  # noqa: BLE001
            raise e from None


def _cid(tag):
    return f"pro-{tag}-{int(time.time() * 1000)}"


def _perp_algo_orders(fu, sym):
    r = fu.call("GET", "/fapi/v1/openAlgoOrders", {"symbol": sym})
    return r.get("orders", r) if isinstance(r, dict) else r


def _cancel_perp_protection(fu, broker, sym):
    n = 0
    for o in _perp_algo_orders(fu, sym):
        try:
            fu.call("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
            n += 1
        except broker.BinanceError:
            pass
    return n


def _place_perp_protection(fu, sym, side, stop, target, f, qty=None):
    """Stop and target as conditional (algo) orders at the mark price. Without qty they close the whole position
    (closePosition; Binance allows only one such order per direction). With qty they are reduce-only orders for
    that quantity, which can sit next to existing closePosition orders (used to replace a stop without a gap)."""
    exit_side = "SELL" if side == "long" else "BUY"
    done = []
    for kind, px in (("STOP_MARKET", stop), ("TAKE_PROFIT_MARKET", target)):
        if not px:
            continue
        p = {"algoType": "CONDITIONAL", "symbol": sym, "side": exit_side, "type": kind, "triggerPrice": fmt_px(px, f),
             "workingType": "MARK_PRICE", "priceProtect": "true"}
        if qty:
            p.update(quantity=fmt_qty(qty, f), reduceOnly="true")
        else:
            p["closePosition"] = "true"
        r = fu.call("POST", "/fapi/v1/algoOrder", p)
        done.append(f"{kind} at {fmt_px(px, f)} (algoId {r.get('algoId')})")
    return done


def _cancel_algo(fu, broker, orders):
    for o in orders:
        try:
            fu.call("DELETE", "/fapi/v1/algoOrder", {"algoId": o["algoId"]})
        except broker.BinanceError:
            pass


def cancel_leftovers(symbols):
    """Cancel stop/target orders of coins that no longer have a position (one side filled, the other stayed)."""
    _, fu, broker = clients()
    done = {}
    for sym in symbols:
        if [p for p in fu.call("GET", "/fapi/v2/positionRisk", {"symbol": sym}) if float(p["positionAmt"]) != 0]:
            continue                                          # a position exists after all: leave its orders alone
        done[sym] = _cancel_perp_protection(fu, broker, sym)
    return done


def _cancel_spot_orders(sp, broker, sym):
    try:
        sp.call("DELETE", "/api/v3/openOrders", {"symbol": sym})
    except broker.BinanceError as e:
        if e.code != -2011:
            raise


def _place_spot_protection(sp, sym, qty_txt, stop, target, f):
    if stop and target:
        r = sp.call("POST", "/api/v3/orderList/oco", {"symbol": sym, "side": "SELL", "quantity": qty_txt,
                                                      "aboveType": "LIMIT_MAKER", "abovePrice": fmt_px(target, f),
                                                      "belowType": "STOP_LOSS", "belowStopPrice": fmt_px(stop, f)})
        return [f"OCO stop {fmt_px(stop, f)} / target {fmt_px(target, f)} (list {r.get('orderListId')})"]
    if stop:
        r = sp.call("POST", "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "STOP_LOSS", "quantity": qty_txt,
                                              "stopPrice": fmt_px(stop, f), "newClientOrderId": _cid("stop")})
        return [f"STOP_LOSS at {fmt_px(stop, f)} (order {r.get('orderId')})"]
    if target:
        r = sp.call("POST", "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "LIMIT_MAKER", "quantity": qty_txt,
                                              "price": fmt_px(target, f), "newClientOrderId": _cid("tp")})
        return [f"take-profit LIMIT_MAKER at {fmt_px(target, f)} (order {r.get('orderId')})"]
    return []


# ---------------------------------------------------------------- checks before ordering

NEED_STOP = ("a modify must include the stop (it replaces the current protection): repeat the current stop to keep "
             "it while changing only the target (nothing changed)")
MAINT = 0.005      # approximate maintenance margin rate used to estimate the liquidation distance


def check_levels(side, price, stop, target, leverage=1, market="perp"):
    """Problems with a stop/target before any order is sent (empty list = fine).
    The stop must be on the losing side of the price and the target on the winning side; on perps the stop
    must be hit well before liquidation, otherwise the 'stop' can never work."""
    bad = []
    up = side == "long"
    if stop:
        if (up and stop >= price) or (not up and stop <= price):
            bad.append(f"stop {stop:g} is on the wrong side of the price {price:g} for a {side}")
        elif market == "perp":
            liq = 1 / max(1.0, float(leverage or 1)) - MAINT
            if abs(price - stop) / price > 0.8 * liq:
                bad.append(f"stop {abs(price - stop) / price:.1%} away but x{leverage} is liquidated about "
                           f"{liq:.1%} away: lower the leverage")
    if target and ((up and target <= price) or (not up and target >= price)):
        bad.append(f"target {target:g} is on the wrong side of the price {price:g} for a {side}")
    return bad


def _flatten_perp(fu, broker, sym, f):
    pos = [p for p in fu.call("GET", "/fapi/v2/positionRisk", {"symbol": sym}) if float(p["positionAmt"]) != 0]
    if pos:
        amt = float(pos[0]["positionAmt"])
        _post(fu, broker, "/fapi/v1/order", {"symbol": sym, "side": "SELL" if amt > 0 else "BUY", "type": "MARKET",
                                             "quantity": fmt_qty(abs(amt), f), "reduceOnly": "true",
                                             "newOrderRespType": "RESULT", "newClientOrderId": _cid("flat")},
              "/fapi/v1/order")
    _cancel_perp_protection(fu, broker, sym)


# ---------------------------------------------------------------- actions

def _note_close(tc, sym, market, by):
    """Who closed a position (Claude, or the owner via the emergency stop), for the trade record."""
    try:
        with open(tc.tpath("closes.jsonl"), "a") as fh:
            fh.write(json.dumps({"ts": tc.now_ms(), "symbol": sym, "market": market, "by": by}) + "\n")
    except Exception:  # noqa: BLE001
        pass


def execute(action):
    """Carry out one action. Returns a dict describing what happened (never raises).
    Serialized with every other money-moving action; new positions are refused while the emergency halt is on."""
    with EXEC_LOCK:
        if action.get("type") == "open" and _HALT.is_set():
            return {"ok": False, "why": "the emergency stop is active: no new positions until trading is switched on again"}
        return _execute(action)


def _execute(action):
    tc = load_tc()
    try:
        sp, fu, broker = clients()
        sym = tc.norm_symbol(action["symbol"])
        market = action.get("market", "perp")
        kind = action["type"]
        f = flt(sym, market)
        price = tc.price(sym, market)
        if market == "perp":
            if kind == "open":
                if not is_crypto_perp(sym):
                    return {"ok": False, "why": f"{sym} is not a crypto perpetual (Binance TradFi contract: stocks, "
                                                "gold, oil, FX): this account trades crypto only"}
                side = action["side"]
                lev = max(1, int(round(float(action.get("leverage") or 1))))
                held = [p for p in fu.call("GET", "/fapi/v2/positionRisk", {"symbol": sym}) if float(p["positionAmt"]) != 0]
                if held:
                    return {"ok": False, "why": f"already holding a {sym} perp position: close or modify it instead "
                                                "(one position per coin)"}
                from . import pending
                if action.get("order_type") == "limit":
                    _cancel_perp_protection(fu, broker, sym)  # leftovers of an earlier position on this coin
                    return pending.place(action, fu, broker, sym, f, price)
                if sym in pending.symbols(tc):
                    return {"ok": False, "why": f"there is a pending limit entry on {sym}: cancel it first (one per coin)"}
                bad = check_levels(side, price, action.get("stop"), action.get("target"), lev, "perp")
                if bad:
                    return {"ok": False, "why": "; ".join(bad)}
                _cancel_perp_protection(fu, broker, sym)      # leftovers of an earlier position on this coin
                try:
                    fu.call("POST", "/fapi/v1/marginType", {"symbol": sym, "marginType": "ISOLATED"})
                except broker.BinanceError as e:
                    if e.code != -4046:                       # -4046: already isolated
                        raise
                fu.call("POST", "/fapi/v1/leverage", {"symbol": sym, "leverage": lev})
                qty = float(action["margin_usdt"]) * lev / price
                if qty * price < f["min_notional"]:
                    return {"ok": False, "why": f"order value {qty * price:.2f} is under Binance's minimum {f['min_notional']}"}
                r = _post(fu, broker, "/fapi/v1/order", {"symbol": sym, "side": "BUY" if side == "long" else "SELL",
                                                         "type": "MARKET", "quantity": fmt_qty(qty, f),
                                                         "newOrderRespType": "RESULT", "newClientOrderId": _cid("open")},
                          "/fapi/v1/order")
                try:
                    prot = _place_perp_protection(fu, sym, side, action.get("stop"), action.get("target"), f)
                except Exception as e:  # noqa: BLE001
                    try:                                          # never leave a position without its stop
                        _flatten_perp(fu, broker, sym, f)
                        return {"ok": False, "flattened": True,
                                "why": f"the stop/target could not be placed ({e}); the position was closed again"}
                    except Exception as e2:  # noqa: BLE001
                        return {"ok": False, "unprotected": True,
                                "why": f"UNPROTECTED: stop failed ({e}) and closing failed ({e2})"}
                avg = r.get("avgPrice")
                avg = avg if avg and float(avg) > 0 else price
                return {"ok": True, "did": f"opened {side} {r.get('executedQty')} {sym} perp x{lev} avg about {avg}",
                        "protection": prot, "recovered": bool(r.get("_recovered"))}
            if kind == "cancel":
                from . import pending
                n = pending.cancel(sym, tc)
                return {"ok": True, "did": f"cancelled {n} pending {sym} limit entr{'y' if n == 1 else 'ies'}"}
            pos = [p for p in fu.call("GET", "/fapi/v2/positionRisk", {"symbol": sym}) if float(p["positionAmt"]) != 0]
            if kind == "close":
                from . import pending
                pending.cancel(sym, tc)                           # closing a coin also drops its pending entry
                if not pos:
                    cancelled = _cancel_perp_protection(fu, broker, sym)
                    return {"ok": True, "did": f"no open {sym} perp position (cancelled {cancelled} stop/target orders)"}
                amt = float(pos[0]["positionAmt"])
                r = _post(fu, broker, "/fapi/v1/order", {"symbol": sym, "side": "SELL" if amt > 0 else "BUY",
                                                         "type": "MARKET", "quantity": fmt_qty(abs(amt), f),
                                                         "reduceOnly": "true", "newOrderRespType": "RESULT",
                                                         "newClientOrderId": _cid("close")}, "/fapi/v1/order")
                _cancel_perp_protection(fu, broker, sym)          # only after the position is gone
                _note_close(tc, sym, "perp", action.get("by", "claude"))
                return {"ok": True, "did": f"closed {sym} perp {amt:+g} at about {r.get('avgPrice') or price}",
                        "pnl_usdt": float(pos[0]["unRealizedProfit"])}
            if kind == "modify":
                if not pos:
                    return {"ok": False, "why": f"no open {sym} perp position to modify"}
                if not action.get("stop"):                   # the old stop is replaced: never leave none
                    return {"ok": False, "why": NEED_STOP}
                side = "long" if float(pos[0]["positionAmt"]) > 0 else "short"
                bad = check_levels(side, price, action.get("stop"), action.get("target"), 1, "spot")
                liqp, stop = float(pos[0].get("liquidationPrice") or 0), action.get("stop")
                if liqp > 0 and stop and ((side == "long" and stop <= liqp) or (side == "short" and stop >= liqp)):
                    bad.append(f"stop {stop:g} is beyond the liquidation price {liqp:g}: it could never trigger")
                if bad:
                    return {"ok": False, "why": "; ".join(bad) + " (nothing changed)"}
                old = _perp_algo_orders(fu, sym)
                qty = abs(float(pos[0]["positionAmt"]))
                new_stop, new_tgt = action.get("stop"), action.get("target")
                try:                                              # 1. new orders next to the old ones, no gap
                    prot = _place_perp_protection(fu, sym, side, new_stop, new_tgt, f, qty=qty)
                except Exception as e1:  # noqa: BLE001
                    # 2. fallback: replace the old orders, and put them back if the new ones are refused
                    _cancel_algo(fu, broker, [o for o in _perp_algo_orders(fu, sym)
                                              if o["algoId"] not in {x["algoId"] for x in old}])
                    _cancel_algo(fu, broker, old)
                    try:
                        prot = _place_perp_protection(fu, sym, side, new_stop, new_tgt, f)
                        return {"ok": True, "did": f"new protection on {sym} perp (replaced)", "protection": prot}
                    except Exception as e2:  # noqa: BLE001
                        olds = {("STOP" if "TAKE" not in str(o.get("orderType", o.get("type"))) else "TP"):
                                float(o.get("triggerPrice") or 0) for o in old}
                        try:
                            _place_perp_protection(fu, sym, side, olds.get("STOP") or None, olds.get("TP") or None, f)
                            return {"ok": False, "why": f"new stop/target refused ({e1}; {e2}); the old ones were put back"}
                        except Exception as e3:  # noqa: BLE001
                            try:
                                _flatten_perp(fu, broker, sym, f)
                                return {"ok": False, "flattened": True,
                                        "why": f"could not re-protect {sym} ({e3}); the position was closed"}
                            except Exception as e4:  # noqa: BLE001
                                return {"ok": False, "unprotected": True, "why": f"UNPROTECTED {sym}: {e4}"}
                if not new_tgt:                                   # stop only: re-place the old target as reduce-only
                    old_tp = [float(o.get("triggerPrice") or 0) for o in old
                              if "TAKE" in str(o.get("orderType", o.get("type")))]
                    if old_tp and old_tp[0] > 0:
                        try:
                            prot += _place_perp_protection(fu, sym, side, None, old_tp[0], f, qty=qty)
                        except Exception:  # noqa: BLE001
                            old = [o for o in old if "TAKE" not in str(o.get("orderType", o.get("type")))]  # keep it
                _cancel_algo(fu, broker, old)
                return {"ok": True, "did": f"new protection on {sym} perp", "protection": prot}
        else:
            base = tc.base_asset(sym)
            if kind == "cancel":
                return {"ok": True, "did": "no pending spot entries (limit entries are perps only)"}
            if kind == "open" and action.get("order_type") == "limit":
                return {"ok": False, "why": "limit entries are available on perps only (use market perp)"}
            if kind == "open":
                if action.get("side") == "short":
                    return {"ok": False, "why": "spot cannot be sold short: use market perp"}
                acct0 = sp.call("GET", "/api/v3/account", {})
                held = next((float(b["free"]) + float(b["locked"]) for b in acct0["balances"] if b["asset"] == base), 0.0)
                if held * price >= f["min_notional"]:
                    return {"ok": False, "why": f"already holding {base} on spot: close or modify it instead (one position per coin)"}
                bad = check_levels("long", price, action.get("stop"), action.get("target"), 1, "spot")
                if bad:
                    return {"ok": False, "why": "; ".join(bad)}
                qty = float(action["margin_usdt"]) / price
                if qty * price < f["min_notional"]:
                    return {"ok": False, "why": f"order value under Binance's minimum {f['min_notional']}"}
                r = _post(sp, broker, "/api/v3/order", {"symbol": sym, "side": "BUY", "type": "MARKET",
                                                        "quantity": fmt_qty(qty, f), "newOrderRespType": "FULL",
                                                        "newClientOrderId": _cid("buy")}, "/api/v3/order")
                fills = r.get("fills") or []
                got = float(r["executedQty"]) - sum(float(x["commission"]) for x in fills if x["commissionAsset"] == base)
                try:
                    prot = _place_spot_protection(sp, sym, fmt_qty(got, f), action.get("stop"), action.get("target"), f)
                except Exception as e:  # noqa: BLE001
                    try:
                        _post(sp, broker, "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "MARKET",
                                                            "quantity": fmt_qty(got, f), "newClientOrderId": _cid("flat")},
                              "/api/v3/order")
                        return {"ok": False, "flattened": True,
                                "why": f"the stop/target could not be placed ({e}); the coins were sold again"}
                    except Exception as e2:  # noqa: BLE001
                        return {"ok": False, "unprotected": True,
                                "why": f"UNPROTECTED: stop failed ({e}) and selling failed ({e2})"}
                return {"ok": True, "did": f"bought {got:g} {base} for {float(r['cummulativeQuoteQty']):.2f} USDT",
                        "protection": prot, "recovered": bool(r.get("_recovered"))}
            acct = sp.call("GET", "/api/v3/account", {})
            have = next((float(b["free"]) + float(b["locked"]) for b in acct["balances"] if b["asset"] == base), 0.0)
            if kind == "close":
                _cancel_spot_orders(sp, broker, sym)
                acct = sp.call("GET", "/api/v3/account", {})
                free = next((float(b["free"]) for b in acct["balances"] if b["asset"] == base), 0.0)
                if free * price < f["min_notional"]:
                    return {"ok": True, "did": f"nothing to sell ({free:g} {base} is under the minimum)"}
                r = _post(sp, broker, "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "MARKET",
                                                        "quantity": fmt_qty(free, f), "newOrderRespType": "FULL",
                                                        "newClientOrderId": _cid("sell")}, "/api/v3/order")
                _note_close(tc, sym, "spot", action.get("by", "claude"))
                return {"ok": True, "did": f"sold {r.get('executedQty')} {base} for {float(r['cummulativeQuoteQty']):.2f} USDT"}
            if kind == "modify":
                if have * price < f["min_notional"]:
                    return {"ok": False, "why": f"no {base} position to protect"}
                if not action.get("stop"):                   # all spot orders are replaced: never leave no stop
                    return {"ok": False, "why": NEED_STOP}
                bad = check_levels("long", price, action.get("stop"), action.get("target"), 1, "spot")
                if bad:
                    return {"ok": False, "why": "; ".join(bad) + " (nothing changed)"}
                _cancel_spot_orders(sp, broker, sym)              # spot orders lock the coins: cancel first
                acct = sp.call("GET", "/api/v3/account", {})
                free = next((float(b["free"]) for b in acct["balances"] if b["asset"] == base), 0.0)
                try:
                    prot = _place_spot_protection(sp, sym, fmt_qty(free, f), action.get("stop"), action.get("target"), f)
                except Exception as e:  # noqa: BLE001
                    _post(sp, broker, "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "MARKET",
                                                        "quantity": fmt_qty(free, f), "newClientOrderId": _cid("flat")},
                          "/api/v3/order")
                    return {"ok": False, "flattened": True,
                            "why": f"the new stop/target was refused ({e}); sold the coins rather than hold them unprotected"}
                return {"ok": True, "did": f"new protection on {base}", "protection": prot}
        return {"ok": False, "why": f"unknown action {kind!r}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": f"{type(e).__name__}: {e}"}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0] != "positions":
        print("usage: python -m autotrader.bot.pro_exec positions")
        return 2
    print(json.dumps(snapshot(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
