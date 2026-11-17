#!/usr/bin/env python3
"""trader-scanner (crypto): find Binance pairs that match a setup rule.

  scan.py universe [--market spot|perp] [--min-volume 10000000]
  scan.py daily  [--symbols BTC,ETH] [--limit 60]
  scan.py orb    [--anchor 00:00] [--or-minutes 15] [--at HH:MM]

Writes trader/universe.json and trader/watchlist.json. Never trades.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

STABLE = {"USDT", "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "PAX", "EUR", "GBP", "AEUR", "USDE",
          "PYUSD", "USD1", "EURI", "XUSD", "BFUSD", "RLUSD"}
LEVERAGED = ("UP", "DOWN", "BULL", "BEAR")
ANCHORS = {"utc": "00:00", "asia": "00:00", "london": "07:00", "ny": "13:30"}


def tradfi_bases():
    """Base names of Binance's TradFi contracts (stocks, gold, oil, FX); spot lists some of them as tokens
    (NVDA -> NVDAB). Crypto only, so these are excluded everywhere."""
    try:
        return {s.get("baseAsset", "") for s in tc.exchange_info("perp")["symbols"]
                if s.get("contractType") == "TRADIFI_PERPETUAL" or s.get("underlyingType") not in (None, "COIN")}
    except Exception:  # noqa: BLE001
        return set()


def build_universe(market, quote, min_qv):
    info = tc.exchange_info(market)
    tradfi = tradfi_bases() if market == "spot" else set()
    tick = {r["symbol"]: r for r in tc.ticker_24h(market)}
    keep = []
    for s in info["symbols"]:
        sym = s["symbol"]
        if s.get("status") != "TRADING" or s.get("quoteAsset") != quote:
            continue
        if market == "perp" and (s.get("contractType") != "PERPETUAL" or s.get("underlyingType", "COIN") != "COIN"):
            continue                       # crypto coins only: no TradFi (stocks, gold, oil, FX) or index contracts
        base = s.get("baseAsset", "")
        if base in tradfi or (base.endswith("B") and base[:-1] in tradfi):
            continue
        if base in STABLE or (base.endswith(LEVERAGED) and len(base) > 4 and market == "spot"):
            continue
        t = tick.get(sym)
        if not t:
            continue
        qv = float(t["quoteVolume"])
        if qv < min_qv:
            continue
        keep.append({"symbol": sym, "base": base, "quote_volume_24h": qv, "last": float(t["lastPrice"]),
                     "change_pct_24h": float(t["priceChangePercent"])})
    keep.sort(key=lambda r: -r["quote_volume_24h"])
    return keep


def load_symbols(a, cfg):
    if a.symbols:
        return [tc.norm_symbol(s, cfg["quote"]) for s in a.symbols.split(",") if s.strip()]
    u = tc.read_json(tc.tpath("universe.json"))
    if u and u.get("market") == a.market:
        syms = [r["symbol"] for r in u["symbols"]]
    else:
        syms = [r["symbol"] for r in build_universe(a.market, cfg["quote"], a.min_volume)]
    return syms[: a.limit] if a.limit else syms


# ---------------------------------------------------------------- daily setups

def daily_setups(bars):
    """Rules on closed daily bars (the UTC day that is still forming is excluded)."""
    c = [b["c"] for b in bars]
    if len(c) < 26:
        return []
    out = []
    last, prev20 = c[-1], c[-21:-1]
    if last > max(prev20):
        out.append(("breakout_20d", 1))
    if last < min(prev20):
        out.append(("breakdown_20d", -1))
    # flag: >10% move over the 10 days before the last 5, then last 5 closes within a 6% band
    run = c[-6] / c[-16] - 1
    band = (max(c[-5:]) - min(c[-5:])) / min(c[-5:])
    if band <= 0.06:
        if run > 0.10:
            out.append(("bull_flag", 1))
        elif run < -0.10:
            out.append(("bear_flag", -1))
    ma = tc.sma(c, 20)
    if ma[-2] is not None:
        if c[-2] < ma[-2] and last > ma[-1]:
            out.append(("reclaim_ma20", 1))
        if c[-2] > ma[-2] and last < ma[-1]:
            out.append(("lose_ma20", -1))
    r = tc.rsi(c, 14)
    if r[-1] is not None:
        if r[-1] < 30:
            out.append(("oversold", 1))
        if r[-1] > 70:
            out.append(("overbought", -1))
        if r[-2] is not None and r[-2] < 30 and last > c[-2]:
            out.append(("oversold_bounce", 1))
        if r[-2] is not None and r[-2] > 70 and last < c[-2]:
            out.append(("overbought_fade", -1))
    qv = [b["qv"] for b in bars]
    avg = sum(qv[-21:-1]) / 20
    if avg > 0 and qv[-1] > 2.5 * avg:
        out.append(("volume_surge", 1 if last > c[-2] else -1))
    return out


def cmd_daily(a, cfg):
    syms = load_symbols(a, cfg)
    hits, failed = [], 0
    for i, sym in enumerate(syms):
        try:
            bars = tc.klines(sym, "1d", 60, a.market, now=a.now)
        except tc.TCError:
            failed += 1
            continue
        for setup, side in daily_setups(bars):
            hits.append({"symbol": sym, "setup": setup, "side": "long" if side > 0 else "short",
                         "close": bars[-1]["c"], "quote_volume": bars[-1]["qv"], "bar": tc.fmt_ms(bars[-1]["t"], cfg, False)})
        if a.pause:
            time.sleep(a.pause)
    hits.sort(key=lambda h: -h["quote_volume"])
    return finish(a, cfg, "daily", syms, failed, hits)


# ---------------------------------------------------------------- opening range (session anchor)

def orb_check(bars, anchor_ms, or_bars, step):
    """bars: 5m closed bars since the anchor. Returns the first close outside the range."""
    rng = [b for b in bars if anchor_ms <= b["t"] < anchor_ms + or_bars * step]
    if len(rng) < or_bars:
        return None, None
    hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
    after = [b for b in bars if b["t"] >= anchor_ms + or_bars * step]
    for b in after:
        if b["c"] > hi:
            return {"side": "long", "bar": b, "or_high": hi, "or_low": lo}, (hi, lo)
        if b["c"] < lo:
            return {"side": "short", "bar": b, "or_high": hi, "or_low": lo}, (hi, lo)
    return None, (hi, lo)


def anchor_for(now, anchor):
    hhmm = ANCHORS.get(anchor, anchor)
    hh, mm = (int(x) for x in hhmm.split(":"))
    day = now - now % 86_400_000
    a = day + (hh * 60 + mm) * 60_000
    return a if a <= now else a - 86_400_000


def cmd_orb(a, cfg):
    now = tc.now_ms(a.now)
    anc = anchor_for(now, a.anchor)
    step = tc.INTERVAL_MS["5m"]
    or_bars = max(1, a.or_minutes // 5)
    if now < anc + (or_bars + 1) * step:
        tc.die(f"Too early: the {a.or_minutes}-minute range from {tc.fmt_ms(anc, cfg)} is not complete plus one bar yet.")
    syms = load_symbols(a, cfg)
    hits, failed, usable = [], 0, 0
    for sym in syms:
        try:
            bars = tc.klines(sym, "5m", 300, a.market, start=anc, now=a.now)
        except tc.TCError:
            failed += 1
            continue
        hit, rng = orb_check(bars, anc, or_bars, step)
        if rng is None:
            continue
        usable += 1
        if hit and (hit["side"] == "long" or a.market == "perp" or a.include_short):
            b = hit["bar"]
            over = (b["c"] / hit["or_high"] - 1) if hit["side"] == "long" else (1 - b["c"] / hit["or_low"])
            hits.append({"symbol": sym, "setup": "orb", "side": hit["side"], "close": b["c"],
                         "at": tc.fmt_ms(b["t"] + step, cfg), "at_ms": b["t"] + step,
                         "or_high": hit["or_high"], "or_low": hit["or_low"], "beyond_pct": 100 * over,
                         "quote_volume": sum(x["qv"] for x in bars)})
        if a.pause:
            time.sleep(a.pause)
    hits.sort(key=lambda h: h["at_ms"])
    print(f"Anchor {tc.fmt_ms(anc, cfg)}, {a.or_minutes}-minute range; {usable} usable charts.")
    return finish(a, cfg, "orb", syms, failed, hits, extra={"anchor": anc, "or_minutes": a.or_minutes})


# ---------------------------------------------------------------- output

def finish(a, cfg, mode, syms, failed, hits, extra=None):
    print(f"Scanned {len(syms) - failed} of {len(syms)} Binance {a.market} pairs ({failed} failed).")
    if not hits:
        print("No chart matched a rule.")
        return 1
    print(f"{len(hits)} matched a rule:")
    for h in hits[: a.show]:
        where = h.get("at") or h.get("bar")
        tail = (f"range {tc.px(h['or_low'])}-{tc.px(h['or_high'])}  {h['beyond_pct']:+.2f}% beyond"
                if mode == "orb" else f"24h vol {h['quote_volume'] / 1e6:,.1f}M")
        print(f"  {h['symbol']:12s} {h['setup']:16s} {h['side']:5s} {tc.px(h['close']):>14s}  {tail}  {where}")
    if len(hits) > a.show:
        print(f"  ... and {len(hits) - a.show} more (--show N)")
    if not a.no_write:
        doc = {"mode": mode, "market": a.market, "as_of": tc.fmt_ms(tc.now_ms(a.now), cfg),
               "scanned": len(syms) - failed, "failed": failed, "hits": hits}
        doc.update(extra or {})
        tc.write_json(tc.tpath("watchlist.json"), doc)
        print(f"Wrote {tc.tpath('watchlist.json')}. Matched a rule is not a buy or a sell.")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["universe", "daily", "orb"])
    p.add_argument("--market", choices=["spot", "perp"])
    p.add_argument("--symbols", default="")
    p.add_argument("--min-volume", type=float, default=10_000_000, help="24h quote volume floor (USDT)")
    p.add_argument("--limit", type=int, default=60, help="how many of the most traded pairs to scan (0 = all)")
    p.add_argument("--anchor", default="utc", help="utc | asia | london | ny | HH:MM (UTC)")
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--include-short", action="store_true", help="list short breaks on spot too (cannot be traded there)")
    p.add_argument("--at", dest="now_hm", default=None, help="HH:MM UTC today: cut the clock")
    p.add_argument("--now", default=None, help="'YYYY-MM-DD HH:MM' UTC: pin the clock")
    p.add_argument("--pause", type=float, default=0.05)
    p.add_argument("--show", type=int, default=25)
    p.add_argument("--no-write", action="store_true")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    a.market = a.market or cfg["market"]
    if a.now_hm and not a.now:
        a.now = tc.utc_day(tc.now_ms()) + " " + a.now_hm
    try:
        if a.cmd == "universe":
            u = build_universe(a.market, cfg["quote"], a.min_volume)
            tc.write_json(tc.tpath("universe.json"), {"market": a.market, "as_of": tc.fmt_ms(tc.now_ms(a.now), cfg),
                                                      "min_quote_volume": a.min_volume, "symbols": u})
            print(f"{len(u)} Binance {a.market} {cfg['quote']} pairs with 24h volume >= {a.min_volume:,.0f}"
                  f" -> {tc.tpath('universe.json')}")
            for r in u[:10]:
                print(f"  {r['symbol']:12s} {r['quote_volume_24h'] / 1e6:10,.1f}M  {r['change_pct_24h']:+6.2f}%")
            return 0 if u else 1
        return cmd_daily(a, cfg) if a.cmd == "daily" else cmd_orb(a, cfg)
    except tc.TCError as e:
        tc.die(f"Could not run: {e}")


if __name__ == "__main__":
    sys.exit(main())
