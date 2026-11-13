"""Monte Carlo on a trade list. Port of trader-timemachine's idea: one history
is one draw of luck; replay the same trades in thousands of random orders (and
with resampling) to see the range of outcomes, not just the one that happened.
"""

import numpy as np


def monte_carlo(r_multiples, risk_pct=0.01, runs=10_000, seed=19, ruin_dd=0.5):
    """Bootstrap R-multiples into equity paths with fixed-fractional sizing.

    Returns percentiles of final return and max drawdown, and the probability
    of a drawdown worse than `ruin_dd` (default 50%).
    """
    r = np.asarray(r_multiples, float)
    r = r[np.isfinite(r)]
    if len(r) < 5:
        return {"runs": 0, "note": "too few trades for Monte Carlo"}
    rng = np.random.default_rng(seed)
    draws = r[rng.integers(0, len(r), size=(runs, len(r)))]
    growth = 1.0 + risk_pct * draws
    growth = np.maximum(growth, 0.0)
    eq = np.cumprod(growth, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.ones((runs, 1)), eq], axis=1), axis=1)[:, 1:]
    dd = (eq / peak - 1).min(axis=1)
    final = eq[:, -1] - 1
    pct = lambda a, q: float(np.percentile(a, q))  # noqa: E731
    return {
        "runs": runs, "trades": int(len(r)),
        "final_return_pct": {"p5": 100 * pct(final, 5), "p50": 100 * pct(final, 50), "p95": 100 * pct(final, 95)},
        "max_drawdown_pct": {"p5": 100 * pct(dd, 5), "p50": 100 * pct(dd, 50), "p95": 100 * pct(dd, 95)},
        "prob_loss_pct": 100 * float((final < 0).mean()),
        "prob_ruin_pct": 100 * float((dd <= -ruin_dd).mean()),
    }
