"""Pattern gallery: real examples of every chart and candlestick pattern the
detectors know, drawn from Binance history, for learning to see them.

  python -m autotrader.research.gallery                 # -> autotrader/knowledge/img/*.png
  python -m autotrader.research.gallery --symbols ETHUSDT --tf 4h

Each chart marks the confirmed swing points the detector used, the breakout
bar, the pattern's stop and its measured-move target, and then shows what
price actually did next. Examples are the most recent clean hit, not the best
looking one: some of them fail, which is the point.
"""

import argparse
import os
from datetime import datetime, timezone

import numpy as np

from .. import indicators as ind
from ..charting import CandleCanvas, DOWN, INK, UP
from ..core import resample
from ..data import get_bars
from ..patterns import CANDLES, CHART_PATTERNS


HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "knowledge", "img")


def _dt(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def _canvas(b, a, z, title, highlight=None, include=None):
    return CandleCanvas(b.t[a:z], b.o[a:z], b.h[a:z], b.l[a:z], b.c[a:z],
                        width=1210, height=572, title=title, highlight=highlight, volume=False, include=include)


def chart_example(name, b, k=5, before=80, after=40):
    detector = CHART_PATTERNS[name]
    hits = detector(b.h, b.l, b.c, ind.atr(b.h, b.l, b.c, 14)) if name == "flag" else detector(b.h, b.l, b.c, k=k)
    indices = np.flatnonzero(hits.side[: len(b) - after])
    if not len(indices):
        return None
    i = int(indices[-1])
    a, z = max(0, i - before), min(len(b), i + after)
    side, stop, target = int(hits.side[i]), float(hits.stop[i]), float(hits.target[i])
    future = slice(i + 1, z)
    hit_target = np.flatnonzero((b.h[future] >= target) if side > 0 else (b.l[future] <= target))
    hit_stop = np.flatnonzero((b.l[future] <= stop) if side > 0 else (b.h[future] >= stop))
    first_target = hit_target[0] if len(hit_target) else 10**9
    first_stop = hit_stop[0] if len(hit_stop) else 10**9
    outcome = "target first" if first_target < first_stop else "stop first" if first_stop < first_target else "neither in the window"
    title = (f"{name.replace('_', ' ')}: {b.symbol} {b.interval}, {_dt(b.t[i]):%Y-%m-%d}. "
             f"What happened next: {outcome}")
    meta = hits.meta.get(i, {})
    chart = _canvas(b, a, z, title, include=[stop, target, meta.get("neckline")])
    local = lambda index: index - a
    pivots = [p for p in meta.get("pivots", []) if a <= p.at < z]
    labels = {"double_top_bottom": ["1st test", "", "2nd test"],
              "head_and_shoulders": ["left shoulder", "", "head", "", "right shoulder"]}.get(name)
    for n, pivot in enumerate(pivots):
        label = labels[n] if labels and n < len(labels) else ""
        chart.marker(local(pivot.at), pivot.price, "down" if pivot.kind == "H" else "up", label, INK)
    if "neckline" in meta:
        first = local(min(p.at for p in pivots)) if pivots else 0
        chart.hline(meta["neckline"], "neckline", INK, 2, i1=first, i2=local(i))
    if name == "triangle" and len(pivots) == 4:
        h1, h2, l1, l2 = pivots
        for p1, p2 in ((h1, h2), (l1, l2)):
            slope = (p2.price - p1.price) / (p2.at - p1.at)
            chart.segment(local(p1.at), p1.price, local(i), p2.price + slope * (i - p2.at), INK, 2)
    if name == "flag" and meta:
        impulse_start, impulse_end = meta["impulse"]
        flag_start, flag_end, flag_high, flag_low = meta["flag"]
        if impulse_start >= a:
            chart.segment(local(impulse_start), b.c[impulse_start], local(impulse_end), b.c[impulse_end], INK, 3)
            chart.label(local(impulse_start), b.c[impulse_start], "pole (impulse)", INK)
        chart.box(local(flag_start), flag_low, local(flag_end), flag_high, INK)
        chart.label(local(flag_start), flag_high, "flag (tight pause)", INK)
    chart.vline(local(i), INK)
    chart.marker(local(i), b.c[i], "up" if side > 0 else "down", f"breakout {'LONG' if side > 0 else 'SHORT'}", INK)
    chart.hline(stop, "stop (pattern invalid past here)", DOWN)
    chart.hline(target, "measured-move target", UP)
    return chart, outcome


def candle_example(name, b, before=25, after=15):
    function, bias = CANDLES[name]
    hits = np.flatnonzero(function(b.o, b.h, b.l, b.c)[: len(b) - after])
    if not len(hits):
        return None
    i = int(hits[-1])
    span = {"morning_star": 3, "evening_star": 3, "three_white_soldiers": 3, "three_black_crows": 3,
            "bullish_engulfing": 2, "bearish_engulfing": 2, "inside_bar": 2, "nr7": 7}.get(name, 1)
    a, z = max(0, i - before), min(len(b), i + after)
    move = 100 * (b.c[min(i + 10, len(b) - 1)] / b.c[i] - 1)
    lean = {1: "bullish", -1: "bearish", 0: "neutral"}[bias]
    title = (f"{name.replace('_', ' ')} ({lean}): {b.symbol} {b.interval}, {_dt(b.t[i]):%Y-%m-%d}. "
             f"Next 10 bars: {move:+.1f}%")
    highlighted = set(range(i - span + 1 - a, i + 1 - a))
    chart = _canvas(b, a, z, title, highlighted)
    chart.band(i - span + 1 - a, i - a)
    return chart, move


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT",
                        help="searched in order until a pattern has an example")
    parser.add_argument("--tf", default="4h")
    args = parser.parse_args(argv)
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):            # start clean: no stale image of a pattern that has no example any more
        if f.endswith(".png"):
            os.remove(os.path.join(OUT, f))
    data = []
    for symbol in args.symbols.split(","):
        bars = get_bars(symbol, "1h", refresh=False)
        if args.tf != "1h":
            bars = resample(bars, args.tf)
        bars.symbol = symbol
        data.append(bars)
    made, missing = [], []
    jobs = [("pattern", name, chart_example) for name in CHART_PATTERNS]
    jobs += [("candle", name, candle_example) for name in CANDLES]
    for kind, name, function in jobs:
        for bars in data:
            result = function(name, bars)
            if result:
                chart, note = result
                path = os.path.join(OUT, f"{kind}_{name}.png")
                chart.save(path)
                made.append((path, note if isinstance(note, str) else f"{note:+.1f}% next 10 bars"))
                break
        else:
            missing.append(name)
    for path, note in made:
        print(f"{os.path.relpath(path, HERE):45s} {note}")
    if missing:
        print("no example found for:", ", ".join(missing))


if __name__ == "__main__":
    main()
