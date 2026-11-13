"""Valuation C (pre-registered 2026-11-13): the 200-day regime rule (long or cash, 2% band)
plus a euphoria trim: while ON, hold 50% instead of 100% when MM > 2.4 (back to 100% below 1.6).
Idea: the regime rule's crash protection plus selling some into blow-off tops."""
import numpy as np

from autotrader.regime import sma_band_state


def weights(t, opens, closes, symbols):
    c = closes[:, 0]
    on, sma = sma_band_state(c, 200, 0.02)
    w = np.zeros(closes.shape)
    trim = False
    for d in range(len(c)):
        if not np.isfinite(sma[d]):
            continue
        mm = c[d] / sma[d]
        if mm > 2.4:
            trim = True
        elif mm < 1.6:
            trim = False
        if on[d]:
            w[d, 0] = 0.5 if trim else 1.0
    return w
