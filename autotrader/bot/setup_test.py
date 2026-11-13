"""Test a trade setup on years of history before taking it.

  python -m autotrader.bot.setup_test SOL --tf 4h --trigger double_top_bottom --stop pattern --target pattern
  python -m autotrader.bot.setup_test BTC --tf 1h --trigger breakout:20 --side short --trend down --stop atr:1.5 --target 2R
  python -m autotrader.bot.setup_test ETH --tf 4h --trigger rsi_below:25 --side long --stop atr:2 --target 1.5R --hold 30
  python -m autotrader.bot.setup_test --list                       (all triggers)

Triggers (the bar that closes with the condition is the signal; entry is the NEXT bar's open):
  double_top_bottom | head_and_shoulders | triangle | flag      chart pattern breakouts (side from the pattern)
  bullish_engulfing | hammer | morning_star | ... (any candle)    candlestick patterns (neutral ones need --side)
  breakout:N           close above the previous N-bar high (long) / below the N-bar low (short)
  rsi_below:X          RSI(14) closes below X (long: buy the dip)  | rsi_above:X  (short: fade the rip)
  ema_cross:F/S        EMA F crosses above EMA S (long) / below (short)
  pullback:N           trend up (close > EMA200) and the bar dips to EMA N and closes back above it (long); mirror short
Filters: --side long|short|both, --trend up|down|any (close vs EMA200 on that timeframe).
Exits: --stop atr:K | pct:P | pattern     --target NR | pct:P | pattern | none     --hold N bars (0 = no time stop)

Costs: fees, slippage and (perps) real funding history. Shorts need --market perp.
The result is compared with the SAME number of entries at random times (same stops, targets and holding rules):
if random entries do about as well, the setup has no edge of its own. Every test is logged to
$TRADER_DIR/setup_tests.jsonl; the more variations you try, the more likely one looks good by luck.
"""

import argparse
import json
import os
import sys
import time

import numpy as np

from .. import indicators as ind
from ..core import Signals, resample
from ..patterns import CANDLES, CHART_PATTERNS
from .skills import tc as load_tc

TRIGGERS = sorted(CHART_PATTERNS) + sorted(CANDLES) + ["breakout:N", "rsi_below:X", "rsi_above:X",
                                                         "ema_cross:F/S", "pullback:N"]
YEAR_MS = 365 * 86_400_000


def load_bars(symbol, tf, market, years):
    from ..data import get_bars, get_funding
    end = int(time.time() * 1000)
    base = "15m" if tf == "15m" else "1h"
    years = min(years, 2) if tf == "15m" else years
    b = get_bars(symbol, base, end - int(years * YEAR_MS), end, market, refresh=True)
    if tf not in (base,):
        b = resample(b, tf)
    fund = None
    if market == "perp":
        ft, fr = get_funding(symbol, int(b.t[0]), end, refresh=True)
        fund = (ft, fr)
    return b, fund


def raw_signals(b, trigger):
    """Per-bar side (+1/-1/0) plus pattern stop/target prices (NaN when the trigger has none)."""
    h, l, c, o = b.h, b.l, b.c, b.o
    n = len(c)
    side = np.zeros(n, np.int8)
    pstop, ptgt = np.full(n, np.nan), np.full(n, np.nan)
    name, _, arg = trigger.partition(":")
    if name in CHART_PATTERNS:
        fn = CHART_PATTERNS[name]
        hits = fn(h, l, c, ind.atr(h, l, c, 14)) if name == "flag" else fn(h, l, c)
        side, pstop, ptgt = hits.side.astype(np.int8), hits.stop, hits.target
    elif name in CANDLES:
        fn, s = CANDLES[name]
        side[fn(o, h, l, c)] = s if s else 2          # 2 = neutral: direction comes from --side
    elif name == "breakout":
        lo, up = ind.donchian(h, l, int(arg or 20))
        with np.errstate(invalid="ignore"):
            side[c > up] = 1
            side[c < lo] = -1
    elif name in ("rsi_below", "rsi_above"):
        r = ind.rsi(c, 14)
        x = float(arg or (30 if name == "rsi_below" else 70))
        with np.errstate(invalid="ignore"):
            if name == "rsi_below":
                side[(r < x) & ~(np.roll(r, 1) < x)] = 1     # first close below, not every bar under it
            else:
                side[(r > x) & ~(np.roll(r, 1) > x)] = -1
    elif name == "ema_cross":
        f, _, s = (arg or "20/50").partition("/")
        ef, es = ind.ema(c, int(f)), ind.ema(c, int(s or 50))
        side[ind.crossover(ef, es)] = 1
        side[ind.crossunder(ef, es)] = -1
    elif name == "pullback":
        e, e200 = ind.ema(c, int(arg or 20)), ind.ema(c, 200)
        with np.errstate(invalid="ignore"):
            side[(c > e200) & (l <= e) & (c > e)] = 1
            side[(c < e200) & (h >= e) & (c < e)] = -1
    else:
        raise ValueError(f"unknown trigger {trigger!r}; see --list")
    return side, pstop, ptgt


def _dist(spec, c, atr, pattern_px, stop_d=None):
    kind, _, v = spec.partition(":")
    if spec == "pattern":
        return np.abs(c - pattern_px)
    if spec == "none":
        return np.full(len(c), np.nan)
    if kind == "atr":
        return float(v) * atr
    if kind == "pct":
        return c * float(v) / 100
    if spec.upper().endswith("R") and stop_d is not None:
        return float(spec[:-1]) * stop_d
    raise ValueError(f"bad exit spec {spec!r}")


def build(b, trigger, side="both", trend="any", stop="atr:2", target="2R", hold=0):
    raw, pstop, ptgt = raw_signals(b, trigger)
    c = b.c
    if (raw == 2).any():
        if side == "both":
            raise ValueError(f"{trigger} has no direction of its own: pass --side long or --side short")
        raw = np.where(raw == 2, 1 if side == "long" else -1, raw).astype(np.int8)
    if side == "long":
        raw[raw < 0] = 0
    elif side == "short":
        raw[raw > 0] = 0
    if trend != "any":
        e200 = ind.ema(c, 200)
        with np.errstate(invalid="ignore"):
            ok = (c > e200) if trend == "up" else (c < e200)
        raw[~ok] = 0
    atr = ind.atr(b.h, b.l, c, 14)
    if "pattern" in (stop, target) and not np.isfinite(pstop[raw != 0]).any():
        stop = "atr:2" if stop == "pattern" else stop
        target = "2R" if target == "pattern" else target
    sd = _dist(stop, c, atr, pstop)
    td = _dist(target, c, atr, ptgt, sd)
    bad = ~np.isfinite(sd) | (sd <= 0)
    raw[bad] = 0
    n = len(c)
    return Signals(raw, sd, td, np.ones(n), np.full(n, int(hold), np.int64))


def run_test(symbol, tf="4h", market="perp", trigger="breakout:20", side="both", trend="any", stop="atr:2",
             target="2R", hold=0, years=5, nulls=100, bars=None, funding=None, seed=7):
    from ..backtest import Config, Costs, run
    tc = load_tc()
    sym = tc.norm_symbol(symbol)
    if market == "spot" and side in ("short",):
        raise ValueError("shorts need --market perp")
    if bars is None:
        bars, funding = load_bars(sym, tf, market, years)
    sig = build(bars, trigger, "long" if market == "spot" and side == "both" else side, trend, stop, target, hold)
    cfg = Config(market=market, risk_pct=0.01, max_leverage=3.0 if market == "perp" else 1.0,
                 costs=Costs(fee_rate=0.0005 if market == "perp" else 0.001))
    start = min(200, len(bars) // 4)
    res = run(bars, sig, cfg, funding, start_index=start)
    out = summarize(res["trades"], bars)
    out.update(symbol=sym, tf=tf, market=market, trigger=trigger, side=side, trend=trend, stop=stop,
               target=target, hold=hold, years=round((bars.t[-1] - bars.t[start]) / YEAR_MS, 1),
               signals=int((sig.side[start:] != 0).sum()))
    # random-timing comparison: same number of entries, same exit rules, random bars
    n_sig = int((sig.side[start:] != 0).sum())
    if nulls and n_sig >= 5:
        rng = np.random.default_rng(seed)
        exp = []
        idx_all = np.arange(start, len(bars) - 1)
        for _ in range(nulls):
            pick = rng.choice(idx_all, size=min(n_sig, len(idx_all)), replace=False)
            s2 = Signals(np.zeros(len(bars), np.int8), sig.stop_dist, sig.target_dist, sig.leverage, sig.max_hold)
            sides = sig.side[sig.side != 0]
            s2.side[pick] = rng.choice(sides, size=len(pick))
            # the random bars need their own stop/target distances (pattern ones exist only on signal bars)
            if stop == "pattern" or target == "pattern":
                atr = ind.atr(bars.h, bars.l, bars.c, 14)
                med_sd = np.nanmedian(sig.stop_dist[sig.side != 0] / atr[sig.side != 0])
                med_td = np.nanmedian(sig.target_dist[sig.side != 0] / atr[sig.side != 0])
                s2.stop_dist, s2.target_dist = med_sd * atr, med_td * atr
            r2 = run(bars, s2, cfg, funding, start_index=start)["trades"]
            exp.append(np.mean([t.r for t in r2]) if r2 else 0.0)
        exp = np.array(exp)
        out["random_entries"] = {"expectancy_r_median": round(float(np.median(exp)), 3),
                                 "beats_random_pct": round(100 * float((exp < out.get("expectancy_r", -9)).mean()), 1),
                                 "runs": nulls}
    _log(tc, out)
    return out


def summarize(trades, bars):
    out = {"trades": len(trades)}
    if not trades:
        return out
    r = np.array([t.r for t in trades])
    wins = r[r > 0]
    loss = r[r <= 0]
    out.update(win_rate_pct=round(100 * float((r > 0).mean()), 1),
               avg_win_r=round(float(wins.mean()), 2) if len(wins) else 0.0,
               avg_loss_r=round(float(loss.mean()), 2) if len(loss) else 0.0,
               expectancy_r=round(float(r.mean()), 3),
               profit_factor=round(float(wins.sum() / -loss.sum()), 2) if loss.sum() < 0 else None,
               total_r=round(float(r.sum()), 1),
               avg_hold_bars=round(float(np.mean([t.exit_i - t.entry_i + 1 for t in trades])), 1))
    streak = worst = 0
    for x in r:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    out["worst_losing_streak"] = worst
    eq = np.cumsum(r)
    out["max_drawdown_r"] = round(float((eq - np.maximum.accumulate(np.maximum(eq, 0))).min()), 1)
    reasons = {}
    for t in trades:
        reasons[t.reason] = reasons.get(t.reason, 0) + 1
    out["exits"] = reasons
    by = {}
    for t in trades:
        y = time.gmtime(t.entry_t / 1000).tm_year
        by.setdefault(y, []).append(t.r)
    out["by_year"] = {str(y): {"trades": len(v), "expectancy_r": round(float(np.mean(v)), 2)} for y, v in sorted(by.items())}
    cut = bars.t[-1] - YEAR_MS
    last = [t.r for t in trades if t.entry_t >= cut]
    out["last_12m"] = {"trades": len(last), "expectancy_r": round(float(np.mean(last)), 2) if last else None}
    by_side = {}
    for t in trades:
        by_side.setdefault("long" if t.side > 0 else "short", []).append(t.r)
    out["by_side"] = {k: {"trades": len(v), "expectancy_r": round(float(np.mean(v)), 2)} for k, v in by_side.items()}
    return out


def one_line(r):
    if not r.get("trades"):
        return f"no trades in {r.get('years')} years"
    s = (f"{r['trades']} trades over {r['years']}y: win {r['win_rate_pct']}%, expectancy {r['expectancy_r']:+.2f}R "
         f"after costs, last 12m {r['last_12m']['expectancy_r'] if r['last_12m']['expectancy_r'] is not None else 'n/a'}R")
    if "random_entries" in r:
        s += f"; random entries {r['random_entries']['expectancy_r_median']:+.2f}R (beats {r['random_entries']['beats_random_pct']}% of them)"
    return s


def render(r):
    L = [f"{r['symbol']} {r['market']} {r['tf']}  trigger {r['trigger']}  side {r['side']}  trend {r['trend']}  "
         f"stop {r['stop']}  target {r['target']}  hold {r['hold'] or 'none'}",
         f"history: {r['years']} years, {r['signals']} signals, {r['trades']} trades taken (one position at a time)"]
    if not r["trades"]:
        return "\n".join(L + ["no trades"])
    L += [f"win rate {r['win_rate_pct']}%  avg win {r['avg_win_r']:+.2f}R  avg loss {r['avg_loss_r']:+.2f}R  "
          f"EXPECTANCY {r['expectancy_r']:+.3f}R per trade (after fees, slippage, funding)",
          f"profit factor {r['profit_factor']}  total {r['total_r']:+.1f}R  worst losing streak {r['worst_losing_streak']}  "
          f"max drawdown {r['max_drawdown_r']}R  avg hold {r['avg_hold_bars']} bars",
          "exits: " + ", ".join(f"{k} {v}" for k, v in r["exits"].items()),
          "by side: " + ", ".join(f"{k} {v['trades']} trades {v['expectancy_r']:+.2f}R" for k, v in r["by_side"].items()),
          "by year: " + ", ".join(f"{y} {v['expectancy_r']:+.2f}R ({v['trades']})" for y, v in r["by_year"].items()),
          f"last 12 months: {r['last_12m']['trades']} trades, "
          f"{'n/a' if r['last_12m']['expectancy_r'] is None else format(r['last_12m']['expectancy_r'], '+.2f') + 'R'}"]
    if "random_entries" in r:
        x = r["random_entries"]
        L.append(f"vs random entries with the same exits: median {x['expectancy_r_median']:+.3f}R; "
                 f"this setup beats {x['beats_random_pct']}% of {x['runs']} random runs"
                 + ("  -> little or no edge from the trigger itself" if x["beats_random_pct"] < 80 else ""))
    if r["expectancy_r"] <= 0:
        L.append("verdict: LOSES money after costs over this history (whatever it does against random entries)")
    if r["trades"] < 30:
        L.append("caution: fewer than 30 trades, the numbers are noisy")
    return "\n".join(L)


def _log(tc, r):
    try:
        p = tc.tpath("setup_tests.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a") as fh:
            fh.write(json.dumps({"ts": tc.now_ms(), **{k: r.get(k) for k in (
                "symbol", "tf", "market", "trigger", "side", "trend", "stop", "target", "hold", "trades",
                "win_rate_pct", "expectancy_r", "random_entries")}}) + "\n")
    except Exception:  # noqa: BLE001
        pass


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbol", nargs="?")
    p.add_argument("--tf", default="4h", choices=["15m", "1h", "4h", "1d"])
    p.add_argument("--market", default="perp", choices=["spot", "perp"])
    p.add_argument("--trigger", default="breakout:20")
    p.add_argument("--side", default="both", choices=["long", "short", "both"])
    p.add_argument("--trend", default="any", choices=["up", "down", "any"])
    p.add_argument("--stop", default="atr:2")
    p.add_argument("--target", default="2R")
    p.add_argument("--hold", type=int, default=0)
    p.add_argument("--years", type=float, default=5)
    p.add_argument("--nulls", type=int, default=100)
    p.add_argument("--json", action="store_true")
    p.add_argument("--list", action="store_true")
    a = p.parse_args(argv)
    if a.list or not a.symbol:
        print("triggers:", ", ".join(TRIGGERS))
        return
    try:
        r = run_test(a.symbol, a.tf, a.market, a.trigger, a.side, a.trend, a.stop, a.target, a.hold, a.years, a.nulls)
    except ValueError as e:
        sys.exit(f"error: {e}")
    print(json.dumps(r, indent=1) if a.json else render(r))


if __name__ == "__main__":
    main()
