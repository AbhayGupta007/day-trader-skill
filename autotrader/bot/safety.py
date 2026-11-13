"""Exchange safety: reconciliation before deciding, and orders that end in a
known, protected state.

Principles:
  * Binance is the truth. Before deciding, the bot compares its ledger with the
    account and its stop order, books anything that happened while it was off,
    and halts (watch only) on a mismatch it cannot explain.
  * An order whose request failed in transit may still have been executed. The
    bot asks Binance by its client order id before assuming anything, so a
    retry never doubles an order.
  * A position must never be left without its stop. If the stop cannot be
    placed after retries, the bot sells the position back and reports it.
"""

import time

STOP_GONE = ("CANCELED", "EXPIRED", "REJECTED", "EXPIRED_IN_MATCH")


class SafetyHalt(RuntimeError):
    """A state the bot cannot fix by itself: it stops trading and reports."""


def is_exchange_error(e, broker):
    return isinstance(e, broker.BinanceError)


def post_order(bx, broker, params):
    """POST an order. If the request fails in transit (not an answer from
    Binance), look the order up by its client id: it may have gone through."""
    try:
        return bx.call("POST", "/api/v3/order", params)
    except Exception as e:  # noqa: BLE001
        if is_exchange_error(e, broker):
            raise                                            # Binance answered "no": nothing was placed
        try:
            found = bx.call("GET", "/api/v3/order", {"symbol": params["symbol"],
                                                     "origClientOrderId": params["newClientOrderId"]})
        except Exception:  # noqa: BLE001
            raise e from None                                # unknown and unreachable: let the caller halt
        found["_recovered"] = True
        return found


def fills_of(bx, res, symbol):
    """Fills with commissions. FULL responses carry them; a recovered order
    (looked up after a network error) does not, so read them from the trades."""
    if res.get("fills"):
        return res["fills"]
    try:
        trades = bx.call("GET", "/api/v3/myTrades", {"symbol": symbol, "orderId": res["orderId"]})
        return [{"price": t["price"], "qty": t["qty"], "commission": t["commission"],
                 "commissionAsset": t["commissionAsset"]} for t in trades]
    except Exception:  # noqa: BLE001
        return []


def place_stop(bx, broker, symbol, qty_txt, stop_txt, tries=3, pause=1.0):
    """Place the exchange-side stop, retrying. Returns (order_id, error)."""
    last = None
    for k in range(tries):
        try:
            res = post_order(bx, broker, {"symbol": symbol, "side": "SELL", "type": "STOP_LOSS",
                                          "quantity": qty_txt, "stopPrice": stop_txt,
                                          "newClientOrderId": f"atbot-stop-{int(time.time() * 1000)}-{k}"})
            return res["orderId"], None
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(pause)
    return None, last


def reconcile(st, bx, broker, symbol, base, min_notional, price, tol=0.02):
    """Compare the bot's ledger with Binance. Mutates `st` for things that
    happened while the bot was off. Returns (events, halt_reason or None)."""
    events = []
    sid = st.get("stop_order_id")
    if sid:
        try:
            o = bx.call("GET", "/api/v3/order", {"symbol": symbol, "orderId": sid})
        except Exception as e:  # noqa: BLE001
            return events, f"could not read the stop order {sid}: {e}"
        status = o.get("status")
        if status == "FILLED":
            sold = float(o["executedQty"])
            proceeds = float(o["cummulativeQuoteQty"]) * (1 - 0.001)          # fee estimate; trades refine it
            gain = proceeds - sold * st.get("avg_cost", 0.0)
            st["cash"] += proceeds
            st["qty"] = max(0.0, st["qty"] - sold)
            st["realised_pnl"] = st.get("realised_pnl", 0.0) + gain
            st["tax_estimate"] = st.get("tax_estimate", 0.0) + (0.30 * gain if gain > 0 else 0.0)
            if st["qty"] * price < min_notional:
                st["qty"], st["avg_cost"] = 0.0, 0.0
            st["stop_order_id"] = None
            events.append(f"the disaster stop FILLED while the bot was off: sold {sold:g} {base} for "
                          f"{proceeds:,.2f}, P&L {gain:+.2f}")
        elif status in STOP_GONE:
            st["stop_order_id"] = None
            events.append(f"the disaster stop was {status} on Binance (not by the bot): it must be re-placed")
        elif status == "PARTIALLY_FILLED":
            return events, "the disaster stop is partially filled: check the account by hand"
    try:
        acct = bx.call("GET", "/api/v3/account", {})
    except Exception as e:  # noqa: BLE001
        return events, f"could not read the account: {e}"
    held = sum(float(b["free"]) + float(b["locked"]) for b in acct["balances"] if b["asset"] == base)
    if st["qty"] > 0 and held < st["qty"] * (1 - tol):
        return events, (f"the bot's ledger says {st['qty']:g} {base} but the account holds only {held:g}: "
                        f"something sold it outside the bot. Halting until a human checks.")
    if st["qty"] * price >= min_notional and not st.get("stop_order_id"):
        events.append("position has no disaster stop on Binance: it will be placed now")
        st["_needs_stop"] = True
    return events, None
