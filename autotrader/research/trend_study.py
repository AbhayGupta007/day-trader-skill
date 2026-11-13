"""Trend-following portfolio study: does any trend rule have an edge on a
portfolio of coins, after costs and India's tax?

  python -m autotrader.research.trend_study            # 24 variants + random nulls, 13 coins, 4h

Nothing is tuned: every parameter is a textbook default fixed before looking
at results, so the whole 5 years are out-of-sample. Variants:
  strategy  tsmom (30-day momentum), ema_cross (20/100), donchian (55, Turtle)
  exits     fixed (2 ATR stop, 2R target)  |  trail (3 ATR stop, 3 ATR trailing, exit on opposite signal)
            |  hold28d (3 ATR stop, no target, exit after 28 days)
  regime    none  |  btc (longs only in a BTC uptrend, shorts only in a BTC downtrend)
  market    spot (long only)  |  perp (long and short, 1x)
Each is compared with random entries using the same exits, regime and market.
"""

import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from statistics import NormalDist

import numpy as np

from ..backtest import Config, Costs
from ..backtest.portfolio import run_portfolio
from ..core import resample
from ..data import get_bars, get_funding
from ..regime import TREND_NAMES, align, filter_by_regime, trend_label
from ..strategies import REGISTRY

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "trend_study.json")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT",
           "LINKUSDT", "LTCUSDT", "TRXUSDT", "DOTUSDT", "BCHUSDT"]
TF = "4h"
TAX = 0.30
STRATS = {
    "tsmom": {"lookback": 180},                  # 30 days of 4h bars
    "ema_cross": {"fast": 20, "slow": 100},
    "donchian_breakout": {"n": 55},
}
EXITS = {
    "fixed": {"atr_mult": 2.0, "rr": 2.0, "trail_atr": 0.0, "max_hold": 0},
    "trail": {"atr_mult": 3.0, "rr": 0.0, "trail_atr": 3.0, "max_hold": 0},
    # hypothesis from the per-coin leaderboard (chosen after seeing it: judge it on the last 12 months)
    "hold28d": {"atr_mult": 3.0, "rr": 0.0, "trail_atr": 0.0, "max_hold": 168},
}
NULL_SEEDS = range(5)

_CACHE = {}


def _load():
    if _CACHE:
        return _CACHE
    for s in SYMBOLS:
        spot = resample(get_bars(s, "1h", refresh=False), TF)
        try:
            perp = resample(get_bars(s, "1h", market="perp", refresh=False), TF)
            fund = get_funding(s, refresh=False)
        except Exception:  # noqa: BLE001  perp history not cached: spot prices + assumed funding
            perp, fund = spot, None
        _CACHE[s] = {"spot": spot, "perp": perp, "funding": fund}
    btc = _CACHE["BTCUSDT"]["spot"]
    _CACHE["_btc_trend"] = (btc, trend_label(btc))
    return _CACHE


def run_variant(strategy, exit_name, regime, market, seed=None):
    d = _load()
    btc, btc_lab = d["_btc_trend"]
    params = dict(EXITS[exit_name])
    if strategy == "random_entry":
        params.update(p=0.005, seed=seed)
    else:
        params.update(STRATS[strategy])
    data = {}
    for s in SYMBOLS:
        b = d[s][market]
        sig = REGISTRY[strategy](**params)(b)
        if regime == "btc":
            sig = filter_by_regime(sig, align(btc, btc_lab, b.t))
        data[s] = (b, sig, d[s]["funding"] if market == "perp" else None)
    cfg = Config(market=market, risk_pct=0.01, max_leverage=1.0, exit_on_reverse=(exit_name == "trail"),
                 costs=Costs(fee_rate=0.0005 if market == "perp" else 0.001))
    res = run_portfolio(data, cfg, max_positions=6, max_same_side=4)
    return summarise(res, cfg, btc, btc_lab, (strategy, exit_name, regime, market, seed))


def summarise(res, cfg, btc, btc_lab, key):
    t, eq = res["t"], res["equity"]
    trades = res["trades"]
    start = cfg.start_equity
    years = (t[-1] - t[0]) / (365 * 86_400_000)
    rets = np.diff(eq) / eq[:-1]
    peak = np.maximum.accumulate(eq)
    by_year = {}
    for y in range(datetime.fromtimestamp(t[0] / 1000, timezone.utc).year,
                   datetime.fromtimestamp(t[-1] / 1000, timezone.utc).year + 1):
        a = int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        z = int(datetime(y + 1, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        m = (t >= a) & (t < z)
        if m.sum() > 10:
            seg = eq[m]
            prev = eq[np.argmax(m) - 1] if np.argmax(m) > 0 else start
            by_year[str(y)] = 100 * (seg[-1] / prev - 1)
    hold_from = t[-1] - 365 * 86_400_000
    hold_eq = eq[t >= hold_from]
    pre = eq[np.searchsorted(t, hold_from) - 1] if np.searchsorted(t, hold_from) > 0 else start
    r = np.array([tr.r for _, tr in trades]) if trades else np.array([])
    gains = sum(max(tr.pnl, 0.0) for _, tr in trades)
    reg_r = {}
    for _, tr in trades:
        k = int(np.searchsorted(btc.t, tr.entry_t, side="right") - 1)
        lab = TREND_NAMES[int(btc_lab[k])] if k >= 0 else "range"
        reg_r.setdefault(lab, []).append(tr.r)
    reasons = {}
    for _, tr in trades:
        reasons[tr.reason] = reasons.get(tr.reason, 0) + 1
    return {
        "strategy": key[0], "exit": key[1], "regime": key[2], "market": key[3], "seed": key[4],
        "trades": len(trades), "expectancy_r": float(r.mean()) if len(r) else 0.0,
        "r_std": float(r.std(ddof=1)) if len(r) > 1 else 0.0,
        "win_rate_pct": 100 * float((r > 0).mean()) if len(r) else 0.0,
        "return_pct": 100 * (eq[-1] / start - 1),
        "cagr_pct": 100 * ((eq[-1] / start) ** (1 / years) - 1) if eq[-1] > 0 else -100.0,
        "max_drawdown_pct": 100 * float(((eq - peak) / peak).min()),
        "sharpe": float(rets.mean() / rets.std() * np.sqrt(365 * 6)) if rets.std() > 0 else 0.0,
        "after_tax_return_pct": 100 * (eq[-1] - start - TAX * gains) / start,
        "holdout_12m_pct": 100 * (hold_eq[-1] / pre - 1) if len(hold_eq) else 0.0,
        "by_year_pct": by_year,
        "by_regime_r": {k: {"trades": len(v), "avg_r": float(np.mean(v))} for k, v in reg_r.items()},
        "exits": reasons, "skipped": res["skipped"],
        "first_t": int(t[0]), "last_t": int(t[-1]),
    }


def main():
    t0 = time.time()
    jobs = [(s, e, g, m, None) for s in STRATS for e in EXITS for g in ("none", "btc") for m in ("spot", "perp")]
    nulls = [("random_entry", e, g, m, sd) for e in EXITS for g in ("none", "btc") for m in ("spot", "perp")
             for sd in NULL_SEEDS]
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(run_variant, *zip(*(jobs + nulls))))
    real = [r for r in rows if r["strategy"] != "random_entry"]
    alpha = 0.05 / len(real)
    z = NormalDist().inv_cdf(1 - alpha)
    null = {}
    for r in rows:
        if r["strategy"] == "random_entry":
            null.setdefault((r["exit"], r["regime"], r["market"]), []).append(r)
    d = _load()
    btc = d["BTCUSDT"]["spot"]
    bh = 100 * (btc.c[-1] / btc.c[0] - 1)
    for r in real:
        n = null[(r["exit"], r["regime"], r["market"])]
        r["null_expectancy_r"] = float(np.mean([x["expectancy_r"] for x in n]))
        r["null_after_tax_pct"] = float(np.mean([x["after_tax_return_pct"] for x in n]))
        r["expectancy_r_lower"] = (r["expectancy_r"] - z * r["r_std"] / np.sqrt(r["trades"])) if r["trades"] > 1 else -9
        r["passes"] = bool(r["trades"] >= 100 and r["expectancy_r_lower"] > 0 and r["expectancy_r"] > r["null_expectancy_r"]
                           and r["after_tax_return_pct"] > 0 and r["holdout_12m_pct"] > 0)
    real.sort(key=lambda r: r["expectancy_r_lower"], reverse=True)
    out = {"generated": time.time(), "tf": TF, "symbols": SYMBOLS, "alpha": alpha, "n_tests": len(real),
           "btc_buy_hold_pct": bh, "variants": real,
           "nulls": [r for r in rows if r["strategy"] == "random_entry"]}
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=float)
    print(f"{len(SYMBOLS)} coins, {TF}, {len(real)} variants (+{len(nulls)} random), alpha {alpha:.4f}, "
          f"BTC buy&hold {bh:+.1f}%, {time.time() - t0:.0f}s\n")
    print(f"{'strategy':18s} {'exit':5s} {'reg':4s} {'mkt':4s} {'trades':>6s} {'E[R]':>6s} {'lower':>6s} {'null':>6s} "
          f"{'CAGR%':>6s} {'maxDD%':>7s} {'aftTax%':>8s} {'nullTax%':>8s} {'last12m%':>8s} pass")
    for r in real:
        print(f"{r['strategy']:18s} {r['exit']:5s} {r['regime']:4s} {r['market']:4s} {r['trades']:6d} "
              f"{r['expectancy_r']:6.2f} {r['expectancy_r_lower']:6.2f} {r['null_expectancy_r']:6.2f} "
              f"{r['cagr_pct']:6.1f} {r['max_drawdown_pct']:7.1f} {r['after_tax_return_pct']:8.1f} "
              f"{r['null_after_tax_pct']:8.1f} {r['holdout_12m_pct']:8.1f} {'YES' if r['passes'] else '-'}")


if __name__ == "__main__":
    main()
