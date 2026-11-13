"""Bar-by-bar backtest engine for spot (long only) and perps (long/short).

Honesty rules baked in:
  * A signal made on bar i's close is filled at bar i+1's OPEN, never earlier.
  * Fees and slippage on every fill; slippage grows with the fill bar's range.
  * Stop and target are checked against bar high/low. If both could have been
    hit inside one bar, the STOP is assumed to hit first (pessimistic).
  * Gaps through a stop fill at the open, not at the stop price.
  * Perps: funding is charged while holding; the guard rejects trades whose stop
    is not safely inside the liquidation price; losses are capped at the margin.
  * One position at a time per run (portfolio handling comes with the live loop).
"""

from dataclasses import dataclass, field

import numpy as np

FUNDING_PERIOD_MS = 8 * 3_600_000


@dataclass
class Costs:
    fee_rate: float = 0.001        # per fill, fraction of notional (spot 0.10%; perp taker ~0.05%)
    slip_bps: float = 2.0          # fixed slippage per fill, basis points
    vol_slip_k: float = 0.10       # plus this fraction of the fill bar's (high-low)/open range
    assumed_funding: float = 0.0001  # per 8h, used only if no funding history is given


@dataclass
class Config:
    market: str = "spot"           # "spot" (long only, 1x) or "perp" (long/short, leverage)
    start_equity: float = 10_000.0
    risk_pct: float = 0.01         # equity risked per trade at the stop
    max_leverage: float = 3.0      # hard ceiling (perp only)
    liq_safety: float = 0.5        # stop must be within this fraction of the liquidation distance
    maint_margin: float = 0.005
    min_notional: float = 10.0
    costs: Costs = field(default_factory=Costs)


@dataclass
class Trade:
    side: int
    entry_i: int
    exit_i: int
    entry_t: int
    exit_t: int
    entry: float
    exit: float
    qty: float
    leverage: float
    pnl: float            # net of fees and funding
    fees: float
    funding: float
    r: float              # pnl / amount risked at the stop
    reason: str           # stop | target | time | end | liquidated


def _slip(price, side_buy, bar_o, bar_h, bar_l, costs):
    rng = (bar_h - bar_l) / bar_o if bar_o > 0 else 0.0
    frac = costs.slip_bps / 1e4 + costs.vol_slip_k * rng
    return price * (1 + frac) if side_buy else price * (1 - frac)


def _funding_paid(side, notional, entry_t, exit_t, ft, fr, costs):
    if ft is not None and len(ft):
        a = np.searchsorted(ft, entry_t, side="right")
        b = np.searchsorted(ft, exit_t, side="right")
        total_rate = float(fr[a:b].sum())
    else:
        total_rate = costs.assumed_funding * (exit_t // FUNDING_PERIOD_MS - entry_t // FUNDING_PERIOD_MS)
    return side * notional * total_rate      # long pays when rate > 0, short receives


def run(bars, sig, cfg=None, funding=None, start_index=0, end_index=None):
    """Run signals over bars. Returns dict(trades, equity, skipped, cfg).

    `start_index`/`end_index` restrict where entries may occur (used by
    walk-forward so the warm-up history is visible but not traded).
    """
    cfg = cfg or Config()
    n = len(bars) if end_index is None else min(end_index, len(bars))
    o, h, l, c, t = bars.o, bars.h, bars.l, bars.c, bars.t
    ft, fr = funding if funding is not None else (None, None)
    perp = cfg.market == "perp"
    eq = cfg.start_equity
    equity = np.full(n, np.nan)
    trades, skipped = [], {"short_on_spot": 0, "liq_guard": 0, "too_small": 0, "bad_stop": 0}
    pos = None

    for i in range(start_index, n):
        # 1. entry at this bar's open from the previous bar's signal
        if pos is None and i > start_index and sig.side[i - 1] != 0:
            side = int(sig.side[i - 1])
            sd = float(sig.stop_dist[i - 1])
            if side < 0 and not perp:
                skipped["short_on_spot"] += 1
            elif not np.isfinite(sd) or sd <= 0 or eq <= 0:
                skipped["bad_stop"] += 1
            else:
                lev = 1.0
                if perp:
                    lev = float(np.clip(sig.leverage[i - 1] if np.isfinite(sig.leverage[i - 1]) else 1.0,
                                        1.0, cfg.max_leverage))
                entry = _slip(o[i], side > 0, o[i], h[i], l[i], cfg.costs)
                liq_dist = entry * (1.0 / lev - cfg.maint_margin)
                if perp and lev > 1.0 and sd > cfg.liq_safety * liq_dist:
                    skipped["liq_guard"] += 1
                else:
                    qty = min(eq * cfg.risk_pct / sd, eq * lev / entry)
                    if qty * entry < cfg.min_notional:
                        skipped["too_small"] += 1
                    else:
                        fee = qty * entry * cfg.costs.fee_rate
                        eq -= fee
                        td = sig.target_dist[i - 1]
                        pos = dict(side=side, qty=qty, entry=entry, lev=lev, i=i, t=int(t[i]),
                                   stop=entry - side * sd, risk=qty * sd, fees=fee,
                                   target=(entry + side * float(td)) if np.isfinite(td) and td > 0 else None,
                                   hold=int(sig.max_hold[i - 1]),
                                   liq=entry - side * entry * (1.0 / lev - cfg.maint_margin) if perp else None)

        # 2. manage the open position inside this bar
        if pos is not None:
            s = pos["side"]
            exit_px, reason = None, None
            # gap through stop at the open (carried positions only)
            if i > pos["i"] and ((s > 0 and o[i] <= pos["stop"]) or (s < 0 and o[i] >= pos["stop"])):
                exit_px, reason = o[i], "stop"
            else:
                hit_stop = (l[i] <= pos["stop"]) if s > 0 else (h[i] >= pos["stop"])
                hit_tgt = pos["target"] is not None and ((h[i] >= pos["target"]) if s > 0 else (l[i] <= pos["target"]))
                if hit_stop:
                    exit_px, reason = pos["stop"], "stop"        # stop wins ties (pessimistic)
                elif hit_tgt:
                    exit_px, reason = pos["target"], "target"
            if exit_px is None and pos["hold"] and (i - pos["i"] + 1) >= pos["hold"]:
                exit_px, reason = c[i], "time"
            if exit_px is None and i == n - 1:
                exit_px, reason = c[i], "end"
            if exit_px is not None:
                if reason != "target":                           # limit fills get no slippage
                    exit_px = _slip(exit_px, s < 0, o[i], h[i], l[i], cfg.costs)
                gross = s * (exit_px - pos["entry"]) * pos["qty"]
                fee = pos["qty"] * exit_px * cfg.costs.fee_rate
                fund = _funding_paid(s, pos["qty"] * pos["entry"], pos["t"], int(t[i]), ft, fr, cfg.costs) if perp else 0.0
                pnl_trade = gross - fee - fund
                margin = pos["qty"] * pos["entry"] / pos["lev"]
                liquidated = perp and (pnl_trade - pos["fees"]) <= -margin
                if liquidated:
                    pnl_trade = -margin + pos["fees"]            # loss capped at the margin
                    reason = "liquidated"
                eq += pnl_trade
                net = pnl_trade - pos["fees"]
                trades.append(Trade(s, pos["i"], i, pos["t"], int(t[i]), pos["entry"], exit_px,
                                    pos["qty"], pos["lev"], net, pos["fees"] + fee, fund,
                                    net / pos["risk"] if pos["risk"] else 0.0, reason))
                pos = None

        # 3. mark to market
        equity[i] = eq if pos is None else eq + pos["side"] * (c[i] - pos["entry"]) * pos["qty"]

    equity[:start_index] = cfg.start_equity
    return {"trades": trades, "equity": equity[:n], "skipped": skipped, "cfg": cfg,
            "start_index": start_index, "n": n}
