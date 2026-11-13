"""Pattern gallery: real examples of every chart and candlestick pattern the
detectors know, drawn from Binance history, for learning to see them.

  python -m autotrader.research.gallery                 # -> autotrader/knowledge/img/*.png
  python -m autotrader.research.gallery --symbol ETHUSDT --tf 4h

Each chart marks the confirmed swing points the detector used, the breakout
bar, the pattern's stop and its measured-move target, and then shows what
price actually did next. Examples are the most recent clean hit, not the best
looking one: some of them fail, which is the point.
"""

import argparse
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

from .. import indicators as ind  # noqa: E402
from ..core import resample  # noqa: E402
from ..data import get_bars  # noqa: E402
from ..patterns import CANDLES, CHART_PATTERNS  # noqa: E402
from ..patterns.swings import swings  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "knowledge", "img")
UP, DOWN, INK, MUTED = "#1a9e6f", "#d1495b", "#1f2933", "#8a94a6"


def _dt(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def draw_candles(ax, b, a, z, highlight=()):
    xs = [mdates.date2num(_dt(t)) for t in b.t[a:z]]
    w = (xs[1] - xs[0]) * 0.7 if len(xs) > 1 else 0.02
    for k, i in enumerate(range(a, z)):
        col = UP if b.c[i] >= b.o[i] else DOWN
        alpha = 1.0 if (not highlight or i in highlight) else 0.45
        ax.vlines(xs[k], b.l[i], b.h[i], color=col, linewidth=0.8, alpha=alpha)
        lo, hi = sorted((b.o[i], b.c[i]))
        ax.add_patch(plt.Rectangle((xs[k] - w / 2, lo), w, max(hi - lo, (b.h[i] - b.l[i]) * 0.02),
                                   facecolor=col, edgecolor=col, alpha=alpha))
    ax.xaxis_date()
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.grid(alpha=0.15)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return xs


def chart_example(name, b, k=5, before=80, after=40):
    det = CHART_PATTERNS[name]
    hits = det(b.h, b.l, b.c, ind.atr(b.h, b.l, b.c, 14)) if name == "flag" else det(b.h, b.l, b.c, k=k)
    idx = np.flatnonzero(hits.side[: len(b) - after])
    if not len(idx):
        return None
    i = int(idx[-1])
    a, z = max(0, i - before), min(len(b), i + after)
    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=110)
    xs = draw_candles(ax, b, a, z)
    x_of = lambda j: xs[j - a]  # noqa: E731
    meta = hits.meta.get(i, {})
    piv = [p for p in meta.get("pivots", []) if p.at >= a]
    names = {
        "double_top_bottom": ["1st test", "", "2nd test"],
        "head_and_shoulders": ["left shoulder", "", "head", "", "right shoulder"],
    }.get(name)
    for k, p in enumerate(piv):
        up = p.kind == "H"
        ax.scatter(x_of(p.at), p.price, s=70, color=INK, zorder=6, marker="v" if up else "^")
        label = names[k] if names and k < len(names) else ""
        if label:
            ax.annotate(label, (x_of(p.at), p.price), xytext=(0, 12 if up else -16), textcoords="offset points",
                        ha="center", fontsize=9, color=INK, weight="bold")
    if "neckline" in meta:
        x0 = x_of(min(p.at for p in piv)) if piv else xs[0]
        ax.hlines(meta["neckline"], x0, x_of(i), color=INK, linewidth=1.4)
        ax.text(x0, meta["neckline"], "neckline ", ha="right", va="center", fontsize=8, color=INK)
    if name == "triangle" and len(piv) == 4:
        h1, h2, l1, l2 = piv
        for p1, p2 in ((h1, h2), (l1, l2)):
            slope = (p2.price - p1.price) / (p2.at - p1.at)
            ax.plot([x_of(p1.at), x_of(i)], [p1.price, p2.price + slope * (i - p2.at)], color=INK, linewidth=1.2)
    if name == "flag" and meta:
        i0, i1 = meta["impulse"]
        f0, f1, fh, fl = meta["flag"]
        if i0 >= a:
            ax.annotate("", (x_of(i1), b.c[i1]), (x_of(i0), b.c[i0]),
                        arrowprops={"arrowstyle": "->", "color": INK, "lw": 1.5})
            ax.text(x_of(i0), b.c[i0], "pole (impulse) ", ha="right", fontsize=9, color=INK)
        ax.add_patch(plt.Rectangle((x_of(f0) - 0.1, fl), x_of(f1) - x_of(f0) + 0.2, fh - fl,
                                   fill=False, edgecolor=INK, linestyle="-", linewidth=1.2))
        ax.text(x_of(f0), fh, "flag (tight pause)", fontsize=9, color=INK, va="bottom")
    side = int(hits.side[i])
    stop, tgt = hits.stop[i], hits.target[i]
    ax.axvline(x_of(i), color=INK, linestyle=":", linewidth=1)
    ax.annotate(f"breakout {'LONG' if side > 0 else 'SHORT'}", (x_of(i), b.c[i]), xytext=(10, 25 * side),
                textcoords="offset points", fontsize=9, color=INK, arrowprops={"arrowstyle": "->", "color": INK})
    ax.axhline(stop, color=DOWN, linestyle="--", linewidth=1)
    ax.axhline(tgt, color=UP, linestyle="--", linewidth=1)
    ax.text(xs[0], stop, " stop (pattern invalid past here)", color=DOWN, fontsize=8, va="bottom")
    ax.text(xs[0], tgt, " measured-move target", color=UP, fontsize=8, va="bottom")
    fut = slice(i + 1, z)
    hit_t = np.flatnonzero((b.h[fut] >= tgt) if side > 0 else (b.l[fut] <= tgt))
    hit_s = np.flatnonzero((b.l[fut] <= stop) if side > 0 else (b.h[fut] >= stop))
    first_t = hit_t[0] if len(hit_t) else 10**9
    first_s = hit_s[0] if len(hit_s) else 10**9
    outcome = "target first" if first_t < first_s else "stop first" if first_s < first_t else "neither in the window"
    ax.set_title(f"{name.replace('_', ' ')}: {b.symbol} {b.interval}, {_dt(b.t[i]):%Y-%m-%d}. What happened next: {outcome}",
                 fontsize=11, color=INK, loc="left")
    return fig, outcome


def candle_example(name, b, before=25, after=15):
    fn, bias = CANDLES[name]
    hits = np.flatnonzero(fn(b.o, b.h, b.l, b.c)[: len(b) - after])
    if not len(hits):
        return None
    i = int(hits[-1])
    span = {"morning_star": 3, "evening_star": 3, "three_white_soldiers": 3, "three_black_crows": 3,
            "bullish_engulfing": 2, "bearish_engulfing": 2, "inside_bar": 2, "nr7": 7}.get(name, 1)
    a, z = max(0, i - before), min(len(b), i + after)
    fig, ax = plt.subplots(figsize=(9, 4.4), dpi=110)
    xs = draw_candles(ax, b, a, z, highlight=set(range(i - span + 1, i + 1)))
    ax.axvspan(xs[i - span + 1 - a] - 0.6 * (xs[1] - xs[0]), xs[i - a] + 0.6 * (xs[1] - xs[0]),
               color="#f2c14e", alpha=0.18)
    move = 100 * (b.c[min(i + 10, len(b) - 1)] / b.c[i] - 1)
    lean = {1: "bullish", -1: "bearish", 0: "neutral"}[bias]
    ax.set_title(f"{name.replace('_', ' ')} ({lean}): {b.symbol} {b.interval}, {_dt(b.t[i]):%Y-%m-%d}. "
                 f"Next 10 bars: {move:+.1f}%", fontsize=11, color=INK, loc="left")
    return fig, move


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT",
                   help="searched in order until a pattern has an example")
    p.add_argument("--tf", default="4h")
    a = p.parse_args(argv)
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        if f.endswith(".png"):
            os.remove(os.path.join(OUT, f))
    data = []
    for sym in a.symbols.split(","):
        b = get_bars(sym, "1h", refresh=False)
        if a.tf != "1h":
            b = resample(b, a.tf)
        b.symbol = sym
        data.append(b)
    made, missing = [], []
    jobs = [("pattern", n, chart_example) for n in CHART_PATTERNS] + [("candle", n, candle_example) for n in CANDLES]
    for kind, name, fn in jobs:
        for b in data:
            r = fn(name, b)
            if r:
                fig, note = r
                path = os.path.join(OUT, f"{kind}_{name}.png")
                fig.tight_layout()
                fig.savefig(path)
                plt.close(fig)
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
