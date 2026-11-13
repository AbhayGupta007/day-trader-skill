"""Baseline strategies. Each factory returns fn(bars) -> Signals.

These are deliberately simple reference points. A fancy strategy that cannot
beat them out of sample is not worth running. All are causal and emit signals
on bar close (the engine fills at the next open).
"""

import numpy as np

from .. import indicators as ind
from ..core import Signals


def _finish(n, side, atr_v, atr_mult, rr, lev, max_hold, trail_atr=0.0):
    """Common tail: ATR stop, optional R target, optional ATR trailing stop."""
    s = Signals.empty(n)
    ok = (side != 0) & np.isfinite(atr_v) & (atr_v > 0)
    s.side[ok] = side[ok]
    s.stop_dist[ok] = atr_v[ok] * atr_mult
    s.target_dist[ok] = atr_v[ok] * atr_mult * rr if rr else np.nan
    if trail_atr:
        s.trail[ok] = atr_v[ok] * trail_atr
    s.leverage[:] = lev
    s.max_hold[:] = max_hold
    return s


def ema_cross(fast=20, slow=50, atr_n=14, atr_mult=2.0, rr=0.0, lev=1.0, max_hold=0, shorts=True, trail_atr=0.0):
    """Trend following: enter with the cross, exit by stop/target/time."""
    def fn(b):
        f, s_ = ind.ema(b.c, fast), ind.ema(b.c, slow)
        side = np.zeros(len(b), np.int8)
        side[ind.crossover(f, s_)] = 1
        if shorts:
            side[ind.crossunder(f, s_)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold, trail_atr)
    return fn


def donchian_breakout(n=20, atr_n=14, atr_mult=2.0, rr=0.0, lev=1.0, max_hold=0, shorts=True, trail_atr=0.0):
    def fn(b):
        lo, up = ind.donchian(b.h, b.l, n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[b.c > up] = 1
            if shorts:
                side[b.c < lo] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold, trail_atr)
    return fn


def rsi2_reversion(rsi_n=2, lo=10, hi=90, trend_n=200, atr_n=14, atr_mult=2.0, rr=1.0, lev=1.0,
                   max_hold=12, shorts=True):
    """Mean reversion in the direction of the long trend (price vs SMA)."""
    def fn(b):
        r, trend = ind.rsi(b.c, rsi_n), ind.sma(b.c, trend_n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[(r < lo) & (b.c > trend)] = 1
            if shorts:
                side[(r > hi) & (b.c < trend)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


_LEGACY = {
    "ema_cross": ema_cross,
    "donchian_breakout": donchian_breakout,
    "rsi2_reversion": rsi2_reversion,
}
