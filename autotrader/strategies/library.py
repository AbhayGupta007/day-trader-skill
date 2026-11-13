"""The strategy library. Every entry: a factory, a parameter grid for
walk-forward, and metadata used by the knowledge base and the meta-controller.

All strategies are causal and both-sided (the engine drops shorts on spot).
Stops/targets come either from ATR multiples or from the pattern itself.
"""

import numpy as np

from .. import indicators as ind
from ..core import INTERVAL_MS, Signals
from ..patterns import CANDLES, CHART_PATTERNS
from ..patterns.swings import swings
from .baseline import _finish, donchian_breakout, ema_cross, rsi2_reversion


def _from_hits(b, hits, rr_cap=None, lev=1.0, max_hold=0, min_stop_atr=0.5, atr_n=14):
    """Turn PatternHits (absolute stop/target) into Signals, rejecting stops that
    are on the wrong side or unrealistically tight."""
    n = len(b)
    s = Signals.empty(n)
    a = ind.atr(b.h, b.l, b.c, atr_n)
    side = hits.side.astype(int)
    sd = np.where(side > 0, b.c - hits.stop, hits.stop - b.c)
    td = np.where(side > 0, hits.target - b.c, b.c - hits.target)
    with np.errstate(invalid="ignore"):
        ok = (side != 0) & np.isfinite(sd) & (sd > 0) & np.isfinite(a) & (sd >= min_stop_atr * a)
    s.side[ok] = side[ok]
    s.stop_dist[ok] = sd[ok]
    tdok = ok & np.isfinite(td) & (td > 0)
    s.target_dist[tdok] = td[tdok] if rr_cap is None else np.minimum(td[tdok], rr_cap * sd[tdok])
    s.leverage[:] = lev
    s.max_hold[:] = max_hold
    return s


# ---------------- trend / momentum ----------------

def macd_cross(fast=12, slow=26, signal=9, trend_n=200, atr_n=14, atr_mult=2.0, rr=0.0, lev=1.0, max_hold=0,
               trail_atr=0.0):
    """MACD line crosses its signal line, only in the direction of the long trend."""
    def fn(b):
        line, sig, _ = ind.macd(b.c, fast, slow, signal)
        tr = ind.ema(b.c, trend_n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[ind.crossover(line, sig) & (b.c > tr)] = 1
            side[ind.crossunder(line, sig) & (b.c < tr)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold, trail_atr)
    return fn


def adx_pullback(trend_n=50, adx_n=14, adx_min=25, pull_n=20, atr_n=14, atr_mult=2.0, rr=2.0, lev=1.0, max_hold=48):
    """Strong trend (ADX high) + price pulls back to the fast EMA, then closes back
    in the trend direction."""
    def fn(b):
        a, pdi, mdi = ind.adx(b.h, b.l, b.c, adx_n)
        slow, fast = ind.ema(b.c, trend_n), ind.ema(b.c, pull_n)
        side = np.zeros(len(b), np.int8)
        prev_l, prev_h = np.roll(b.l, 1), np.roll(b.h, 1)
        with np.errstate(invalid="ignore"):
            up = (a > adx_min) & (pdi > mdi) & (b.c > slow) & (prev_l <= fast) & (b.c > fast)
            dn = (a > adx_min) & (mdi > pdi) & (b.c < slow) & (prev_h >= fast) & (b.c < fast)
        side[up], side[dn] = 1, -1
        side[0] = 0
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


def tsmom(lookback=168, trend_n=0, atr_n=14, atr_mult=3.0, rr=0.0, lev=1.0, max_hold=168, trail_atr=0.0):
    """Time-series momentum: go with the sign of the return over `lookback`
    bars, re-entering only when the sign flips."""
    def fn(b):
        r = ind.roc(b.c, lookback)
        sgn = np.sign(np.nan_to_num(r))
        prev = np.roll(sgn, 1)
        prev[0] = 0
        side = np.where(sgn != prev, sgn, 0).astype(np.int8)
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold, trail_atr)
    return fn


def daily_orb(range_hours=1, atr_n=14, atr_mult=1.5, rr=1.0, lev=1.0, max_hold=24):
    """Port of trader-entry's opening-range breakout to 24/7 crypto: the 'open'
    is 00:00 UTC. Range = high/low of the first `range_hours`; trade the first
    close outside it that day."""
    def fn(b):
        n = len(b)
        side = np.zeros(n, np.int8)
        step = INTERVAL_MS[b.interval]
        k = max(1, int(range_hours * 3_600_000 // step))
        day = b.t // 86_400_000
        start = 0
        while start < n:
            end = start
            while end < n and day[end] == day[start]:
                end += 1
            if end - start > k:
                hi, lo = b.h[start:start + k].max(), b.l[start:start + k].min()
                for i in range(start + k, end):
                    if b.c[i] > hi:
                        side[i] = 1
                        break
                    if b.c[i] < lo:
                        side[i] = -1
                        break
            start = end
        return _finish(n, side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


# ---------------- mean reversion ----------------

def bb_reversion(n=20, k=2.0, rsi_n=14, rsi_lo=30, rsi_hi=70, atr_n=14, atr_mult=1.5, rr=1.5, lev=1.0, max_hold=24):
    """Close outside the Bollinger band with RSI stretched: bet on a snap back."""
    def fn(b):
        lo, mid, up = ind.bbands(b.c, n, k)
        r = ind.rsi(b.c, rsi_n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[(b.c < lo) & (r < rsi_lo)] = 1
            side[(b.c > up) & (r > rsi_hi)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


def vwap_reversion(n=24, z_n=48, z_entry=2.5, atr_n=14, atr_mult=1.5, rr=1.5, lev=1.0, max_hold=24):
    """Price far from its rolling VWAP (z-score of the gap) tends to revert."""
    def fn(b):
        vw = ind.rolling_vwap(b.h, b.l, b.c, b.v, n)
        z = ind.zscore(b.c - vw, z_n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[z < -z_entry] = 1
            side[z > z_entry] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


def stoch_reversion(k=14, d=3, lo=15, hi=85, trend_n=200, atr_n=14, atr_mult=2.0, rr=1.5, lev=1.0, max_hold=24):
    """Stochastic %K crosses up out of oversold in an uptrend (mirror for shorts)."""
    def fn(b):
        kk, dd = ind.stoch(b.h, b.l, b.c, k, d)
        tr = ind.sma(b.c, trend_n)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[ind.crossover(kk, dd) & (dd < lo) & (b.c > tr)] = 1
            side[ind.crossunder(kk, dd) & (dd > hi) & (b.c < tr)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


# ---------------- volatility / breakout ----------------

def squeeze_breakout(n=20, k=2.0, kc_mult=1.5, atr_n=20, atr_mult=2.0, rr=2.0, lev=1.0, max_hold=48):
    """Bollinger bands inside Keltner channels = volatility squeeze. Trade the
    first close outside the bands after a squeeze releases."""
    def fn(b):
        lo, mid, up = ind.bbands(b.c, n, k)
        a = ind.atr(b.h, b.l, b.c, atr_n)
        em = ind.ema(b.c, n)
        with np.errstate(invalid="ignore"):
            sq = (up < em + kc_mult * a) & (lo > em - kc_mult * a)
        was = np.roll(sq, 1)
        was[0] = False
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            side[was & ~sq & (b.c > up)] = 1
            side[was & ~sq & (b.c < lo)] = -1
        return _finish(len(b), side, a, atr_mult, rr, lev, max_hold)
    return fn


def volume_breakout(n=48, vol_mult=3.0, atr_n=14, atr_mult=2.0, rr=2.0, lev=1.0, max_hold=24):
    """A close beyond the recent range on a volume spike."""
    def fn(b):
        lo, up = ind.donchian(b.h, b.l, n)
        vavg = np.roll(ind.sma(b.v, n), 1)
        side = np.zeros(len(b), np.int8)
        with np.errstate(invalid="ignore"):
            spike = b.v > vol_mult * vavg
            side[spike & (b.c > up)] = 1
            side[spike & (b.c < lo)] = -1
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


def nr7_breakout(atr_n=14, atr_mult=1.0, rr=2.0, lev=1.0, max_hold=12):
    """After the narrowest bar of 7 (or an inside bar), trade the break of its
    high/low on the next bars."""
    def fn(b):
        n = len(b)
        quiet = CANDLES["nr7"][0](b.o, b.h, b.l, b.c) | CANDLES["inside_bar"][0](b.o, b.h, b.l, b.c)
        side = np.zeros(n, np.int8)
        ref_h = ref_l = None
        for i in range(n):
            if ref_h is not None:
                if b.c[i] > ref_h:
                    side[i] = 1
                    ref_h = None
                elif b.c[i] < ref_l:
                    side[i] = -1
                    ref_h = None
            if quiet[i]:
                ref_h, ref_l = b.h[i], b.l[i]
        return _finish(n, side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold)
    return fn


# ---------------- price action / patterns ----------------

def candle_at_level(k=5, near_atr=0.5, trend_n=100, atr_n=14, atr_mult=1.5, rr=2.0, lev=1.0, max_hold=24):
    """Bullish reversal candle (engulfing, hammer, morning star) at a recent
    confirmed swing low, or the bearish mirror at a swing high."""
    def fn(b):
        n = len(b)
        a = ind.atr(b.h, b.l, b.c, atr_n)
        bull = CANDLES["bullish_engulfing"][0](b.o, b.h, b.l, b.c) | CANDLES["hammer"][0](b.o, b.h, b.l, b.c) \
            | CANDLES["morning_star"][0](b.o, b.h, b.l, b.c)
        bear = CANDLES["bearish_engulfing"][0](b.o, b.h, b.l, b.c) | CANDLES["shooting_star"][0](b.o, b.h, b.l, b.c) \
            | CANDLES["evening_star"][0](b.o, b.h, b.l, b.c)
        piv = swings(b.h, b.l, k)
        last_lo = np.full(n, np.nan)
        last_hi = np.full(n, np.nan)
        for p in piv:
            if p.confirm < n:
                (last_lo if p.kind == "L" else last_hi)[p.confirm] = p.price
        # forward fill (causal)
        for arr in (last_lo, last_hi):
            for i in range(1, n):
                if np.isnan(arr[i]):
                    arr[i] = arr[i - 1]
        side = np.zeros(n, np.int8)
        with np.errstate(invalid="ignore"):
            side[bull & (np.abs(b.l - last_lo) <= near_atr * a)] = 1
            side[bear & (np.abs(b.h - last_hi) <= near_atr * a)] = -1
        return _finish(n, side, a, atr_mult, rr, lev, max_hold)
    return fn


def pattern_strategy(pattern, rr_cap=3.0, lev=1.0, max_hold=72, **pk):
    def fn(b):
        det = CHART_PATTERNS[pattern]
        if pattern == "flag":
            hits = det(b.h, b.l, b.c, ind.atr(b.h, b.l, b.c, 14), **pk)
        else:
            hits = det(b.h, b.l, b.c, **pk)
        return _from_hits(b, hits, rr_cap, lev, max_hold)
    return fn


def double_top_bottom(k=5, tol=0.015, min_depth=0.03, **kw):
    return pattern_strategy("double_top_bottom", k=k, tol=tol, min_depth=min_depth, **kw)


def head_and_shoulders(k=5, shoulder_tol=0.03, **kw):
    return pattern_strategy("head_and_shoulders", k=k, shoulder_tol=shoulder_tol, **kw)


def triangle_breakout(k=5, **kw):
    return pattern_strategy("triangle", k=k, **kw)


def flag_breakout(impulse_bars=8, impulse_atr=4.0, flag_bars=6, flag_frac=0.5, **kw):
    return pattern_strategy("flag", impulse_bars=impulse_bars, impulse_atr=impulse_atr,
                            flag_bars=flag_bars, flag_frac=flag_frac, **kw)


# ---------------- null benchmark ----------------

def random_entry(p=0.01, seed=0, atr_n=14, atr_mult=2.0, rr=1.5, lev=1.0, max_hold=24, trail_atr=0.0):
    """Coin-flip entries with ordinary exits. THE benchmark: a strategy that
    cannot beat this out of sample has no edge, just costs."""
    def fn(b):
        u = np.random.default_rng(seed).random((len(b), 2))
        side = np.zeros(len(b), np.int8)
        hit = u[:, 0] < p
        side[hit] = np.where(u[hit, 1] < 0.5, 1, -1)
        return _finish(len(b), side, ind.atr(b.h, b.l, b.c, atr_n), atr_mult, rr, lev, max_hold, trail_atr)
    return fn


# ---------------- catalogue ----------------
# family, hypothesis (one line), parameter grid for walk-forward

STRATEGIES = {
    "ema_cross": (ema_cross, "trend", "Trends persist; a fast average crossing a slow one marks a new trend.",
                  {"fast": [10, 20, 30], "slow": [50, 100, 200], "atr_mult": [1.5, 2.5]}),
    "macd_cross": (macd_cross, "trend", "Momentum turning in the direction of the long trend continues.",
                   {"trend_n": [100, 200], "atr_mult": [1.5, 2.5], "rr": [0.0, 2.0]}),
    "adx_pullback": (adx_pullback, "trend", "In a strong trend, buying a pullback to the mean gets a better price than chasing.",
                     {"adx_min": [20, 25, 30], "atr_mult": [1.5, 2.5], "rr": [1.5, 3.0]}),
    "tsmom": (tsmom, "momentum", "Assets that went up over the past week/month keep going up (time-series momentum).",
              {"lookback": [72, 168, 336], "atr_mult": [2.0, 3.0]}),
    "donchian_breakout": (donchian_breakout, "breakout", "A new N-bar high/low starts a move (the Turtle rule).",
                          {"n": [20, 55, 100], "atr_mult": [1.5, 2.5]}),
    "daily_orb": (daily_orb, "breakout", "The first hour of the UTC day sets a range; the break of it shows the day's direction.",
                  {"range_hours": [1, 2, 4], "rr": [1.0, 2.0]}),
    "squeeze_breakout": (squeeze_breakout, "volatility", "Low volatility is followed by high volatility; trade the release.",
                         {"kc_mult": [1.25, 1.5], "rr": [1.5, 3.0]}),
    "volume_breakout": (volume_breakout, "breakout", "Breakouts with heavy volume are more likely to be real.",
                        {"n": [24, 48], "vol_mult": [2.0, 3.0], "rr": [1.5, 3.0]}),
    "nr7_breakout": (nr7_breakout, "volatility", "A very quiet bar (NR7/inside bar) precedes an expansion.",
                     {"atr_mult": [0.75, 1.25], "rr": [1.5, 3.0]}),
    "rsi2_reversion": (rsi2_reversion, "mean_reversion", "Short-term extremes inside a long trend snap back.",
                       {"lo": [5, 10, 15], "atr_mult": [1.5, 2.5]}),
    "bb_reversion": (bb_reversion, "mean_reversion", "Closes outside the Bollinger band with stretched RSI revert to the mean.",
                     {"k": [2.0, 2.5], "rr": [1.0, 2.0]}),
    "vwap_reversion": (vwap_reversion, "mean_reversion", "Price far from volume-weighted average price gets pulled back.",
                       {"z_entry": [2.0, 2.5, 3.0], "rr": [1.0, 2.0]}),
    "stoch_reversion": (stoch_reversion, "mean_reversion", "Stochastic turning from oversold in an uptrend marks the dip's end.",
                        {"lo": [10, 20], "rr": [1.0, 2.0]}),
    "candle_at_level": (candle_at_level, "price_action", "Reversal candles mean more at a known support/resistance level.",
                        {"k": [3, 5, 8], "rr": [1.5, 3.0]}),
    "double_top_bottom": (double_top_bottom, "chart_pattern", "Two failed tests of a level, then a neckline break, flips direction.",
                          {"k": [3, 5, 8], "tol": [0.01, 0.02]}),
    "head_and_shoulders": (head_and_shoulders, "chart_pattern", "A failed higher high (head) and a lower high (right shoulder) end a trend.",
                           {"k": [3, 5, 8], "shoulder_tol": [0.02, 0.04]}),
    "triangle_breakout": (triangle_breakout, "chart_pattern", "Converging swings store energy; the breakout direction is followed.",
                          {"k": [3, 5, 8]}),
    "flag_breakout": (flag_breakout, "chart_pattern", "A sharp move, a tight pause, then continuation (flag/pennant).",
                      {"impulse_atr": [3.0, 4.0, 5.0], "flag_bars": [4, 8]}),
    "random_entry": (random_entry, "null", "No edge. Exists to measure what costs alone do to a random trader.",
                     {"seed": [0, 1, 2]}),
}
