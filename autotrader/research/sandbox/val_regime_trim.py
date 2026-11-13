"""Valuation C (pre-registered 2026-11-13): the 200-day regime rule (long or cash, 2% band)
plus a euphoria trim: while ON, hold 50% instead of 100% when MM > 2.4 (back to 100% below 1.6).
Idea: the regime rule's crash protection plus selling some into blow-off tops.
Uses the shared function the live bot runs (autotrader.regime.regime_trim_target)."""
import numpy as np

from autotrader.regime import regime_trim_target


def weights(t, opens, closes, symbols):
    w = np.zeros(closes.shape)
    w[:, 0] = regime_trim_target(closes[:, 0])[0]
    return w
