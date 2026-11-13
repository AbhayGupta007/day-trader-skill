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
                   hold=False, short_ok=None, funding=None, perp_fee=0.0005):
    """opens/closes: (T, K) prices on a common daily grid. weights: (T, K) target
    weights decided at each day's close; sum of |weights| <= 1, the rest is cash.
    Positive = spot long. Negative = 1x perp short (margin = |weight| x equity),
    allowed only where short_ok[d, k] is True (the perp existed), paying perp fees,
    receiving (or paying) funding[d, k] (the day's summed rate) on its notional, and
    taxed on each closing gain. A short that loses its whole margin is liquidated.
    hold=True: buy and hold (longs only): no rebalancing as prices drift.
    Returns equity (T,), trades count, turnover, tax paid, fees paid."""
    T, K = closes.shape
    weights = np.asarray(weights, float)
    if (weights < 0).any() and short_ok is None:
        raise ValueError("negative weights (shorts) need short_ok: when did the perp exist?")
    if short_ok is None:
        short_ok = np.zeros((T, K), bool)
    funding = np.zeros((T, K)) if funding is None else np.nan_to_num(funding)
    s_qty, s_entry, s_margin = np.zeros(K), np.zeros(K), np.zeros(K)
    liquidations = 0
    units = np.zeros(K)
    cost = np.zeros(K)                 # average cost per unit
    cash = start_equity
    equity = np.empty(T)
    n_trades, turnover, tax_paid, fees_paid = 0, 0.0, 0.0, 0.0
    equity[0] = cash
    for d in range(1, T):
        w_all = weights[d - 1]
        w = np.maximum(w_all, 0.0)
        w_short = np.where(short_ok[d], np.maximum(-w_all, 0.0), 0.0)
        px = opens[d]
        value = cash + float(units @ px) + float((s_margin + s_qty * (s_entry - px)).sum())
        cur_w = units * px / value if value > 0 else np.zeros(K)
        if hold:
            entering = (units == 0) & (w > 0)
            exiting = (units > 0) & (w == 0)
            if not (entering.any() or exiting.any()):
                equity[d] = cash + float(units @ closes[d]) + float((s_margin + s_qty * (s_entry - closes[d])).sum())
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
        # ---- the short book (1x perp shorts)
        for k in range(K):
            cur = s_qty[k] * px[k] / value if value > 0 else 0.0
            tgt = w_short[k]
            if not (abs(tgt - cur) > band or (tgt == 0 and s_qty[k] > 0)):
                continue
            target_qty = tgt * value / px[k] if px[k] > 0 else 0.0
            if target_qty < s_qty[k]:                                     # cover (buy back)
                q = s_qty[k] - target_qty
                fill = px[k] * (1 + slip)
                f = q * fill * perp_fee
                part = s_margin[k] * q / s_qty[k]
                pnl = q * (s_entry[k] - fill) - f
                t = tax * pnl if pnl > 0 else 0.0
                cash += max(part + pnl, 0.0) - t
                tax_paid += t
                s_qty[k] -= q
                s_margin[k] -= part
                if s_qty[k] <= 1e-12:
                    s_qty[k], s_entry[k], s_margin[k] = 0.0, 0.0, 0.0
            else:                                                         # open or add to a short
                q = target_qty - s_qty[k]
                fill = px[k] * (1 - slip)
                margin = q * fill
                f = margin * perp_fee
                if margin + f > cash:
                    q = cash / (fill * (1 + perp_fee))
                    margin, f = q * fill, q * fill * perp_fee
                if q <= 0:
                    continue
                s_entry[k] = (s_entry[k] * s_qty[k] + fill * q) / (s_qty[k] + q)
                s_qty[k] += q
                s_margin[k] += margin
                cash -= margin + f
            fees_paid += f
            turnover += q * px[k]
            n_trades += 1
        # funding through the day (shorts receive positive funding), then liquidation check at the close
        cash += float((s_qty * closes[d] * funding[d]).sum())
        for k in range(K):
            if s_qty[k] > 0 and s_qty[k] * (closes[d][k] - s_entry[k]) >= s_margin[k]:
                s_qty[k], s_entry[k], s_margin[k] = 0.0, 0.0, 0.0             # margin gone
                liquidations += 1
        equity[d] = cash + float(units @ closes[d]) + float((s_margin + s_qty * (s_entry - closes[d])).sum())
    return {"equity": equity, "trades": n_trades, "turnover": turnover, "tax_paid": tax_paid, "fees_paid": fees_paid,
            "liquidations": liquidations}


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
