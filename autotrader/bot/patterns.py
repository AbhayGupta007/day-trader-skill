"""Chart and candlestick patterns on live bars, for the trader.

  python -m autotrader.bot.patterns SOL ETH --tf 4h --market perp
  python -m autotrader.bot.patterns BTC --tf 1h --lookback 20 --history

For each coin it prints:
  structure   the last swing points and whether they make higher highs/lows (uptrend) or lower (downtrend)
  chart       double top/bottom, head and shoulders, triangle and flag breakouts in the last --lookback bars,
              with the pattern's own stop and target and whether price has since hit either
  candles     candlestick patterns on the last 3 closed bars
  --history   adds how that same chart pattern did on this coin and timeframe over the past years
              (runs the setup tester: python -m autotrader.bot.setup_test)

Uses closed bars only. The detectors are the research engine's (autotrader/patterns/).
"""

import argparse
import json
import sys
from datetime import datetime, timezone

import numpy as np

from .. import indicators as ind
from ..patterns import CANDLES, CHART_PATTERNS, swings
from ..patterns.swings import alternate
from .skills import tc as load_tc

LABEL = {"double_top_bottom": ("double bottom", "double top"),
         "head_and_shoulders": ("inverse head and shoulders", "head and shoulders"),
         "triangle": ("triangle breakout up", "triangle breakdown"),
         "flag": ("bull flag", "bear flag")}


def _when(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%m-%d %H:%M")


def detect_arrays(t, o, h, l, c, lookback=12):
    """Pure function (testable): returns dict(structure, chart, candles) for the given closed bars."""
    n = len(c)
    atr = ind.atr(h, l, c, 14)
    out = {"chart": [], "candles": [], "structure": structure(h, l, c)}
    for name, fn in CHART_PATTERNS.items():
        hits = fn(h, l, c, atr) if name == "flag" else fn(h, l, c)
        for i in np.flatnonzero(hits.side[max(0, n - lookback):]) + max(0, n - lookback):
            side = int(hits.side[i])
            stop, target = float(hits.stop[i]), float(hits.target[i])
            after_h, after_l = h[i + 1:], l[i + 1:]
            if side > 0:
                hit_stop = bool(len(after_l) and after_l.min() <= stop)
                hit_target = bool(len(after_h) and after_h.max() >= target)
            else:
                hit_stop = bool(len(after_h) and after_h.max() >= stop)
                hit_target = bool(len(after_l) and after_l.min() <= target)
            status = ("stopped out" if hit_stop and not hit_target else "target hit" if hit_target and not hit_stop
                      else "both hit" if hit_stop else "still live")
            out["chart"].append({"pattern": name, "label": LABEL[name][0 if side > 0 else 1],
                                 "side": "long" if side > 0 else "short", "bars_ago": n - 1 - int(i),
                                 "at": int(t[i]), "close": float(c[i]), "stop": stop, "target": target,
                                 "status": status, "now": float(c[-1])})
    for name, (fn, side) in CANDLES.items():
        hit = fn(o, h, l, c)
        for i in range(max(0, n - 3), n):
            if hit[i]:
                out["candles"].append({"pattern": name, "side": {1: "bullish", -1: "bearish", 0: "neutral"}[side],
                                       "bars_ago": n - 1 - i, "at": int(t[i])})
    out["chart"].sort(key=lambda x: x["bars_ago"])
    return out


def structure(h, l, c, k=5):
    piv = [p for p in alternate(swings(h, l, k))]
    if len(piv) < 4:
        return {"trend": "unclear", "pivots": []}
    hs = [p.price for p in piv if p.kind == "H"][-2:]
    ls = [p.price for p in piv if p.kind == "L"][-2:]
    trend = "unclear"
    if len(hs) == 2 and len(ls) == 2:
        if hs[1] > hs[0] and ls[1] > ls[0]:
            trend = "up (higher highs and higher lows)"
        elif hs[1] < hs[0] and ls[1] < ls[0]:
            trend = "down (lower highs and lower lows)"
        else:
            trend = "range / mixed swings"
    return {"trend": trend, "pivots": [{"kind": p.kind, "price": float(p.price)} for p in piv[-4:]],
            "last_high": hs[-1] if hs else None, "last_low": ls[-1] if ls else None}


def detect(symbol, tf="4h", market="perp", lookback=12, bars=600):
    tc = load_tc()
    sym = tc.norm_symbol(symbol)
    k = tc.klines(sym, tf, bars, market)
    if len(k) < 60:
        raise ValueError(f"not enough data for {sym} {tf}")
    t, o, h, l, c = (np.array([b[x] for b in k]) for x in ("t", "o", "h", "l", "c"))
    d = detect_arrays(t, o, h, l, c, lookback)
    d.update(symbol=sym, tf=tf, market=market, last_close=float(c[-1]), last_bar=int(t[-1]))
    return d


def render(d, tc, hist=None):
    px = tc.px
    L = [f"{d['symbol']} {d['market']} {d['tf']}  last close {px(d['last_close'])} ({_when(d['last_bar'])} UTC)",
         f"  structure: {d['structure']['trend']}"
         + (f"; last swing high {px(d['structure']['last_high'])}, low {px(d['structure']['last_low'])}"
            if d["structure"].get("last_high") else "")]
    if d["chart"]:
        for x in d["chart"]:
            L.append(f"  chart: {x['label']} ({x['side']}) {x['bars_ago']} bars ago at {px(x['close'])}; "
                     f"stop {px(x['stop'])}, target {px(x['target'])}; {x['status']}")
            if hist and x["pattern"] in hist:
                L.append(f"         history: {hist[x['pattern']]}")
    else:
        L.append(f"  chart: no completed pattern breakout in the last bars")
    L.append("  candles: " + (", ".join(f"{x['pattern']} ({x['side']}, {x['bars_ago']} bars ago)" for x in d["candles"])
                              or "none on the last 3 bars"))
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="+")
    p.add_argument("--tf", default="4h", choices=["15m", "1h", "4h", "1d"])
    p.add_argument("--market", default="perp", choices=["spot", "perp"])
    p.add_argument("--lookback", type=int, default=12, help="how many recent bars to report chart patterns from")
    p.add_argument("--history", action="store_true", help="add each pattern's past results on this coin/timeframe")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    tc = load_tc()
    res = []
    for s in a.symbols:
        try:
            d = detect(s, a.tf, a.market, a.lookback)
        except Exception as e:  # noqa: BLE001
            print(f"{s}: {e}", file=sys.stderr)
            continue
        hist = {}
        if a.history:
            from . import setup_test
            for x in d["chart"]:
                if x["pattern"] not in hist:
                    try:
                        r = setup_test.run_test(d["symbol"], a.tf, a.market, x["pattern"], side="both",
                                                stop="pattern", target="pattern", nulls=50)
                        hist[x["pattern"]] = setup_test.one_line(r)
                    except Exception as e:  # noqa: BLE001
                        hist[x["pattern"]] = f"n/a ({e})"
        res.append(d)
        if not a.json:
            print(render(d, tc, hist))
            print()
    if a.json:
        print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
