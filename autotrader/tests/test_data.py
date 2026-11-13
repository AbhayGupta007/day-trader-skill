import numpy as np

from autotrader.data.quality import check_bars
from autotrader.data.store import merge
from conftest import make_bars


def test_merge_dedupes_and_sorts_later_wins():
    a = make_bars([1, 2, 3], [1, 2, 3], [1, 2, 3], [1, 2, 3])
    b = make_bars([9, 9, 9], [9, 9, 9], [9, 9, 9], [9, 9, 9])
    b.t = a.t[1:] .copy()
    b = b.slice(0, 2)
    m = merge(a, b)
    assert len(m) == 3 and (np.diff(m.t) > 0).all()
    assert m.c.tolist() == [1, 9, 9]


def test_quality_flags_gaps_and_bad_ohlc():
    b = make_bars([1, 1, 1, 1], [1, 1, 1, 1], [1, 1, 1, 1], [1, 1, 1, 1])
    b.t = np.array([0, 3_600_000, 3 * 3_600_000, 4 * 3_600_000], dtype=np.int64)
    r = check_bars(b)
    assert r["gaps"] == 1 and r["missing_bars"] == 1 and r["ok"]
    b.h = np.array([1.0, 0.5, 1, 1])
    assert not check_bars(b)["ok"]
