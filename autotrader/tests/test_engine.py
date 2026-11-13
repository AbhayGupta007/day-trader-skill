import numpy as np

from autotrader.backtest import Config, Costs, compute_metrics, run
from autotrader.core import Signals
from conftest import make_bars

FREE = Costs(fee_rate=0.0, slip_bps=0.0, vol_slip_k=0.0, assumed_funding=0.0)


def cfg(**kw):
    kw.setdefault("costs", FREE)
    return Config(**kw)


def one_signal(n, i, side, stop, target=np.nan, lev=1.0, hold=0):
    s = Signals.empty(n)
    s.side[i], s.stop_dist[i], s.target_dist[i], s.leverage[i], s.max_hold[i] = side, stop, target, lev, hold
    return s


def flat_bars(prices, spread=0.0):
    p = np.array(prices, float)
    return make_bars(p, p + spread, p - spread, p)


def test_fill_is_next_bar_open_not_signal_close():
    b = make_bars([10, 11, 12, 13], [10, 11, 12, 13], [10, 11, 12, 13], [10, 10.5, 12, 13])
    res = run(b, one_signal(4, 0, 1, 1.0), cfg())
    t = res["trades"][0]
    assert t.entry_i == 1 and t.entry == 11.0        # bar 1 open, not bar 0 close (10)


def test_buy_and_hold_matches_manual_math():
    b = flat_bars([100, 100, 110, 120, 130])
    res = run(b, one_signal(5, 0, 1, 100.0), cfg(risk_pct=1.0))   # 100 shares, all-in
    t = res["trades"][0]
    assert t.reason == "end" and t.exit == 130.0
    assert abs(res["equity"][-1] - 10_000 * 130 / 100) < 1e-6


def test_stop_hit_loses_about_risk_pct():
    b = make_bars([100, 100, 100, 100], [100, 100, 100, 100], [100, 100, 94, 100], [100, 100, 98, 100])
    res = run(b, one_signal(4, 0, 1, 5.0), cfg(risk_pct=0.01))
    t = res["trades"][0]
    assert t.reason == "stop" and t.exit == 95.0
    assert abs(t.pnl - (-100.0)) < 1e-6 and abs(t.r + 1.0) < 1e-9


def test_stop_wins_when_stop_and_target_in_same_bar():
    b = make_bars([100, 100, 100, 100], [100, 100, 110, 100], [100, 100, 90, 100], [100, 100, 100, 100])
    res = run(b, one_signal(4, 0, 1, 5.0, target=5.0), cfg())
    assert res["trades"][0].reason == "stop"


def test_target_hit():
    b = make_bars([100, 100, 100, 100], [100, 100, 106, 100], [100, 100, 99, 100], [100, 100, 105, 100])
    res = run(b, one_signal(4, 0, 1, 5.0, target=5.0), cfg())
    t = res["trades"][0]
    assert t.reason == "target" and t.exit == 105.0 and t.r > 0


def test_gap_through_stop_fills_at_open_not_stop():
    b = make_bars([100, 100, 100, 80, 80], [100, 100, 100, 80, 80], [100, 100, 100, 80, 80], [100, 100, 100, 80, 80])
    res = run(b, one_signal(5, 0, 1, 5.0), cfg())
    t = res["trades"][0]
    assert t.exit == 80.0 and t.r < -1.0              # worse than the planned 1R


def test_time_stop():
    b = flat_bars([100] * 8)
    res = run(b, one_signal(8, 0, 1, 5.0, hold=3), cfg())
    t = res["trades"][0]
    assert t.reason == "time" and t.exit_i - t.entry_i + 1 == 3


def test_short_skipped_on_spot_taken_on_perp():
    b = flat_bars([100, 100, 100, 90, 90])
    sig = one_signal(5, 0, -1, 5.0)
    assert run(b, sig, cfg(market="spot"))["skipped"]["short_on_spot"] == 1
    res = run(b, sig, cfg(market="perp", max_leverage=3))
    assert len(res["trades"]) == 1 and res["trades"][0].pnl > 0


def test_perp_short_pnl_sign_and_stop():
    b = make_bars([100, 100, 100, 100], [100, 100, 106, 100], [100, 100, 100, 100], [100, 100, 100, 100])
    res = run(b, one_signal(4, 0, -1, 5.0), cfg(market="perp"))
    t = res["trades"][0]
    assert t.reason == "stop" and t.exit == 105.0 and t.pnl < 0


def test_costs_reduce_pnl():
    b = flat_bars([100, 100, 100, 100, 100])
    free = run(b, one_signal(5, 0, 1, 5.0), cfg())
    paid = run(b, one_signal(5, 0, 1, 5.0), cfg(costs=Costs(fee_rate=0.001, slip_bps=5, vol_slip_k=0)))
    assert free["trades"][0].pnl == 0
    assert paid["trades"][0].pnl < 0 and paid["equity"][-1] < free["equity"][-1]


def test_liquidation_guard_rejects_stop_too_far_for_leverage():
    b = flat_bars([100] * 6)
    # 3x leverage: liquidation ~33 away, stop 25 > 50% of that -> rejected
    res = run(b, one_signal(6, 0, 1, 25.0, lev=3.0), cfg(market="perp"))
    assert res["skipped"]["liq_guard"] == 1 and not res["trades"]
    ok = run(b, one_signal(6, 0, 1, 10.0, lev=3.0), cfg(market="perp"))
    assert len(ok["trades"]) == 1


def test_leverage_clipped_to_ceiling():
    b = flat_bars([100] * 6)
    res = run(b, one_signal(6, 0, 1, 1.0, lev=50.0), cfg(market="perp", max_leverage=3.0))
    assert res["trades"][0].leverage == 3.0


def test_funding_is_charged_to_longs_and_paid_to_shorts():
    n = 30
    b = flat_bars([100.0] * n)
    ft = b.t[[5, 13, 21]]
    fr = np.array([0.001, 0.001, 0.001])
    longs = run(b, one_signal(n, 0, 1, 5.0), cfg(market="perp", risk_pct=0.5), funding=(ft, fr))
    shorts = run(b, one_signal(n, 0, -1, 5.0), cfg(market="perp", risk_pct=0.5), funding=(ft, fr))
    assert longs["trades"][0].funding > 0 and shorts["trades"][0].funding < 0
    assert longs["trades"][0].pnl < 0 < shorts["trades"][0].pnl


def test_gap_beyond_liquidation_caps_loss_at_margin():
    b = make_bars([100, 100, 100, 10, 10], [100, 100, 100, 10, 10], [100, 100, 100, 10, 10], [100, 100, 100, 10, 10])
    res = run(b, one_signal(5, 0, 1, 10.0, lev=3.0), cfg(market="perp", risk_pct=0.1, max_leverage=3))
    t = res["trades"][0]
    assert t.reason == "liquidated"
    assert abs(t.pnl + t.qty * t.entry / 3.0) < 1e-6
    assert res["equity"][-1] > 0


def test_start_index_blocks_warmup_entries():
    b = flat_bars([100] * 10)
    res = run(b, one_signal(10, 2, 1, 5.0), cfg(), start_index=5)
    assert not res["trades"]


def test_metrics_report_trades_and_profit_factor():
    b = make_bars([100] * 12, [100] * 4 + [110] + [100] * 7, [100] * 12, [100] * 12)
    s = Signals.empty(12)
    for i in (0, 6):
        s.side[i], s.stop_dist[i] = 1, 5.0
    s.target_dist[0] = 10.0
    res = run(b, s, cfg(risk_pct=0.5))
    m = compute_metrics(res, b)
    assert m["trades"] == 2 and m["long_trades"] == 2 and "after_tax_return_pct" not in m
    assert m["profit_factor"] > 0


def test_trailing_stop_ratchets_and_locks_in_profit():
    # rises 100 -> 120, then falls back; trail of 5 should exit near 115, not at the 95 initial stop
    up = list(range(100, 121))
    down = list(range(119, 90, -1))
    b = flat_bars(up + down)
    s = one_signal(len(b), 0, 1, 5.0)
    s.trail[0] = 5.0
    t = run(b, s, cfg())["trades"][0]
    assert t.reason == "trail"
    assert 114 <= t.exit <= 116 and t.pnl > 0


def test_trail_never_loosens_and_works_for_shorts():
    p = list(range(100, 80, -1)) + list(range(81, 110))
    b = flat_bars(p)
    s = one_signal(len(b), 0, -1, 5.0)
    s.trail[0] = 4.0
    t = run(b, s, cfg(market="perp"))["trades"][0]
    assert t.reason == "trail" and t.exit <= 86 and t.pnl > 0


def test_exit_on_reverse_closes_at_next_open_and_can_flip():
    b = flat_bars([100, 100, 105, 110, 110, 108, 100, 95, 95])
    s = Signals.empty(len(b))
    s.side[0], s.stop_dist[0] = 1, 50.0
    s.side[4], s.stop_dist[4] = -1, 50.0
    res = run(b, s, cfg(market="perp", exit_on_reverse=True))
    first, second = res["trades"][:2]
    assert first.reason == "reverse" and first.exit_i == 5 and first.side == 1
    assert second.side == -1 and second.entry_i == 5
