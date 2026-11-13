"""Candlestick patterns. Each returns a boolean array: True on the bar that
completes the pattern (so it uses only that bar and earlier ones)."""

import numpy as np


def _parts(o, h, l, c):
    o, h, l, c = (np.asarray(x, float) for x in (o, h, l, c))
    body = np.abs(c - o)
    rng = h - l
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    return o, h, l, c, body, rng, upper, lower


def _avg_prev(x, n=20):
    """Average of the previous n values (excludes the current bar: causal)."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    if len(x) > n:
        cs = np.cumsum(np.insert(x, 0, 0.0))
        out[n:] = (cs[n:-1] - cs[:-n - 1]) / n
    return out


def _big(body, k=1.0, ago=0):
    """Body at least k times the average of the 20 bodies before it (filters
    meaningless tiny candles). `ago` asks about the candle `ago` bars back."""
    with np.errstate(invalid="ignore"):
        big = body >= k * _avg_prev(body)
    if ago:
        big = np.roll(big, ago)
        big[:ago] = False
    return big


def _prev(x, k=1):
    y = np.roll(x, k)
    y[:k] = np.nan
    return y


def bullish_engulfing(o, h, l, c):
    o, h, l, c, body, *_ = _parts(o, h, l, c)
    po, pc = _prev(o), _prev(c)
    with np.errstate(invalid="ignore"):
        return (pc < po) & (c > o) & (c >= po) & (o <= pc) & (body > _prev(body)) & _big(body, 1.2)


def bearish_engulfing(o, h, l, c):
    o, h, l, c, body, *_ = _parts(o, h, l, c)
    po, pc = _prev(o), _prev(c)
    with np.errstate(invalid="ignore"):
        return (pc > po) & (c < o) & (c <= po) & (o >= pc) & (body > _prev(body)) & _big(body, 1.2)


def hammer(o, h, l, c):
    o, h, l, c, body, rng, upper, lower = _parts(o, h, l, c)
    return (rng > 0) & (lower >= 2 * body) & (upper <= 0.3 * np.maximum(body, 1e-12) + 0.1 * rng) & _big(rng, 1.0)


def shooting_star(o, h, l, c):
    o, h, l, c, body, rng, upper, lower = _parts(o, h, l, c)
    return (rng > 0) & (upper >= 2 * body) & (lower <= 0.3 * np.maximum(body, 1e-12) + 0.1 * rng) & _big(rng, 1.0)


def doji(o, h, l, c):
    o, h, l, c, body, rng, *_ = _parts(o, h, l, c)
    return (rng > 0) & (body <= 0.1 * rng)


def morning_star(o, h, l, c):
    o, h, l, c, body, rng, *_ = _parts(o, h, l, c)
    o2, c2, b2 = _prev(o, 2), _prev(c, 2), _prev(body, 2)
    b1 = _prev(body, 1)
    with np.errstate(invalid="ignore"):
        return (c2 < o2) & (b1 < 0.5 * b2) & (c > o) & (c > (o2 + c2) / 2) & _big(body, 1.0, ago=2) & _big(body, 0.8)


def evening_star(o, h, l, c):
    o, h, l, c, body, rng, *_ = _parts(o, h, l, c)
    o2, c2, b2 = _prev(o, 2), _prev(c, 2), _prev(body, 2)
    b1 = _prev(body, 1)
    with np.errstate(invalid="ignore"):
        return (c2 > o2) & (b1 < 0.5 * b2) & (c < o) & (c < (o2 + c2) / 2) & _big(body, 1.0, ago=2) & _big(body, 0.8)


def inside_bar(o, h, l, c):
    h, l = np.asarray(h, float), np.asarray(l, float)
    with np.errstate(invalid="ignore"):
        return (h < _prev(h)) & (l > _prev(l))


def nr7(o, h, l, c):
    """Narrowest range of the last 7 bars (volatility contraction)."""
    rng = np.asarray(h, float) - np.asarray(l, float)
    out = np.zeros(len(rng), bool)
    if len(rng) >= 7:
        w = np.lib.stride_tricks.sliding_window_view(rng, 7)
        out[6:] = rng[6:] <= w.min(axis=1)
    return out


def three_white_soldiers(o, h, l, c):
    o, h, l, c, body, *_ = _parts(o, h, l, c)
    g = (c > o) & _big(body, 0.7)
    up = np.zeros(len(c), bool)
    up[1:] = c[1:] > c[:-1]
    out = np.zeros(len(c), bool)
    out[2:] = g[2:] & g[1:-1] & g[:-2] & up[2:] & up[1:-1]
    return out


def three_black_crows(o, h, l, c):
    o, h, l, c, body, *_ = _parts(o, h, l, c)
    r = (c < o) & _big(body, 0.7)
    dn = np.zeros(len(c), bool)
    dn[1:] = c[1:] < c[:-1]
    out = np.zeros(len(c), bool)
    out[2:] = r[2:] & r[1:-1] & r[:-2] & dn[2:] & dn[1:-1]
    return out


CANDLES = {
    "bullish_engulfing": (bullish_engulfing, +1), "bearish_engulfing": (bearish_engulfing, -1),
    "hammer": (hammer, +1), "shooting_star": (shooting_star, -1), "doji": (doji, 0),
    "morning_star": (morning_star, +1), "evening_star": (evening_star, -1),
    "inside_bar": (inside_bar, 0), "nr7": (nr7, 0),
    "three_white_soldiers": (three_white_soldiers, +1), "three_black_crows": (three_black_crows, -1),
}
