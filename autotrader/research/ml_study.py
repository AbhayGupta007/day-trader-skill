"""Machine-learning experiment: can a trained model predict the next candle well
enough to trade both directions (long when it says up, flip short when it says
down) profitably after fees, funding and India's per-trade tax?

  python -m autotrader.research.ml_study --tf 1h
  python -m autotrader.research.ml_study --tf 15m

For BTC and ETH:
  * ~45 features per bar, all causal: returns over several lookbacks, RSI, MACD,
    ATR, Bollinger z, distance to EMAs, ADX, volume surprise, candle shape, the
    11 candlestick and 4 chart patterns, hour and weekday, BTC trend regime,
    perp funding and premium (from 2019, when perps exist).
  * target: does the next candle close higher?
  * walk-forward: retrain every month on everything before it, predict the
    next month only (never seen in training).
  * models: gradient-boosted trees, and logistic regression as a baseline.
  * strategy: position +1 / -1 from the prediction (always in, flipping), or
    only when the model is confident (|p - 0.5| > threshold), else flat.
    Costs: 0.05% taker fee + 0.02% slippage per side (a flip pays both sides),
    real funding while in a position, 30% tax on each winning trade.
  * breakeven: a synthetic predictor that is right q% of the time, traded the
    same way: how accurate must a model be to make money here?
"""

import argparse
import json
import os
import time
from datetime import datetime, timezone

import numpy as np

from .. import indicators as ind
from ..core import resample
from ..data import get_bars, get_funding
from ..patterns import CANDLES, CHART_PATTERNS
from ..regime import trend_label

HERE = os.path.dirname(os.path.abspath(__file__))
FEE, SLIP, TAX = 0.0005, 0.0002, 0.30
TRAIN_MIN_DAYS = 730


def features(b, perp=None, fund=None, btc_trend=None):
    c, o, h, l, v = b.c, b.o, b.h, b.l, b.v
    n = len(c)
    F = {}
    lc = np.log(c)
    for k in (1, 2, 4, 8, 24, 72):
        r = np.full(n, np.nan)
        r[k:] = lc[k:] - lc[:-k]
        F[f"ret_{k}"] = r
    F["rsi14"] = ind.rsi(c, 14) / 100 - 0.5
    F["rsi2"] = ind.rsi(c, 2) / 100 - 0.5
    F["macd_h"] = ind.macd(c)[2] / c
    a = ind.atr(h, l, c, 14)
    F["atr_pct"] = a / c
    F["bb_z"] = ind.zscore(c, 20)
    for p in (20, 50, 200):
        F[f"dist_ema{p}"] = c / ind.ema(c, p) - 1
    adx, pdi, mdi = ind.adx(h, l, c, 14)
    F["adx"] = adx / 100
    F["di_diff"] = (pdi - mdi) / 100
    F["vol_z"] = ind.zscore(np.log(np.maximum(v, 1e-9)), 48)
    rng = np.maximum(h - l, 1e-12)
    F["range_pct"] = (h - l) / c
    F["body"] = (c - o) / rng
    F["upper_wick"] = (h - np.maximum(o, c)) / rng
    F["lower_wick"] = (np.minimum(o, c) - l) / rng
    for name, (fn, _) in CANDLES.items():
        F[f"cdl_{name}"] = fn(o, h, l, c).astype(float)
    for name, det in CHART_PATTERNS.items():
        hits = det(h, l, c, a) if name == "flag" else det(h, l, c)
        F[f"pat_{name}"] = hits.side.astype(float)
    hours = (b.t // 3_600_000) % 24
    dows = (b.t // 86_400_000 + 4) % 7
    F["hour_sin"], F["hour_cos"] = np.sin(2 * np.pi * hours / 24), np.cos(2 * np.pi * hours / 24)
    F["dow_sin"], F["dow_cos"] = np.sin(2 * np.pi * dows / 7), np.cos(2 * np.pi * dows / 7)
    F["trend"] = trend_label(b).astype(float)
    if btc_trend is not None:
        F["btc_trend"] = btc_trend.astype(float)
    if perp is not None:
        pc = dict(zip(perp.t.tolist(), perp.c))
        F["basis"] = np.array([pc.get(int(t), np.nan) / cc - 1 for t, cc in zip(b.t, c)])
    if fund is not None:
        ft, fr = fund
        idx = np.searchsorted(ft, b.t + b.interval_ms, side="right") - 1      # last funding known at the bar's close
        f = np.where(idx >= 0, fr[np.clip(idx, 0, None)], np.nan)
        f[b.t + b.interval_ms < ft[0]] = np.nan
        F["funding"] = f
    names = sorted(F)
    return np.column_stack([F[k] for k in names]), names


def funding_per_bar(b, fund):
    """Sum of funding rates whose time falls inside each bar's holding period (t+1 bar)."""
    out = np.zeros(len(b))
    if fund is None:
        return out
    ft, fr = fund
    step = b.interval_ms
    idx = np.searchsorted(b.t, ft, side="right") - 1          # bar during which each funding happens
    for i, r in zip(idx, fr):
        if 0 <= i < len(b):
            out[i] += r
    return out


def walk_forward(X, y, t, model_name):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    p = np.full(len(y), np.nan)
    months = (t // (30 * 86_400_000))
    first_test = t[0] + TRAIN_MIN_DAYS * 86_400_000
    for m in np.unique(months[t >= first_test]):
        test = np.flatnonzero(months == m)
        train = np.flatnonzero(t < t[test[0]] - 86_400_000)            # one-day gap: no overlap with the target
        train = train[np.isfinite(y[train])]
        if len(train) < 1000:
            continue
        Xt = X[train]
        with np.errstate(all="ignore"):
            spread = np.nanmax(Xt, axis=0) - np.nanmin(Xt, axis=0)
        # features that existed and varied in this window (empty or constant columns break the binning)
        cols = np.flatnonzero((np.isfinite(Xt).mean(axis=0) > 0.05) & (np.nan_to_num(spread) > 0))
        Xw = X[:, cols]
        if model_name == "gbm":
            mdl = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=31,
                                                 l2_regularization=1.0, min_samples_leaf=200, random_state=0)
            mdl.fit(Xw[train], y[train])
            p[test] = mdl.predict_proba(Xw[test])[:, 1]
        else:
            Xf = np.nan_to_num(Xw)
            mdl = make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=500))
            mdl.fit(Xf[train], y[train])
            p[test] = mdl.predict_proba(Xf[test])[:, 1]
    return p


def simulate(pos, r_next, fund_next, t):
    """pos[i] in {-1, 0, 1} is held from bar i's close to bar i+1's close.
    Returns equity curves before costs, after costs, after costs and tax, and trade count."""
    n = len(pos)
    eq_g = eq_c = eq_t = 1.0
    curve = np.empty(n)
    cur, trades = 0, 0
    trade_start_eq = None
    for i in range(n):
        new = int(pos[i])
        if new != cur:
            if cur != 0:                                                # closing a trade: tax on its gain
                gain = eq_t - trade_start_eq
                if gain > 0:
                    eq_t -= TAX * gain
                trades += 1
            cost = abs(new - cur) * (FEE + SLIP)
            eq_c *= 1 - cost
            eq_t *= 1 - cost
            trade_start_eq = eq_t if new != 0 else None
            cur = new
        if cur != 0 and np.isfinite(r_next[i]):
            g = cur * r_next[i]
            fcost = cur * fund_next[i]                                  # longs pay positive funding
            eq_g *= 1 + g
            eq_c *= 1 + g - fcost
            eq_t *= 1 + g - fcost
        curve[i] = eq_t
    if cur != 0 and trade_start_eq is not None and eq_t > trade_start_eq:
        eq_t -= TAX * (eq_t - trade_start_eq)
    years = (t[-1] - t[0]) / (365 * 86_400_000)
    cagr = lambda e: 100 * (e ** (1 / years) - 1) if e > 0 else -100.0  # noqa: E731
    peak = np.maximum.accumulate(curve)
    return {"trades": trades, "gross_cagr_pct": cagr(eq_g), "after_costs_cagr_pct": cagr(eq_c),
            "after_tax_cagr_pct": cagr(eq_t), "max_drawdown_pct": float(100 * ((curve - peak) / peak).min()),
            "trades_per_day": trades / max(years * 365, 1e-9)}


def run_symbol(sym, tf, btc_trend_full=None):
    raw = get_bars(sym, tf if tf != "1h" else "1h", 1_500_000_000_000 if tf == "1h" else None, None, "spot", refresh=False)
    b = raw
    try:
        perp = get_bars(sym, tf, 1_500_000_000_000 if tf == "1h" else None, None, "perp", refresh=False)
    except Exception:  # noqa: BLE001
        perp = None
    if perp is not None and tf != "1h":
        perp = None if len(perp) < 1000 else perp
    try:
        fund = get_funding(sym, 1_500_000_000_000, None, refresh=False)
    except Exception:  # noqa: BLE001
        fund = None
    X, names = features(b, perp, fund)
    r_next = np.full(len(b), np.nan)
    r_next[:-1] = b.c[1:] / b.c[:-1] - 1
    y = np.where(np.isfinite(r_next), (r_next > 0).astype(float), np.nan)
    fnext = np.zeros(len(b))
    fnext[:-1] = funding_per_bar(b, fund)[1:]
    out = {"symbol": sym, "tf": tf, "bars": len(b), "features": len(names)}
    for model in ("gbm", "logit"):
        t0 = time.time()
        p = walk_forward(X, y, b.t, model)
        m = np.isfinite(p) & np.isfinite(y)
        res = {"test_bars": int(m.sum()), "accuracy_pct": 100 * float(((p[m] > 0.5) == (y[m] == 1)).mean()),
               "fit_seconds": round(time.time() - t0)}
        tm = b.t[m]
        res["test_span"] = [datetime.fromtimestamp(x / 1000, timezone.utc).strftime("%Y-%m-%d") for x in (tm[0], tm[-1])]
        strategies = {}
        for th in (0.0, 0.02, 0.05, 0.08):
            pp = p[m]
            pos = np.where(pp > 0.5 + th, 1, np.where(pp < 0.5 - th, -1, 0)) if th else np.where(pp > 0.5, 1, -1)
            conf = pos != 0
            acc = 100 * float(((pos[conf] > 0) == (y[m][conf] == 1)).mean()) if conf.any() else None
            s = simulate(pos, r_next[m], fnext[m], tm)
            s.update(threshold=th, in_market_pct=100 * float(conf.mean()), accuracy_when_trading_pct=acc)
            strategies[str(th)] = s
        res["strategies"] = strategies
        out[model] = res
    # buy and hold over the same test span, after tax at the end
    m = np.isfinite(r_next) & (b.t >= b.t[0] + TRAIN_MIN_DAYS * 86_400_000)
    tm = b.t[m]
    years = (tm[-1] - tm[0]) / (365 * 86_400_000)
    gross = float(np.prod(1 + r_next[m]))
    after = gross - TAX * max(gross - 1, 0)
    out["buy_hold_after_tax_cagr_pct"] = 100 * (after ** (1 / years) - 1)
    # breakeven: a synthetic predictor right q% of the time, always in, flipping
    rng = np.random.default_rng(1)
    be = {}
    rr = r_next[m]
    truth = np.where(rr > 0, 1, -1)
    for q in (0.50, 0.52, 0.54, 0.56, 0.58, 0.60, 0.62, 0.65, 0.70):
        vals = []
        for _ in range(3):
            right = rng.random(len(rr)) < q
            pos = np.where(right, truth, -truth)
            vals.append(simulate(pos, rr, fnext[m], tm)["after_tax_cagr_pct"])
        be[f"{q:.2f}"] = float(np.median(vals))
    out["synthetic_accuracy_after_tax_cagr"] = be
    return out


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--tf", default="1h", choices=["15m", "1h"])
    p.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    a = p.parse_args(argv)
    t0 = time.time()
    rows = [run_symbol(s, a.tf) for s in a.symbols.split(",")]
    path = os.path.join(HERE, f"ml_study_{a.tf}.json")
    with open(path, "w") as fh:
        json.dump(rows, fh, indent=1, default=float)
    for r in rows:
        print(f"\n=== {r['symbol']} {r['tf']}: {r['bars']:,} bars, {r['features']} features "
              f"(test {r['gbm']['test_span'][0]} to {r['gbm']['test_span'][1]}), {time.time() - t0:.0f}s")
        print(f"buy and hold over the test span, after tax: {r['buy_hold_after_tax_cagr_pct']:+.1f}%/yr")
        for model in ("gbm", "logit"):
            m = r[model]
            print(f"  {model}: out-of-sample accuracy {m['accuracy_pct']:.2f}% on {m['test_bars']:,} bars")
            for th, s in m["strategies"].items():
                acc = f"{s['accuracy_when_trading_pct']:.2f}%" if s["accuracy_when_trading_pct"] is not None else "n/a"
                print(f"    threshold {th:4s}: in market {s['in_market_pct']:5.1f}%, right {acc}, "
                      f"{s['trades_per_day']:5.1f} trades/day | yearly: before costs {s['gross_cagr_pct']:+8.1f}%, "
                      f"after costs {s['after_costs_cagr_pct']:+8.1f}%, after tax {s['after_tax_cagr_pct']:+8.1f}%, "
                      f"max DD {s['max_drawdown_pct']:.0f}%")
        print("  a predictor that is right q% of the time (always in, flipping), yearly after costs and tax:")
        print("    " + "  ".join(f"{q}: {v:+.0f}%" for q, v in r["synthetic_accuracy_after_tax_cagr"].items()))


if __name__ == "__main__":
    main()
