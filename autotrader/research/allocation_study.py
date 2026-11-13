"""Low-turnover strategies, judged after costs and India's per-trade tax.

  python -m autotrader.research.allocation_study

1. Regime allocation: hold BTC (or BTC+ETH) only while it is above its N-day
   average (with a +/-2% band against whipsaws), else USDT.
   Null: the same on/off series shifted to random dates (same number of
   switches, same time invested, random timing).
2. Cross-sectional momentum: every 7 days hold the K coins with the best
   N-day return (only those with a positive return), equal weight.
   Null: K random coins each week, invested in the same weeks.
3. Funding carry: when the perp's funding rate is high, hold spot long + perp
   short in equal size and collect funding; exit when it falls. Real funding
   history, both legs' prices, fees on all four fills, tax on each closed carry.

Every run sells everything on the last day, so all tax is counted.
"""

import json
import os
import time

import numpy as np

from ..backtest.allocation import run_allocation, stats
from ..core import resample
from ..data import get_bars, get_funding

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "allocation_study.json")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT",
           "LINKUSDT", "LTCUSDT", "TRXUSDT", "DOTUSDT", "BCHUSDT"]
CARRY = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
N_NULL = 300
TAX = 0.30


def daily_panel():
    bars = {s: resample(get_bars(s, "1h", refresh=False), "1d") for s in SYMBOLS}
    common = sorted(set.intersection(*(set(b.t.tolist()) for b in bars.values())))
    idx = {s: {t: i for i, t in enumerate(b.t)} for s, b in bars.items()}
    o = np.array([[bars[s].o[idx[s][t]] for s in SYMBOLS] for t in common])
    c = np.array([[bars[s].c[idx[s][t]] for s in SYMBOLS] for t in common])
    return np.array(common), o, c


def sma(x, n):
    out = np.full(len(x), np.nan)
    cs = np.cumsum(np.insert(x, 0, 0.0))
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def liquidate_last(w):
    w = w.copy()
    w[-2:] = 0.0          # decided on the second-to-last close, sold on the last open
    return w


def summary(res, t, c_btc=None):
    eq = res["equity"]
    s = stats(eq)
    year = 365
    s.update(trades=res["trades"], tax_paid=res["tax_paid"], fees_paid=res["fees_paid"],
             last_12m_pct=100 * (eq[-1] / eq[-1 - year] - 1) if len(eq) > year else None)
    return s


# ---------------------------------------------------------------- 1. regime allocation

def regime_onoff(c, n, band=0.02):
    m = sma(c, n)
    on = np.zeros(len(c), bool)
    state = False
    for d in range(len(c)):
        if not np.isfinite(m[d]):
            continue
        if not state and c[d] > m[d] * (1 + band):
            state = True
        elif state and c[d] < m[d] * (1 - band):
            state = False
        on[d] = state
    return on


def study_regime(t, o, c, rng):
    out = []
    K = o.shape[1]
    for assets, label in (([0], "BTC"), ([0, 1], "BTC+ETH")):
        for n in (100, 200):
            on = regime_onoff(c[:, 0], n)                      # BTC's own trend decides
            w = np.zeros((len(t), K))
            for k in assets:
                w[on, k] = 1.0 / len(assets)
            res = run_allocation(o, c, liquidate_last(w), tax=TAX)
            pre = run_allocation(o, c, liquidate_last(w), tax=0.0)
            warm = n                                           # random shifts only inside the tradable span
            nulls = []
            for _ in range(N_NULL):
                sh = np.roll(on[warm:], rng.integers(1, len(on) - warm))
                wn = np.zeros_like(w)
                for k in assets:
                    wn[warm:, k] = sh / len(assets)
                nulls.append(stats(run_allocation(o, c, liquidate_last(wn), tax=TAX)["equity"])["cagr_pct"])
            bh = np.zeros_like(w)
            bh[n:, assets] = 1.0 / len(assets)                 # buy and hold over the same span
            s = summary(res, t)
            s.update(name=f"regime {label} SMA{n}", pre_tax_cagr_pct=stats(pre["equity"])["cagr_pct"],
                     time_invested_pct=100 * on.mean(),
                     null_cagr_median=float(np.median(nulls)),
                     beats_random_pct=100 * float((np.array(nulls) < s["cagr_pct"]).mean()),
                     buy_hold=summary(run_allocation(o, c, liquidate_last(bh), tax=TAX, hold=True), t))
            out.append(s)
    return out


# ---------------------------------------------------------------- 2. cross-sectional momentum

def study_momentum(t, o, c, rng):
    out = []
    T, K = c.shape
    for look in (30, 90):
        for top in (2, 3):
            w = np.zeros((T, K))
            held = np.zeros(T, int)
            cur = np.zeros(K)
            for d in range(look, T):
                if (d - look) % 7 == 0:
                    mom = c[d] / c[d - look] - 1
                    pick = [k for k in np.argsort(-mom)[:top] if mom[k] > 0]
                    cur = np.zeros(K)
                    for k in pick:
                        cur[k] = 1.0 / top
                w[d] = cur
                held[d] = int((cur > 0).sum())
            res = run_allocation(o, c, liquidate_last(w), tax=TAX)
            pre = run_allocation(o, c, liquidate_last(w), tax=0.0)
            nulls = []
            for _ in range(N_NULL):
                wn = np.zeros((T, K))
                cur = np.zeros(K)
                for d in range(look, T):
                    if (d - look) % 7 == 0:
                        cur = np.zeros(K)
                        for k in rng.choice(K, size=held[d], replace=False):
                            cur[k] = 1.0 / top
                    wn[d] = cur
                nulls.append(stats(run_allocation(o, c, liquidate_last(wn), tax=TAX)["equity"])["cagr_pct"])
            ew = np.zeros((T, K))
            ew[look:] = 1.0 / K                                # equal-weight buy and hold of all 13
            s = summary(res, t)
            s.update(name=f"momentum top{top} {look}d weekly", pre_tax_cagr_pct=stats(pre["equity"])["cagr_pct"],
                     time_invested_pct=100 * float((held > 0).mean()),
                     null_cagr_median=float(np.median(nulls)),
                     beats_random_pct=100 * float((np.array(nulls) < s["cagr_pct"]).mean()),
                     buy_hold=summary(run_allocation(o, c, liquidate_last(ew), tax=TAX, hold=True), t))
            out.append(s)
    return out


def study_momentum_slow(t, o, c, rng):
    """Exploratory (designed after seeing the weekly results): the same signal,
    traded slowly. Rebalance every 28 days; keep a holding while it stays in the
    top `keep`; hold nothing while BTC is below its 200-day average."""
    out = []
    T, K = c.shape
    btc_on = regime_onoff(c[:, 0], 200)
    for look in (30, 90):
        for top, keep in ((2, 5), (3, 6)):
            for use_regime in (False, True):
                w = np.zeros((T, K))
                held = np.zeros(T, int)
                cur = np.zeros(K)
                for d in range(max(look, 200), T):
                    if use_regime and not btc_on[d]:
                        cur = np.zeros(K)
                    elif (d - look) % 28 == 0 or (use_regime and not cur.any() and btc_on[d]):
                        mom = c[d] / c[d - look] - 1
                        rank = list(np.argsort(-mom))
                        stay = [k for k in np.flatnonzero(cur) if rank.index(k) < keep and mom[k] > 0]
                        add = [k for k in rank if mom[k] > 0 and k not in stay][: max(0, top - len(stay))]
                        cur = np.zeros(K)
                        for k in stay + add:
                            cur[k] = 1.0 / top
                    w[d] = cur
                    held[d] = int((cur > 0).sum())
                res = run_allocation(o, c, liquidate_last(w), tax=TAX)
                pre = run_allocation(o, c, liquidate_last(w), tax=0.0)
                nulls = []
                for _ in range(N_NULL):
                    wn = np.zeros((T, K))
                    cur = np.zeros(K)
                    for d in range(max(look, 200), T):
                        if held[d] != held[d - 1] or (d - look) % 28 == 0:
                            cur = np.zeros(K)
                            for k in rng.choice(K, size=held[d], replace=False):
                                cur[k] = 1.0 / top
                        wn[d] = cur
                    nulls.append(stats(run_allocation(o, c, liquidate_last(wn), tax=TAX)["equity"])["cagr_pct"])
                s = summary(res, t)
                s.update(name=f"slow mom top{top}/keep{keep} {look}d{' +BTCfilter' if use_regime else ''}",
                         pre_tax_cagr_pct=stats(pre["equity"])["cagr_pct"], exploratory=True,
                         time_invested_pct=100 * float((held > 0).mean()),
                         null_cagr_median=float(np.median(nulls)),
                         beats_random_pct=100 * float((np.array(nulls) < s["cagr_pct"]).mean()),
                         buy_hold={"cagr_pct": float("nan")})
                out.append(s)
    return out


# ---------------------------------------------------------------- 3. funding carry

def carry_sleeve(sym, enter, exit_, always=False, fee_spot=0.001, fee_perp=0.0005, slip=0.0005):
    spot = get_bars(sym, "1h", refresh=False)
    perp = get_bars(sym, "1h", market="perp", refresh=False)
    ft, fr = get_funding(sym, refresh=False)
    sp = {int(t): p for t, p in zip(spot.t, spot.o)}
    pp = {int(t): p for t, p in zip(perp.t, perp.o)}
    eq, peak, mdd = 1.0, 1.0, 0.0
    pos, n_trades, tax_paid = None, 0, 0.0
    curve = []
    cost_rt = 2 * (fee_spot + fee_perp) + 4 * slip            # four fills per round trip, as a share of notional
    for t, rate in zip(ft.tolist(), fr.tolist()):
        s, p = sp.get(t - t % 3_600_000), pp.get(t - t % 3_600_000)
        if s is None or p is None:
            continue
        if pos is not None:
            pos["funding"] += rate * p / pos["p0"]             # short receives positive funding, per unit notional
            if not always and rate < exit_:
                basis = (s / pos["s0"] - 1) - (p / pos["p0"] - 1)
                pnl = 0.5 * (pos["funding"] + basis - cost_rt)  # half the capital per leg: return on total capital
                tx = TAX * pnl if pnl > 0 else 0.0
                eq *= 1 + pnl - tx
                tax_paid += tx
                pos = None
                n_trades += 1
        elif always or rate >= enter:
            pos = {"s0": s, "p0": p, "funding": 0.0}
        open_val = eq if pos is None else eq * (1 + 0.5 * (pos["funding"] - cost_rt / 2))
        peak = max(peak, open_val)
        mdd = min(mdd, open_val / peak - 1)
        curve.append((t, open_val))
    if pos is not None:                                         # close at the end
        s, p = spot.c[-1], perp.c[-1]
        basis = (s / pos["s0"] - 1) - (p / pos["p0"] - 1)
        pnl = 0.5 * (pos["funding"] + basis - cost_rt)
        tx = TAX * pnl if pnl > 0 else 0.0
        eq *= 1 + pnl - tx
        tax_paid += tx
        n_trades += 1
    years = (ft[-1] - ft[0]) / (365 * 86_400_000)
    last_year = [v for tt, v in curve if tt >= ft[-1] - 365 * 86_400_000]
    return {"cagr_pct": 100 * (eq ** (1 / years) - 1), "trades": n_trades, "max_drawdown_pct": 100 * mdd,
            "tax_paid_frac": tax_paid, "last_12m_pct": 100 * (last_year[-1] / last_year[0] - 1) if last_year else None}


def study_carry():
    out = []
    for enter, label in ((0.0002, "enter 0.02%"), (0.0003, "enter 0.03%"), (0.0005, "enter 0.05%"), (None, "always on")):
        sleeves = {s: carry_sleeve(s, enter or 0, 0.00005, always=enter is None) for s in CARRY}
        out.append({"name": f"funding carry {label}", "cagr_pct": float(np.mean([v["cagr_pct"] for v in sleeves.values()])),
                    "trades": int(sum(v["trades"] for v in sleeves.values())),
                    "worst_sleeve_drawdown_pct": float(min(v["max_drawdown_pct"] for v in sleeves.values())),
                    "last_12m_pct": float(np.mean([v["last_12m_pct"] for v in sleeves.values()])),
                    "per_coin_cagr": {k: round(v["cagr_pct"], 2) for k, v in sleeves.items()}})
    return out


def main():
    t0 = time.time()
    rng = np.random.default_rng(7)
    t, o, c = daily_panel()
    regime = study_regime(t, o, c, rng)
    mom = study_momentum(t, o, c, rng) + study_momentum_slow(t, o, c, rng)
    carry = study_carry()
    btc_bh = summary(run_allocation(o, c, liquidate_last(np.tile(np.eye(len(SYMBOLS))[0], (len(t), 1))), tax=TAX,
                                    hold=True), t)
    out = {"generated": time.time(), "days": len(t), "btc_buy_hold": btc_bh, "regime": regime, "momentum": mom,
           "carry": carry, "n_null": N_NULL}
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=float)
    print(f"{len(t)} days, {len(SYMBOLS)} coins, {N_NULL} random runs per variant, {time.time() - t0:.0f}s")
    print(f"BTC buy and hold (after tax at the end): CAGR {btc_bh['cagr_pct']:+.1f}%, max DD {btc_bh['max_drawdown_pct']:.0f}%\n")
    print(f"{'strategy':28s} {'trades':>6s} {'CAGR':>7s} {'preTax':>7s} {'maxDD':>6s} {'Sharpe':>6s} {'last12m':>8s} "
          f"{'random':>7s} {'beats%':>6s} {'B&H CAGR':>9s}")
    for r in regime + mom:
        print(f"{r['name']:28s} {r['trades']:6d} {r['cagr_pct']:+7.1f} {r['pre_tax_cagr_pct']:+7.1f} "
              f"{r['max_drawdown_pct']:6.0f} {r['sharpe']:6.2f} {r['last_12m_pct']:+8.1f} {r['null_cagr_median']:+7.1f} "
              f"{r['beats_random_pct']:6.0f} {r['buy_hold']['cagr_pct']:+9.1f}")
    print()
    for r in carry:
        print(f"{r['name']:28s} {r['trades']:6d} {r['cagr_pct']:+7.2f} (after tax, on total capital)  "
              f"worst DD {r['worst_sleeve_drawdown_pct']:.1f}%  last12m {r['last_12m_pct']:+.2f}%  {r['per_coin_cagr']}")


if __name__ == "__main__":
    main()
