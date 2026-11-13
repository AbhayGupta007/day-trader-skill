"""Combined risk: what the open positions add up to.

Crypto coins mostly move together, so several positions in the same direction behave like one bigger bet.
This module adds up, from Binance's own positions and stop orders:
  - the result if every stop is hit (vs entry), per position and in total, as USDT and % of equity
  - how much of today's open profit would be given back (from the current price to the stop)
  - longs vs shorts: count, notional, risk
It is information for Claude and the dashboard, not a limit.
"""


def _stops(snap):
    perp = {}
    for o in snap.get("perp", {}).get("stops_and_targets", []):
        t = str(o.get("type"))
        if "STOP" in t and "TAKE" not in t and o.get("trigger"):
            perp[o["symbol"]] = float(o["trigger"])
    spot = {}
    for o in snap.get("spot", {}).get("open_orders", []):
        if "STOP" in str(o.get("type")) and o.get("stop"):
            spot[o["symbol"]] = float(o["stop"])
    return perp, spot


def open_risk(snap, fee_rate=0.0005):
    """Returns dict(positions=[...], long={...}, short={...}, total={...}, equity, text)."""
    eq = float(snap.get("equity_usdt") or 0) or 1.0
    pstops, sstops = _stops(snap)
    rows = []
    for p in snap.get("perp", {}).get("positions", []):
        rows.append(("perp", p["symbol"], p["side"], float(p["qty"]), float(p["entry"]), float(p["mark"]),
                     pstops.get(p["symbol"]), fee_rate))
    for h in snap.get("spot", {}).get("holdings", []):
        if h.get("value_usdt", 0) >= 10:
            sym = h["asset"] + "USDT"
            rows.append(("spot", sym, "long", float(h["qty"]), None, float(h["price"]), sstops.get(sym), 0.001))
    out = []
    for market, sym, side, qty, entry, mark, stop, fee in rows:
        sign = 1 if side == "long" else -1
        r = {"symbol": sym, "market": market, "side": side, "notional": round(qty * mark, 2), "stop": stop}
        if stop is None:
            r.update(at_stop_usdt=None, give_back_usdt=None, no_stop=True)
        else:
            r["give_back_usdt"] = round(-sign * (stop - mark) * qty - fee * qty * stop, 2)   # from now to the stop
            r["at_stop_usdt"] = (round(sign * (stop - entry) * qty - fee * qty * stop, 2)  # vs entry
                                 if entry else None)
        out.append(r)

    def agg(sel):
        rs = [x for x in out if sel(x)]
        gb = sum(x["give_back_usdt"] or 0 for x in rs)
        at = sum(x["at_stop_usdt"] for x in rs if x.get("at_stop_usdt") is not None)
        return {"positions": len(rs), "notional": round(sum(x["notional"] for x in rs), 2),
                "give_back_usdt": round(gb, 2), "give_back_pct": round(100 * gb / eq, 2),
                "at_stop_usdt": round(at, 2), "at_stop_pct": round(100 * at / eq, 2),
                "no_stop": [x["symbol"] for x in rs if x.get("no_stop")]}
    res = {"equity": eq, "positions": out, "long": agg(lambda x: x["side"] == "long"),
           "short": agg(lambda x: x["side"] == "short"), "total": agg(lambda x: True)}
    res["text"] = describe(res)
    return res


def describe(r):
    t, lo, sh = r["total"], r["long"], r["short"]
    if not t["positions"]:
        return "No open positions: nothing at risk."
    side = ("all LONG" if not sh["positions"] else "all SHORT" if not lo["positions"]
            else f"{lo['positions']} long / {sh['positions']} short")
    s = (f"{t['positions']} open positions, {side}; long notional {lo['notional']:,.0f} USDT, short notional "
         f"{sh['notional']:,.0f} USDT. If every stop is hit: {t['at_stop_usdt']:+,.2f} USDT vs entry "
         f"({t['at_stop_pct']:+.2f}% of equity), giving back {t['give_back_usdt']:,.2f} USDT "
         f"({t['give_back_pct']:.2f}%) from the current prices.")
    big = max((lo, "long"), (sh, "short"), key=lambda x: x[0]["positions"])
    if big[0]["positions"] >= 2:
        s += (f" The {big[0]['positions']} {big[1]} positions move largely together (crypto is highly correlated), "
              f"so treat them as ONE bet on the market going {'up' if big[1] == 'long' else 'down'}: "
              f"{big[0]['give_back_usdt']:,.2f} USDT ({big[0]['give_back_pct']:.2f}%) rides on that one view.")
    if t["no_stop"]:
        s += f" NO STOP on: {', '.join(t['no_stop'])} (risk not limited)."
    return s


def stack_before(snap, symbol, side):
    """For the trade record: what was already open in the same direction when this trade was opened."""
    r = open_risk(snap)
    same = [x for x in r["positions"] if x["side"] == side and x["symbol"] != symbol]
    gb = sum(x["give_back_usdt"] or 0 for x in same)
    return {"same_direction_open": len(same), "same_direction_risk_pct": round(100 * gb / r["equity"], 2),
            "total_open": len([x for x in r["positions"] if x["symbol"] != symbol])}
