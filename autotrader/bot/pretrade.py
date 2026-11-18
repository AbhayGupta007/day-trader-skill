"""The pre-trade check: everything worth knowing about one trade before placing it, in one command.

  python -m autotrader.bot.pretrade ETH short --entry 1815 --stop 1852 --target 1715 --setup-type pullback
      [--market perp] [--tf 4h] [--risk-pct 0.5] [--hours 48]

It combines the skills that answer "is this specific trade sound?":
  1. PLAN (exit-plan / budget skills): stop and target on the right side, reward:risk before and after fees and
     slippage, the win rate needed to break even, the size for the planned risk %, leverage and liquidation distance
  2. ENTRY (entry-check skill, for crypto): where price is against the entry now; market or limit; whether a closed
     1h / 4h bar has already gone beyond the entry level
  3. ODDS (time-machine skill): over the last 180 days of this coin's 1h bars, how often a move to the target came
     before a move to the stop (from any bar, same distances, within --hours). This is the base rate a random entry
     gets; your edge is how much better than this you expect to do
  4. HISTORY (backtest tool): the closest backtestable version of the setup type on ~5 years of this coin
  5. KNOWLEDGE: the knowledge page section and the measured research card for the setup type
"""

import argparse
import json
import os
import re
import sys

import numpy as np

from .skills import ROOT, tc as load_tc

KNOW = os.path.join(ROOT, "autotrader", "knowledge")
FEE_SIDE = {"perp": 0.0007, "spot": 0.0015}           # fee + slippage per side, as told to Claude
SECTIONS = {   # setup_type -> knowledge sections (file, heading) and research cards
    "pullback": ([("06-strategies.md", "### adx_pullback")], ["adx_pullback"]),
    "breakout": ([("06-strategies.md", "### donchian_breakout"), ("05-chart-patterns.md", "## Flag")],
                 ["donchian_breakout", "volume_breakout", "flag_breakout"]),
    "breakdown": ([("06-strategies.md", "### donchian_breakout"), ("05-chart-patterns.md", "## Triangle")],
                  ["donchian_breakout", "triangle_breakout"]),
    "trend_continuation": ([("06-strategies.md", "### ema_cross"), ("06-strategies.md", "### tsmom")],
                           ["ema_cross", "tsmom"]),
    "reversal": ([("06-strategies.md", "### rsi2_reversion"), ("05-chart-patterns.md", "## Double Top Bottom")],
                 ["rsi2_reversion", "double_top_bottom"]),
    "range": ([("06-strategies.md", "### bb_reversion")], ["bb_reversion", "stoch_reversion"]),
    "squeeze": ([("06-strategies.md", "### squeeze_breakout"), ("07-crypto.md", "### Funding")], ["squeeze_breakout"]),
    "news": ([("07-crypto.md", "## Risks unique to crypto")], []),
    "other": ([("02-risk-and-sizing.md", "## Size comes from the stop")], []),
}


# ---------------------------------------------------------------- 1. plan

def plan(side, entry, stop, target, market="perp", risk_pct=0.5, equity=10_000.0, max_lev=10):
    """Pure math for the plan. Returns dict with problems (empty = sound)."""
    up = side == "long"
    problems = []
    if (up and stop >= entry) or (not up and stop <= entry):
        problems.append(f"stop {stop:g} is on the wrong side of the entry {entry:g} for a {side}")
    if (up and target <= entry) or (not up and target >= entry):
        problems.append(f"target {target:g} is on the wrong side of the entry {entry:g} for a {side}")
    risk_d, rew_d = abs(entry - stop) / entry, abs(target - entry) / entry
    if problems or risk_d == 0:
        return {"problems": problems}
    cost = 2 * FEE_SIDE[market]                         # round trip, as a fraction of price
    rr = rew_d / risk_d
    rr_net = (rew_d - cost) / (risk_d + cost)
    breakeven = 1 / (1 + rr_net) if rr_net > 0 else 1.0
    notional = equity * risk_pct / 100 / (risk_d + cost)
    lev = 1
    if market == "perp":
        # smallest leverage that keeps margin at or under 20% of equity, but stop well before liquidation
        lev = max(1, min(int(max_lev), int(np.ceil(notional / (equity * 0.2)))))
        while lev > 1 and risk_d > 0.8 * (1 / lev - 0.005):
            lev -= 1
        if risk_d > 0.8 * (1 / lev - 0.005):
            problems.append(f"stop {risk_d:.1%} away is too far even at 1x")
    liq = 1 / lev - 0.005 if market == "perp" else None
    if rr_net < 1:
        problems.append(f"after costs the reward is only {rr_net:.2f}x the risk")
    return {"problems": problems, "risk_pct_dist": round(100 * risk_d, 2), "reward_pct_dist": round(100 * rew_d, 2),
            "rr": round(rr, 2), "rr_after_costs": round(rr_net, 2), "breakeven_win_rate_pct": round(100 * breakeven, 1),
            "cost_in_r": round(cost / risk_d, 3), "notional_usdt": round(notional, 2), "leverage": lev,
            "margin_usdt": round(notional / lev, 2), "liquidation_pct_away": round(100 * liq, 1) if liq else None,
            "loss_at_stop_usdt": round(equity * risk_pct / 100, 2)}


# ---------------------------------------------------------------- 3. odds from the coin's own bars

def odds(h, l, c, risk_d, rew_d, side, horizon, bar_hours=1.0):
    """From every bar's close: does price reach the target distance before the stop distance within `horizon`
    bars? Ties inside one bar count as the stop (conservative). Returns dict of rates in %."""
    n = len(c)
    up = side == "long"
    tgt_first = stop_first = neither = 0
    bars_to = []
    for i in range(n - 1):
        e = c[i]
        hi, lo = h[i + 1:i + 1 + horizon], l[i + 1:i + 1 + horizon]
        if not len(hi):
            break
        if up:
            hit_t, hit_s = hi >= e * (1 + rew_d), lo <= e * (1 - risk_d)
        else:
            hit_t, hit_s = lo <= e * (1 - rew_d), hi >= e * (1 + risk_d)
        it = int(np.argmax(hit_t)) if hit_t.any() else None
        is_ = int(np.argmax(hit_s)) if hit_s.any() else None
        if it is None and is_ is None:
            neither += 1
        elif is_ is None or (it is not None and it < is_):
            tgt_first += 1
            bars_to.append(it + 1)
        else:
            stop_first += 1
            bars_to.append(is_ + 1)
    tot = max(1, tgt_first + stop_first + neither)
    return {"starts": tot, "target_first_pct": round(100 * tgt_first / tot, 1),
            "stop_first_pct": round(100 * stop_first / tot, 1), "neither_pct": round(100 * neither / tot, 1),
            "median_hours_to_resolve": round(float(np.median(bars_to)) * bar_hours, 2) if bars_to else None}


# ---------------------------------------------------------------- 2. entry

def entry_state(side, entry, price, closes_1h, closes_4h):
    up = side == "long"
    gap = (entry - price) / price * 100
    if abs(gap) < 0.15:
        how = "at the market now"
    elif (up and entry < price) or (not up and entry > price):
        how = f"limit order: waits for a {'dip' if up else 'rise'} of {abs(gap):.2f}% to {entry:g}"
    else:
        how = (f"entry {entry:g} is {abs(gap):.2f}% {'above' if up else 'below'} the price: a market order now fills "
               f"worse than planned; for a breakout entry wait for a close beyond {entry:g}")

    def beyond(cl):
        for k, x in enumerate(reversed(cl)):
            if (up and x > entry) or (not up and x < entry):
                return k
        return None
    if how.startswith("limit"):                      # a resting entry: crossing the level is the fill itself
        return {"price_now": price, "gap_pct": round(gap, 2), "how": how}
    b1, b4 = beyond(closes_1h[-24:]), beyond(closes_4h[-12:])
    return {"price_now": price, "gap_pct": round(gap, 2), "how": how,
            "closed_beyond_entry_1h": f"{b1} bars ago" if b1 is not None else "no (last 24h)",
            "closed_beyond_entry_4h": f"{b4} bars ago" if b4 is not None else "no (last 2 days)"}


# ---------------------------------------------------------------- 4. history and 5. knowledge

def history(sym, side, setup_type, tf, risk_d, rr, market):
    from . import setup_test
    trig = {"pullback": ("pullback:20", "up" if side == "long" else "down"),
            "breakout": ("breakout:20", "any"), "breakdown": ("breakout:20", "any"),
            "trend_continuation": ("ema_cross:20/50", "up" if side == "long" else "down"),
            "reversal": ("rsi_below:30" if side == "long" else "rsi_above:70", "any"),
            "range": ("rsi_below:30" if side == "long" else "rsi_above:70", "any"),
            "squeeze": ("breakout:20", "any")}.get(setup_type)
    if not trig:
        return {"note": f"no backtestable version of '{setup_type}'"}
    r = setup_test.run_test(sym, tf, market if side == "long" else "perp", trig[0], side=side, trend=trig[1],
                            stop=f"pct:{100 * risk_d:.2f}", target=f"{rr:.2f}R", nulls=30,
                            years=1 if tf == "15m" else 5)
    return {"tested": f"{trig[0]} {side}, trend {trig[1]}, same stop distance and reward:risk, {tf}",
            "result": setup_test.one_line(r)}


def knowledge(setup_type, words=110):
    secs, cards = SECTIONS.get(setup_type, SECTIONS["other"])
    out = []
    for fname, heading in secs:
        p = os.path.join(KNOW, fname)
        if not os.path.exists(p):
            continue
        txt = open(p).read()
        i = txt.find(heading + "\n")
        if i < 0:
            continue
        level = heading.split()[0]
        body = txt[i + len(heading):]
        m = re.search(r"\n#{1,%d} " % len(level), body)
        body = re.sub(r"<[^>]+>|!\[[^\]]*\]\([^)]*\)", "", body[:m.start()] if m else body)
        w = body.split()
        out.append(f"{fname} {heading.strip('# ')}: " + " ".join(w[:words]) + (" ..." if len(w) > words else ""))
    try:
        cc = json.load(open(os.path.join(KNOW, "cards.json"))).get("cards", {})
    except (OSError, ValueError):
        cc = {}
    for k in cards:
        c = cc.get(k)
        if c:
            best = max((x for x in c.get("per_coin_walkforward", []) if x.get("trades")),
                       key=lambda x: x.get("expectancy_r", -9), default=None)
            out.append(f"research card {k}: status {c.get('status')} ({c.get('hypothesis', '')})"
                       + (f"; best {best['market']} {best['tf']}: {best['expectancy_r']:+.2f}R over {best['trades']} "
                          f"trades vs random {best.get('null_expectancy_r', 0):+.2f}R" if best else ""))
    return out


# ---------------------------------------------------------------- the command

def run(symbol, side, entry, stop, target, setup_type="other", market="perp", tf="4h", risk_pct=0.5, hours=48,
        equity=None):
    tc = load_tc()
    sym = tc.norm_symbol(symbol)
    if equity is None:
        try:
            from .pro_exec import snapshot
            equity = float(snapshot()["equity_usdt"]) or 10_000.0
        except Exception:  # noqa: BLE001
            equity = 10_000.0
    res = {"symbol": sym, "side": side, "entry_price": entry, "stop": stop, "target": target, "setup_type": setup_type,
           "market": market, "equity": equity}
    res["plan"] = plan(side, entry, stop, target, market, risk_pct, equity)
    if res["plan"]["problems"] and "rr" not in res["plan"]:
        return res
    from ..data import get_bars
    end = tc.now_ms()
    mkt = "perp" if market == "perp" else "spot"
    b = get_bars(sym, "1h", end - 180 * 86_400_000, end, mkt, refresh=True)
    price = tc.price(sym, market)
    c4 = b.c[3::4] if len(b.c) > 8 else b.c
    res["entry_check"] = entry_state(side, entry, price, b.c, c4)
    p = res["plan"]
    if hours <= 24:   # intraday trade: 15m bars resolve tight stops and targets far better than 1h bars
        q = get_bars(sym, "15m", end - 60 * 86_400_000, end, mkt, refresh=True)
        res["odds"] = odds(q.h, q.l, q.c, p["risk_pct_dist"] / 100, p["reward_pct_dist"] / 100, side,
                           max(1, int(round(hours * 4))), bar_hours=0.25)
        res["odds"]["window"] = f"last 60 days of 15m bars, within {hours}h"
    else:
        res["odds"] = odds(b.h, b.l, b.c, p["risk_pct_dist"] / 100, p["reward_pct_dist"] / 100, side, int(hours))
        res["odds"]["window"] = f"last 180 days of 1h bars, within {hours}h"
    try:
        res["history"] = history(sym, side, setup_type, tf, p["risk_pct_dist"] / 100, p["rr"], market)
    except Exception as e:  # noqa: BLE001
        res["history"] = {"note": f"backtest unavailable: {e}"}
    res["knowledge"] = knowledge(setup_type)
    _log(tc, res)
    return res


def render(r):
    p = r["plan"]
    L = [f"PRE-TRADE CHECK {r['symbol']} {r['market']} {r['side']} ({r['setup_type']}): entry {r['entry_price']:g} "
         f"stop {r['stop']:g} target {r['target']:g}"]
    if "rr" not in p:
        return "\n".join(L + ["REFUSED: " + "; ".join(p["problems"])])
    e = r["entry_check"]
    L += [f"1 PLAN: risk {p['risk_pct_dist']}% / reward {p['reward_pct_dist']}% -> reward:risk {p['rr']} "
          f"({p['rr_after_costs']} after fees+slippage, costs = {p['cost_in_r']}R). Needs {p['breakeven_win_rate_pct']}% "
          f"wins to break even.",
          f"  size for the planned risk: {p['notional_usdt']} USDT notional = margin {p['margin_usdt']} x{p['leverage']}"
          + (f", liquidation about {p['liquidation_pct_away']}% away" if p.get("liquidation_pct_away") else "")
          + f"; loses about {p['loss_at_stop_usdt']} USDT at the stop (equity {r['equity']:,.0f})"]
    if p["problems"]:
        L.append("  PROBLEMS: " + "; ".join(p["problems"]))
    L += [f"2 ENTRY: price now {e['price_now']:g} ({e['gap_pct']:+.2f}% to entry): {e['how']}."
          + (f" Closed beyond the entry: 1h {e['closed_beyond_entry_1h']}, 4h {e['closed_beyond_entry_4h']}"
             if "closed_beyond_entry_1h" in e else "")]
    o = r["odds"]
    L += [f"3 ODDS (base rate, {o['window']}): target first {o['target_first_pct']}%, stop first {o['stop_first_pct']}%, "
          f"neither {o['neither_pct']}% (median {o['median_hours_to_resolve']}h). Break-even needs "
          f"{p['breakeven_win_rate_pct']}%: your setup must beat the base rate by "
          f"{p['breakeven_win_rate_pct'] - o['target_first_pct']:+.1f} points to pay."]
    h = r.get("history", {})
    L += ["4 HISTORY: " + (f"{h['tested']}: {h['result']}" if "result" in h else h.get("note", "n/a"))]
    L += ["5 KNOWLEDGE:"] + [f"  - {k}" for k in r.get("knowledge", [])]
    return "\n".join(L)


def _log(tc, r):
    try:
        with open(tc.tpath("pretrade.jsonl"), "a") as fh:
            fh.write(json.dumps({"ts": tc.now_ms(), **{k: r.get(k) for k in ("symbol", "side", "setup_type", "stop",
                                                                             "target", "plan", "odds")}},
                                default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("symbol")
    a.add_argument("side", choices=["long", "short"])
    a.add_argument("--entry", type=float, required=True)
    a.add_argument("--stop", type=float, required=True)
    a.add_argument("--target", type=float, required=True)
    a.add_argument("--setup-type", default="other", choices=sorted(SECTIONS))
    a.add_argument("--market", default="perp", choices=["perp", "spot"])
    a.add_argument("--tf", default="4h", choices=["15m", "1h", "4h", "1d"])
    a.add_argument("--risk-pct", type=float, default=0.5)
    a.add_argument("--hours", type=float, default=48, help="how long the trade gets (for the odds)")
    a.add_argument("--json", action="store_true")
    x = a.parse_args(argv)
    if x.side == "short" and x.market == "spot":
        sys.exit("spot cannot be sold short: use --market perp")
    r = run(x.symbol, x.side, x.entry, x.stop, x.target, x.setup_type, x.market, x.tf, x.risk_pct, x.hours)
    print(json.dumps(r, indent=1, default=str) if x.json else render(r))


if __name__ == "__main__":
    main()
