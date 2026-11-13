"""Chart images for Claude to read: candles, EMA 20/50/200, volume, swing points.

  python -m autotrader.bot.chart BTCUSDT --tf 4h --bars 150
  -> prints the PNG path (under $TRADER_DIR/charts/)

Data: Binance public klines (spot by default, --market perp for perps).
"""

import argparse
import os
import sys
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from .. import indicators as ind  # noqa: E402
from ..patterns.swings import swings  # noqa: E402
from .skills import tc as load_tc  # noqa: E402

UP, DOWN, INK = "#1a9e6f", "#d1495b", "#1f2933"
TF_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def render(symbol, tf="4h", bars=150, market="spot", out_dir=None, levels=None, name=None, end=None):
    """levels: optional [(price, label, color)] drawn as horizontal lines (entries, stops, targets)."""
    tc = load_tc()
    sym = tc.norm_symbol(symbol)
    k = tc.klines(sym, tf, min(bars + 210, 1000), market, end=end)
    if len(k) < 30:
        raise SystemExit(f"not enough data for {sym} {tf}")
    t = np.array([b["t"] for b in k])
    o, h, l, c, v = (np.array([b[x] for b in k]) for x in ("o", "h", "l", "c", "v"))
    emas = {n: ind.ema(c, n) for n in (20, 50, 200)}
    a = max(0, len(k) - bars)
    xs = [mdates.date2num(datetime.fromtimestamp(x / 1000, timezone.utc)) for x in t[a:]]
    w = (xs[1] - xs[0]) * 0.7
    fig, (ax, axv) = plt.subplots(2, 1, figsize=(13, 7), dpi=100, sharex=True,
                                  gridspec_kw={"height_ratios": [4, 1]})
    for j, i in enumerate(range(a, len(k))):
        col = UP if c[i] >= o[i] else DOWN
        ax.vlines(xs[j], l[i], h[i], color=col, linewidth=0.8)
        lo, hi = sorted((o[i], c[i]))
        ax.add_patch(plt.Rectangle((xs[j] - w / 2, lo), w, max(hi - lo, (h[i] - l[i]) * 0.02), color=col))
        axv.bar(xs[j], v[i], width=w, color=col, alpha=0.6)
    for n, style in ((20, "-"), (50, "--"), (200, ":")):
        ax.plot(xs, emas[n][a:], style, color=INK, linewidth=1, label=f"EMA {n}")
    for p in swings(h, l, 5):
        if p.at >= a:
            ax.scatter(xs[p.at - a], p.price, s=28, color=INK, marker="v" if p.kind == "H" else "^", zorder=5)
    last = c[-1]
    for price, label, color in (levels or []):
        if price:
            ax.axhline(price, color=color, linewidth=1.2, linestyle="--")
            ax.text(xs[0], price, f" {label} {tc.px(price)}", color=color, va="bottom", fontsize=9, weight="bold")
    ax.axhline(last, color="#7a5af8", linewidth=0.8, linestyle="-.")
    ax.text(xs[-1], last, f" {tc.px(last)}", color="#7a5af8", va="center", fontsize=9)
    ax.set_title(f"{sym} {market} {tf}  last close {tc.px(last)}  "
                 f"({datetime.fromtimestamp(t[-1] / 1000, timezone.utc):%Y-%m-%d %H:%M} UTC)", loc="left", fontsize=11)
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(alpha=0.15)
    axv.grid(alpha=0.15)
    axv.xaxis_date()
    axv.xaxis.set_major_formatter(mdates.DateFormatter("%b %d" if tf in ("4h", "1d") else "%d %H:%M"))
    fig.tight_layout()
    out_dir = out_dir or tc.tpath("charts")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name or f"{sym}_{market}_{tf}.png")
    fig.savefig(path)
    plt.close(fig)
    return path


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("symbol")
    p.add_argument("--tf", default="4h", choices=sorted(TF_MS))
    p.add_argument("--bars", type=int, default=150)
    p.add_argument("--market", default="spot", choices=["spot", "perp"])
    p.add_argument("--end", help="draw the bars up to this time (UTC 'YYYY-MM-DD HH:MM' or epoch ms), e.g. a past trade")
    p.add_argument("--levels", default="", help="horizontal lines, e.g. entry=1.022,stop=1.047,target=0.975")
    a = p.parse_args(argv)
    end = None
    if a.end:
        end = int(a.end) if a.end.isdigit() else int(datetime.strptime(a.end, "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc).timestamp() * 1000)
    colors = {"stop": "#d1495b", "target": "#1a9e6f", "exit": "#7a5af8"}
    levels = []
    for part in filter(None, a.levels.split(",")):
        k, _, v = part.partition("=")
        levels.append((float(v), k.strip(), colors.get(k.strip(), "#1f2933")))
    name = f"{load_tc().norm_symbol(a.symbol)}_{a.market}_{a.tf}" + (f"_{end}" if end else "") + ".png"
    print(render(a.symbol, a.tf, a.bars, a.market, levels=levels, end=end, name=name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
