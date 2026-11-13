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
          "its trades and still average positive R. Fees, slippage and tax then take roughly 0.1-0.3R a trade.",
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
         "repeated across 5 years, 5 coins, spot and perps, 1h and 4h). Costs and funding included; after-tax",
         "uses India's 30% on each gain with no loss offset.", "",
         f"Tests run: {lb.get('n_tests', 0)}. To pass, a strategy's average R must stay above zero even at a",
         f"{100 * (1 - lb.get('alpha', 0.05)):.2f}% confidence lower bound (strict, because trying many strategies",
         "makes some look good by luck), beat random entries, and be positive after tax on most coins.", "",
         "| strategy | family | best market/tf | trades | avg R | lower bound | random-entry avg R | after tax | passed |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, m in META.items():
        r = best.get(name)
        if not r:
            L.append(f"| {name} | {m['family']} | not run | | | | | | |")
            continue
        L.append(f"| {name} | {m['family']} | {r['market']} {r['tf']} | {r['trades']:,} | {r['expectancy_r']:+.2f} | "
                 f"{r['expectancy_r_lower_bound']:+.2f} | {r['null_expectancy_r']:+.2f} | "
                 f"{r['avg_oos_after_tax_pct']:+.1f}% | {'yes' if r['passes'] else 'no'} |")
    ts = json.load(open(TREND_STUDY)) if os.path.exists(TREND_STUDY) else None
    if ts:
        L += ["", "## Portfolio study: trend following on 13 coins", "",
              f"All {len(ts['symbols'])} coins traded together as one account (max 6 positions, max 4 in one direction),",
              "4h bars, textbook parameters fixed in advance (nothing tuned), each variant compared with random",
              "entries that use the same exits. After-tax uses 30% on every winning trade with no loss offset.", "",
              "| strategy | exit | BTC filter | market | trades | avg R | random avg R | CAGR | max drawdown | after tax | last 12 months |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in sorted(ts["variants"], key=lambda r: -r["expectancy_r"])[:12]:
            L.append(f"| {r['strategy']} | {r['exit']} | {r['regime']} | {r['market']} | {r['trades']:,} | "
                     f"{r['expectancy_r']:+.2f} | {r['null_expectancy_r']:+.2f} | {r['cagr_pct']:+.1f}% | "
                     f"{r['max_drawdown_pct']:.0f}% | {r['after_tax_return_pct']:+.0f}% | {r['holdout_12m_pct']:+.1f}% |")
        L += ["", f"(Top 12 of {len(ts['variants'])} by average R. BTC buy and hold over the same period: "
              f"{ts['btc_buy_hold_pct']:+.1f}%.)", "",
              "**What it shows:** the best-looking variants all use the long hold (`hold28d`), and random entries",
              "with the same hold did just as well. The positive R came from the exit (a wide stop and a month-long",
              "hold that rides crypto's big moves), not from the trend signal. And with India's tax applied trade",
              "by trade, high-turnover strategies can owe more tax than they made.", ""]
    al = json.load(open(ALLOC)) if os.path.exists(ALLOC) else None
    if al:
        L += ["", "## Low-turnover study: regime allocation, momentum, funding carry", "",
              "Daily bars, 13 coins, about 5 years. India's 30% tax charged on every sale with a gain, no loss",
              "offset; everything sold on the last day so all tax is counted. 'Beats random' = share of 300",
              "random versions (same number of switches or picks, random timing) that the strategy beat.", "",
              f"BTC buy and hold over the whole period: {al['btc_buy_hold']['cagr_pct']:+.1f}% a year after tax, "
              f"max drawdown {al['btc_buy_hold']['max_drawdown_pct']:.0f}%.", "",
              "| strategy | trades | a year after tax | before tax | max drawdown | last 12 months | beats random |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
        for r in al["regime"] + al["momentum"]:
            flag = " (exploratory)" if r.get("exploratory") else ""
            L.append(f"| {r['name']}{flag} | {r['trades']} | {r['cagr_pct']:+.1f}% | {r['pre_tax_cagr_pct']:+.1f}% | "
                     f"{r['max_drawdown_pct']:.0f}% | {r['last_12m_pct']:+.1f}% | {r['beats_random_pct']:.0f}% |")
        for r in al["carry"]:
            L.append(f"| {r['name']} | {r['trades']} | {r['cagr_pct']:+.2f}% | | {r['worst_sleeve_drawdown_pct']:.1f}% | "
                     f"{r['last_12m_pct']:+.2f}% | |")
        L += ["", "**What it shows:**", "",
              "- **BTC regime allocation** (hold BTC above its 100- or 200-day average, else USDT) is the best result",
              "  so far: about +16-17% a year after tax with roughly half of buy-and-hold's drawdown, from only",
              "  16-24 trades in five years. It beat about 89% of random timings: encouraging, not proof.",
              "- **Weekly momentum has a real signal** (it beat every random pick before tax) **but India's tax",
              "  destroys it**: hundreds of trades, each winning one taxed, no credit for losers.",
              "- **Funding carry** is very safe and very small: under 1% a year after tax.", ""]
    rb = json.load(open(ROBUST)) if os.path.exists(ROBUST) else None
    if rb:
        bh = rb["btc_buy_hold"]
        g = rb["grid"]
        L += ["", "## Is the regime rule robust? (same start date for every variant)", "",
              f"BTC buy and hold over the same {rb['days_traded']} days: {bh['cagr_pct']:+.1f}% a year after tax, "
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
              "**What it shows:** the rule is a robust **risk reducer** for BTC (every setting cut the worst",
              "drawdown) but not a return booster (it usually gave up some return in strong rallies), and it does",
              "not carry over to choppier coins. Nothing tested so far beats simply holding BTC on return after",
              "India's tax.", ""]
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
              "on 'up', short on 'down' (or only when confident), paying 0.05% fee + 0.02% slippage per side, funding,",
              "and 30% tax on each winning trade.", "",
              "| coin | candles | accuracy | trades a day | a year before costs | a year after costs and tax | buy and hold after tax |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
        for tf, rows in ml.items():
            for r in rows:
                s0 = r["gbm"]["strategies"]["0.0"]
                L.append(f"| {r['symbol']} | {tf} | {r['gbm']['accuracy_pct']:.1f}% | {s0['trades_per_day']:.0f} | "
                         f"{s0['gross_cagr_pct']:+.0f}% | {s0['after_tax_cagr_pct']:+.0f}% | {r['buy_hold_after_tax_cagr_pct']:+.0f}% |")
        L += ["", "**What it shows:** the model predicts direction better than a coin flip (53-55%, up to 58-59% when",
              "it is most confident), and that is worth a lot before costs. But every flip pays fees and slippage on",
              "both sides: at 9-31 trades a day the costs exceed the edge many times over and the account is wiped out.",
              "A synthetic predictor needs about 64-65% accuracy on 1h candles to break even after costs and tax; on",
              "15m candles even 70% loses everything. Small, frequent trades cannot work at retail costs.", ""]
    L += ["", "## What the results say", "",
          "- **Nothing passed yet.** That is a normal, useful result: it stops the bot from trading noise.",
          "- **Costs decide most short-timeframe strategies.** On 1h bars the random-entry baseline loses about",
          "  0.2-0.3R a trade purely from fees and slippage, and most strategies land near it.",
          "- **Trend following looked closest on single coins**, but on a 13-coin portfolio with fixed textbook",
          "  settings it did not beat random entries that used the same exits (see the portfolio study above).",
          "- **The exit mattered more than the entry**: wide stops and month-long holds turned random entries",
          "  positive before tax; India's per-trade tax then erased it.",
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
                                                         "avg_oos_after_tax_pct", "passes")} for r in per],
            "portfolio": [{k: r[k] for k in ("exit", "regime", "market", "trades", "expectancy_r", "null_expectancy_r",
                                              "cagr_pct", "max_drawdown_pct", "after_tax_return_pct",
                                              "holdout_12m_pct", "by_regime_r", "passes")} for r in port],
        }
    doc = {"note": "Measured on Binance history. status=no_edge means: do not trade it on its own; it may still be "
                   "used as context. Re-generated by python -m autotrader.knowledge.build.",
           "findings": [
               "Costs: on 1h bars random entries lose about 0.2-0.3R a trade from fees and slippage alone.",
               "Candlestick patterns alone moved the expected way about as often as no pattern (about 49-51%).",
               "Trend signals did not beat random entries with the same exits on a 13-coin portfolio (4h).",
               "Long holds with wide stops had positive average R, but random entries with the same exit did too.",
               "India tax (30% per winning trade, no loss offset) can exceed the profit of high-turnover strategies.",
           ],
           "cards": cards}
    al = json.load(open(ALLOC)) if os.path.exists(ALLOC) else None
    if al:
        doc["allocation_strategies"] = {
            "status_note": "regime_btc is the only candidate so far: best after-tax result, lowest turnover, about half "
                           "the drawdown of buy and hold, but not statistically proven (beats ~89% of random timings).",
            "results": [{k: r[k] for k in ("name", "trades", "cagr_pct", "pre_tax_cagr_pct", "max_drawdown_pct",
                                            "last_12m_pct", "beats_random_pct") if k in r}
                        for r in al["regime"] + al["momentum"]],
            "carry": al["carry"]}
        doc["findings"].append("BTC regime allocation (hold BTC above its 200-day average) is the only candidate: "
                               "+17% a year after tax, -41% max drawdown vs -75% buy and hold, 16 trades in 5 years.")
        doc["findings"].append("Cross-sectional momentum has a real pre-tax signal, but per-trade tax makes it lose.")
    sg = json.load(open(SIGNALS)) if os.path.exists(SIGNALS) else None
    if sg:
        doc["signal_study"] = sg
        doc["findings"].append("New data (funding, basis, taker flow, capitulation): no signal passes. A high perp "
                               "premium (basis) hinted at continuation (p~0.015, stable in both halves); it is being "
                               "forward-tested as a shadow signal, not traded.")
    if any(os.path.exists(p) for p in ML.values()):
        doc["findings"].append("Machine learning on 1h/15m candles (40+ features, monthly walk-forward) predicts the next "
                               "candle 53-55% right (58-59% when confident), but flipping long/short on it is wiped out "
                               "by fees and slippage; breakeven needs ~64-65% on 1h, and even 70% loses on 15m.")
    sw = [os.path.join(os.path.dirname(HERE), "research", f"swing_study_{tf}.json") for tf in ("4h", "1d")]
    if any(os.path.exists(p) for p in sw):
        doc["findings"].append("Turning-point model (swings of 5%/10% on 4h/1d, monthly walk-forward): knows the current "
                               "swing's direction 59-66% of the time but cannot predict how far a move goes (correlation "
                               "~0). Long/short loses everywhere; long-or-flat on BTC daily matches buy and hold before "
                               "tax but ~26 taxed trades a year bring it to about zero.")
        doc["findings"].append("Valuation (Mayer multiple) alone hurts; the 200-day regime rule plus a 50% trim above "
                               "Mayer 2.4 matched buy and hold on return (+22.4% vs +23.6%/yr, 2018-2026, after tax) with "
                               "a -54% instead of -77% worst drawdown.")
    rb = json.load(open(ROBUST)) if os.path.exists(ROBUST) else None
    if rb:
        g, bh = rb["grid"], rb["btc_buy_hold"]
        doc["regime_robustness"] = rb
        doc["findings"].append(
            f"On a fair common start date, BTC buy and hold made {bh['cagr_pct']:+.1f}%/yr after tax; the regime rule beat "
            f"it on return in {sum(1 for x in g if x['cagr_pct'] > bh['cagr_pct'])} of {len(g)} settings but had a "
            f"smaller drawdown in {sum(1 for x in g if x['max_drawdown_pct'] > bh['max_drawdown_pct'])} of {len(g)}: "
            "it is a risk reducer, not a return booster, and it does not carry over to choppy coins (BNB, XRP).")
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
