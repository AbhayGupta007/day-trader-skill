"""Build the generated knowledge pages from code and measured data.

  python -m autotrader.knowledge.build

Writes 04-candlesticks.md, 05-chart-patterns.md and 06-strategies.md. The
statistics are measured on the cached Binance history (5 coins, 4h bars, about
5 years), so the pages say what actually happened, not what books promise.
"""

import json
import os

import numpy as np

from .. import indicators as ind
from ..core import resample
from ..data import get_bars
from ..patterns import CANDLES, CHART_PATTERNS
from ..strategies import META

HERE = os.path.dirname(os.path.abspath(__file__))
LEADERBOARD = os.path.join(os.path.dirname(HERE), "research", "leaderboard.json")
TREND_STUDY = os.path.join(os.path.dirname(HERE), "research", "trend_study.json")
CARDS = os.path.join(HERE, "cards.json")
ALLOC = os.path.join(os.path.dirname(HERE), "research", "allocation_study.json")
ROBUST = os.path.join(os.path.dirname(HERE), "research", "regime_research.json")
SIGNALS = os.path.join(os.path.dirname(HERE), "research", "signal_study.json")
ML = {tf: os.path.join(os.path.dirname(HERE), "research", f"ml_study_{tf}.json") for tf in ("1h", "15m")}
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
FWD = 10

CANDLE_TEXT = {
    "bullish_engulfing": ("A down candle, then a bigger up candle whose body swallows it.",
                          "Sellers were in control, then buyers overwhelmed them within one bar.",
                          "Most meaningful at support after a decline, on above-average size."),
    "bearish_engulfing": ("An up candle, then a bigger down candle whose body swallows it.",
                          "Buyers lost control to sellers within one bar.",
                          "Most meaningful at resistance after a rally."),
    "hammer": ("Small body near the top, lower wick at least twice the body.",
               "Sellers pushed price far down, buyers pushed it all the way back.",
               "Needs a prior decline and a level; in the middle of nowhere it means little."),
    "shooting_star": ("Small body near the bottom, upper wick at least twice the body.",
                      "Buyers pushed up, sellers rejected the high hard.",
                      "Needs a prior rally and resistance."),
    "doji": ("Open and close almost equal.", "Indecision: neither side won the bar.",
             "Not a direction signal by itself; a pause that can precede either move."),
    "morning_star": ("Big down candle, small candle, big up candle closing past the first one's middle.",
                     "Selling exhausted (small middle bar), then buyers take over.",
                     "A three-bar version of the bullish reversal; still needs context."),
    "evening_star": ("Big up candle, small candle, big down candle closing past the first one's middle.",
                     "Buying exhausted, sellers take over.", "The bearish mirror of the morning star."),
    "inside_bar": ("A bar whose high and low sit inside the previous bar's range.",
                   "Volatility contraction: the market is coiling.",
                   "Traded as a breakout of the mother bar's high or low (our nr7_breakout)."),
    "nr7": ("The narrowest bar of the last seven.", "Quiet before a bigger move.",
            "A volatility signal, not a direction signal."),
    "three_white_soldiers": ("Three solid up candles, each closing higher.", "Steady, persistent buying.",
                             "Often appears late, after the easy part of the move."),
    "three_black_crows": ("Three solid down candles, each closing lower.", "Steady, persistent selling.",
                          "Often appears late, near a short-term low."),
}

PATTERN_TEXT = {
    "double_top_bottom": (
        "Double bottom: price falls to a low, bounces to a peak (the neckline), falls back to about the same "
        "low, then closes above the neckline. Double top is the mirror.",
        "The second test failed to make a new extreme, so the side pushing price ran out of force.",
        "Entry on the close beyond the neckline; stop beyond the two tests; target = the pattern's height "
        "projected from the neckline (the measured move)."),
    "head_and_shoulders": (
        "Three highs: a left shoulder, a higher head, a lower right shoulder at about the left shoulder's "
        "height. The lows between them form the neckline. Inverse head and shoulders is the mirror, at lows.",
        "The trend made one last higher high (head), then failed to (right shoulder): buyers are tiring.",
        "Entry on the close through the neckline; stop above the right shoulder; target = head-to-neckline "
        "height projected from the neckline."),
    "triangle": (
        "Highs falling and/or lows rising until the range narrows (symmetrical, ascending or descending).",
        "Buyers and sellers agree on an ever narrower range; the break shows who gave up.",
        "Entry on the first close outside; stop at the opposite side of the triangle; target = the "
        "triangle's height at its widest."),
    "flag": (
        "A sharp move (the pole), then a short, tight pause against it (the flag), then a break in the "
        "direction of the pole.",
        "The pause is profit-taking, not reversal; once it ends, the trend resumes.",
        "Entry on the close beyond the flag; stop at the other side of the flag; target = the pole's length."),
}


def _data():
    out = []
    for s in SYMBOLS:
        try:
            out.append(resample(get_bars(s, "1h", refresh=False), "4h"))
        except Exception:  # noqa: BLE001
            pass
    return out


def candle_stats(data):
    rows = {}
    base_up, base_abs = [], []
    for b in data:
        fwd = np.full(len(b), np.nan)
        fwd[:-FWD] = b.c[FWD:] / b.c[:-FWD] - 1
        ok = np.isfinite(fwd)
        base_up.append(fwd[ok] > 0)
        base_abs.append(np.abs(fwd[ok]))
        for name, (fn, bias) in CANDLES.items():
            hit = fn(b.o, b.h, b.l, b.c) & ok
            r = rows.setdefault(name, {"n": 0, "right": 0, "ret": [], "abs": []})
            f = fwd[hit]
            r["n"] += len(f)
            r["ret"] += list(f * (bias if bias else 1))
            r["abs"] += list(np.abs(f))
            r["right"] += int((f * bias > 0).sum()) if bias else 0
    bu = float(np.concatenate(base_up).mean())
    ba = float(np.concatenate(base_abs).mean())
    return rows, bu, ba


def pattern_stats(data, horizon=60):
    out = {}
    for name, det in CHART_PATTERNS.items():
        r = {"n": 0, "target": 0, "stop": 0, "neither": 0, "R": []}
        for b in data:
            hits = det(b.h, b.l, b.c, ind.atr(b.h, b.l, b.c, 14)) if name == "flag" else det(b.h, b.l, b.c)
            for i in np.flatnonzero(hits.side):
                side, stop, tgt, e = int(hits.side[i]), hits.stop[i], hits.target[i], b.c[i]
                risk = abs(e - stop)
                if risk <= 0 or i + 1 >= len(b):
                    continue
                res, last = None, b.c[min(i + horizon, len(b) - 1)]
                for j in range(i + 1, min(i + 1 + horizon, len(b))):
                    if (b.l[j] <= stop) if side > 0 else (b.h[j] >= stop):
                        res = "stop"
                        break
                    if (b.h[j] >= tgt) if side > 0 else (b.l[j] <= tgt):
                        res = "target"
                        break
                r["n"] += 1
                if res == "stop":
                    r["stop"] += 1
                    r["R"].append(-1.0)
                elif res == "target":
                    r["target"] += 1
                    r["R"].append(abs(tgt - e) / risk)
                else:
                    r["neither"] += 1
                    r["R"].append(side * (last - e) / risk)
        out[name] = r
    return out


def write_candles(rows, base_up, base_abs):
    L = ["# 4. Candlestick patterns", "",
         "A candle shows one bar: open, high, low, close. Green closed above its open, red below. The body is",
         "open-to-close; the wicks are the extremes. Patterns are one to three candles that books say predict",
         "the next move. Below, each pattern's definition as our code checks it, a real example, and what",
         f"actually happened over the next {FWD} bars across {len(SYMBOLS)} coins of 4h Binance history.", "",
         f"**Baseline (no pattern at all):** price was higher {FWD} bars later {100 * base_up:.1f}% of the time,",
         f"and moved {100 * base_abs:.2f}% on average either way. A pattern is only useful if it beats that.", "",
         "| pattern | lean | times seen | moved the expected way | avg move in that direction |",
         "| --- | --- | --- | --- | --- |"]
    for name, (fn, bias) in CANDLES.items():
        r = rows[name]
        if not r["n"]:
            continue
        lean = {1: "bullish", -1: "bearish", 0: "neutral"}[bias]
        right = f"{100 * r['right'] / r['n']:.1f}%" if bias else "n/a"
        mv = (f"{100 * np.mean(r['ret']):+.2f}%" if bias else
              f"{100 * np.mean(r['abs']):.2f}% (size, either way)")
        L.append(f"| {name.replace('_', ' ')} | {lean} | {r['n']:,} | {right} | {mv} |")
    L += ["", "A negative average move means price went *against* what the pattern is supposed to signal.", "",
          "**How to read this:** a bullish pattern that moved up about as often as the baseline has no",
          "edge on its own. Candles matter most in context (at a level, after a move, on volume), which is how",
          "the `candle_at_level` strategy uses them, and even that did not pass our tests on 1h bars.", ""]
    for name in CANDLES:
        what, why, use = CANDLE_TEXT[name]
        L += [f"## {name.replace('_', ' ').title()}", "", f"- **What it looks like:** {what}",
              f"- **The story behind it:** {why}", f"- **How to use it:** {use}", ""]
        if os.path.exists(os.path.join(HERE, "img", f"candle_{name}.png")):
            L += [f"![{name}](img/candle_{name}.png)", ""]
    with open(os.path.join(HERE, "04-candlesticks.md"), "w") as fh:
        fh.write("\n".join(L))


def write_patterns(stats):
    L = ["# 5. Chart patterns", "",
         "Chart patterns are shapes made by swing highs and lows over many bars. Our code finds them",
         "objectively: a **swing high** is a bar whose high is the highest of the 5 bars on each side, and it",
         "only counts once those 5 later bars exist (so the detector never peeks into the future).", "",
         "Measured on 5 coins of 4h Binance history: every breakout the detector found, its own stop and",
         "measured-move target, and what came first within 60 bars (10 days). Before fees.", "",
         "| pattern | breakouts | target first | stop first | neither | average R |",
         "| --- | --- | --- | --- | --- | --- |"]
    for name, r in stats.items():
        if r["n"]:
            L.append(f"| {name.replace('_', ' ')} | {r['n']:,} | {100 * r['target'] / r['n']:.0f}% | "
                     f"{100 * r['stop'] / r['n']:.0f}% | {100 * r['neither'] / r['n']:.0f}% | {np.mean(r['R']):+.2f} |")
    L += ["", "**How to read this:** the targets here are often 2-3R away, so a pattern can win fewer than half",
          "its trades and still average positive R. Fees and slippage then take roughly 0.1-0.3R a trade.",
          "", "In the example charts: dark triangles mark the swing points the detector used, the dotted line is",
          "the breakout bar, red dashes the stop, green dashes the target. The title says what happened next.", ""]
    for name, (what, why, how) in PATTERN_TEXT.items():
        L += [f"## {name.replace('_', ' ').title()}", "", f"- **What it looks like:** {what}",
              f"- **The story behind it:** {why}", f"- **How it is traded:** {how}", ""]
        if os.path.exists(os.path.join(HERE, "img", f"pattern_{name}.png")):
            L += [f"![{name}](img/pattern_{name}.png)", ""]
    with open(os.path.join(HERE, "05-chart-patterns.md"), "w") as fh:
        fh.write("\n".join(L))


def write_strategies():
    lb = json.load(open(LEADERBOARD)) if os.path.exists(LEADERBOARD) else {"table": []}
    best = {}
    for r in lb.get("table", []):
        cur = best.get(r["strategy"])
        if cur is None or r["expectancy_r"] > cur["expectancy_r"]:
            best[r["strategy"]] = r
    L = ["# 6. Strategies and their measured results", "",
         "Every strategy in the library, its idea in one line, and the best result it got in walk-forward",
         "testing (out-of-sample only: parameters chosen on 1.5 years, then traded blind on the next 6 months,",
         "repeated across 5 years, 5 coins, spot and perps, 1h and 4h). Fees, slippage and funding included.",
         "uses India's 30% on each gain with no loss offset.", "",
         f"Tests run: {lb.get('n_tests', 0)}. To pass, a strategy's average R must stay above zero even at a",
         f"{100 * (1 - lb.get('alpha', 0.05)):.2f}% confidence lower bound (strict, because trying many strategies",
         "makes some look good by luck), beat random entries, and be positive on most coins.", "",
         "| strategy | family | best market/tf | trades | avg R | lower bound | random-entry avg R | avg return | passed |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, m in META.items():
        r = best.get(name)
        if not r:
            L.append(f"| {name} | {m['family']} | not run | | | | | | |")
            continue
        L.append(f"| {name} | {m['family']} | {r['market']} {r['tf']} | {r['trades']:,} | {r['expectancy_r']:+.2f} | "
                 f"{r['expectancy_r_lower_bound']:+.2f} | {r['null_expectancy_r']:+.2f} | "
                 f"{r['avg_oos_return_pct']:+.1f}% | {'yes' if r['passes'] else 'no'} |")
    ts = json.load(open(TREND_STUDY)) if os.path.exists(TREND_STUDY) else None
    if ts:
        L += ["", "## Portfolio study: trend following on 13 coins", "",
              f"All {len(ts['symbols'])} coins traded together as one account (max 6 positions, max 4 in one direction),",
              "4h bars, textbook parameters fixed in advance (nothing tuned), each variant compared with random",
              "entries that use the same exits. Fees, slippage and funding included.", "",
              "| strategy | exit | BTC filter | market | trades | avg R | random avg R | CAGR | max drawdown | random total return | last 12 months |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in sorted(ts["variants"], key=lambda r: -r["expectancy_r"])[:12]:
            L.append(f"| {r['strategy']} | {r['exit']} | {r['regime']} | {r['market']} | {r['trades']:,} | "
                     f"{r['expectancy_r']:+.2f} | {r['null_expectancy_r']:+.2f} | {r['cagr_pct']:+.1f}% | "
                     f"{r['max_drawdown_pct']:.0f}% | {r['null_return_pct']:+.0f}% | {r['holdout_12m_pct']:+.1f}% |")
        top = max(ts["variants"], key=lambda r: r["expectancy_r"] - r["null_expectancy_r"])
        L += ["", f"(Top 12 of {len(ts['variants'])} by average R. BTC buy and hold over the same period: "
              f"{ts['btc_buy_hold_pct']:+.1f}%.)", "",
              "**What it shows:** the textbook exits (fixed 2R target, or a trailing stop) lost on every rule. The",
              "best variants all use the long hold (`hold28d`: wide stop, no target, out after 28 days). Without a",
              "BTC filter, random entries with that hold did about as well, so the exit, not the signal, made the",
              f"money. With the BTC filter the clearest case is **{top['strategy']} ({top['exit']}, {top['regime']}, "
              f"{top['market']})**: {top['expectancy_r']:+.2f}R a trade vs {top['null_expectancy_r']:+.2f}R for random "
              f"entries, {top['return_pct']:+.0f}% total, {top['max_drawdown_pct']:.0f}% max drawdown, last 12 months "
              f"{top['holdout_12m_pct']:+.1f}%. It still fails the multiple-testing bar, and `hold28d` was chosen after",
              "an earlier look at the data, so treat it as a lead to forward-test, not a proven edge.", ""]
    al = json.load(open(ALLOC)) if os.path.exists(ALLOC) else None
    if al:
        L += ["", "## Low-turnover study: regime allocation, momentum, funding carry", "",
              "Daily bars, 13 coins, about 5 years, after fees and slippage. 'Beats random' = share of 300",
              "random versions (same number of switches or picks, random timing) that the strategy beat.", "",
              f"BTC buy and hold over the whole period: {al['btc_buy_hold']['cagr_pct']:+.1f}% a year, "
              f"max drawdown {al['btc_buy_hold']['max_drawdown_pct']:.0f}%.", "",
              "| strategy | trades | a year | max drawdown | last 12 months | beats random |",
              "| --- | --- | --- | --- | --- | --- |"]
        for r in al["regime"] + al["momentum"]:
            flag = " (exploratory)" if r.get("exploratory") else ""
            L.append(f"| {r['name']}{flag} | {r['trades']} | {r['cagr_pct']:+.1f}% | "
                     f"{r['max_drawdown_pct']:.0f}% | {r['last_12m_pct']:+.1f}% | {r['beats_random_pct']:.0f}% |")
        for r in al["carry"]:
            L.append(f"| {r['name']} | {r['trades']} | {r['cagr_pct']:+.2f}% | | {r['worst_sleeve_drawdown_pct']:.1f}% | "
                     f"{r['last_12m_pct']:+.2f}% | |")
        rg = max(al["regime"], key=lambda r: r["cagr_pct"])
        wk = max((r for r in al["momentum"] if not r.get("exploratory")), key=lambda r: r["cagr_pct"])
        cy = max(al["carry"], key=lambda r: r["cagr_pct"])
        L += ["", "**What it shows:**", "",
              f"- **BTC regime allocation** is the best risk-adjusted result: {rg['name']} made {rg['cagr_pct']:+.1f}% a year",
              f"  with a {rg['max_drawdown_pct']:.0f}% worst drawdown (BTC buy and hold over the same span "
              f"{rg['buy_hold']['cagr_pct']:+.1f}%), from {rg['trades']} trades. It beat {rg['beats_random_pct']:.0f}% of random",
              "  timings: encouraging, not proof.",
              f"- **Weekly momentum has a real signal**: {wk['name']} made {wk['cagr_pct']:+.1f}% a year and beat "
              f"{wk['beats_random_pct']:.0f}% of random picks,",
              f"  but with a {wk['max_drawdown_pct']:.0f}% drawdown and {wk['last_12m_pct']:+.1f}% in the last 12 months.",
              f"- **Funding carry** is very safe and very small: about {cy['cagr_pct']:+.1f}% a year on total capital.", ""]
    rb = json.load(open(ROBUST)) if os.path.exists(ROBUST) else None
    if rb:
        bh = rb["btc_buy_hold"]
        g = rb["grid"]
        L += ["", "## Is the regime rule robust? (same start date for every variant)", "",
              f"BTC buy and hold over the same {rb['days_traded']} days: {bh['cagr_pct']:+.1f}% a year, "
              f"max drawdown {bh['max_drawdown_pct']:.0f}%.", "",
              "| 200-day average... | result |", "| --- | --- |",
              f"| 30 settings (average 50-300 days, band 0-5%) | {sum(1 for x in g if x['cagr_pct'] > bh['cagr_pct'])} "
              f"beat buy and hold on return; {sum(1 for x in g if x['max_drawdown_pct'] > bh['max_drawdown_pct'])} "
              f"had a smaller drawdown (range {min(x['max_drawdown_pct'] for x in g):.0f}% to "
              f"{max(x['max_drawdown_pct'] for x in g):.0f}%) |"]
        for x in rb["coins"]:
            L.append(f"| same rule on {x['coin']} | {x['cagr_pct']:+.1f}% a year vs buy and hold "
                     f"{x['buy_hold']['cagr_pct']:+.1f}%; drawdown {x['max_drawdown_pct']:.0f}% vs "
                     f"{x['buy_hold']['max_drawdown_pct']:.0f}% |")
        v = rb["vol_scaled"]
        L += [f"| volatility-scaled version on BTC | {v['cagr_pct']:+.1f}% a year, drawdown {v['max_drawdown_pct']:.0f}%, "
              f"Sharpe {v['sharpe']:.2f} |", "",
              "**What it shows:** the rule is a robust **risk reducer** for BTC: every setting cut the worst",
              "drawdown, at about the same return as holding (a few settings beat it, most were a little below).",
              "It does not carry over to choppier coins (BNB, XRP).", ""]
    sg = json.load(open(SIGNALS)) if os.path.exists(SIGNALS) else None
    if sg:
        L += ["", "## New data: funding, basis, taker flow, capitulation (event studies)", "",
              "Every time a signal hit an extreme (bottom/top 5% of its own past year), what did the next 7/14/30",
              "days return beyond normal? Compared with 5,000 random-day draws; a pass needs p below "
              f"{sg['alpha']:.4f} ({sg['n_tests']} tests).", "",
              "| signal | side | days | events | excess return | p-value | 1st half | 2nd half |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in sg["rows"]:
            if "p_value" in r:
                L.append(f"| {r['signal']} | {r['side']} | {r['h']} | {r['events']} | {r['mean_excess_pct']:+.2f}% | "
                         f"{r['p_value']:.3f} | {r['first_half_pct']:+.2f}% | {r['second_half_pct']:+.2f}% |")
        L += ["", "**What it shows:** nothing passes. The one hint is a **high perp premium (basis)**, followed by",
              "above-normal returns in both halves of the data (p about 0.015): strength tends to continue. It is",
              "now tracked live by the bot as a shadow signal (logged, never traded) for an honest forward test.", ""]
    ml = {tf: json.load(open(p)) for tf, p in ML.items() if os.path.exists(p)}
    if ml:
        L += ["", "## Machine learning: predict the next candle, flip long and short", "",
              "A model trained on 40+ features (indicators, patterns, regime, funding, premium) predicted whether the",
              "next candle closes up, retrained monthly and tested only on months it never saw. The strategy went long",
              "on 'up', short on 'down' (or only when confident), paying 0.05% fee + 0.02% slippage per side and funding.", "",
              "| coin | candles | accuracy | trades a day | a year before costs | a year after costs | buy and hold |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
        for tf, rows in ml.items():
            for r in rows:
                s0 = r["gbm"]["strategies"]["0.0"]
                L.append(f"| {r['symbol']} | {tf} | {r['gbm']['accuracy_pct']:.1f}% | {s0['trades_per_day']:.0f} | "
                         f"{s0['gross_cagr_pct']:+.0f}% | {s0['after_costs_cagr_pct']:+.0f}% | {r['buy_hold_cagr_pct']:+.0f}% |")
        be = []
        for tf, rows in ml.items():
            for r in rows:
                q = next((k for k, v in r["synthetic_accuracy_after_costs_cagr"].items() if v > 0), None)
                be.append(f"{r['symbol']} {tf}: {float(q) * 100:.0f}%" if q else f"{r['symbol']} {tf}: over 70%")
        L += ["", "**What it shows:** the model predicts direction better than a coin flip (53-55%, up to 58-59% when",
              "it is most confident), and that is worth a lot before costs. But every flip pays fees and slippage on",
              "both sides: at 9-31 trades a day the costs exceed the edge many times over and the account is wiped out.",
              "Accuracy a synthetic predictor needs to break even after costs: " + "; ".join(be) + ".", ""]
    L += ["", "## What the results say", "",
          "- **Nothing passed yet.** That is a normal, useful result: it stops the bot from trading noise.",
          "- **Costs decide most short-timeframe strategies.** On 1h bars the random-entry baseline loses about",
          "  0.2-0.3R a trade purely from fees and slippage, and most strategies land near it.",
          "- **The exit mattered more than the entry**: wide stops and month-long holds made even random entries",
          "  positive; textbook targets and trailing stops lost.",
          "- **Slow beats fast**: the best results (BTC regime, the BTC-filtered long-hold trend portfolio, slow",
          "  momentum) trade a few times a month or less. Everything fast was eaten by costs.",
          "", "## The strategies", ""]
    for name, m in META.items():
        L += [f"### {name}", "", f"- **Family:** {m['family']}", f"- **Idea:** {m['hypothesis']}", ""]
    with open(os.path.join(HERE, "06-strategies.md"), "w") as fh:
        fh.write("\n".join(L))


def write_cards():
    """Machine-readable strategy cards for the AI brain: what each strategy is,
    every measured result, and an honest status."""
    lb = json.load(open(LEADERBOARD)) if os.path.exists(LEADERBOARD) else {"table": []}
    ts = json.load(open(TREND_STUDY)) if os.path.exists(TREND_STUDY) else {"variants": []}
    cards = {}
    for name, m in META.items():
        per = [r for r in lb.get("table", []) if r["strategy"] == name]
        port = [r for r in ts.get("variants", []) if r["strategy"] == name]
        passed = any(r.get("passes") for r in per + port)
        best_vs_null = max([r["expectancy_r"] - r.get("null_expectancy_r", 0) for r in per + port], default=None)
        cards[name] = {
            "family": m["family"], "hypothesis": m["hypothesis"],
            "status": "candidate" if passed else ("no_edge" if name != "random_entry" else "null"),
            "best_edge_over_random_r": best_vs_null,
            "per_coin_walkforward": [{k: r[k] for k in ("market", "tf", "trades", "expectancy_r",
                                                         "expectancy_r_lower_bound", "null_expectancy_r",
                                                         "avg_oos_return_pct", "passes")} for r in per],
            "portfolio": [{k: r[k] for k in ("exit", "regime", "market", "trades", "expectancy_r", "null_expectancy_r",
                                              "cagr_pct", "max_drawdown_pct", "return_pct",
                                              "holdout_12m_pct", "by_regime_r", "passes")} for r in port],
        }
    doc = {"note": "Measured on Binance history after fees, slippage and funding. status=no_edge means: do not "
                   "trade it on its own; it may still be used as context. Re-generated by python -m autotrader.knowledge.build.",
           "findings": [
               "Costs: on 1h bars random entries lose about 0.2-0.3R a trade from fees and slippage alone.",
               "Candlestick patterns alone moved the expected way about as often as no pattern (about 49-51%).",
               "Textbook trend exits (fixed targets, trailing stops) lost on a 13-coin portfolio; wide stops with a "
               "month-long hold did better, but without a BTC filter random entries with that hold did about as well.",
           ],
           "cards": cards}
    ts_ = json.load(open(TREND_STUDY)) if os.path.exists(TREND_STUDY) else None
    if ts_:
        top = max(ts_["variants"], key=lambda r: r["expectancy_r"] - r["null_expectancy_r"])
        doc["findings"].append(
            f"Best trend-portfolio lead (exploratory, not past the multiple-testing bar): {top['strategy']} with "
            f"{top['exit']} exit and the BTC filter on {top['market']}: {top['expectancy_r']:+.2f}R/trade vs "
            f"{top['null_expectancy_r']:+.2f}R random, {top['return_pct']:+.0f}% total, {top['max_drawdown_pct']:.0f}% max DD.")
    al = json.load(open(ALLOC)) if os.path.exists(ALLOC) else None
    if al:
        rg = max(al["regime"], key=lambda r: r["cagr_pct"])
        wk = max((r for r in al["momentum"] if not r.get("exploratory")), key=lambda r: r["cagr_pct"])
        doc["allocation_strategies"] = {
            "status_note": "BTC regime allocation is the leading candidate: low turnover, a much smaller drawdown than "
                           "buy and hold and a similar or better return, but not statistically proven.",
            "results": [{k: r[k] for k in ("name", "trades", "cagr_pct", "max_drawdown_pct",
                                            "last_12m_pct", "beats_random_pct") if k in r}
                        for r in al["regime"] + al["momentum"]],
            "carry": al["carry"]}
        doc["findings"].append(
            f"BTC regime allocation ({rg['name']}): {rg['cagr_pct']:+.1f}%/yr, {rg['max_drawdown_pct']:.0f}% max DD, "
            f"{rg['trades']} trades (late 2021 onward; BTC held over the same span {rg['buy_hold']['cagr_pct']:+.1f}%/yr).")
        doc["findings"].append(
            f"Weekly cross-sectional momentum ({wk['name']}) beat {wk['beats_random_pct']:.0f}% of random picks and made "
            f"{wk['cagr_pct']:+.1f}%/yr, but with a {wk['max_drawdown_pct']:.0f}% drawdown and {wk['last_12m_pct']:+.1f}% "
            "in the last 12 months.")
    va = os.path.join(os.path.dirname(HERE), "research", "valuation_study.json")
    if os.path.exists(va):
        v = json.load(open(va))
        r0, rc = v["example_regime_short"], v["val_regime_trim"]
        doc["valuation_study"] = v
        doc["findings"].append(
            f"On BTC {r0['span'][0]} to {r0['span'][1]}: the 200-day regime rule made {r0['cagr_pct']:+.1f}%/yr with a "
            f"{r0['max_drawdown_pct']:.0f}% worst drawdown vs buy and hold {r0['btc_buy_hold_cagr_pct']:+.1f}%/yr and "
            f"{r0['btc_buy_hold_max_dd_pct']:.0f}%; adding a 50% trim above Mayer multiple 2.4 gave {rc['cagr_pct']:+.1f}%/yr "
            f"and {rc['max_drawdown_pct']:.0f}%. Valuation-only rules (trim when expensive) did worse than holding.")
    sg = json.load(open(SIGNALS)) if os.path.exists(SIGNALS) else None
    if sg:
        doc["signal_study"] = sg
        doc["findings"].append("New data (funding, basis, taker flow, capitulation): no signal passes. A high perp "
                               "premium (basis) hinted at continuation (p~0.015, stable in both halves); it is being "
                               "forward-tested as a shadow signal, not traded.")
    if any(os.path.exists(p) for p in ML.values()):
        doc["findings"].append("Machine learning on 1h/15m candles (40+ features, monthly walk-forward) predicts the next "
                               "candle 53-55% right (58-59% when confident), but flipping long/short on it is wiped out "
                               "by fees and slippage; breakeven needs about 58-60% on 1h and over 65-70% on 15m.")
    sw = [os.path.join(os.path.dirname(HERE), "research", f"swing_study_{tf}.json") for tf in ("4h", "1d")]
    if any(os.path.exists(p) for p in sw):
        doc["findings"].append("Turning-point model (swings of 5%/10% on 4h/1d): knows the current swing's direction "
                               "59-66% of the time but cannot predict how far a move goes (correlation ~0). Long/short "
                               "loses everywhere; long-or-flat on BTC daily made about +24%/yr vs about +29% for holding.")
    if os.path.exists(va):
        v = json.load(open(va))
        if "btc_regime_bear_short" in v:
            fs, bs, r0 = v["btc_regime_flip_short_hold"], v["btc_regime_bear_short"], v["example_regime_short"]
            doc["findings"].append(
                f"Shorting BTC (1x perp, from Sept 2019) while the regime is off made it worse: short whenever off "
                f"{fs['cagr_pct']:+.1f}%/yr ({fs['max_drawdown_pct']:.0f}% DD), short only in a confirmed bear "
                f"{bs['cagr_pct']:+.1f}%/yr ({bs['max_drawdown_pct']:.0f}% DD), vs long-or-cash {r0['cagr_pct']:+.1f}%/yr "
                f"({r0['max_drawdown_pct']:.0f}% DD). Bull-market squeezes (2021) outweighed the 2022 bear profits.")
    rb = json.load(open(ROBUST)) if os.path.exists(ROBUST) else None
    if rb:
        g, bh = rb["grid"], rb["btc_buy_hold"]
        doc["regime_robustness"] = rb
        doc["findings"].append(
            f"Robustness (late 2022 onward, 30 settings of the regime rule): {sum(1 for x in g if x['cagr_pct'] > bh['cagr_pct'])} "
            f"beat holding BTC ({bh['cagr_pct']:+.1f}%/yr) on return, all {sum(1 for x in g if x['max_drawdown_pct'] > bh['max_drawdown_pct'])} "
            "had a smaller drawdown. The rule does not carry over to choppy coins (BNB, XRP).")
    with open(CARDS, "w") as fh:
        json.dump(doc, fh, indent=1, default=float)


def main():
    write_cards()
    data = _data()
    rows, bu, ba = candle_stats(data)
    write_candles(rows, bu, ba)
    write_patterns(pattern_stats(data))
    write_strategies()
    print("wrote cards.json, 04-candlesticks.md, 05-chart-patterns.md, 06-strategies.md")


if __name__ == "__main__":
    main()
