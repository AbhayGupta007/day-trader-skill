"""Market regime labels. All causal: a bar's label uses only data up to its close.

trend:  +1 up, -1 down, 0 range. Up = close above its 200-bar EMA with ADX
        showing a real trend; down = the mirror; anything else = range.
vol:    +1 volatile, 0 normal, -1 calm: ATR as % of price versus its own
        percentile over the last ~6 months of bars.

The BTC regime is the market's regime: most coins follow BTC, so a long in an
altcoin while BTC is in a downtrend fights the tide.
"""

import numpy as np

from . import indicators as ind
from .core import Signals

TREND_NAMES = {1: "uptrend", -1: "downtrend", 0: "range"}
VOL_NAMES = {1: "volatile", 0: "normal", -1: "calm"}


def trend_label(b, ema_n=200, adx_n=14, adx_min=20.0):
    e = ind.ema(b.c, ema_n)
    a, pdi, mdi = ind.adx(b.h, b.l, b.c, adx_n)
    lab = np.zeros(len(b), np.int8)
    with np.errstate(invalid="ignore"):
        lab[(b.c > e) & (a >= adx_min) & (pdi > mdi)] = 1
        lab[(b.c < e) & (a >= adx_min) & (mdi > pdi)] = -1
    return lab


def vol_label(b, atr_n=14, window=1000, hi=0.8, lo=0.2):
    atrp = ind.atr(b.h, b.l, b.c, atr_n) / b.c
    lab = np.zeros(len(b), np.int8)
    for i in range(len(b)):
        a = max(0, i - window + 1)
        hist = atrp[a:i + 1]
        hist = hist[np.isfinite(hist)]
        if len(hist) < 100 or not np.isfinite(atrp[i]):
            continue
        rank = (hist < atrp[i]).mean()
        lab[i] = 1 if rank >= hi else -1 if rank <= lo else 0
    return lab


def align(ref, ref_label, target_t):
    """Label of the reference series' bar with the same or the latest earlier
    open time. Bars on the same grid close together, so this is causal."""
    idx = np.searchsorted(ref.t, target_t, side="right") - 1
    out = np.zeros(len(target_t), np.int8)
    ok = idx >= 0
    out[ok] = ref_label[idx[ok]]
    return out


def filter_by_regime(sig, regime):
    """Keep longs only in an uptrend and shorts only in a downtrend."""
    s = Signals(sig.side.copy(), sig.stop_dist, sig.target_dist, sig.leverage, sig.max_hold, sig.trail)
    s.side[(s.side > 0) & (regime != 1)] = 0
    s.side[(s.side < 0) & (regime != -1)] = 0
    return s


def sma_band_state(closes, n=200, band=0.02):
    """Hysteresis regime on one series: turns ON when the close is more than
    `band` above its n-period SMA, OFF when more than `band` below, otherwise
    keeps its last state. Returns (on: bool array, sma: array). Causal."""
    c = np.asarray(closes, float)
    m = np.full(len(c), np.nan)
    if len(c) >= n:
        cs = np.cumsum(np.insert(c, 0, 0.0))
        m[n - 1:] = (cs[n:] - cs[:-n]) / n
    on = np.zeros(len(c), bool)
    state = False
    for d in range(len(c)):
        if np.isfinite(m[d]):
            if not state and c[d] > m[d] * (1 + band):
                state = True
            elif state and c[d] < m[d] * (1 - band):
                state = False
        on[d] = state
    return on, m


def regime_trim_target(closes, n=200, band=0.02, trim_hi=2.4, trim_reset=1.6, trim_to=0.5):
    """The bot's strategy, shared with the research so live and backtest match:
    hold 100% while the regime is ON (close above its n-day average, +/-band),
    0% while OFF; while ON, hold only `trim_to` once the Mayer multiple
    (close / n-day average) has gone above `trim_hi`, until it falls back below
    `trim_reset`. Returns (target fraction array, Mayer multiple array). Causal."""
    c = np.asarray(closes, float)
    on, sma = sma_band_state(c, n, band)
    target = np.zeros(len(c))
    mayer = np.full(len(c), np.nan)
    trim = False
    for d in range(len(c)):
        if not np.isfinite(sma[d]):
            continue
        mayer[d] = c[d] / sma[d]
        if mayer[d] > trim_hi:
            trim = True
        elif mayer[d] < trim_reset:
            trim = False
        if on[d]:
            target[d] = trim_to if trim else 1.0
    return target, mayer
