"""Example signal strategy (template): long when the 20-bar EMA crosses above
the 100-bar EMA, short on the cross below; 3-ATR stop, 3-ATR trailing stop."""
import numpy as np

from autotrader import indicators as ind
from autotrader.core import Signals


def make(fast=20, slow=100):
    def fn(b):
        f, s = ind.ema(b.c, fast), ind.ema(b.c, slow)
        a = ind.atr(b.h, b.l, b.c, 14)
        sig = Signals.empty(len(b))
        side = np.zeros(len(b), np.int8)
        side[ind.crossover(f, s)] = 1
        side[ind.crossunder(f, s)] = -1
        ok = (side != 0) & np.isfinite(a)
        sig.side[ok] = side[ok]
        sig.stop_dist[ok] = 3 * a[ok]
        sig.trail[ok] = 3 * a[ok]
        return sig
    return fn
