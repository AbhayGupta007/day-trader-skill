"""Valuation B (pre-registered 2026-11-13): BTC weight scaled by valuation, in steps of 25%.
  weight = clip(1.6 - 0.5 * MM, 0.25, 1.0), rounded down to 0.25 steps
  MM <= 1.2 -> 100%, 1.6 -> 75%(0.8->0.75), 2.0 -> 50%(0.6), 2.4 -> 25%(0.4->0.25)
Idea: own more when cheap relative to the trend, less when stretched. Steps limit the number of trades."""
import numpy as np


def weights(t, opens, closes, symbols):
    c = closes[:, 0]
    w = np.zeros(closes.shape)
    cs = np.cumsum(np.insert(c, 0, 0.0))
    for d in range(199, len(c)):
        mm = c[d] / ((cs[d + 1] - cs[d - 199]) / 200)
        x = min(max(1.6 - 0.5 * mm, 0.25), 1.0)
        w[d, 0] = np.floor(x * 4) / 4
    return w
