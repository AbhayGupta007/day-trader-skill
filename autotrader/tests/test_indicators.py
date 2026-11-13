import numpy as np

from autotrader import indicators as ind
from conftest import random_walk


def test_sma_hand():
    out = ind.sma([1, 2, 3, 4, 5], 3)
    assert np.isnan(out[:2]).all()
    assert out[2:].tolist() == [2.0, 3.0, 4.0]


def test_ema_seeded_with_sma_then_recursive():
    x = [1, 2, 3, 4, 5, 6]
    out = ind.ema(x, 3)
    assert out[2] == 2.0
    assert abs(out[3] - (2.0 + 0.5 * (4 - 2.0))) < 1e-12      # alpha = 2/(3+1)


def test_rsi_extremes():
    up = np.arange(1.0, 40.0)
    assert ind.rsi(up, 14)[-1] == 100.0
    assert ind.rsi(np.full(40, 5.0), 14)[-1] == 50.0
    assert ind.rsi(up[::-1], 14)[-1] == 0.0


def test_rsi_bounded_on_random():
    r = ind.rsi(random_walk(500).c, 14)
    v = r[~np.isnan(r)]
    assert (v >= 0).all() and (v <= 100).all()


def test_atr_constant_range():
    n = 60
    h, l, c = np.full(n, 11.0), np.full(n, 9.0), np.full(n, 10.0)
    assert abs(ind.atr(h, l, c, 14)[-1] - 2.0) < 1e-12


def test_bbands_flat_series_has_zero_width():
    lo, mid, up = ind.bbands(np.full(50, 7.0), 20, 2)
    assert lo[-1] == mid[-1] == up[-1] == 7.0


def test_donchian_excludes_current_bar():
    h = np.array([1, 2, 3, 4, 100.0])
    l = np.array([0, 0, 0, 0, 0.0])
    _, up = ind.donchian(h, l, 3)
    assert up[4] == 4.0          # the 100 on the current bar is not in its own channel


def test_macd_histogram_identity():
    c = random_walk(300).c
    line, sig, hist = ind.macd(c)
    ok = ~np.isnan(hist)
    assert np.allclose(hist[ok], (line - sig)[ok])


def test_crossover():
    a, b = [1, 2, 3, 2], [2, 2, 2, 2]
    assert ind.crossover(a, b).tolist() == [False, False, True, False]
    assert ind.crossunder(a, b).tolist() == [False, False, False, False]


def test_all_indicators_are_causal():
    """value[k] on a truncated series must equal value[k] on the full series."""
    b = random_walk(400, seed=3)
    fns = {
        "sma": lambda x: ind.sma(x.c, 20), "ema": lambda x: ind.ema(x.c, 20),
        "rsi": lambda x: ind.rsi(x.c, 14), "atr": lambda x: ind.atr(x.h, x.l, x.c, 14),
        "macd": lambda x: ind.macd(x.c)[2], "bb": lambda x: ind.bbands(x.c)[2],
        "donch": lambda x: ind.donchian(x.h, x.l, 20)[1], "stoch": lambda x: ind.stoch(x.h, x.l, x.c)[0],
        "adx": lambda x: ind.adx(x.h, x.l, x.c)[0], "obv": lambda x: ind.obv(x.c, x.v),
        "vwap": lambda x: ind.rolling_vwap(x.h, x.l, x.c, x.v), "roc": lambda x: ind.roc(x.c, 10),
        "z": lambda x: ind.zscore(x.c, 20),
    }
    for name, f in fns.items():
        full = f(b)
        for k in (60, 150, 399):
            part = f(b.slice(0, k + 1))[k]
            assert (np.isnan(part) and np.isnan(full[k])) or abs(part - full[k]) < 1e-9, (name, k)


def test_sma_recovers_after_nan_warmup():
    x = np.array([np.nan, np.nan, 1, 2, 3, 4, 5.0])
    out = ind.sma(x, 2)
    assert np.isnan(out[:3]).all()
    assert out[3:].tolist() == [1.5, 2.5, 3.5, 4.5]


def test_stoch_signal_line_is_not_all_nan():
    b = random_walk(300)
    _, d = ind.stoch(b.h, b.l, b.c)
    assert np.isfinite(d[-50:]).all()
