"""The decay monitor: is a live strategy doing what its backtest promised?

After every closed strategy trade (checked by the runner), each live strategy's live trades since its deployment
are compared with its backtest:
  z = (live average R - backtest average R) / (backtest spread of R / sqrt(live trades))
  - fewer than MIN_TRADES live trades: "learning" (too early to judge), full size
  - z <= -2: "reduced": the strategy trades at half size until it recovers (z > -1 brings full size back)
  - z <= -3: "paused": it stops opening trades
  - a live drawdown of MAX_DRAWDOWN_R or more pauses it at any trade count (a fast, deep loss)
A pause sticks: it ends only when Claude backtests and deploys the strategy again, or when the owner resumes it
on the dashboard. Every change is logged and wakes Claude so it can decide what to do (fix, re-test, retire).
"""

import math

from . import ledger, strategies

MIN_TRADES = 10
REDUCE_Z, PAUSE_Z, RECOVER_Z = -2.0, -3.0, -1.0
MAX_DRAWDOWN_R = 8.0
DEFAULT_STD_R = 1.2            # older backtests did not store the spread of R


def drawdown(rs):
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def assess(bt_total, live_rs, previous=None):
    """The strategy's health from its backtest summary and its live R results (oldest first)."""
    n = len(live_rs)
    bt_mean = bt_total.get("avg_r") or 0.0
    sd = bt_total.get("std_r") or DEFAULT_STD_R
    mean = sum(live_rs) / n if n else None
    z = (mean - bt_mean) / (sd / math.sqrt(n)) if n else None
    dd = drawdown(live_rs)
    h = {"live_trades": n, "live_avg_r": round(mean, 3) if mean is not None else None, "backtest_avg_r": bt_mean,
         "z": round(z, 2) if z is not None else None, "drawdown_r": round(dd, 2)}
    prev = (previous or {}).get("state")
    if prev == "paused":
        return {**h, "state": "paused", "size_factor": 0.0, "reason": previous.get("reason")}
    if dd >= MAX_DRAWDOWN_R:
        return {**h, "state": "paused", "size_factor": 0.0,
                "reason": f"live drawdown {dd:.1f}R (limit {MAX_DRAWDOWN_R}R) after {n} trades"}
    if n < MIN_TRADES:
        return {**h, "state": "learning", "size_factor": 1.0, "reason": f"{n} of {MIN_TRADES} live trades: too early"}
    if z <= PAUSE_Z:
        return {**h, "state": "paused", "size_factor": 0.0,
                "reason": f"live {mean:+.2f}R per trade vs backtest {bt_mean:+.2f}R over {n} trades (z {z:.1f})"}
    if z <= REDUCE_Z or (prev == "reduced" and z <= RECOVER_Z):
        return {**h, "state": "reduced", "size_factor": 0.5,
                "reason": f"live {mean:+.2f}R per trade vs backtest {bt_mean:+.2f}R over {n} trades (z {z:.1f}): half size"}
    return {**h, "state": "ok", "size_factor": 1.0, "reason": f"in line with the backtest (z {z:.1f})"}


def check(tc, event=None, now=None):
    """Re-assess every live strategy; record changes, tell the owner and wake Claude. Returns {name: health}."""
    from .runner import FOLDER
    now = now or tc.now_ms()
    outs = ledger.read_outcomes(tc, FOLDER)
    with strategies.registry_lock(tc):
        out, changed = _check(tc, outs, now)
    for name, was, h in changed:
        msg = f"decay monitor: strategy {name} {was or 'new'} -> {h['state'].upper()}: {h['reason']}"
        if event:
            event("strategy" if h["state"] in ("ok", "learning") else "error", msg)
        if h["state"] in ("reduced", "paused"):
            from . import pro
            st = pro.load_state(tc)
            st["wake_reason"] = msg + " (decide: fix and re-test, or retire it)"
            pro.save_state(tc, st)
    return out


def _check(tc, outs, now):
    reg = strategies.registry(tc)
    out, changed = {}, []
    for name, e in reg.items():
        if e.get("status") != "live" or not e.get("backtest"):
            continue
        since = max(e.get("deployed_at") or 0, e.get("health_since") or 0)
        rs = [o["r"] for o in sorted(outs, key=lambda o: o.get("closed") or 0)
              if o.get("setup_type") == name and (o.get("opened") or 0) >= since and o.get("r") is not None]
        old = e.get("health") or {}
        h = assess((e["backtest"].get("result") or {}).get("total") or {}, rs, old)
        h["updated"] = now
        e["health"] = h
        out[name] = h
        if h["state"] != old.get("state") and not (h["state"] == "learning" and not old):
            changed.append((name, old.get("state"), h))
    if out:
        strategies.save_registry(tc, reg)
    return out, changed
