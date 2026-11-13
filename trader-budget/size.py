#!/usr/bin/env python3
"""trader-budget (crypto): size one position to your budget and max loss.

  size.py                         # trader/plan.json + trader/config.json
  size.py --write                 # write the order to trader/orders.json
  size.py --limit                 # limit entry at the plan's entry price (default: market)
  size.py --leverage 2            # perps: fixed leverage (default: auto = lowest that fits)

The loss at the stop is set by quantity x stop distance (+ fees), never by
leverage. Leverage only changes margin used and how close liquidation is.
"""

import argparse
import hashlib
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

MMR = 0.005        # maintenance margin rate used for the liquidation estimate (majors: 0.4-0.5% at small size)


class SizeError(ValueError):
    pass


def liq_price(side, entry, lev, mmr=MMR):
    """Isolated-margin estimate, ignoring fees. Binance's own figure is the truth."""
    return entry * (1 - 1 / lev + mmr) if side == "long" else entry * (1 + 1 / lev - mmr)


def size(plan, cfg, flt, cash, *, leverage="auto", fresh_price=None, market_order=True):
    side, market = plan["side"], plan["market"]
    entry = max(plan["entry"], fresh_price) if (fresh_price and side == "long") else \
        min(plan["entry"], fresh_price) if (fresh_price and side == "short") else plan["entry"]
    stop = plan["stop"]
    fee = plan.get("fee_rate", 0.001 if market == "spot" else 0.0005)
    # A market order fills at whatever the book gives: size as if it fills a little worse.
    slip = cfg.get("slippage_buffer_pct", 0.05) / 100 if market_order else 0.0
    worst = entry * (1 + slip) if side == "long" else entry * (1 - slip)
    per_unit_loss = abs(worst - stop) + fee * (worst + stop)           # price risk + slippage + both fees
    max_loss = min(cfg["max_loss_per_trade"], cfg["budget"] * cfg["max_loss_per_trade_pct"] / 100)
    spendable = cash * (1 - cfg["cash_buffer_pct"] / 100)
    cap_notional_margin = cfg["budget"] * cfg["max_position_pct"] / 100
    limits = {"max loss per trade": max_loss / per_unit_loss}
    lev = 1.0
    if market == "spot":
        limits["position cap"] = cap_notional_margin / entry
        limits["cash after buffer"] = spendable / entry
    else:
        maxlev = float(cfg["max_leverage"])
        if leverage == "auto":
            q_risk = limits["max loss per trade"]
            need = q_risk * entry / min(spendable, cap_notional_margin)      # leverage needed so margin fits
            lev = float(min(maxlev, max(1, math.ceil(need))))
        else:
            lev = float(leverage)
            if lev > maxlev:
                raise SizeError(f"leverage {lev:g}x is over your ceiling {maxlev:g}x (config max_leverage)")
            if lev < 1:
                raise SizeError("leverage must be at least 1x")
        limits["position cap"] = cap_notional_margin * lev / entry
        limits["margin after buffer"] = spendable * lev / entry
    binding = min(limits, key=limits.get)
    qty = tc.round_step(limits[binding], flt["step"], "down")
    if qty < flt["min_qty"] or qty * entry < flt["min_notional"]:
        raise SizeError(f"the size that fits ({limits[binding]:.8g}) is under Binance's minimum "
                        f"({flt['min_qty']} units, {flt['min_notional']} {cfg['quote']} notional). "
                        f"Limit: {binding}. A wider stop needs more budget, not a smaller order.")
    notional = qty * entry
    out = {"qty": qty, "entry": entry, "notional": notional, "leverage": lev, "binding_limit": binding,
           "max_loss_at_stop": qty * per_unit_loss, "max_loss_allowed": max_loss,
           "margin": notional / lev, "fee_rate": fee, "limits": limits}
    if market == "perp":
        lp = liq_price(side, entry, lev)
        out["liq_price_est"] = lp
        stop_dist, liq_dist = abs(entry - stop), abs(entry - lp)
        if stop_dist > cfg["liq_safety"] * liq_dist:
            raise SizeError(f"at {lev:g}x the estimated liquidation is {tc.px(lp)}; the stop {tc.px(stop)} uses "
                            f"{stop_dist / liq_dist:.0%} of that distance (max {cfg['liq_safety']:.0%}). Use lower leverage.")
    return out


def binance_requests(plan, s, entry_type, flt):
    """The exact request parameters trader-broker sends, in order."""
    sym, side = plan["symbol"], plan["side"]
    buy, sell = ("BUY", "SELL") if side == "long" else ("SELL", "BUY")
    q = f"{s['qty']:.{tc._dec(flt['step'])}f}"
    d = tc._dec(flt["tick"])
    pf = lambda x: f"{x:.{d}f}"  # noqa: E731
    reqs = []
    entry = {"symbol": sym, "side": buy, "type": entry_type, "quantity": q}
    if entry_type == "LIMIT":
        entry.update(price=pf(plan["entry"]), timeInForce="GTC")
    if plan["market"] == "spot":
        reqs.append({"step": "entry", "method": "POST", "path": "/api/v3/order", "params": entry})
        reqs.append({"step": "exits (after the entry fills)", "method": "POST", "path": "/api/v3/orderList/oco",
                     "params": {"symbol": sym, "side": sell, "quantity": q,
                                "aboveType": "LIMIT_MAKER", "abovePrice": pf(plan["target"]),
                                "belowType": "STOP_LOSS", "belowStopPrice": pf(plan["stop"])}})
    else:
        reqs.append({"step": "margin mode", "method": "POST", "path": "/fapi/v1/marginType",
                     "params": {"symbol": sym, "marginType": "ISOLATED"}})
        reqs.append({"step": "leverage", "method": "POST", "path": "/fapi/v1/leverage",
                     "params": {"symbol": sym, "leverage": int(s["leverage"])}})
        reqs.append({"step": "entry", "method": "POST", "path": "/fapi/v1/order", "params": entry})
        # Since 2025-12-09 Binance USD-M conditional orders go through the Algo Service;
        # /fapi/v1/order rejects STOP_MARKET/TAKE_PROFIT_MARKET with -4120.
        for step, typ, px in (("stop-loss", "STOP_MARKET", plan["stop"]), ("take-profit", "TAKE_PROFIT_MARKET", plan["target"])):
            reqs.append({"step": step, "method": "POST", "path": "/fapi/v1/algoOrder",
                         "params": {"algoType": "CONDITIONAL", "symbol": sym, "side": sell, "type": typ,
                                    "triggerPrice": pf(px), "closePosition": "true", "workingType": "MARK_PRICE",
                                    "priceProtect": "true"}})
    return reqs


def fingerprint(order):
    core = {k: order[k] for k in ("symbol", "market", "side", "qty", "entry", "stop", "target", "leverage")}
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()[:12]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", action="store_true")
    p.add_argument("--leverage", default="auto")
    p.add_argument("--write", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--step", type=float)
    p.add_argument("--tick", type=float)
    p.add_argument("--min-notional", type=float)
    p.add_argument("--no-funding", action="store_true")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    plan = tc.read_json(tc.tpath("plan.json"))
    if not plan:
        tc.die("No trader/plan.json. Run /trader-exit plan --write first.")
    port = tc.read_json(tc.tpath("portfolio.json"), {}) or {}
    cash = float(port.get("cash", cfg["budget"]))
    fresh = (tc.read_json(tc.tpath("prices.json"), {}) or {}).get(plan["symbol"], {}).get("price")
    try:
        flt = {"step": a.step, "tick": a.tick or plan.get("tick"), "min_qty": a.step or 0,
               "min_notional": a.min_notional if a.min_notional is not None else 5.0}
        if not (a.step and flt["tick"]):
            flt = tc.filters(plan["symbol"], plan["market"])
        s = size(plan, cfg, flt, cash, leverage=a.leverage if a.leverage == "auto" else float(a.leverage),
                 fresh_price=fresh, market_order=not a.limit)
    except (SizeError, tc.TCError) as e:
        tc.die(f"REFUSED: {e}")
    funding = None
    if plan["market"] == "perp" and not a.no_funding:
        try:
            pr = tc.premium(plan["symbol"])
            periods = max(1, int(plan.get("max_hold_hours", 24) // 8))
            sgn = 1 if plan["side"] == "long" else -1
            funding = {"rate": pr["funding"], "periods": periods,
                       "cost": sgn * pr["funding"] * s["notional"] * periods}
        except tc.TCError:
            pass
    order = {"symbol": plan["symbol"], "market": plan["market"], "side": plan["side"], "qty": s["qty"],
             "entry_type": "LIMIT" if a.limit else "MARKET", "entry": s["entry"], "stop": plan["stop"],
             "target": plan["target"], "leverage": s["leverage"], "margin_type": "ISOLATED" if plan["market"] == "perp" else None,
             "notional": s["notional"], "margin": s["margin"], "max_loss_at_stop": s["max_loss_at_stop"],
             "reward_risk": plan["reward_risk"], "exit_by": plan.get("exit_by"), "liq_price_est": s.get("liq_price_est"),
             "funding_est": funding}
    order["fingerprint"] = fingerprint(order)
    order["binance"] = binance_requests(plan, s, order["entry_type"], flt)
    q = cfg["quote"]
    if a.json:
        print(json.dumps(order, indent=2))
    else:
        verb = "BUY" if plan["side"] == "long" else "SELL SHORT"
        print(f"{verb} {s['qty']:g} {tc.base_asset(plan['symbol'])} ({plan['symbol']} {plan['market']}) "
              f"at {'limit ' + tc.px(s['entry']) if a.limit else 'market'} (~{tc.money(s['notional'], q)})")
        print(f"  stop {tc.px(plan['stop'])}, target {tc.px(plan['target'])} ({plan['reward_risk']:.2f}R)")
        print(f"  loss if the stop fills: {tc.money(s['max_loss_at_stop'], q)} incl. fees "
              f"(your max {tc.money(s['max_loss_allowed'], q)}). Decided by: {s['binding_limit']}.")
        if plan["market"] == "perp":
            print(f"  leverage {s['leverage']:g}x isolated: margin {tc.money(s['margin'], q)}, "
                  f"est. liquidation {tc.px(s['liq_price_est'])} (stop is well inside it)")
            if funding:
                print(f"  funding now {funding['rate']:+.4%} per 8h: about {tc.money(funding['cost'], q)} over "
                      f"{funding['periods']} periods ({'you pay' if funding['cost'] > 0 else 'you receive'})")
        if fresh:
            print(f"  sized from a fresh price {tc.px(fresh)} (trader/prices.json)")
    if a.write:
        tc.write_json(tc.tpath("orders.json"), {"orders": [order]})
        print(f"Wrote {tc.tpath('orders.json')}. Nothing was placed. Next: /trader-risk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
