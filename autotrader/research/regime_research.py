"""Is the regime rule robust, or a lucky setting?

  python -m autotrader.research.regime_research

1. Robustness grid: SMA length 50..300 x band 0..5% on BTC. Every variant
   starts trading on the same day, so they are comparable. A real effect shows
   a broad plateau of good results, not one lucky cell.
2. Other coins: the same rule (200-day, 2% band) on ETH, SOL, BNB, XRP alone.
3. Dual momentum: each 28 days hold whichever of BTC / ETH has the better
   90-day return, only if it is above its own 200-day average; else USDT.
4. Volatility-scaled regime: when the regime is on, hold BTC at a size that
   targets 50% annual volatility (capped at 100%), rebalanced only on 10%+ changes.
All after fees, slippage and India's per-sale tax; buy and hold over the same span
for comparison; 200 random-timing versions for the main variants.
"""

import json
import os
import time

import numpy as np

from ..backtest.allocation import run_allocation, stats
from ..regime import sma_band_state
from .allocation_study import SYMBOLS, daily_panel, liquidate_last

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "regime_research.json")
TAX = 0.30
START = 300                      # every variant starts trading here (the longest SMA's warm-up)
N_NULL = 200


def run_w(o, c, w, tax=TAX, band=0.05, hold=False):
    w = w.copy()
    w[:START] = 0.0
    return run_allocation(o, c, liquidate_last(w), tax=tax, band=band, hold=hold)


def summ(res):
    s = stats(res["equity"][START:])
    s["trades"] = res["trades"]
    return s


def random_null(o, c, on, k, rng, n=N_NULL):
    """Same on/off pattern (same switches, same time invested) at random dates."""
    seg = on[START:]
    out = []
    for _ in range(n):
        sh = np.roll(seg, rng.integers(1, len(seg)))
        w = np.zeros(o.shape)
        w[START:, k] = sh
        out.append(summ(run_w(o, c, w))["cagr_pct"])
    return np.array(out)


def main():
    t0 = time.time()
    rng = np.random.default_rng(11)
    t, o, c = daily_panel()
    T, K = c.shape
    ix = {s: i for i, s in enumerate(SYMBOLS)}
    res = {"start_day_index": START, "days_traded": T - START}

    def bh(k):
        w = np.zeros((T, K))
        w[:, k] = 1.0
        return summ(run_w(o, c, w, hold=True))

    # 1. robustness grid on BTC
    grid = []
    for n in (50, 100, 150, 200, 250, 300):
        for band in (0.0, 0.01, 0.02, 0.03, 0.05):
            on, _ = sma_band_state(c[:, 0], n, band)
            w = np.zeros((T, K))
            w[on, 0] = 1.0
            s = summ(run_w(o, c, w))
            grid.append({"sma": n, "band_pct": 100 * band, **s})
    res["btc_buy_hold"] = bh(0)
    res["grid"] = grid

    # 2. other coins, the same rule
    coins = []
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"):
        k = ix[sym]
        on, _ = sma_band_state(c[:, k], 200, 0.02)
        w = np.zeros((T, K))
        w[on, k] = 1.0
        s = summ(run_w(o, c, w))
        nulls = random_null(o, c, on, k, rng)
        coins.append({"coin": sym, **s, "buy_hold": bh(k), "beats_random_pct": float(100 * (nulls < s["cagr_pct"]).mean()),
                      "random_median_cagr": float(np.median(nulls))})
    res["coins"] = coins

    # 3. dual momentum BTC / ETH
    b, e = ix["BTCUSDT"], ix["ETHUSDT"]
    on_b, _ = sma_band_state(c[:, b], 200, 0.02)
    on_e, _ = sma_band_state(c[:, e], 200, 0.02)
    w = np.zeros((T, K))
    cur = np.zeros(K)
    for d in range(START, T):
        if (d - START) % 28 == 0 or (cur[b] and not on_b[d]) or (cur[e] and not on_e[d]):
            mb, me = c[d, b] / c[d - 90, b] - 1, c[d, e] / c[d - 90, e] - 1
            cur = np.zeros(K)
            cands = [(mb, b, on_b[d]), (me, e, on_e[d])]
            best = max((x for x in cands if x[2] and x[0] > 0), default=None)
            if best:
                cur[best[1]] = 1.0
        w[d] = cur
    s = summ(run_w(o, c, w))
    res["dual_momentum"] = s

    # 4. volatility-scaled regime on BTC
    r = np.diff(np.log(c[:, b]), prepend=np.nan)
    vol = np.array([np.nanstd(r[max(0, d - 29):d + 1]) * np.sqrt(365) if d >= 30 else np.nan for d in range(T)])
    on, _ = sma_band_state(c[:, b], 200, 0.02)
    w = np.zeros((T, K))
    with np.errstate(invalid="ignore", divide="ignore"):
        w[:, b] = np.where(on, np.clip(0.50 / vol, 0, 1.0), 0.0)
    w = np.nan_to_num(w)
    s = summ(run_w(o, c, w, band=0.10))
    res["vol_scaled"] = s
    w_plain = np.zeros((T, K))
    w_plain[on, b] = 1.0
    res["plain_same_span"] = summ(run_w(o, c, w_plain))

    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, default=float)

    print(f"{T - START} days traded (same start for every variant), after fees, slippage and tax. {time.time() - t0:.0f}s\n")
    print(f"BTC buy and hold, same span: CAGR {res['btc_buy_hold']['cagr_pct']:+.1f}%, "
          f"max DD {res['btc_buy_hold']['max_drawdown_pct']:.0f}%\n")
    print("1. Robustness grid: CAGR after tax (max drawdown) for SMA length x band")
    bands = (0.0, 1.0, 2.0, 3.0, 5.0)
    print("   SMA  " + "".join(f"{f'band {b_:g}%':>16s}" for b_ in bands))
    for n in (50, 100, 150, 200, 250, 300):
        row = [g for g in grid if g["sma"] == n]
        print(f"   {n:3d}  " + "".join(f"{g['cagr_pct']:+7.1f}% ({g['max_drawdown_pct']:4.0f}%)" for g in row))
    good = sum(1 for g in grid if g["cagr_pct"] > res["btc_buy_hold"]["cagr_pct"])
    print(f"   {good} of {len(grid)} settings beat buy and hold; "
          f"{sum(1 for g in grid if g['max_drawdown_pct'] > res['btc_buy_hold']['max_drawdown_pct'])} have a smaller drawdown\n")
    print("2. Same rule (200-day, 2% band) on other coins")
    print(f"   {'coin':9s} {'trades':>6s} {'CAGR':>7s} {'maxDD':>6s} {'B&H CAGR':>9s} {'B&H DD':>7s} {'beats random':>12s}")
    for x in coins:
        print(f"   {x['coin']:9s} {x['trades']:6d} {x['cagr_pct']:+7.1f} {x['max_drawdown_pct']:6.0f} "
              f"{x['buy_hold']['cagr_pct']:+9.1f} {x['buy_hold']['max_drawdown_pct']:7.0f} {x['beats_random_pct']:11.0f}%")
    for name in ("dual_momentum", "vol_scaled", "plain_same_span"):
        x = res[name]
        print(f"\n{name}: trades {x['trades']}, CAGR {x['cagr_pct']:+.1f}%, max DD {x['max_drawdown_pct']:.0f}%, "
              f"Sharpe {x['sharpe']:.2f}", end="")
    print()


if __name__ == "__main__":
    main()
