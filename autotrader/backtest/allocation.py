"""Allocation backtest: hold target weights in a set of coins, rebalance rarely.

For low-turnover strategies (regime switching, cross-sectional momentum).
  * Weights are decided on day d's close and traded at day d+1's open.
  * Every trade pays fees + slippage on the traded value.
  * India-style tax: each sale that realises a gain over the average cost pays
    `tax` on that gain immediately; losses give no credit.
  * Rebalances smaller than `band` (absolute weight change) are skipped, to
    avoid paying fees for noise.
"""

import numpy as np


def run_allocation(opens, closes, weights, start_equity=10_000.0, fee=0.001, slip=0.0005, tax=0.30, band=0.05,
                   hold=False):
    """opens/closes: (T, K) prices on a common daily grid. weights: (T, K) target
    weights decided at each day's close (row sums <= 1; the rest is cash).
    hold=True: buy and hold. Only the first entry and exits to zero trade; no
    rebalancing back to the target weights as prices drift.
    Returns equity (T,), trades count, turnover, tax paid, fees paid."""
    T, K = closes.shape
    units = np.zeros(K)
    cost = np.zeros(K)                 # average cost per unit
    cash = start_equity
    equity = np.empty(T)
    n_trades, turnover, tax_paid, fees_paid = 0, 0.0, 0.0, 0.0
    equity[0] = cash
    for d in range(1, T):
        w = weights[d - 1]
        px = opens[d]
        value = cash + float(units @ px)
        cur_w = units * px / value if value > 0 else np.zeros(K)
        if hold:
            entering = (units == 0) & (w > 0)
            exiting = (units > 0) & (w == 0)
            if not (entering.any() or exiting.any()):
                equity[d] = cash + float(units @ closes[d])
                continue
            w = np.where(entering | exiting, w, cur_w)            # leave existing holdings alone
        if np.any(np.abs(w - cur_w) > band) or (np.any((w == 0) & (units > 0))):
            target_units = np.where(px > 0, w * value / px, 0.0)
            # sells first (they free cash), then buys
            for k in np.argsort(target_units - units):
                delta = target_units[k] - units[k]
                if abs(delta) * px[k] < 1e-9:
                    continue
                if w[k] != 0 and abs(w[k] - cur_w[k]) <= band and not (w[k] == 0 and units[k] > 0):
                    continue
                if delta < 0:
                    q = -delta
                    fill = px[k] * (1 - slip)
                    proceeds = q * fill
                    f = proceeds * fee
                    gain = q * (fill - cost[k]) - f
                    t = tax * gain if gain > 0 else 0.0
                    cash += proceeds - f - t
                    units[k] -= q
                    if units[k] <= 1e-12:
                        units[k], cost[k] = 0.0, 0.0
                    tax_paid += t
                else:
                    fill = px[k] * (1 + slip)
                    spend = delta * fill
                    f = spend * fee
                    if spend + f > cash:                     # never borrow
                        delta = cash / (fill * (1 + fee))
                        spend, f = delta * fill, delta * fill * fee
                    if delta <= 0:
                        continue
                    cost[k] = (cost[k] * units[k] + spend + f) / (units[k] + delta)
                    units[k] += delta
                    cash -= spend + f
                fees_paid += f
                turnover += abs(delta) * px[k]
                n_trades += 1
        equity[d] = cash + float(units @ closes[d])
    return {"equity": equity, "trades": n_trades, "turnover": turnover, "tax_paid": tax_paid, "fees_paid": fees_paid}


def stats(equity, days_per_year=365):
    years = (len(equity) - 1) / days_per_year
    r = np.diff(equity) / equity[:-1]
    peak = np.maximum.accumulate(equity)
    return {
        "return_pct": 100 * (equity[-1] / equity[0] - 1),
        "cagr_pct": 100 * ((equity[-1] / equity[0]) ** (1 / years) - 1) if equity[-1] > 0 else -100.0,
        "max_drawdown_pct": 100 * float(((equity - peak) / peak).min()),
        "sharpe": float(r.mean() / r.std() * np.sqrt(days_per_year)) if r.std() > 0 else 0.0,
    }
