"""Hypothesis: the BTC 200-day regime rule (2% hysteresis band) also works in reverse.
When it turns OFF, a perp SHORT earns the bear-market drift (2018/2022-style declines) instead of
sitting in cash; when it turns ON, go long. Only BTC is traded (the only one of the 13 coins priced
above $10k, so the check `close > 10000` picks BTC without looking ahead).

Entries only on regime flips (low turnover, few taxable trades). Exit: chandelier trailing stop
of 3 daily-ATR equivalents (4h ATR over 14 days x sqrt(6)), fixed in advance, so a long bear
trend is ridden but the gain is kept when a bear-market rally starts.
Spot run = long leg only (the plain regime rule); perp run = long and short."""
import math

import numpy as np

from autotrader import indicators as ind
from autotrader.core import Signals
from autotrader.regime import sma_band_state


def make(n_days=200, band=0.02, atr_mult=3.0):
    def fn(b):
        n = len(b)
        sig = Signals.empty(n)
        on, _ = sma_band_state(b.c, n_days * 6, band)          # 6 x 4h bars a day
        a = ind.atr(b.h, b.l, b.c, 14 * 6) * math.sqrt(6) * atr_mult
        prev = np.concatenate([[False], on[:-1]])
        side = np.zeros(n, np.int8)
        side[on & ~prev] = 1
        side[~on & prev] = -1
        ok = (side != 0) & np.isfinite(a) & (b.c > 10000)
        sig.side[ok] = side[ok]
        sig.stop_dist[ok] = a[ok]
        sig.trail[ok] = a[ok]
        return sig
    return fn
