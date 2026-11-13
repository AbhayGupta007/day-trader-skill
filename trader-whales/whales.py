#!/usr/bin/env python3
"""trader-whales (crypto): large trades on the Binance tape and what the
biggest futures traders are doing.

  whales.py BTC                         # last 15 min, prints >= 250k USD, perps
  whales.py BTC ETH --minutes 30 --min-usd 500000 --market spot
  whales.py SOL --new                   # only prints not shown before (for a loop or cron)
  whales.py --watchlist --json

A "print" here is one aggregate trade (one taker order hitting the book at one
price). Buy = a market buy hit the asks; sell = a market sell hit the bids.
On-chain wallet tracking needs paid APIs and is not included.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

MAX_PAGES = 40


def agg_trades(sym, market, start, end, max_pages=MAX_PAGES):
    """Aggregate trades in [start, end), paging by id. Returns (trades, complete)."""
    path = "/api/v3/aggTrades" if market == "spot" else "/fapi/v1/aggTrades"
    url = tc.data_host(market) + path
    page = tc.get(url, {"symbol": sym, "startTime": start, "endTime": min(end, start + 3_600_000) - 1, "limit": 1000})
    out = list(page)
    pages = 1
    while out and len(page) == 1000 and out[-1]["T"] < end and pages < max_pages:
        page = tc.get(url, {"symbol": sym, "fromId": out[-1]["a"] + 1, "limit": 1000})
        out.extend(t for t in page if t["T"] < end)
        pages += 1
    complete = not (len(page) == 1000 and out and out[-1]["T"] < end)
    return [t for t in out if start <= t["T"] < end], complete


def big_prints(trades, min_usd):
    out = []
    for t in trades:
        usd = float(t["p"]) * float(t["q"])
        if usd >= min_usd:
            out.append({"id": t["a"], "ts": t["T"], "price": float(t["p"]), "qty": float(t["q"]), "usd": usd,
                        "side": "sell" if t["m"] else "buy"})
    return out


def flow(trades):
    """Taker buy and sell volume in USD. m=True means the buyer was the maker, so a sell hit the bid."""
    buy = sum(float(t["p"]) * float(t["q"]) for t in trades if not t["m"])
    sell = sum(float(t["p"]) * float(t["q"]) for t in trades if t["m"])
    return buy, sell


def top_trader_shift(sym, period="1h", n=25):
    rows = tc.get(tc.PERP_DATA + "/futures/data/topLongShortPositionRatio", {"symbol": sym, "period": period, "limit": n})
    if len(rows) < 2:
        return None
    a, b = float(rows[0]["longShortRatio"]), float(rows[-1]["longShortRatio"])
    return {"from": a, "to": b, "hours": len(rows) - 1}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("coins", nargs="*")
    p.add_argument("--watchlist", action="store_true")
    p.add_argument("--market", choices=["spot", "perp"], default="perp")
    p.add_argument("--minutes", type=float, default=15)
    p.add_argument("--min-usd", type=float, default=250_000)
    p.add_argument("--new", action="store_true", help="only prints not shown before")
    p.add_argument("--show", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    syms = [tc.norm_symbol(c, cfg["quote"]) for c in a.coins]
    if a.watchlist:
        syms += [h["symbol"] for h in (tc.read_json(tc.tpath("watchlist.json"), {}) or {}).get("hits", [])]
    syms = list(dict.fromkeys(syms)) or ["BTCUSDT"]
    now = tc.now_ms(a.now)
    start = now - int(a.minutes * 60_000)
    st = tc.read_json(tc.tpath("state", "whales.json"), {"last_id": {}})
    report, found = [], 0
    for s in syms:
        try:
            trades, complete = agg_trades(s, a.market, start, now)
        except tc.TCError as e:
            print(f"{s}: {e}")
            continue
        prints = big_prints(trades, a.min_usd)
        key = f"{a.market}:{s}"
        if a.new:
            prints = [x for x in prints if x["id"] > st["last_id"].get(key, -1)]
        if prints:
            st["last_id"][key] = max(x["id"] for x in prints)
        buy, sell = flow(trades)
        shift = None
        if a.market == "perp":
            try:
                shift = top_trader_shift(s)
            except tc.TCError:
                pass
        report.append({"symbol": s, "market": a.market, "minutes": a.minutes, "complete": complete,
                       "trades": len(trades), "buy_usd": buy, "sell_usd": sell, "big_prints": prints,
                       "top_trader_shift": shift})
        found += len(prints)
        if a.json:
            continue
        cover = "" if complete else f" (PARTIAL: first {len(trades):,} trades only; shorten --minutes)"
        bb = sum(x["usd"] for x in prints if x["side"] == "buy")
        bs = sum(x["usd"] for x in prints if x["side"] == "sell")
        print(f"{s} {a.market}, last {a.minutes:g} min{cover}: taker buys {buy / 1e6:,.1f}M vs sells {sell / 1e6:,.1f}M USD")
        print(f"  {len(prints)} prints >= {a.min_usd / 1e3:,.0f}k USD: buys {bb / 1e6:,.2f}M, sells {bs / 1e6:,.2f}M")
        for x in sorted(prints, key=lambda x: -x["usd"])[: a.show]:
            print(f"    {tc.fmt_ms(x['ts'], cfg)}  {x['side'].upper():4s} {x['usd'] / 1e3:>9,.0f}k USD"
                  f"  {x['qty']:g} @ {tc.px(x['price'])}")
        if shift:
            d = "more long" if shift["to"] > shift["from"] else "more short" if shift["to"] < shift["from"] else "unchanged"
            print(f"  top traders' long/short {shift['from']:.2f} -> {shift['to']:.2f} over {shift['hours']}h ({d})")
    tc.write_json(tc.tpath("state", "whales.json"), st)
    if a.json:
        print(json.dumps(report, indent=2))
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
