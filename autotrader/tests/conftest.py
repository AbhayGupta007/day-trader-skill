import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from autotrader.core import Bars  # noqa: E402


def make_bars(o, h, l, c, v=None, interval="1h"):
    n = len(c)
    step = 3_600_000
    return Bars(np.arange(n, dtype=np.int64) * step + 1_600_000_000_000 // step * step,
                np.array(o, float), np.array(h, float), np.array(l, float), np.array(c, float),
                np.array(v if v is not None else [100.0] * n, float), interval)


def random_walk(n=3000, seed=1, drift=0.0, vol=0.01):
    r = np.random.default_rng(seed)
    ret = r.normal(drift, vol, n)
    c = 100 * np.exp(np.cumsum(ret))
    o = np.concatenate([[100.0], c[:-1]])
    spread = np.abs(r.normal(0, vol / 2, n))
    h = np.maximum(o, c) * (1 + spread)
    l = np.minimum(o, c) * (1 - spread)
    return make_bars(o, h, l, c, r.uniform(50, 150, n))


@pytest.fixture
def walk():
    return random_walk()
