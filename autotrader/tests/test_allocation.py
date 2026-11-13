import pytest
import numpy as np

from autotrader.backtest.allocation import run_allocation, stats


def flat(T, K, p=100.0):
    return np.full((T, K), p)


def test_buy_and_hold_tracks_price_minus_one_entry_cost():
    T = 10
    px = np.linspace(100, 200, T)[:, None]
    w = np.ones((T, 1))
    res = run_allocation(px, px, w, fee=0.0, slip=0.0)
    assert res["trades"] == 1
    assert abs(res["equity"][-1] - 10_000 * 200 / px[1, 0]) < 1e-6      # bought at day 1's open


def test_gains_and_losses_are_booked_exactly():
    T = 6
    up = np.array([100, 100, 150, 150, 150, 150.0])[:, None]
    w = np.array([1, 1, 0, 0, 0, 0.0])[:, None]                         # buy day 1, sell day 3
    res = run_allocation(up, up, w, fee=0.0, slip=0.0)
    assert abs(res["equity"][-1] - 15_000) < 1e-6
    down = np.array([100, 100, 50, 50, 50, 50.0])[:, None]
    res = run_allocation(down, down, w, fee=0.0, slip=0.0)
    assert abs(res["equity"][-1] - 5_000) < 1e-6


def test_band_skips_small_rebalances_and_cash_never_negative():
    T, K = 30, 2
    rng = np.random.default_rng(1)
    px = 100 * np.cumprod(1 + rng.normal(0, 0.02, (T, K)), axis=0)
    w = np.tile([0.5, 0.5], (T, 1)) + rng.normal(0, 0.01, (T, K))      # tiny noise in the targets
    res = run_allocation(px, px, w, band=0.05)
    assert res["trades"] <= 4
    w2 = np.tile([0.9, 0.9], (T, 1))                                    # asks for 180%: must not borrow
    res2 = run_allocation(px, px, w2, band=0.0)
    assert (res2["equity"] > 0).all()


def test_stats():
    eq = np.array([100, 110, 99, 121.0])
    s = stats(eq, days_per_year=3)
    assert abs(s["return_pct"] - 21) < 1e-9
    assert abs(s["max_drawdown_pct"] - (-10)) < 1e-9


def test_hold_mode_buys_once_and_never_rebalances():
    T = 40
    rng = np.random.default_rng(3)
    px = 100 * np.cumprod(1 + rng.normal(0, 0.05, (T, 3)), axis=0)
    w = np.full((T, 3), 1 / 3)
    w[-2:] = 0
    res = run_allocation(px, px, w, hold=True)
    assert res["trades"] == 6                          # 3 buys on day 1, 3 sells at the end
    rebal = run_allocation(px, px, w, hold=False, band=0.01)
    assert rebal["trades"] > 6


def test_short_profits_in_a_fall():
    T = 8
    px = np.array([100, 100, 90, 80, 80, 80, 80, 80.0])[:, None]
    w = np.array([-1, -1, -1, -1, 0, 0, 0, 0.0])[:, None]
    ok = np.ones((T, 1), bool)
    res = run_allocation(px, px, w, fee=0.0, slip=0.0, short_ok=ok, perp_fee=0.0)
    # shorted 100 units at 100 on day 1, covered at 80 on day 5: +2000
    assert abs(res["equity"][-1] - 12_000) < 1e-6


def test_short_needs_the_perp_to_exist_and_long_only_is_unchanged():
    T = 6
    px = np.linspace(100, 50, T)[:, None]
    w = np.full((T, 1), -1.0)
    with pytest.raises(ValueError):
        run_allocation(px, px, w)
    none_ok = np.zeros((T, 1), bool)
    res = run_allocation(px, px, w, short_ok=none_ok)
    assert res["trades"] == 0 and res["equity"][-1] == 10_000                   # no perp yet: stays in cash
    lw = np.ones((T, 1))
    a = run_allocation(px, px, lw)
    b = run_allocation(px, px, lw, short_ok=np.ones((T, 1), bool))
    assert np.allclose(a["equity"], b["equity"])                                 # longs unaffected by the new code


def test_short_receives_funding_and_is_liquidated_on_a_doubling():
    T = 5
    px = np.full((T, 1), 100.0)
    w = np.full((T, 1), -0.5)
    fund = np.full((T, 1), 0.001)                                                # +0.1% a day: longs pay shorts
    ok = np.ones((T, 1), bool)
    res = run_allocation(px, px, w, fee=0.0, slip=0.0, perp_fee=0.0, short_ok=ok, funding=fund)
    assert res["equity"][-1] > 10_000
    up = np.array([100, 100, 150, 210, 210.0])[:, None]
    res = run_allocation(up, up, w, fee=0.0, slip=0.0, perp_fee=0.0, short_ok=ok)
    assert res["liquidations"] == 1 and res["equity"][-1] >= 5_000 - 1e-6       # lost the margin, not more


def test_cash_interest_only_on_idle_cash():
    T = 366
    px = np.full((T, 1), 100.0)
    res = run_allocation(px, px, np.zeros((T, 1)), cash_apy=0.05)
    assert abs(res["equity"][-1] / 10_000 - 1.05) < 0.001                      # a year in cash at 5%
    res = run_allocation(px, px, np.ones((T, 1)), cash_apy=0.05, fee=0.0, slip=0.0)
    assert abs(res["equity"][-1] - 10_000) < 1e-6                              # fully invested: no interest
