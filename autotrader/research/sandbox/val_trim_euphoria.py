"""Valuation A (pre-registered 2026-11-13, written before testing):
Hold BTC fully, but trim when it is euphoric by the Mayer multiple (price / 200-day average).
  MM > 2.4  -> 0% BTC (historic euphoria zone)
  MM > 2.0  -> 50% BTC
  back to 100% only once MM < 1.6 (hysteresis: avoids flip-flopping and taxed churn)
Idea: keep the tax-efficient holding, sell only into blow-off tops."""
import numpy as np


def weights(t, opens, closes, symbols, hi=2.4, mid=2.0, reset=1.6):
    c = closes[:, 0]
    n = len(c)
    w = np.zeros(closes.shape)
    cs = np.cumsum(np.insert(c, 0, 0.0))
    state = 1.0
    for d in range(n):
        if d < 199:
            continue
        mm = c[d] / ((cs[d + 1] - cs[d - 199]) / 200)
        if mm > hi:
            state = 0.0
        elif mm > mid:
            state = min(state, 0.5)
        elif mm < reset:
            state = 1.0
        w[d, 0] = state
    return w
