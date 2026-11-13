"""Technical indicators. Pure numpy functions, all causal.

Causal means value[i] depends only on inputs[0..i]. The backtester's
look-ahead check relies on this. Warm-up values are NaN, never filled.
"""

import numpy as np

__all__ = ["sma", "ema", "rma", "rsi", "true_range", "atr", "macd", "bbands", "donchian",
           "stoch", "adx", "obv", "rolling_vwap", "roc", "zscore", "rolling_max",
           "rolling_min", "crossover", "crossunder"]


def _nan(n):
    return np.full(n, np.nan)


def sma(x, n):
    """Simple moving average. NaN only where the window contains a NaN, so a
    NaN warm-up in the input does not poison everything after it."""
    x = np.asarray(x, float)
    out = _nan(len(x))
    if len(x) < n:
        return out
    bad = np.isnan(x)
    cs = np.cumsum(np.insert(np.where(bad, 0.0, x), 0, 0.0))
    cb = np.cumsum(np.insert(bad.astype(np.int64), 0, 0))
    win = (cs[n:] - cs[:-n]) / n
    out[n - 1:] = np.where((cb[n:] - cb[:-n]) == 0, win, np.nan)
    return out


def _seeded_recursive(x, n, alpha):
    """Recursive smoothing seeded with the SMA of the first n valid values."""
    x = np.asarray(x, float)
    out = _nan(len(x))
    valid = np.where(~np.isnan(x))[0]
    if len(valid) < n:
        return out
    f = valid[0]
    i0 = f + n - 1
    out[i0] = x[f:f + n].mean()
    for i in range(i0 + 1, len(x)):
        out[i] = out[i - 1] + alpha * (x[i] - out[i - 1])
    return out


def ema(x, n):
    return _seeded_recursive(x, n, 2.0 / (n + 1))


def rma(x, n):
    """Wilder's smoothing."""
    return _seeded_recursive(x, n, 1.0 / n)


def rsi(c, n=14):
    c = np.asarray(c, float)
    d = np.diff(c, prepend=np.nan)
    gain = np.where(np.isnan(d), np.nan, np.maximum(d, 0))
    loss = np.where(np.isnan(d), np.nan, np.maximum(-d, 0))
    ag, al = rma(gain, n), rma(loss, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = ag / al
        out = 100 - 100 / (1 + rs)
    out = np.where((al == 0) & (ag > 0), 100.0, out)
    out = np.where((al == 0) & (ag == 0), 50.0, out)
    return np.where(np.isnan(ag) | np.isnan(al), np.nan, out)


def true_range(h, l, c):
    h, l, c = (np.asarray(a, float) for a in (h, l, c))
    pc = np.roll(c, 1)
    tr = np.maximum.reduce([h - l, np.abs(h - pc), np.abs(l - pc)])
    tr[0] = h[0] - l[0]
    return tr


def atr(h, l, c, n=14):
    return rma(true_range(h, l, c), n)


def macd(c, fast=12, slow=26, signal=9):
    line = ema(c, fast) - ema(c, slow)
    sig = _seeded_recursive(line, signal, 2.0 / (signal + 1))
    return line, sig, line - sig


def bbands(c, n=20, k=2.0):
    c = np.asarray(c, float)
    mid = sma(c, n)
    sd = _nan(len(c))
    if len(c) >= n:
        w = np.lib.stride_tricks.sliding_window_view(c, n)
        sd[n - 1:] = w.std(axis=1)          # population std, as most charting packages do
    return mid - k * sd, mid, mid + k * sd


def rolling_max(x, n):
    x = np.asarray(x, float)
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = np.lib.stride_tricks.sliding_window_view(x, n).max(axis=1)
    return out


def rolling_min(x, n):
    x = np.asarray(x, float)
    out = _nan(len(x))
    if len(x) >= n:
        out[n - 1:] = np.lib.stride_tricks.sliding_window_view(x, n).min(axis=1)
    return out


def donchian(h, l, n=20):
    """Channel of the previous n bars (excludes the current bar, so a close
    above `upper` is a true breakout and not a self-reference)."""
    up = np.roll(rolling_max(h, n), 1)
    lo = np.roll(rolling_min(l, n), 1)
    up[0] = lo[0] = np.nan
    return lo, up


def stoch(h, l, c, k=14, d=3):
    hh, ll = rolling_max(h, k), rolling_min(l, k)
    with np.errstate(divide="ignore", invalid="ignore"):
        kk = 100 * (np.asarray(c, float) - ll) / (hh - ll)
    return kk, sma(kk, d)


def adx(h, l, c, n=14):
    h, l, c = (np.asarray(a, float) for a in (h, l, c))
    up = h - np.roll(h, 1)
    dn = np.roll(l, 1) - l
    up[0] = dn[0] = 0
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(h, l, c, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * rma(pdm, n) / a
        mdi = 100 * rma(mdm, n) / a
        dx = 100 * np.abs(pdi - mdi) / (pdi + mdi)
    return rma(np.where(np.isnan(dx), np.nan, dx), n), pdi, mdi


def obv(c, v):
    c, v = np.asarray(c, float), np.asarray(v, float)
    d = np.sign(np.diff(c, prepend=c[0]))
    return np.cumsum(d * v)


def rolling_vwap(h, l, c, v, n=24):
    tp = (np.asarray(h, float) + np.asarray(l, float) + np.asarray(c, float)) / 3
    return sma(tp * v, n) / sma(v, n)


def roc(c, n=10):
    c = np.asarray(c, float)
    out = _nan(len(c))
    out[n:] = c[n:] / c[:-n] - 1
    return out


def zscore(x, n=20):
    x = np.asarray(x, float)
    m = sma(x, n)
    out = _nan(len(x))
    if len(x) >= n:
        sd = np.lib.stride_tricks.sliding_window_view(x, n).std(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            out[n - 1:] = (x[n - 1:] - m[n - 1:]) / sd
    return out


def crossover(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    out = np.zeros(len(a), bool)
    out[1:] = (a[1:] > b[1:]) & (a[:-1] <= b[:-1])
    return out


def crossunder(a, b):
    return crossover(b, a)
