"""Hypothesis: averaging the BTC regime rule over the textbook 50/100/200-day averages (2% band
each) scales exposure in thirds instead of all-or-nothing. Exits start earlier (the 50-day turns
first) and re-entry is gradual, so drawdowns should be smaller than the single 200-day rule
and the result less dependent on one lucky lookback. Partial sells mean partial tax events, but
turnover stays low (each average flips a handful of times a year at most)."""
import numpy as np

from autotrader.regime import sma_band_state


def weights(t, opens, closes, symbols, ns=(50, 100, 200), band=0.02):
    w = np.zeros(closes.shape)
    acc = np.zeros(len(closes))
    for n in ns:
        on, _ = sma_band_state(closes[:, 0], n, band)
        acc += on
    w[:, 0] = acc / len(ns)
    return w
