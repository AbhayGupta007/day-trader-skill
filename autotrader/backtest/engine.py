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
    exit_on_reverse: bool = False  # an opposite signal closes the position at the next open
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
    reason: str           # stop | trail | target | time | reverse | end | liquidated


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


def open_position(i, side, sd, td, lev_req, hold, trail, bars, cfg, eq, room=None):
    """Try to open at bar i's open. Returns (pos, None) or (None, skip_reason).

    eq: equity used for risk sizing. room: margin/cash still free (None = eq).
    """
    perp = cfg.market == "perp"
    o, h, l = bars.o, bars.h, bars.l
    if side < 0 and not perp:
        return None, "short_on_spot"
    if not np.isfinite(sd) or sd <= 0 or eq <= 0:
        return None, "bad_stop"
    lev = float(np.clip(lev_req if np.isfinite(lev_req) else 1.0, 1.0, cfg.max_leverage)) if perp else 1.0
    entry = _slip(o[i], side > 0, o[i], h[i], l[i], cfg.costs)
    if perp and lev > 1.0 and sd > cfg.liq_safety * entry * (1.0 / lev - cfg.maint_margin):
        return None, "liq_guard"
    free = eq if room is None else room
    qty = min(eq * cfg.risk_pct / sd, free * lev / entry)
    if qty * entry < cfg.min_notional:
        return None, "too_small"
    fee = qty * entry * cfg.costs.fee_rate
    pos = dict(side=side, qty=qty, entry=entry, lev=lev, i=i, t=int(bars.t[i]),
               stop=entry - side * sd, risk=qty * sd, fees=fee, margin=qty * entry / lev,
               target=(entry + side * float(td)) if np.isfinite(td) and td > 0 else None,
               hold=int(hold), trail=float(trail) if np.isfinite(trail) and trail > 0 else None,
               best=entry)
    return pos, None


def step_position(pos, i, bars, last_i, reverse=False):
    """Decide whether the position exits during bar i. Returns (price, reason)
    or (None, None). The stop/target logic is pessimistic (stop wins ties)."""
    o, h, l, c = bars.o, bars.h, bars.l, bars.c
    s = pos["side"]
    if reverse and i > pos["i"]:
        return o[i], "reverse"                                # opposite signal on the last close: out at the open
    if i > pos["i"] and ((s > 0 and o[i] <= pos["stop"]) or (s < 0 and o[i] >= pos["stop"])):
        return o[i], ("trail" if pos.get("trailed") else "stop")   # gap through the stop
    hit_stop = (l[i] <= pos["stop"]) if s > 0 else (h[i] >= pos["stop"])
    hit_tgt = pos["target"] is not None and ((h[i] >= pos["target"]) if s > 0 else (l[i] <= pos["target"]))
    if hit_stop:
        return pos["stop"], ("trail" if pos.get("trailed") else "stop")
    if hit_tgt:
        return pos["target"], "target"
    if pos["hold"] and (i - pos["i"] + 1) >= pos["hold"]:
        return c[i], "time"
    if i == last_i:
        return c[i], "end"
    return None, None


def trail_position(pos, i, bars):
    """After bar i closes: ratchet a trailing stop (chandelier style). Only ever
    tightens, and only takes effect from the next bar."""
    if not pos["trail"]:
        return
    s = pos["side"]
    if s > 0:
        pos["best"] = max(pos["best"], bars.h[i])
        new = pos["best"] - pos["trail"]
        if new > pos["stop"]:
            pos["stop"], pos["trailed"] = new, True
    else:
        pos["best"] = min(pos["best"], bars.l[i])
        new = pos["best"] + pos["trail"]
        if new < pos["stop"]:
            pos["stop"], pos["trailed"] = new, True


def close_position(pos, exit_px, reason, i, bars, cfg, funding=None):
    """Book the exit. Returns (cash change at exit, Trade)."""
    o, h, l, t = bars.o, bars.h, bars.l, bars.t
    perp = cfg.market == "perp"
    ft, fr = funding if funding is not None else (None, None)
    s = pos["side"]
    if reason != "target":                                    # limit fills get no slippage
        exit_px = _slip(exit_px, s < 0, o[i], h[i], l[i], cfg.costs)
    gross = s * (exit_px - pos["entry"]) * pos["qty"]
    fee = pos["qty"] * exit_px * cfg.costs.fee_rate
    fund = _funding_paid(s, pos["qty"] * pos["entry"], pos["t"], int(t[i]), ft, fr, cfg.costs) if perp else 0.0
    pnl_trade = gross - fee - fund
    if perp and (pnl_trade - pos["fees"]) <= -pos["margin"]:
        pnl_trade = -pos["margin"] + pos["fees"]               # loss capped at the margin
        reason = "liquidated"
    net = pnl_trade - pos["fees"]
    tr = Trade(s, pos["i"], i, pos["t"], int(t[i]), pos["entry"], exit_px, pos["qty"], pos["lev"], net,
               pos["fees"] + fee, fund, net / pos["risk"] if pos["risk"] else 0.0, reason)
    return pnl_trade, tr


def run(bars, sig, cfg=None, funding=None, start_index=0, end_index=None):
    """Run signals over bars. Returns dict(trades, equity, skipped, cfg).

    `start_index`/`end_index` restrict where entries may occur (used by
    walk-forward so the warm-up history is visible but not traded).
    """
    cfg = cfg or Config()
    n = len(bars) if end_index is None else min(end_index, len(bars))
    c = bars.c
    eq = cfg.start_equity
    equity = np.full(n, np.nan)
    trades, skipped = [], {"short_on_spot": 0, "liq_guard": 0, "too_small": 0, "bad_stop": 0}
    pos = None
    trail = getattr(sig, "trail", None)

    for i in range(start_index, n):
        prev = int(sig.side[i - 1]) if i > start_index else 0
        # 0. an opposite signal closes the position at this open (exit_on_reverse)
        if pos is not None and cfg.exit_on_reverse and prev == -pos["side"]:
            px, why = step_position(pos, i, bars, n - 1, reverse=True)
            pnl, tr = close_position(pos, px, why, i, bars, cfg, funding)
            eq += pnl
            trades.append(tr)
            pos = None
        # 1. entry at this bar's open from the previous bar's signal
        if pos is None and prev != 0:
            pos, why = open_position(i, prev, float(sig.stop_dist[i - 1]), sig.target_dist[i - 1],
                                     sig.leverage[i - 1], sig.max_hold[i - 1],
                                     trail[i - 1] if trail is not None else np.nan, bars, cfg, eq)
            if pos is None:
                skipped[why] += 1
            else:
                eq -= pos["fees"]
        # 2. manage the open position inside this bar
        if pos is not None:
            px, why = step_position(pos, i, bars, n - 1)
            if px is not None:
                pnl, tr = close_position(pos, px, why, i, bars, cfg, funding)
                eq += pnl
                trades.append(tr)
                pos = None
            else:
                trail_position(pos, i, bars)
        # 3. mark to market
        equity[i] = eq if pos is None else eq + pos["side"] * (c[i] - pos["entry"]) * pos["qty"]

    equity[:start_index] = cfg.start_equity
    return {"trades": trades, "equity": equity[:n], "skipped": skipped, "cfg": cfg,
            "start_index": start_index, "n": n}
