"""Same hypothesis as btc_regime_flip_short.py (test #6): 200-day BTC regime, 1x BTC perp short instead
of cash while OFF. Test #6 made 558 trades because a constant -1 target makes the engine re-size the short
every time its weight drifts 5% as the price moves, and every profitable partial cover is taxed at once
(no loss offset later). That is an implementation artifact, not the rule. Here the short is HELD: the
target weight follows the natural drift of a 1x short opened at entry price P0, w = -P/(2*P0 - P)
(short notional / equity of the short), capped at -1, so the engine opens it once and closes it once.
No parameter changes (n=200, band=0.02)."""
import numpy as np

from autotrader.regime import sma_band_state


def held_short(closes, want_short):
    """-1 at entry, then the drifted weight of an un-rebalanced 1x short until it ends."""
    w = np.zeros(len(closes))
    p0 = 0.0
    for d in range(len(closes)):
        if want_short[d]:
            if d == 0 or not want_short[d - 1]:
                p0 = closes[d]
            den = 2.0 * p0 - closes[d]
            w[d] = -1.0 if den <= 0 else -min(1.0, closes[d] / den)
    return w


def weights(t, opens, closes, symbols, n=200, band=0.02):
    w = np.zeros(closes.shape)
    on, m = sma_band_state(closes[:, 0], n, band)
    w[on, 0] = 1.0
    w[:, 0] += held_short(closes[:, 0], ~on & np.isfinite(m))
    return w
