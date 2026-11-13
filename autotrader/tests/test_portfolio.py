import numpy as np

from autotrader.backtest import Config, run
from autotrader.backtest.portfolio import run_portfolio
from autotrader.core import Signals
from autotrader.regime import align, filter_by_regime, trend_label, vol_label
from autotrader.strategies import REGISTRY
from conftest import make_bars, random_walk


def test_single_coin_portfolio_matches_the_engine_exactly():
    b = random_walk(3000, seed=4, vol=0.012)
    for name, kw, ex in (("ema_cross", {}, False), ("tsmom", {"trail_atr": 3.0}, True)):
        sig = REGISTRY[name](**kw)(b)
        cfg = Config(market="perp", exit_on_reverse=ex)
        one = run(b, sig, cfg)
        port = run_portfolio({"X": (b, sig, None)}, cfg, max_positions=10, max_same_side=10)
        assert len(one["trades"]) == len(port["trades"]), name
        assert abs(one["equity"][-1] - port["equity"][-1]) < 1e-6, name
        assert [t.r for t in one["trades"]] == [t.r for _, t in port["trades"]]


def test_caps_limit_concurrent_positions():
    data = {}
    for k in range(5):
        b = random_walk(500, seed=10 + k)
        s = Signals.empty(len(b))
        s.side[5], s.stop_dist[5] = 1, b.c[5] * 0.5          # all go long on the same bar, wide stops
        data[f"C{k}"] = (b, s, None)
    res = run_portfolio(data, Config(market="spot"), max_positions=10, max_same_side=3)
    assert res["skipped"]["caps"] == 2
    assert len(res["trades"]) == 3


def test_spot_cannot_use_more_cash_than_it_has():
    data = {}
    for k in range(4):
        b = random_walk(300, seed=20 + k)
        s = Signals.empty(len(b))
        s.side[5], s.stop_dist[5] = 1, b.c[5] * 0.9           # stops never hit, so all would be open together
        data[f"C{k}"] = (b, s, None)
    res = run_portfolio(data, Config(market="spot", risk_pct=2.0))   # risk sizing alone would want 2x equity each
    opened = [t for _, t in res["trades"] if t.entry_i == 6]
    assert sum(t.qty * t.entry for t in opened) <= Config().start_equity * 1.0001
    assert res["skipped"]["too_small"] >= 1                           # the cash ran out, later ones were refused


def test_regime_labels_and_filter():
    up = make_bars(*([np.linspace(100, 300, 600)] * 4))
    up.h = up.c * 1.01
    up.l = up.c * 0.995
    lab = trend_label(up)
    assert lab[-1] == 1 and lab[:150].max() == 0              # warm-up is range, then uptrend
    s = Signals.empty(600)
    s.side[[300, 400]] = [1, -1]
    f = filter_by_regime(s, lab)
    assert f.side[300] == 1 and f.side[400] == 0              # the short against the uptrend is dropped
    assert s.side[400] == -1                                  # original untouched


def test_regime_is_causal_and_aligns_by_time():
    b = random_walk(800, seed=6)
    full, part = trend_label(b), trend_label(b.slice(0, 500))
    assert (full[:500] == part).all()
    v_full, v_part = vol_label(b), vol_label(b.slice(0, 500))
    assert (v_full[:500] == v_part).all()
    lab = np.arange(len(b)) % 3 - 1
    assert (align(b, lab, b.t) == lab).all()
    assert align(b, lab, np.array([b.t[0] - 1]))[0] == 0      # before the reference series: neutral


def test_regime_trim_target_holds_full_half_and_none():
    from autotrader.regime import regime_trim_target
    c = np.concatenate([np.full(250, 100.0), np.linspace(100, 1000, 120), np.linspace(1000, 150, 200)])
    frac, mayer = regime_trim_target(c)
    assert frac[:250].max() == 0.0                                              # warm-up / flat: not on
    on_idx = np.flatnonzero(frac > 0)
    assert len(on_idx) and frac[on_idx[0]] == 1.0                               # first full allocation
    assert (frac == 0.5).any() and mayer[frac == 0.5].max() > 2.0               # trimmed while euphoric
    assert frac[-1] == 0.0                                                      # trend broke: back to cash
    cut = regime_trim_target(c[:300])[0]
    assert (cut == frac[:300]).all()                                            # causal
