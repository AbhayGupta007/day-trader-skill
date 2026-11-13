#!/usr/bin/env python3
"""trader-entry (crypto): call the moment a setup triggers, bar by bar.

  entry.py check SOL                         # session opening range from 00:00 UTC, 5m bars
  entry.py check SOL --setup level --level 90.5 --side long
  entry.py check BTC --anchor ny --or-minutes 30 --write
  entry.py watch ETH --minutes 120           # one line per closed bar, stops on trigger
  entry.py watchlist                         # every hit in trader/watchlist.json

Statuses: TRIGGERED, WAITING, EXPIRED, NOT READY. Never places an order.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

ANCHORS = {"utc": "00:00", "asia": "00:00", "london": "07:00", "ny": "13:30"}


def anchor_ms(now, anchor):
    hh, mm = (int(x) for x in ANCHORS.get(anchor, anchor).split(":"))
    a = now - now % 86_400_000 + (hh * 60 + mm) * 60_000
    return a if a <= now else a - 86_400_000


def evaluate(bars, *, setup, side, step, anchor, or_bars, level=None, min_volume_x=0.0, window_ms=None, now=None):
    """Pure function over closed bars. Returns a dict with status and details."""
    res = {"setup": setup, "anchor": anchor}
    if setup == "orb":
        rng = [b for b in bars if anchor <= b["t"] < anchor + or_bars * step]
        if len(rng) < or_bars:
            return dict(res, status="NOT READY", why=f"range needs {or_bars} closed bars, have {len(rng)}")
        hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
        res.update(or_high=hi, or_low=lo)
        after = [b for b in bars if b["t"] >= anchor + or_bars * step]
        up, dn = hi, lo
    else:
        if level is None:
            return dict(res, status="NOT READY", why="--level is required for --setup level")
        after = [b for b in bars if b["t"] >= anchor]
        up = dn = level
        res["level"] = level
    vols = [b["v"] for b in bars]
    for k, b in enumerate(after):
        idx = bars.index(b)
        vol_ok = True
        if min_volume_x > 0 and idx >= 20:
            avg = sum(vols[idx - 20:idx]) / 20
            vol_ok = avg > 0 and b["v"] >= min_volume_x * avg
        long_hit = side in ("long", "auto") and b["c"] > up
        short_hit = side in ("short", "auto") and b["c"] < dn
        if (long_hit or short_hit) and vol_ok:
            s = "long" if long_hit else "short"
            ref = up if s == "long" else dn
            return dict(res, status="TRIGGERED", side=s, price=b["c"], bar_t=b["t"], time_ms=b["t"] + step,
                        beyond_pct=100 * (b["c"] / ref - 1) * (1 if s == "long" else -1))
    if window_ms and now is not None and now > anchor + window_ms:
        return dict(res, status="EXPIRED", why="entry window over without a trigger")
    last = bars[-1]["c"] if bars else None
    if last is None:
        return dict(res, status="NOT READY", why="no bars")
    dist = []
    if side in ("long", "auto"):
        dist.append(("long", up, 100 * (up / last - 1)))
    if side in ("short", "auto"):
        dist.append(("short", dn, 100 * (1 - dn / last)))
    return dict(res, status="WAITING", last=last, distances=dist)


def run_check(sym, a, cfg, quiet=False):
    now = tc.now_ms(a.now)
    step = tc.INTERVAL_MS[a.interval]
    # orb: the session anchor. level: look back over the window for a close through the level.
    anc = anchor_ms(now, a.anchor) if a.setup == "orb" else now - now % step - int(a.window_hours * 3_600_000)
    or_bars = max(1, a.or_minutes * 60_000 // step)
    start = anc - 25 * step                       # some history for the volume average
    bars = tc.klines(sym, a.interval, 1000, a.market, start=start, now=a.now)
    side = a.side
    if a.market == "spot" and side == "auto":
        side = "long"                             # spot cannot short
    r = evaluate(bars, setup=a.setup, side=side, step=step, anchor=anc, or_bars=or_bars, level=a.level,
                 min_volume_x=a.min_volume_x, window_ms=a.window_hours * 3_600_000 if a.setup == "orb" else None, now=now)
    r.update(symbol=sym, market=a.market, interval=a.interval, checked=tc.fmt_ms(now, cfg))
    if not quiet:
        print(describe(r, cfg))
    if a.write and r["status"] == "TRIGGERED":
        tc.write_json(tc.tpath("entry.json"), r)
        print(f"Wrote {tc.tpath('entry.json')} for /trader-exit.")
    return r


def describe(r, cfg):
    head = f"{r['symbol']} ({r['market']}, {r['interval']}, anchor {tc.fmt_ms(r['anchor'], cfg)}): "
    if r.get("or_high") is not None:
        head += f"range {tc.px(r['or_low'])}-{tc.px(r['or_high'])}. "
    st = r["status"]
    if st == "TRIGGERED":
        return head + (f"TRIGGERED {r['side'].upper()} at {tc.fmt_ms(r['time_ms'], cfg)}: bar closed {tc.px(r['price'])}, "
                       f"{r['beyond_pct']:+.3f}% beyond. A trigger is a rule firing, not a reason to trade.")
    if st == "WAITING":
        parts = [f"{s} needs a close {'above' if s == 'long' else 'below'} {tc.px(lv)} ({d:+.2f}% away)"
                 for s, lv, d in r["distances"]]
        return head + f"WAITING. Last close {tc.px(r['last'])}; " + "; ".join(parts) + "."
    return head + f"{st}: {r.get('why', '')}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["check", "watch", "watchlist"])
    p.add_argument("symbol", nargs="?")
    p.add_argument("--market", choices=["spot", "perp"])
    p.add_argument("--setup", choices=["orb", "level"], default="orb")
    p.add_argument("--level", type=float)
    p.add_argument("--side", choices=["auto", "long", "short"], default="auto")
    p.add_argument("--anchor", default="utc")
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--interval", choices=["1m", "5m", "15m"], default="5m")
    p.add_argument("--min-volume-x", type=float, default=0.0, help="trigger bar volume >= X times the 20-bar average")
    p.add_argument("--window-hours", type=float, default=8.0, help="setup expires this long after the anchor")
    p.add_argument("--minutes", type=int, default=60, help="watch: how long to keep watching")
    p.add_argument("--write", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    a.market = a.market or cfg["market"]
    if a.side == "short" and a.market == "spot":
        tc.die("Spot cannot be sold short. Use --market perp for a short.")
    try:
        if a.cmd == "watchlist":
            wl = tc.read_json(tc.tpath("watchlist.json"))
            if not wl or not wl.get("hits"):
                tc.die("No trader/watchlist.json hits. Run /trader-scanner first.")
            syms = list(dict.fromkeys(h["symbol"] for h in wl["hits"]))
            n = 0
            for s in syms:
                r = run_check(s, a, cfg)
                n += r["status"] == "TRIGGERED"
            return 0 if n else 1
        if not a.symbol:
            tc.die("Give a symbol, e.g. entry.py check SOL")
        sym = tc.norm_symbol(a.symbol, cfg["quote"])
        if a.cmd == "check":
            return 0 if run_check(sym, a, cfg)["status"] == "TRIGGERED" else 1
        end = time.time() + a.minutes * 60
        a.write = True
        while True:
            r = run_check(sym, a, cfg)
            if r["status"] in ("TRIGGERED", "EXPIRED") or time.time() > end:
                return 0 if r["status"] == "TRIGGERED" else 1
            step = tc.INTERVAL_MS[a.interval] / 1000
            time.sleep(step - (time.time() % step) + 3)     # wake just after the next bar closes
    except tc.TCError as e:
        tc.die(f"Could not run: {e}")


if __name__ == "__main__":
    sys.exit(main())
