"""Validation tools: look-ahead detector and walk-forward testing."""

import itertools

import numpy as np

from ..core import Signals
from .engine import run
from .metrics import compute_metrics


def _same(a, b):
    return bool(np.all((a == b) | (np.isnan(a) & np.isnan(b)))) if a.dtype.kind == "f" else bool(a == b)


def check_lookahead(make_signals, bars, checkpoints=25, warmup=None, seed=7):
    """Detect strategies that peek at the future.

    For random bars k, signals computed on the full series must equal signals
    computed on bars[:k+1] at index k. A strategy that uses future data gives
    different answers. Returns a list of offending bar indices (empty = clean).
    """
    full = make_signals(bars)
    n = len(bars)
    warmup = warmup if warmup is not None else min(300, n // 4)
    rng = np.random.default_rng(seed)
    ks = rng.choice(np.arange(warmup, n - 1), size=min(checkpoints, max(n - warmup - 1, 0)), replace=False)
    bad = []
    for k in sorted(int(x) for x in ks):
        cut = make_signals(bars.slice(0, k + 1))
        ok = (full.side[k] == cut.side[k])
        if ok and full.side[k] != 0:
            ok = all(_same(np.asarray(getattr(full, f)[k]), np.asarray(getattr(cut, f)[k]))
                     for f in ("stop_dist", "target_dist", "leverage", "trail"))
        if not ok:
            bad.append(k)
    return bad


def walk_forward(make_strategy, grid, bars, cfg, train_bars, test_bars, funding=None,
                 objective="sharpe", min_trades=10):
    """Rolling walk-forward.

    For each window: pick the best params on the train span, then trade the
    next test span with those params, untouched. Returns per-window results and
    the stitched out-of-sample metrics (windows compounded).

    make_strategy(**params) -> callable(bars) -> Signals
    grid: dict name -> list of values
    """
    names = list(grid)
    combos = [dict(zip(names, v)) for v in itertools.product(*(grid[k] for k in names))]
    n = len(bars)
    windows, a = [], 0
    while a + train_bars + test_bars <= n:
        sub_funding = funding
        best, best_score = None, -np.inf
        for p in combos:
            sub = bars.slice(a, a + train_bars)
            res = run(sub, make_strategy(**p)(sub), cfg, sub_funding)
            m = compute_metrics(res, sub)
            score = m.get(objective, -np.inf) if m.get("trades", 0) >= min_trades else -np.inf
            if score > best_score:
                best, best_score = p, score
        if best is None:
            best = combos[0]
        seg = bars.slice(a, a + train_bars + test_bars)
        res = run(seg, make_strategy(**best)(seg), cfg, sub_funding, start_index=train_bars)
        windows.append({"params": best, "train_score": float(best_score), "start_t": int(bars.t[a + train_bars]),
                        "metrics": compute_metrics(res, seg), "trades": res["trades"]})
        a += test_bars
    rets = [w["metrics"].get("return_pct", 0.0) / 100 for w in windows]
    total = float(np.prod([1 + r for r in rets]) - 1) if rets else 0.0
    all_trades = [t for w in windows for t in w["trades"]]
    return {
        "windows": windows,
        "oos_return_pct": 100 * total,
        "windows_positive_pct": 100 * float(np.mean([r > 0 for r in rets])) if rets else 0.0,
        "oos_trades": len(all_trades),
        "oos_expectancy_r": float(np.mean([t.r for t in all_trades])) if all_trades else 0.0,
    }
