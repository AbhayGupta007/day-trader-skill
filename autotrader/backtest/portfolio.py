"""Portfolio backtest: many coins, one account.

Uses exactly the same open/step/trail/close rules as the single-coin engine,
plus account-level limits:
  * risk per trade is a % of current (realised) equity
  * margin/cash in use cannot exceed equity (spot: no borrowing)
  * at most `max_positions` open, and at most `max_same_side` in one direction
    (most coins move with BTC: five longs are nearly one bet)
"""

import numpy as np

from .engine import close_position, open_position, step_position, trail_position


def run_portfolio(data, cfg, max_positions=6, max_same_side=4):
    """data: {symbol: (bars, signals, funding_or_None)}. Returns a dict with the
    account equity curve on the union timeline and every trade tagged by symbol."""
    syms = sorted(data)
    t_all = np.unique(np.concatenate([data[s][0].t for s in syms]))
    index = {s: {int(t): i for i, t in enumerate(data[s][0].t)} for s in syms}
    last = {s: len(data[s][0]) - 1 for s in syms}
    eq = cfg.start_equity
    equity = np.empty(len(t_all))
    pos = {}
    trades, skipped = [], {"short_on_spot": 0, "liq_guard": 0, "too_small": 0, "bad_stop": 0, "caps": 0}

    for k, t in enumerate(t_all):
        t = int(t)
        for s in syms:
            i = index[s].get(t)
            if i is None:
                continue
            bars, sig, funding = data[s]
            prev = int(sig.side[i - 1]) if i > 0 else 0
            p = pos.get(s)
            if p is not None and cfg.exit_on_reverse and prev == -p["side"]:
                px, why = step_position(p, i, bars, last[s], reverse=True)
                pnl, tr = close_position(p, px, why, i, bars, cfg, funding)
                eq += pnl
                trades.append((s, tr))
                pos.pop(s)
                p = None
            if p is None and prev != 0:
                same = sum(1 for q in pos.values() if q["side"] == prev)
                if len(pos) >= max_positions or same >= max_same_side:
                    skipped["caps"] += 1
                else:
                    room = eq - sum(q["margin"] for q in pos.values())
                    trail = sig.trail[i - 1] if sig.trail is not None else np.nan
                    p, why = open_position(i, prev, float(sig.stop_dist[i - 1]), sig.target_dist[i - 1],
                                           sig.leverage[i - 1], sig.max_hold[i - 1], trail, bars, cfg, eq, room)
                    if p is None:
                        skipped[why] += 1
                    else:
                        eq -= p["fees"]
                        pos[s] = p
            if p is not None:
                px, why = step_position(p, i, bars, last[s])
                if px is not None:
                    pnl, tr = close_position(p, px, why, i, bars, cfg, funding)
                    eq += pnl
                    trades.append((s, tr))
                    pos.pop(s)
                else:
                    trail_position(p, i, bars)
        unreal = 0.0
        for s, p in pos.items():
            b = data[s][0]
            j = index[s].get(t)
            px = b.c[j] if j is not None else p["entry"]
            unreal += p["side"] * (px - p["entry"]) * p["qty"]
        equity[k] = eq + unreal
    return {"t": t_all, "equity": equity, "trades": trades, "skipped": skipped, "cfg": cfg, "start_index": 0}
