"""Performance metrics, pre-tax and India-style after-tax."""

import numpy as np

INDIA_VDA_TAX = 0.30   # flat tax on each gain; losses cannot offset gains (verify with a CA)


def after_tax_pnl(trades, tax=INDIA_VDA_TAX):
    """Each winning trade is taxed; losing trades give no relief."""
    return float(sum(t.pnl - tax * max(t.pnl, 0.0) for t in trades))


def compute_metrics(res, bars, tax=INDIA_VDA_TAX):
    eq = res["equity"][res["start_index"]:]
    trades = res["trades"]
    start = res["cfg"].start_equity
    out = {"trades": len(trades)}
    if len(eq) < 2:
        return out
    years = max(len(eq) / bars.bars_per_year, 1e-9)
    final = float(eq[-1])
    out["return_pct"] = 100 * (final / start - 1)
    out["cagr_pct"] = 100 * ((final / start) ** (1 / years) - 1) if final > 0 else -100.0
    rets = np.diff(eq) / np.where(eq[:-1] != 0, eq[:-1], np.nan)
    rets = rets[np.isfinite(rets)]
    sd = rets.std()
    out["sharpe"] = float(rets.mean() / sd * np.sqrt(bars.bars_per_year)) if sd > 0 else 0.0
    dd = rets[rets < 0]
    dsd = np.sqrt((dd ** 2).mean()) if len(dd) else 0.0
    out["sortino"] = float(rets.mean() / dsd * np.sqrt(bars.bars_per_year)) if dsd > 0 else 0.0
    peak = np.maximum.accumulate(eq)
    mdd = float(((eq - peak) / peak).min())
    out["max_drawdown_pct"] = 100 * mdd
    out["calmar"] = float(out["cagr_pct"] / abs(100 * mdd)) if mdd < 0 else 0.0
    if trades:
        pnl = np.array([t.pnl for t in trades])
        r = np.array([t.r for t in trades])
        wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
        out["win_rate_pct"] = 100 * float((pnl > 0).mean())
        out["profit_factor"] = float(wins.sum() / -losses.sum()) if losses.sum() < 0 else float("inf")
        out["expectancy_r"] = float(r.mean())
        out["avg_hold_bars"] = float(np.mean([t.exit_i - t.entry_i + 1 for t in trades]))
        out["exposure_pct"] = 100 * float(sum(t.exit_i - t.entry_i + 1 for t in trades) / len(eq))
        out["fees_paid"] = float(sum(t.fees for t in trades))
        out["funding_paid"] = float(sum(t.funding for t in trades))
        out["long_trades"] = int(sum(1 for t in trades if t.side > 0))
        out["short_trades"] = int(sum(1 for t in trades if t.side < 0))
        at = after_tax_pnl(trades, tax)
        out["after_tax_return_pct"] = 100 * at / start
        out["tax_drag_pct"] = out["return_pct"] - out["after_tax_return_pct"]
    return out
