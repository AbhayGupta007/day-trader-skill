#!/usr/bin/env python3
"""trader-analyst (crypto): market-structure read from Binance futures data.

  structure.py BTC                  # one coin
  structure.py BTC ETH SOL --period 4h
  structure.py --watchlist --json

What it reads (public, no key): funding now and its 7-day history, open
interest now and its change, the long/short ratio of all accounts and of top
traders, the taker buy/sell volume ratio, and perp vs spot (basis). It says
who is crowded and how price and open interest moved together. It does not
say buy or sell.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

F = tc.PERP_DATA


def series(path, sym, period, limit):
    return tc.get(F + path, {"symbol": sym, "period": period, "limit": limit})


def read(sym, period="1h", lookback=24):
    """Collect the raw numbers. One coin, about 8 requests."""
    prem = tc.premium(sym)
    fr = tc.get(F + "/fapi/v1/fundingRate", {"symbol": sym, "limit": 21})
    oi = series("/futures/data/openInterestHist", sym, period, lookback + 1)
    gl = series("/futures/data/globalLongShortAccountRatio", sym, period, lookback + 1)
    tp = series("/futures/data/topLongShortPositionRatio", sym, period, lookback + 1)
    tk = series("/futures/data/takerlongshortRatio", sym, period, lookback)
    k = tc.klines(sym, period, lookback + 1, "perp")
    try:
        spot = tc.price(sym, "spot")
    except tc.TCError:
        spot = None
    return {"symbol": sym, "period": period, "premium": prem, "funding_hist": [float(x["fundingRate"]) for x in fr],
            "oi": [float(x["sumOpenInterestValue"]) for x in oi], "global_ls": [float(x["longShortRatio"]) for x in gl],
            "global_long_pct": [float(x["longAccount"]) for x in gl],
            "top_ls": [float(x["longShortRatio"]) for x in tp], "taker": [float(x["buySellRatio"]) for x in tk],
            "price": [b["c"] for b in k], "spot": spot}


def interpret(d):
    """Turn the raw numbers into plain findings. Pure function."""
    out = {"symbol": d["symbol"], "period": d["period"], "bars": len(d["price"]) - 1}
    f = d["premium"]["funding"]
    fh = d["funding_hist"]
    out["funding_pct_8h"] = 100 * f
    out["funding_apr_pct"] = 100 * f * 3 * 365
    out["funding_7d_avg_pct_8h"] = 100 * sum(fh) / len(fh) if fh else None
    if f >= 0.0005:
        out["funding_read"] = "high positive: longs pay a lot to stay in; crowded long, prone to long squeezes"
    elif f >= 0.0001:
        out["funding_read"] = "normal positive: mild long bias (0.01% per 8h is Binance's baseline)"
    elif f > -0.0001:
        out["funding_read"] = "flat: no strong crowding"
    else:
        out["funding_read"] = "negative: shorts pay longs; crowded short, prone to short squeezes"
    p0, p1 = d["price"][0], d["price"][-1]
    o0, o1 = d["oi"][0], d["oi"][-1]
    dp, doi = (p1 / p0 - 1) * 100, (o1 / o0 - 1) * 100 if o0 else 0.0
    out.update(price_change_pct=dp, oi_change_pct=doi, oi_usd=o1)
    flat = abs(doi) < 1.0
    if flat:
        out["oi_read"] = "open interest roughly flat: the move came without much new positioning"
    elif dp >= 0 and doi > 0:
        out["oi_read"] = "price up, OI up: new longs opening; the move has fresh money behind it"
    elif dp < 0 and doi > 0:
        out["oi_read"] = "price down, OI up: new shorts opening (or longs averaging down)"
    elif dp >= 0 and doi < 0:
        out["oi_read"] = "price up, OI down: shorts covering; can fade once covering ends"
    else:
        out["oi_read"] = "price down, OI down: longs closing or being liquidated; flushes often end in a bounce"
    g, t = d["global_ls"][-1], d["top_ls"][-1]
    out.update(global_long_short=g, global_long_pct=100 * d["global_long_pct"][-1], top_trader_long_short=t)
    reads = []
    if g >= 2.0:
        reads.append(f"retail accounts heavily long ({out['global_long_pct']:.0f}% long)")
    elif g <= 0.8:
        reads.append(f"retail accounts leaning short ({out['global_long_pct']:.0f}% long)")
    if (t > 1.1 and g < 0.95) or (t < 0.95 and g > 1.1):
        reads.append("top traders positioned against the crowd")
    out["positioning_read"] = "; ".join(reads) or "no extreme in account positioning"
    tk = d["taker"]
    out["taker_buy_sell"] = sum(tk) / len(tk) if tk else None
    if out["taker_buy_sell"]:
        out["taker_read"] = ("aggressive buyers dominated" if out["taker_buy_sell"] > 1.05 else
                             "aggressive sellers dominated" if out["taker_buy_sell"] < 0.95 else "taker flow balanced")
    if d.get("spot"):
        out["basis_pct"] = 100 * (d["premium"]["mark"] / d["spot"] - 1)
    return out


def show(r, cfg):
    lines = [f"{r['symbol']} perp, last {r['bars']} x {r['period']}: price {r['price_change_pct']:+.2f}%,"
             f" open interest {r['oi_change_pct']:+.2f}% (now {r['oi_usd'] / 1e6:,.0f}M USD)",
             f"  funding {r['funding_pct_8h']:+.4f}% per 8h ({r['funding_apr_pct']:+.1f}% a year), 7-day avg "
             f"{r['funding_7d_avg_pct_8h']:+.4f}%: {r['funding_read']}",
             f"  OI: {r['oi_read']}",
             f"  accounts long/short {r['global_long_short']:.2f}, top traders {r['top_trader_long_short']:.2f}: "
             f"{r['positioning_read']}"]
    if r.get("taker_buy_sell"):
        lines.append(f"  taker buy/sell {r['taker_buy_sell']:.2f}: {r['taker_read']}")
    if r.get("basis_pct") is not None:
        lines.append(f"  perp vs spot {r['basis_pct']:+.3f}%")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("coins", nargs="*")
    p.add_argument("--watchlist", action="store_true")
    p.add_argument("--period", default="1h", choices=["5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"])
    p.add_argument("--lookback", type=int, default=24, help="periods to compare (default 24)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    syms = [tc.norm_symbol(c, cfg["quote"]) for c in a.coins]
    if a.watchlist:
        wl = tc.read_json(tc.tpath("watchlist.json"), {}) or {}
        syms += [h["symbol"] for h in wl.get("hits", [])]
    syms = list(dict.fromkeys(syms)) or ["BTCUSDT"]
    res = []
    for s in syms:
        try:
            r = interpret(read(s, a.period, a.lookback))
        except (tc.TCError, KeyError, IndexError, ZeroDivisionError) as e:
            print(f"{s}: could not read ({e}); perps data exists only for pairs with a USD-M perpetual")
            continue
        res.append(r)
        if not a.json:
            print(show(r, cfg))
    if a.json:
        print(json.dumps(res, indent=2))
    if a.write and res:
        tc.write_json(tc.tpath("structure.json"), {"as_of": tc.now_ms(), "coins": res})
    return 0 if res else 1


if __name__ == "__main__":
    sys.exit(main())
