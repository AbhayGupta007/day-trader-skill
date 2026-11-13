import numpy as np

from autotrader.backtest import Config, check_lookahead, run, walk_forward
from autotrader.core import Signals
from autotrader.strategies import REGISTRY, donchian_breakout, ema_cross, rsi2_reversion
from conftest import random_walk


def leaky(b):
    """Cheats: goes long when the NEXT close is higher."""
    s = Signals.empty(len(b))
    nxt = np.roll(b.c, -1)
    s.side[(nxt > b.c)] = 1
    s.side[-1] = 0
    s.stop_dist[:] = b.c * 0.02
    return s


def test_lookahead_detector_catches_a_cheating_strategy():
    assert check_lookahead(leaky, random_walk(1200)) != []


def test_lookahead_detector_passes_honest_strategies():
    b = random_walk(1500, seed=5)
    for fn in (ema_cross(), donchian_breakout(), rsi2_reversion()):
        assert check_lookahead(fn, b) == []


def test_cheating_strategy_would_have_looked_amazing():
    """Why the detector matters: the leaky strategy 'wins' on paper."""
    b = random_walk(1500, seed=9)
    res = run(b, leaky(b), Config())
    # (fills happen at next open, so the leak is partial, but still far above random)
    assert res["equity"][-1] > Config().start_equity


def test_walk_forward_runs_and_reports():
    b = random_walk(6000, seed=11, drift=0.0002)
    out = walk_forward(ema_cross, {"fast": [10, 20], "slow": [50, 100]}, b,
                       Config(market="perp"), train_bars=2000, test_bars=1000, min_trades=3)
    assert len(out["windows"]) == 4
    assert 0 <= out["windows_positive_pct"] <= 100
    assert all(w["params"] in ({"fast": f, "slow": s} for f in (10, 20) for s in (50, 100)) for w in out["windows"])


def test_registry_strategies_produce_valid_signals():
    b = random_walk(800)
    for name, fac in REGISTRY.items():
        s = fac()(b)
        assert len(s.side) == len(b)
        m = s.side != 0
        assert np.all(np.isfinite(s.stop_dist[m])) and np.all(s.stop_dist[m] > 0)


def test_candle_size_filter_survives_shifted_inputs():
    """Regression: a NaN-shifted series must not poison the size filter."""
    from autotrader.patterns import CANDLES
    b = random_walk(3000, seed=21, vol=0.02)
    for name in ("morning_star", "evening_star", "bullish_engulfing"):   # synthetic wicks are too short for hammers
        hits = CANDLES[name][0](b.o, b.h, b.l, b.c)
        assert hits.sum() > 0, name


def test_chart_patterns_record_their_pivots():
    from autotrader import indicators as ind
    from autotrader.patterns import CHART_PATTERNS
    b = random_walk(4000, seed=8, vol=0.012)
    hits = CHART_PATTERNS["head_and_shoulders"](b.h, b.l, b.c, k=3)
    idx = np.flatnonzero(hits.side)
    assert len(idx) and all(len(hits.meta[i]["pivots"]) == 5 for i in idx)
    flags = CHART_PATTERNS["flag"](b.h, b.l, b.c, ind.atr(b.h, b.l, b.c, 14), impulse_atr=3.0)
    assert all("flag" in flags.meta[i] for i in np.flatnonzero(flags.side))


def test_lab_blocks_file_and_system_access():
    import pytest as _pt
    from autotrader.research.lab import LabError, check_source
    for bad in ['import numpy as np\nx = np.genfromtxt(".env", dtype=str)',
                'import numpy as np\nnp.save("x", 1)',
                'import numpy as np\na = np.zeros(3)\na.tofile("x")',
                'from numpy import load',
                'from numpy import *',
                'from autotrader import regime\nregime.os.system("ls")']:
        with _pt.raises(LabError):
            check_source(bad)
    assert check_source("import numpy as np\nfrom autotrader import indicators\nx = np.zeros(3).mean()")
