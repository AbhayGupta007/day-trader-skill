"""Run every strategy through walk-forward on every symbol/market/timeframe,
compare with the random-entry null, and decide idea -> candidate.

  python -m autotrader.research.leaderboard            # full run (parallel)
  python -m autotrader.research.leaderboard --quick    # BTC only, 1h, spot+perp
"""

import argparse
import json
import os
import time
from statistics import NormalDist
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

from .. import registry, results
from ..backtest import Config, Costs, walk_forward
from ..backtest.montecarlo import monte_carlo
from ..core import resample
from ..data import get_bars, get_funding
from ..strategies import GRIDS, META, REGISTRY

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "leaderboard.json")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
TAX = 0.30


def _job(strategy, symbol, market, tf):
    bars = get_bars(symbol, "1h", market=market, refresh=False)
    if tf != "1h":
        bars = resample(bars, tf)
    funding = get_funding(symbol, refresh=False) if market == "perp" else None
    cfg = Config(market=market, costs=Costs(fee_rate=0.0005 if market == "perp" else 0.001))
    per_year = bars.bars_per_year
    wf = walk_forward(REGISTRY[strategy], GRIDS[strategy], bars, cfg,
                      train_bars=int(1.5 * per_year), test_bars=int(0.5 * per_year),
                      funding=funding, min_trades=5)
    rs = [t.r for w in wf["windows"] for t in w["trades"]]
    # after tax, per window (each gain taxed, no loss offset), compounded
    at = 1.0
    for w in wf["windows"]:
        pnl = sum(t.pnl - TAX * max(t.pnl, 0.0) for t in w["trades"])
        at *= 1 + pnl / cfg.start_equity
    return {
        "strategy": strategy, "symbol": symbol, "market": market, "tf": tf,
        "oos_return_pct": wf["oos_return_pct"], "oos_after_tax_pct": 100 * (at - 1),
        "windows_positive_pct": wf["windows_positive_pct"], "trades": wf["oos_trades"],
        "expectancy_r": wf["oos_expectancy_r"], "r": rs,
        "params_chosen": [w["params"] for w in wf["windows"]],
    }


def lower_bound(r, alpha):
    """One-sided lower confidence bound of mean R (normal approximation; fine
    for the >= 30 trades we require)."""
    r = np.asarray(r, float)
    if len(r) < 30:
        return float("-inf")
    z = NormalDist().inv_cdf(1 - alpha)
    return float(r.mean() - z * r.std(ddof=1) / np.sqrt(len(r)))


def summarise(rows):
    groups = {}
    for x in rows:
        groups.setdefault((x["strategy"], x["market"], x["tf"]), []).append(x)
    n_tests = len([g for g in groups if g[0] != "random_entry"])
    alpha = 0.05 / max(n_tests, 1)            # Bonferroni: many strategies tried -> higher bar
    null = {}
    for (s, m, tf), xs in groups.items():
        if s == "random_entry":
            null[(m, tf)] = float(np.mean([r for x in xs for r in x["r"]])) if any(x["r"] for x in xs) else 0.0
    table = []
    for (s, m, tf), xs in groups.items():
        rs = [r for x in xs for r in x["r"]]
        mean_r = float(np.mean(rs)) if rs else 0.0
        lo = lower_bound(rs, alpha)
        pos_sym = sum(1 for x in xs if x["oos_after_tax_pct"] > 0)
        row = {
            "strategy": s, "family": META[s]["family"], "market": m, "tf": tf,
            "symbols": len(xs), "trades": len(rs), "expectancy_r": mean_r,
            "expectancy_r_lower_bound": lo, "null_expectancy_r": null.get((m, tf), 0.0),
            "symbols_positive_after_tax": pos_sym,
            "avg_oos_return_pct": float(np.mean([x["oos_return_pct"] for x in xs])),
            "avg_oos_after_tax_pct": float(np.mean([x["oos_after_tax_pct"] for x in xs])),
        }
        row["mc"] = monte_carlo(rs, runs=1000) if len(rs) >= 30 else None
        row["passes"] = bool(s != "random_entry" and len(rs) >= 100 and lo > 0
                             and mean_r > row["null_expectancy_r"] and pos_sym >= max(3, (len(xs) + 1) // 2))
        table.append(row)
    table.sort(key=lambda r: r["expectancy_r_lower_bound"], reverse=True)
    return {"alpha": alpha, "n_tests": n_tests, "table": table}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--quick", action="store_true")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--symbols", help="comma list (default: the 5 majors)")
    p.add_argument("--strategies", help="comma list (default: all)")
    p.add_argument("--markets", default="spot,perp")
    p.add_argument("--tfs", default="1h,4h")
    p.add_argument("--tag", help="write leaderboard_<tag>.json instead of the main leaderboard")
    a = p.parse_args(argv)
    symbols = ["BTCUSDT"] if a.quick else (a.symbols.split(",") if a.symbols else SYMBOLS)
    tfs = ["1h"] if a.quick else a.tfs.split(",")
    strategies = a.strategies.split(",") if a.strategies else list(REGISTRY)
    if "random_entry" not in strategies:
        strategies.append("random_entry")          # the null is always needed for comparison
    out_path = OUT if not a.tag else os.path.join(HERE, f"leaderboard_{a.tag}.json")
    jobs = [(s, sym, m, tf) for s in strategies for sym in symbols for m in a.markets.split(",") for tf in tfs]
    t0 = time.time()
    rows = []
    with ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(_job, *j): j for j in jobs}
        for k, f in enumerate(as_completed(futs), 1):
            j = futs[f]
            try:
                rows.append(f.result())
            except Exception as e:  # noqa: BLE001
                print(f"FAILED {j}: {e}")
            if k % 20 == 0 or k == len(jobs):
                print(f"{k}/{len(jobs)} done, {time.time() - t0:.0f}s", flush=True)
    summ = summarise(rows)
    with open(out_path, "w") as fh:
        json.dump({"generated": time.time(), "rows": [{k: v for k, v in r.items() if k != "r"} for r in rows],
                   **summ}, fh, indent=1, default=float)
    for r in summ["table"]:
        scope = f"{r['market']}:{r['tf']}"
        results.log_run("leaderboard", r["strategy"], GRIDS[r["strategy"]], r["market"], "MULTI", r["tf"], 0, 0,
                        {k: v for k, v in r.items() if k != "mc"})
        if r["passes"] and registry.get_state(r["strategy"], scope) == "idea":
            registry.transition(r["strategy"], "candidate", r, scope)
    print(f"\nalpha per test = {summ['alpha']:.5f} ({summ['n_tests']} tests)\n")
    hdr = f"{'strategy':20s} {'mkt':4s} {'tf':3s} {'trades':>6s} {'E[R]':>6s} {'E[R] lo':>8s} {'null':>6s} {'+sym':>4s} {'OOS%':>7s} {'afterTax%':>9s} pass"
    print(hdr)
    for r in summ["table"]:
        print(f"{r['strategy']:20s} {r['market']:4s} {r['tf']:3s} {r['trades']:6d} {r['expectancy_r']:6.2f} "
              f"{r['expectancy_r_lower_bound']:8.2f} {r['null_expectancy_r']:6.2f} {r['symbols_positive_after_tax']:4d} "
              f"{r['avg_oos_return_pct']:7.1f} {r['avg_oos_after_tax_pct']:9.1f} {'YES' if r['passes'] else '-'}")


if __name__ == "__main__":
    main()
