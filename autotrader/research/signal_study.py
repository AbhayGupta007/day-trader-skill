"""Event studies on new kinds of data: does an extreme reading predict the
next 7/14/30 days better than a random day?

  python -m autotrader.research.signal_study

Signals (daily, causal):
  funding     3-day average perp funding rate (5 coins with funding history)
  basis       perp close / spot close - 1 (5 coins)
  taker       7-day taker-buy volume share (13 coins)
  capitulation  close 20%+ below its 30-day high on 2x average volume (13 coins)
Extremes are the bottom / top 5% of each coin's own past 365 days (rank uses
only past data). Events are declustered (14+ days apart). Entry at the next
day's open. Excess return = forward return minus that coin's average forward
return. Significance: 5,000 random-day draws with the same events per coin;
Bonferroni-corrected. Stability: the excess in the first and second half.
"""

import json
import os
import time
from statistics import NormalDist  # noqa: F401  (kept for parity with other studies)

import numpy as np

from ..core import resample
from ..data import get_bars, get_funding
from ..data.store import CACHE

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "signal_study.json")
SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT",
        "LINKUSDT", "LTCUSDT", "TRXUSDT", "DOTUSDT", "BCHUSDT"]
PERP = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
H = (7, 14, 30)
WINDOW, MIN_HIST, TAIL, GAP, DRAWS = 365, 180, 0.05, 14, 5000


def load_daily(sym):
    z = np.load(os.path.join(CACHE, f"taker_{sym}_1d.npz"))
    return {k: z[k] for k in ("t", "o", "h", "l", "c", "v", "tbv")}


def rolling_pct(x):
    """Rank of today's value among the previous WINDOW days (inclusive). Causal."""
    out = np.full(len(x), np.nan)
    for i in range(len(x)):
        a = max(0, i - WINDOW + 1)
        hist = x[a:i + 1]
        hist = hist[np.isfinite(hist)]
        if len(hist) >= MIN_HIST and np.isfinite(x[i]):
            out[i] = (hist < x[i]).mean()
    return out


def first_entries(mask):
    """Days where the condition becomes true, at least GAP days after the last event."""
    ev, last = [], -10**9
    for i in np.flatnonzero(mask):
        if (i == 0 or not mask[i - 1]) and i - last >= GAP:
            ev.append(int(i))
            last = i
    return ev


def forward(d, h):
    out = np.full(len(d["c"]), np.nan)
    n = len(d["c"])
    out[: n - h - 1] = d["c"][h + 1:] / d["o"][1:n - h] - 1      # buy next open, hold h days
    return out


def signals():
    sig = {}
    for s in SYMS:
        d = load_daily(s)
        with np.errstate(invalid="ignore", divide="ignore"):
            tb = np.convolve(d["tbv"], np.ones(7), "full")[: len(d["v"])] / np.convolve(d["v"], np.ones(7), "full")[: len(d["v"])]
        tb[:6] = np.nan
        sig.setdefault("taker", {})[s] = (d, rolling_pct(tb))
        hi30 = np.array([d["c"][max(0, i - 29):i + 1].max() for i in range(len(d["c"]))])
        v30 = np.array([d["v"][max(0, i - 30):i].mean() if i >= 30 else np.nan for i in range(len(d["v"]))])
        with np.errstate(invalid="ignore"):
            cap = (d["c"] / hi30 - 1 <= -0.20) & (d["v"] >= 2 * v30)
        sig.setdefault("capitulation", {})[s] = (d, cap)
    for s in PERP:
        d = load_daily(s)
        ft, fr = get_funding(s, refresh=False)
        day = ft // 86_400_000 * 86_400_000
        f3 = np.full(len(d["t"]), np.nan)
        for i, t in enumerate(d["t"]):
            m = (day > t - 3 * 86_400_000) & (day <= t)
            if m.sum() >= 6:
                f3[i] = fr[m].mean()
        sig.setdefault("funding", {})[s] = (d, rolling_pct(f3))
        perp = resample(get_bars(s, "1h", market="perp", refresh=False), "1d")
        spot = resample(get_bars(s, "1h", refresh=False), "1d")
        pc = dict(zip(perp.t.tolist(), perp.c))
        sc = dict(zip(spot.t.tolist(), spot.c))
        basis = np.array([pc[t] / sc[t] - 1 if t in pc and t in sc else np.nan for t in d["t"].tolist()])
        sig.setdefault("basis", {})[s] = (d, rolling_pct(basis))
    return sig


def study(sig, rng):
    rows = []
    for name, per in sig.items():
        sides = [("event", None)] if name == "capitulation" else [("low", "low"), ("high", "high")]
        for side, kind in sides:
            for h in H:
                ex, base_pool, counts, halves = [], {}, {}, ([], [])
                for s, (d, x) in per.items():
                    fwd = forward(d, h)
                    ok = np.isfinite(fwd)
                    mu = fwd[ok].mean()
                    if kind is None:
                        mask = x.astype(bool)
                    elif kind == "low":
                        mask = np.nan_to_num(x, nan=0.5) <= TAIL
                    else:
                        mask = np.nan_to_num(x, nan=0.5) >= 1 - TAIL
                    ev = [i for i in first_entries(mask & ok)]
                    vals = fwd[ev] - mu
                    ex += list(vals)
                    mid = len(d["t"]) // 2
                    halves[0].extend(v for i, v in zip(ev, vals) if i < mid)
                    halves[1].extend(v for i, v in zip(ev, vals) if i >= mid)
                    base_pool[s] = fwd[ok] - mu
                    counts[s] = len(ev)
                n = len(ex)
                if n < 8:
                    rows.append({"signal": name, "side": side, "h": h, "events": n, "note": "too few events"})
                    continue
                obs = float(np.mean(ex))
                draws = np.zeros(DRAWS)
                for s, k in counts.items():
                    if k:
                        pool = base_pool[s]
                        draws += pool[rng.integers(0, len(pool), size=(DRAWS, k))].sum(axis=1)
                draws /= n
                p = float(((np.abs(draws) >= abs(obs)).sum() + 1) / (DRAWS + 1))
                rows.append({"signal": name, "side": side, "h": h, "events": n, "mean_excess_pct": 100 * obs,
                             "hit_rate_pct": 100 * float((np.array(ex) > 0).mean()), "p_value": p,
                             "first_half_pct": 100 * float(np.mean(halves[0])) if halves[0] else None,
                             "second_half_pct": 100 * float(np.mean(halves[1])) if halves[1] else None,
                             "events_per_coin": counts})
    return rows


def main():
    t0 = time.time()
    rng = np.random.default_rng(5)
    rows = study(signals(), rng)
    tested = [r for r in rows if "p_value" in r]
    alpha = 0.05 / max(len(tested), 1)
    for r in tested:
        same_sign = (r["first_half_pct"] or 0) * (r["second_half_pct"] or 0) > 0
        r["significant"] = r["p_value"] < alpha
        r["stable"] = bool(same_sign)
    with open(OUT, "w") as fh:
        json.dump({"alpha": alpha, "n_tests": len(tested), "rows": rows}, fh, indent=1, default=float)
    print(f"{len(tested)} tests, Bonferroni alpha {alpha:.4f}, {time.time() - t0:.0f}s\n")
    print(f"{'signal':13s} {'side':5s} {'days':>4s} {'events':>6s} {'excess':>8s} {'hit%':>5s} {'p':>7s} "
          f"{'1st half':>8s} {'2nd half':>8s}  verdict")
    for r in rows:
        if "p_value" not in r:
            print(f"{r['signal']:13s} {r['side']:5s} {r['h']:4d} {r['events']:6d}  {r['note']}")
            continue
        v = ("SIGNIFICANT" + (" + stable" if r["stable"] else " but flips") if r["significant"]
             else ("weak (p<0.05)" if r["p_value"] < 0.05 else "-"))
        print(f"{r['signal']:13s} {r['side']:5s} {r['h']:4d} {r['events']:6d} {r['mean_excess_pct']:+7.2f}% "
              f"{r['hit_rate_pct']:5.0f} {r['p_value']:7.4f} {r['first_half_pct']:+7.2f}% {r['second_half_pct']:+7.2f}%  {v}")


if __name__ == "__main__":
    main()
