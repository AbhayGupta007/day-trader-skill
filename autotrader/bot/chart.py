"""Chart images for Claude to read: candles, EMA 20/50/200, volume, swing points, trade levels.

  python -m autotrader.bot.chart BTCUSDT --tf 4h --bars 150
  -> prints the PNG path (under $TRADER_DIR/charts/)

Data: Binance public klines (spot by default, --market perp).
"""

import argparse
import os
import sys
from datetime import datetime, timezone

import numpy as np

from .. import indicators as ind
from ..charting import CandleCanvas, DOWN, INK, UP
from ..patterns.swings import swings
from .skills import tc as load_tc


TF_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}


def render(symbol, tf="4h", bars=150, market="spot", out_dir=None, levels=None, name=None, end=None):
    """levels: optional [(price, label, color)] drawn as horizontal lines (entries, stops, targets); the price
    scale always stretches to include them."""
    tc = load_tc()
    sym = tc.norm_symbol(symbol)
    rows = tc.klines(sym, tf, min(bars + 210, 1000), market, end=end)
    if len(rows) < 30:
        raise SystemExit(f"not enough data for {sym} {tf}")
    t = np.array([b["t"] for b in rows])
    o, h, l, c, v = (np.array([b[x] for b in rows], dtype=float) for x in ("o", "h", "l", "c", "v"))
    emas = {n: ind.ema(c, n) for n in (20, 50, 200)}
    start = max(0, len(rows) - bars)
    title = (f"{sym} {market} {tf}  last close {tc.px(c[-1])}  "
             f"({datetime.fromtimestamp(t[-1] / 1000, timezone.utc):%Y-%m-%d %H:%M} UTC)")
    ema_colors = ((20, "#1f2933"), (50, "#2f6fdf"), (200, "#e08a1e"))
    include = [lv[0] for lv in levels or [] if lv[0]] + [x for n, _ in ema_colors for x in emas[n][start:]]
    chart = CandleCanvas(t[start:], o[start:], h[start:], l[start:], c[start:], v[start:], title=title,
                         include=include)
    for n, color in ema_colors:
        chart.line(emas[n][start:], color=color, width=2)
    chart.legend([(f"EMA {n}", color) for n, color in ema_colors])
    for pivot in swings(h, l, 5):
        if pivot.at >= start:
            chart.marker(pivot.at - start, pivot.price, "down" if pivot.kind == "H" else "up", color=INK)
    for value, label, color in levels or []:
        if value:
            chart.hline(value, f"{label} {tc.px(value)}", color)
    chart.hline(c[-1], tc.px(c[-1]), "#7a5af8", 1)
    out_dir = out_dir or tc.tpath("charts")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name or f"{sym}_{market}_{tf}.png")
    chart.save(path)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("symbol")
    parser.add_argument("--tf", default="4h", choices=sorted(TF_MS))
    parser.add_argument("--bars", type=int, default=150)
    parser.add_argument("--market", default="spot", choices=["spot", "perp"])
    parser.add_argument("--end", help="UTC 'YYYY-MM-DD HH:MM' or epoch ms")
    parser.add_argument("--levels", default="", help="entry=1.022,stop=1.047,target=0.975")
    args = parser.parse_args(argv)
    end = None
    if args.end:
        end = int(args.end) if args.end.isdigit() else int(datetime.strptime(args.end, "%Y-%m-%d %H:%M").replace(
            tzinfo=timezone.utc).timestamp() * 1000)
    colors = {"stop": DOWN, "target": UP, "exit": "#7a5af8"}
    levels = []
    for part in filter(None, args.levels.split(",")):
        label, _, value = part.partition("=")
        levels.append((float(value), label.strip(), colors.get(label.strip(), INK)))
    name = f"{load_tc().norm_symbol(args.symbol)}_{args.market}_{args.tf}" + (f"_{end}" if end else "") + ".png"
    print(render(args.symbol, args.tf, args.bars, args.market, levels=levels, end=end, name=name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
