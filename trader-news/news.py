#!/usr/bin/env python3
"""trader-news (crypto): what is new on the coins you watch, and what moves them.

  news.py                          # watchlist + plan + portfolio coins, plus market-wide items
  news.py --coins SOL ETH --hours 12
  news.py --all --json             # everything new, not only your coins
  news.py --no-binance             # RSS only

Sources (free, no key): Binance announcements (new listings, delistings,
Binance news), CoinTelegraph, Decrypt and CoinDesk RSS. Only items not shown
before are printed; each is tagged.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

RSS = {
    "CoinTelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
}
BINANCE = {48: "Binance listing", 161: "Binance delisting", 49: "Binance news"}
BINANCE_API = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
NAMES = {
    "BTC": ["bitcoin"], "ETH": ["ethereum", "ether"], "SOL": ["solana"], "BNB": ["bnb chain", "binance coin"],
    "XRP": ["ripple", "xrp"], "DOGE": ["dogecoin"], "ADA": ["cardano"], "TRX": ["tron"], "AVAX": ["avalanche"],
    "LINK": ["chainlink"], "DOT": ["polkadot"], "TON": ["toncoin"], "SUI": ["sui network"], "LTC": ["litecoin"],
    "NEAR": ["near protocol"], "APT": ["aptos"], "ARB": ["arbitrum"], "OP": ["optimism"], "PEPE": ["pepe"],
    "SHIB": ["shiba inu"], "UNI": ["uniswap"], "ATOM": ["cosmos"], "FIL": ["filecoin"], "ZEC": ["zcash"],
    "HYPE": ["hyperliquid"], "ENA": ["ethena"], "AAVE": ["aave"], "INJ": ["injective"], "TIA": ["celestia"],
}
TAGS = [
    ("hack", r"\bhack|exploit|drain|stolen|breach|security incident|attack"),
    ("listing", r"\bwill list|listing|lists |launch(es)? .*perpetual|new trading pair"),
    ("delisting", r"delist|removal of .*trading pairs|will remove|cease trading"),
    ("regulation", r"\bsec\b|cftc|regulat|lawsuit|court|ban\b|sanction|compliance|license|mica\b"),
    ("india", r"\bindian?\b|\brbi\b|\bsebi\b|\btds\b|\bfiu\b|\binr\b|\brupee"),
    ("etf", r"\betf"),
    ("macro", r"\bfed\b|fomc|rate cut|rate hike|inflation|\bcpi\b|jobs report|treasury|tariff|recession"),
    ("unlock", r"token unlock|unlock"),
    ("upgrade", r"upgrade|hard fork|mainnet|network update"),
    ("outage", r"outage|halt|paused|downtime|maintenance"),
    ("stablecoin", r"stablecoin|depeg|usdt|usdc|tether"),
    ("liquidations", r"liquidat"),
    ("whales", r"whale"),
    ("airdrop", r"airdrop"),
    ("partnership", r"partner|integrat|adopt"),
    ("price", r"rall(y|ies)|surge|plunge|crash|soar|tumble|all-time high|record high"),
]


def _strip(s):
    return re.sub(r"<[^>]+>", "", s or "").strip()


def parse_rss(text, source):
    items = []
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError:
        return items
    for it in root.iter("item"):
        title = _strip(it.findtext("title"))
        link = (it.findtext("link") or "").strip()
        desc = _strip(it.findtext("description"))[:300]
        pub = it.findtext("pubDate")
        try:
            ts = int(parsedate_to_datetime(pub).timestamp() * 1000) if pub else None
        except (TypeError, ValueError):
            ts = None
        items.append({"source": source, "title": title, "link": link, "summary": desc, "ts": ts})
    return items


def fetch_binance(catalog, label, n=20):
    d = tc.get(BINANCE_API, {"type": 1, "catalogId": catalog, "pageNo": 1, "pageSize": n})
    cats = (d.get("data") or {}).get("catalogs") or []
    out = []
    for c in cats[:1]:
        for a in c.get("articles", []):
            out.append({"source": label, "title": a["title"], "summary": "",
                        "link": f"https://www.binance.com/en/support/announcement/detail/{a.get('code')}",
                        "ts": a.get("releaseDate")})
    return out


def tag(item):
    text = (item["title"] + " " + item.get("summary", "")).lower()
    tags = [name for name, rx in TAGS if re.search(rx, text)]
    if item["source"] == "Binance delisting":
        tags = ["delisting"] + [t for t in tags if t != "delisting"]
    if item["source"] == "Binance listing" and "listing" not in tags:
        tags.insert(0, "listing")
    return tags


def coins_in(item, coins):
    """Which watched base assets an item mentions (ticker as a word, or the coin's name)."""
    title, summ = item["title"], item.get("summary", "")
    text = title + " " + summ
    low = text.lower()
    hit = []
    for c in coins:
        names = NAMES.get(c, [])
        ticker_rx = rf"(?<![A-Za-z0-9])\$?{re.escape(c)}(?![A-Za-z0-9])"
        if (len(c) >= 3 and re.search(ticker_rx, text)) or any(re.search(rf"\b{re.escape(n)}\b", low) for n in names):
            hit.append(c)
    return hit


def item_id(item):
    return hashlib.sha1((item.get("link") or item["title"]).encode()).hexdigest()[:16]


def watched_coins(a, cfg):
    if a.coins:
        return [tc.base_asset(tc.norm_symbol(c, cfg["quote"])) for c in a.coins]
    syms = []
    wl = tc.read_json(tc.tpath("watchlist.json"), {}) or {}
    syms += [h["symbol"] for h in wl.get("hits", [])]
    plan = tc.read_json(tc.tpath("plan.json"), {}) or {}
    if plan.get("symbol"):
        syms.append(plan["symbol"])
    port = tc.read_json(tc.tpath("portfolio.json"), {}) or {}
    syms += list((port.get("holdings") or {}).keys())
    coins = list(dict.fromkeys(tc.base_asset(s) for s in syms))
    return coins or ["BTC", "ETH"]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--coins", nargs="*")
    p.add_argument("--hours", type=float, default=24)
    p.add_argument("--all", action="store_true", help="show every new item, not only your coins")
    p.add_argument("--market-items", type=int, default=6, help="market-wide items to show (0 = none)")
    p.add_argument("--no-binance", action="store_true")
    p.add_argument("--no-rss", action="store_true")
    p.add_argument("--repeat", action="store_true", help="show items seen before too")
    p.add_argument("--json", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    now = tc.now_ms(a.now)
    coins = watched_coins(a, cfg)
    items, notes = [], []
    if not a.no_binance:
        for cat, label in BINANCE.items():
            try:
                items += fetch_binance(cat, label)
            except tc.TCError as e:
                notes.append(f"{label}: {e}")
    if not a.no_rss:
        for name, url in RSS.items():
            try:
                items += parse_rss(tc.get(url, raw=True), name)
            except tc.TCError as e:
                notes.append(f"{name}: {e}")
    cutoff = now - int(a.hours * 3_600_000)
    st = tc.read_json(tc.tpath("state", "news.json"), {"seen": {}})
    st["seen"] = {k: v for k, v in st["seen"].items() if v > now - 30 * 86_400_000}
    mine, market = [], []
    for it in items:
        if it["ts"] and it["ts"] < cutoff:
            continue
        iid = item_id(it)
        if iid in st["seen"] and not a.repeat:
            continue
        it["id"], it["tags"], it["coins"] = iid, tag(it), coins_in(it, coins)
        if it["coins"]:
            mine.append(it)
        elif a.all or set(it["tags"]) & {"hack", "regulation", "macro", "etf", "india", "outage", "stablecoin", "delisting"}:
            market.append(it)
    key = lambda x: -(x["ts"] or 0)  # noqa: E731
    mine.sort(key=key)
    market.sort(key=key)
    market = market if a.all else market[: a.market_items]
    moves = {}
    try:
        for r in tc.ticker_24h("spot", [c + cfg["quote"] for c in coins]):
            moves[tc.base_asset(r["symbol"])] = float(r["priceChangePercent"])
    except tc.TCError:
        pass
    for it in mine + market:
        st["seen"][it["id"]] = now
    tc.write_json(tc.tpath("state", "news.json"), st)
    if a.json:
        print(json.dumps({"coins": coins, "moves_24h": moves, "yours": mine, "market": market, "notes": notes}, indent=2))
        return 0 if (mine or market) else 1
    print(f"Watching {', '.join(coins)}: " + ", ".join(f"{c} {moves[c]:+.1f}%" for c in coins if c in moves)
          + f" (24h). New in the last {a.hours:g}h:")
    for title, group in (("Your coins", mine), ("Market-wide", market)):
        print(f"\n{title}: {len(group)}")
        for it in group:
            when = tc.fmt_ms(it["ts"], cfg) if it["ts"] else "time n/a"
            tags = ",".join(it["tags"]) or "-"
            cs = f"[{','.join(it['coins'])}] " if it["coins"] else ""
            print(f"  {when}  {cs}{it['title']}\n      {it['source']} | {tags} | {it['link']}")
    for n in notes:
        print(f"note: {n}")
    return 0 if (mine or market) else 1


if __name__ == "__main__":
    sys.exit(main())
