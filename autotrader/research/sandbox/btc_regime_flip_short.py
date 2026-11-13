"""Hypothesis (direct question): the BTC 200-day regime rule (2% hysteresis band, same as test #5)
does better if, while the regime is OFF, the portfolio holds a 1x BTC perp SHORT instead of cash.
Reason: OFF periods include the 2022 bear and other long declines; a short earns that drift
(plus funding, which shorts usually receive). Risk: whipsaws now cost twice, and tax takes 30% of
each winning short with no credit for losing ones. Before Sept 2019 (no perp) the lab keeps OFF in cash.
Parameters are those of test #5 (n=200, band=0.02): no new tuning. ETH not used (one series, one rule)."""
import numpy as np

from autotrader.regime import sma_band_state


def weights(t, opens, closes, symbols, n=200, band=0.02):
    w = np.zeros(closes.shape)
    on, m = sma_band_state(closes[:, 0], n, band)
    ready = np.isfinite(m)
    w[on, 0] = 1.0
    w[~on & ready, 0] = -1.0
    return w
