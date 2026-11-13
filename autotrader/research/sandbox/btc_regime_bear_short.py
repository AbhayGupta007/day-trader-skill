"""Hypothesis: short BTC only in a CONFIRMED bear, not every time the 200-day regime is OFF.
Reason: the plain OFF state includes dips inside bull markets (e.g. mid-2021, when test #6 lost 52%),
where a short gets hit by sharp rallies; per-trade tax (no loss offset) makes those losing shorts pure
drag while winners are taxed. A real bear has a FALLING 200-day average. So:
  long 1x BTC   while the regime is ON (close crossed 2% above the 200d SMA; same as test #5)
  short 1x BTC  while the regime is OFF AND the 200d SMA is lower than 20 days ago (one month)
  cash          otherwise (OFF but the long average still rising: a dip, not a bear)
Cover: as soon as the SMA stops falling or the regime turns ON. The short is HELD (drifted weight,
not re-sized every 5%; see btc_regime_flip_short_hold.py). Parameters fixed by reasoning. BTC only."""
import numpy as np

from autotrader.regime import sma_band_state


def held_short(closes, want_short):
    w = np.zeros(len(closes))
    p0 = 0.0
    for d in range(len(closes)):
        if want_short[d]:
            if d == 0 or not want_short[d - 1]:
                p0 = closes[d]
            den = 2.0 * p0 - closes[d]
            w[d] = -1.0 if den <= 0 else -min(1.0, closes[d] / den)
    return w


def weights(t, opens, closes, symbols, n=200, band=0.02, slope_days=20):
    w = np.zeros(closes.shape)
    on, m = sma_band_state(closes[:, 0], n, band)
    w[on, 0] = 1.0
    falling = np.zeros(len(m), bool)
    if len(m) > slope_days:
        prev = m[:-slope_days]
        cur = m[slope_days:]
        falling[slope_days:] = np.isfinite(prev) & np.isfinite(cur) & (cur < prev)
    w[:, 0] += held_short(closes[:, 0], ~on & falling)
    return w
