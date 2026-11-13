"""Turning-point model: predict the current swing's direction and how far it
still has to run; trade whole swings, long and short.

  python -m autotrader.research.swing_study --tf 4h
  python -m autotrader.research.swing_study --tf 1d

Answer key: a zig-zag on closes with a minimum swing (4h: 5%, 1d: 10%). Each
bar inside a swing gets: the swing's direction, and the remaining move from
this bar's close to the swing's end. A swing's end is only known once price
has reversed by the threshold from it ("confirmed"); a training window may
only use bars whose swing was confirmed before the window ends.

Features: the 40+ from ml_study plus causal zig-zag state (bars and return
since the last CONFIRMED pivot, size of the last confirmed swing).

Model: gradient boosting, retrained monthly (walk-forward): a classifier for
the swing direction and a regressor for the signed remaining move.

Trading rule (the owner's idea):
  enter long  if P(up)   > 0.5 + th and predicted remaining move >  k x round-trip cost
  enter short if P(down) > 0.5 + th and predicted remaining move < -k x round-trip cost
  hold while the model still expects the move to continue; exit when it no
  longer does; reverse when the opposite entry condition holds.
Variants: long/short on perps, and long-or-flat (spot, no shorts).
Costs: 0.05% fee + 0.02% slippage per side, perp funding, 30% tax per winning trade.
"""

import argparse
import json
import os
import time
from datetime import datetime, timezone

import numpy as np

from ..core import resample
from ..data import get_bars, get_funding
from .ml_study import FEE, SLIP, features, funding_per_bar, simulate

HERE = os.path.dirname(os.path.abspath(__file__))
THRESH = {"4h": 0.05, "1d": 0.10}
TRAIN_MIN_DAYS = 730


def zigzag(c, th):
    """Pivots on closes: list of (pivot_index, confirm_index, price, kind 'H'/'L')."""
    piv = []
    ext_i, trend = 0, 0
    for i in range(1, len(c)):
        if trend == 0:
            if c[i] >= c[0] * (1 + th):
                piv.append((int(np.argmin(c[: i + 1])), i, float(c[: i + 1].min()), "L"))
                trend, ext_i = 1, i
            elif c[i] <= c[0] * (1 - th):
                piv.append((int(np.argmax(c[: i + 1])), i, float(c[: i + 1].max()), "H"))
                trend, ext_i = -1, i
            continue
        if trend == 1:
            if c[i] > c[ext_i]:
                ext_i = i
            elif c[i] <= c[ext_i] * (1 - th):
                piv.append((ext_i, i, float(c[ext_i]), "H"))
                trend, ext_i = -1, i
        else:
            if c[i] < c[ext_i]:
                ext_i = i
            elif c[i] >= c[ext_i] * (1 + th):
                piv.append((ext_i, i, float(c[ext_i]), "L"))
                trend, ext_i = 1, i
    return piv


def labels(c, piv):
    """Per bar: swing direction (+1/-1), remaining signed move to the swing's end,
    and the bar index at which that swing end became known (its confirm bar)."""
    n = len(c)
    d = np.full(n, np.nan)
    rem = np.full(n, np.nan)
    known = np.full(n, np.iinfo(np.int64).max, dtype=np.int64)
    for (a, _, pa, ka), (b, cb, pb, kb) in zip(piv, piv[1:]):
        sgn = 1.0 if kb == "H" else -1.0
        for i in range(a, b):
            d[i] = sgn
            rem[i] = pb / c[i] - 1
            known[i] = cb
    return d, rem, known


def zz_state(c, piv):
    """Causal zig-zag features: only pivots already confirmed at each bar."""
    n = len(c)
    since_bars = np.full(n, np.nan)
    since_ret = np.full(n, np.nan)
    last_size = np.full(n, np.nan)
    last_kind = np.zeros(n)
    j = 0
    conf = []
    for i in range(n):
        while j < len(piv) and piv[j][1] <= i:
            conf.append(piv[j])
            j += 1
        if conf:
            p = conf[-1]
            since_bars[i] = i - p[0]
            since_ret[i] = c[i] / p[2] - 1
            last_kind[i] = 1.0 if p[3] == "H" else -1.0
            if len(conf) >= 2:
                last_size[i] = p[2] / conf[-2][2] - 1
    return np.column_stack([since_bars, since_ret, last_size, last_kind])


def walk_forward(X, d, rem, known, t):
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

    p_up = np.full(len(t), np.nan)
    r_hat = np.full(len(t), np.nan)
    months = t // (30 * 86_400_000)
    first = t[0] + TRAIN_MIN_DAYS * 86_400_000
    idx_all = np.arange(len(t))
    for m in np.unique(months[t >= first]):
        test = np.flatnonzero(months == m)
        start = test[0]
        train = idx_all[(known < start) & np.isfinite(d)]          # only swings confirmed before this month
        if len(train) < 500:
            continue
        Xt = X[train]
        with np.errstate(all="ignore"):
            spread = np.nanmax(Xt, axis=0) - np.nanmin(Xt, axis=0)
        cols = np.flatnonzero((np.isfinite(Xt).mean(axis=0) > 0.05) & (np.nan_to_num(spread) > 0))
        clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=31,
                                             l2_regularization=1.0, min_samples_leaf=100, random_state=0)
        clf.fit(Xt[:, cols], (d[train] > 0).astype(int))
        reg = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=31,
                                            l2_regularization=1.0, min_samples_leaf=100, random_state=0,
                                            loss="absolute_error")
        reg.fit(Xt[:, cols], np.clip(rem[train], -0.6, 0.6))
        p_up[test] = clf.predict_proba(X[test][:, cols])[:, 1]
        r_hat[test] = reg.predict(X[test][:, cols])
    return p_up, r_hat


def positions(p_up, r_hat, th, k, allow_short):
    """The owner's rule: enter with conviction, hold while the move is expected to continue,
    exit when it is not, reverse when the other side qualifies."""
    rt = 2 * (FEE + SLIP)
    pos = np.zeros(len(p_up), int)
    cur = 0
    for i in range(len(p_up)):
        if not np.isfinite(p_up[i]):
            pos[i] = cur = 0
            continue
        long_in = p_up[i] > 0.5 + th and r_hat[i] > k * rt
        short_in = allow_short and p_up[i] < 0.5 - th and r_hat[i] < -k * rt
        if cur == 1:
            if short_in:
                cur = -1
            elif p_up[i] < 0.5 or r_hat[i] <= 0:          # the model no longer expects more upside: take it
                cur = 0
        elif cur == -1:
            if long_in:
                cur = 1
            elif p_up[i] > 0.5 or r_hat[i] >= 0:
                cur = 0
        else:
            cur = 1 if long_in else (-1 if short_in else 0)
        pos[i] = cur
    return pos


def run_symbol(sym, tf):
    raw = get_bars(sym, "1h", 1_500_000_000_000, None, "spot", refresh=False)
    b = resample(raw, tf)
    try:
        praw = get_bars(sym, "1h", 1_500_000_000_000, None, "perp", refresh=False)
        perp = resample(praw, tf)
    except Exception:  # noqa: BLE001
        perp = None
    fund = get_funding(sym, 1_500_000_000_000, None, refresh=False)
    X0, names = features(b, perp, fund)
    piv = zigzag(b.c, THRESH[tf])
    X = np.column_stack([X0, zz_state(b.c, piv)])
    d, rem, known = labels(b.c, piv)
    t0 = time.time()
    p_up, r_hat = walk_forward(X, d, rem, known, b.t)
    m = np.isfinite(p_up)
    lab = m & np.isfinite(d)
    r_next = np.full(len(b), np.nan)
    r_next[:-1] = b.c[1:] / b.c[:-1] - 1
    fnext = np.zeros(len(b))
    fnext[:-1] = funding_per_bar(b, fund)[1:]
    out = {"symbol": sym, "tf": tf, "bars": len(b), "swings": len(piv), "threshold_pct": 100 * THRESH[tf],
           "fit_seconds": round(time.time() - t0),
           "test_span": [datetime.fromtimestamp(x / 1000, timezone.utc).strftime("%Y-%m-%d") for x in (b.t[m][0], b.t[m][-1])],
           "direction_accuracy_pct": 100 * float(((p_up[lab] > 0.5) == (d[lab] > 0)).mean()),
           "remaining_move_corr": float(np.corrcoef(r_hat[lab], rem[lab])[0, 1]),
           "avg_swing_pct": float(np.mean([abs(b_[2] / a_[2] - 1) for a_, b_ in zip(piv, piv[1:])]) * 100)}
    tm = b.t[m]
    years = (tm[-1] - tm[0]) / (365 * 86_400_000)
    gross = float(np.nanprod(1 + r_next[m]))
    out["buy_hold_after_tax_cagr_pct"] = 100 * ((gross - 0.30 * max(gross - 1, 0)) ** (1 / years) - 1)
    res = {}
    for allow_short in (True, False):
        for th in (0.05, 0.10, 0.15):
            for k in (3, 6):
                pos = positions(p_up[m], r_hat[m], th, k, allow_short)
                s = simulate(pos, r_next[m], fnext[m] if allow_short else np.zeros(m.sum()), tm)
                s["in_market_pct"] = 100 * float((pos != 0).mean())
                s["trades_per_week"] = s["trades_per_day"] * 7
                res[f"{'longshort' if allow_short else 'longflat'} th={th} k={k}"] = s
    out["strategies"] = res
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", default="4h", choices=["4h", "1d"])
    a = ap.parse_args(argv)
    rows = [run_symbol(s, a.tf) for s in ("BTCUSDT", "ETHUSDT")]
    with open(os.path.join(HERE, f"swing_study_{a.tf}.json"), "w") as fh:
        json.dump(rows, fh, indent=1, default=float)
    for r in rows:
        print(f"\n=== {r['symbol']} {r['tf']}: {r['bars']:,} bars, {r['swings']} swings of >= {r['threshold_pct']:.0f}% "
              f"(average {r['avg_swing_pct']:.1f}%), test {r['test_span'][0]}..{r['test_span'][1]}")
        print(f"  swing direction right {r['direction_accuracy_pct']:.1f}% of bars; predicted vs actual remaining move "
              f"correlation {r['remaining_move_corr']:+.2f}")
        print(f"  buy and hold over the test span, after tax: {r['buy_hold_after_tax_cagr_pct']:+.1f}%/yr")
        for name, s in r["strategies"].items():
            print(f"  {name:24s} in market {s['in_market_pct']:5.1f}%, {s['trades_per_week']:4.1f} trades/wk | yearly "
                  f"before costs {s['gross_cagr_pct']:+7.1f}%, after costs {s['after_costs_cagr_pct']:+7.1f}%, "
                  f"after tax {s['after_tax_cagr_pct']:+7.1f}% | max DD {s['max_drawdown_pct']:.0f}%")


if __name__ == "__main__":
    main()
