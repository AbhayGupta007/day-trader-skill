"""Example allocation (written by a human as a template for the researcher):
hold BTC above its 200-day average, else USDT. (Perp shorts need a signal file.)"""
import numpy as np

from autotrader.regime import sma_band_state


def weights(t, opens, closes, symbols, n=200, band=0.02):
    w = np.zeros(closes.shape)
    on, _ = sma_band_state(closes[:, 0], n, band)
    w[on, 0] = 1.0
    return w
