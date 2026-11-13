"""Claude as the trader: a shadow experiment with its own paper portfolio.

Every day Claude sees everything the skills produce for a universe of coins,
plus the knowledge findings, its own portfolio, track record and past lessons,
and decides the portfolio it wants: coins, long or short, spot or perp, size,
leverage, stops, or no change. It is paper-traded at live prices with fees,
slippage, perp funding, India's 30% tax on each closing gain, and stops checked
against real highs and lows. It is scored against the rule bot and against
buying and holding BTC from the same day.

Why paper and not backtested: Claude was trained on market history, so a
backtest of its judgement would be contaminated. Forward testing is the only
honest test. If it beats both benchmarks over months, it earns real authority
(inside the locked guard). It never touches the exchange from here.
"""

import json
import os
import subprocess
import tempfile

import numpy as np

from ..regime import sma_band_state
from . import brain
from .skills import skill

UNIVERSE = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT"]
PERP_ANALYST = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
LIMITS = {"max_positions": 5, "max_leverage": 3.0, "stop_min_pct": 2.0, "stop_max_pct": 30.0,
          "max_spot_weight": 1.0, "max_gross_notional": 2.0, "min_change": 0.05}
FEES = {"spot": 0.001, "perp": 0.0005}
SLIP = 0.0005
TAX = 0.30

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["keep", "rebalance"]},
        "positions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "market": {"type": "string", "enum": ["spot", "perp"]},
                "side": {"type": "string", "enum": ["long", "short"]},
                "weight": {"type": "number", "minimum": 0, "maximum": 1},
                "leverage": {"type": "number", "minimum": 1, "maximum": 3},
                "stop_pct": {"type": "number", "minimum": 2, "maximum": 30},
                "why": {"type": "string"}},
            "required": ["symbol", "market", "side", "weight", "leverage", "stop_pct", "why"],
            "additionalProperties": False}},
        "summary": {"type": "string"},
        "lesson": {"type": "string"},
    },
    "required": ["action", "positions", "summary"],
    "additionalProperties": False,
}

SYSTEM = """You are the trader in a forward-tested experiment. You manage a PAPER portfolio (no real money)
that is scored daily against (a) a simple rule bot that holds BTC only above its 200-day average and
(b) buying and holding BTC. Your goal: grow the portfolio after costs and tax, with drawdowns you can justify.

You decide the whole target portfolio each day: coins from the universe given, spot (long only) or perp
(long or short, leverage 1-3), a weight (share of equity used as margin), and a stop distance in percent.
Return action "keep" to change nothing (costs nothing), or "rebalance" with the full target list
(positions not listed are closed). An empty list on rebalance means all cash.

What this project measured on 5 years of Binance data (take it seriously):
- Fees and slippage cost about 0.2-0.3R per short-term trade; most short-term ideas lost.
- India taxes 30% of every closing gain with no credit for losses, so every round trip is expensive.
  Turnover destroys returns: trade only with real conviction, prefer holding over frequent changes.
- Candlestick and chart patterns alone were coin flips. Trend signals did not beat random entries.
- Holding BTC only above its 200-day average cut drawdowns but did not beat buy and hold on return.
- High perp premium hinted at continuation; very negative funding hinted at bounces (not proven).
- Shorts on perps lost money in earlier tests; perps also pay or receive funding every 8 hours.

Hard limits (the code clips anything beyond them): at most 5 positions; spot weights sum <= 1;
total notional (weight x leverage) <= 2; every position needs a stop of 2-30%; changes smaller than
5% of equity in a position are ignored.

Write `summary` in plain English for a beginner (at most 120 words): what you hold and why.
Give each position a one-sentence `why`. `lesson`: optional, one sentence worth remembering."""


# ---------------------------------------------------------------- state

def path(tc):
    return tc.tpath("bot", "claude_trader.json")


def load(tc, capital):
    st = tc.read_json(path(tc), None)
    if not st:
        st = {"cash": float(capital), "capital": float(capital), "positions": [], "trades": [], "history": [],
              "lessons": [], "start_ts": None, "start_btc": None, "last_ts": None, "tax_paid": 0.0, "fees_paid": 0.0}
    return st


def save(tc, st):
    tc.write_json(path(tc), st)


# ---------------------------------------------------------------- paper mechanics

def value(pos, price):
    """Equity contribution of a position at `price`."""
    if pos["market"] == "spot":
        return pos["qty"] * price
    sgn = 1 if pos["side"] == "long" else -1
    return pos["margin"] + sgn * (price - pos["entry"]) * pos["qty"] - pos.get("funding_paid", 0.0)


def equity(st, prices):
    return st["cash"] + sum(value(p, prices[p["symbol"]]) for p in st["positions"])


def open_pos(st, sym, market, side, weight, lev, stop_pct, price, eq, ts):
    if market == "spot":
        side, lev = "long", 1.0
    sgn = 1 if side == "long" else -1
    fill = price * (1 + sgn * SLIP)
    margin = weight * eq
    notional = margin * lev
    qty = notional / fill
    fee = notional * FEES[market]
    cost = (margin if market == "perp" else notional) + fee
    if cost > st["cash"] + 1e-9:
        scale = st["cash"] / cost
        margin, notional, qty, fee = margin * scale, notional * scale, qty * scale, fee * scale
        cost = st["cash"]
    if notional < 5:
        return None
    st["cash"] -= cost
    st["fees_paid"] += fee
    pos = {"symbol": sym, "market": market, "side": side, "qty": qty, "entry": fill, "lev": lev, "margin": margin,
           "stop": fill * (1 - sgn * stop_pct / 100), "stop_pct": stop_pct, "opened": ts, "cost_basis": notional + fee,
           "funding_paid": 0.0}
    st["positions"].append(pos)
    return pos


def close_pos(st, pos, price, ts, reason):
    sgn = 1 if pos["side"] == "long" else -1
    fill = price * (1 - sgn * SLIP)
    notional = pos["qty"] * fill
    fee = notional * FEES[pos["market"]]
    if pos["market"] == "spot":
        proceeds = notional - fee
        gain = proceeds - pos["cost_basis"]
    else:
        pnl = sgn * (fill - pos["entry"]) * pos["qty"] - fee - pos.get("funding_paid", 0.0)
        pnl = max(pnl, -pos["margin"])                    # isolated margin: cannot lose more than the margin
        proceeds = pos["margin"] + pnl
        gain = pnl - pos["qty"] * pos["entry"] * FEES["perp"]   # include the entry fee in the trade's result
    tax = TAX * gain if gain > 0 else 0.0
    st["cash"] += proceeds - tax
    st["tax_paid"] += tax
    st["fees_paid"] += fee
    st["positions"].remove(pos)
    st["trades"].append({"symbol": pos["symbol"], "market": pos["market"], "side": pos["side"], "opened": pos["opened"],
                         "closed": ts, "entry": pos["entry"], "exit": fill, "gain": gain, "tax": tax, "reason": reason})
    return gain


def adjust_pos(st, pos, new_weight, price, eq, ts):
    """Resize in place. Trimming sells only the difference (tax on that part's
    gain only); adding buys more at a blended entry. Returns realised gain."""
    cur = value(pos, price)
    target = new_weight * eq
    if target < cur:
        f = 1 - target / cur if cur > 0 else 1.0
        part = dict(pos, qty=pos["qty"] * f, margin=pos["margin"] * f, cost_basis=pos["cost_basis"] * f,
                    funding_paid=pos.get("funding_paid", 0.0) * f)
        for k in ("qty", "margin", "cost_basis", "funding_paid"):
            pos[k] = pos.get(k, 0.0) - part[k]
        st["positions"].append(part)
        return close_pos(st, part, price, ts, "trim")
    extra = open_pos(st, pos["symbol"], pos["market"], pos["side"], (target - cur) / eq if eq else 0, pos["lev"],
                     pos["stop_pct"], price, eq, ts)
    if extra:
        st["positions"].remove(extra)
        q = pos["qty"] + extra["qty"]
        pos["entry"] = (pos["entry"] * pos["qty"] + extra["entry"] * extra["qty"]) / q
        pos["qty"] = q
        pos["margin"] += extra["margin"]
        pos["cost_basis"] += extra["cost_basis"]
    return 0.0


def check_stops(st, ranges, ts):
    """ranges: {symbol: (low, high)} since the last run. A stop that was touched fills at the stop."""
    hits = []
    for pos in list(st["positions"]):
        lo, hi = ranges.get(pos["symbol"], (None, None))
        if lo is None:
            continue
        if (pos["side"] == "long" and lo <= pos["stop"]) or (pos["side"] == "short" and hi >= pos["stop"]):
            g = close_pos(st, pos, pos["stop"], ts, "stop")
            hits.append(f"{pos['symbol']} {pos['side']} stopped at {pos['stop']:.4g} ({g:+.2f})")
    return hits


def accrue_funding(st, funding, hours):
    """Perp funding since the last run (rate per 8h, at the current rate). Longs pay positive funding."""
    for pos in st["positions"]:
        if pos["market"] != "perp":
            continue
        rate = funding.get(pos["symbol"], 0.0)
        sgn = 1 if pos["side"] == "long" else -1
        pos["funding_paid"] = pos.get("funding_paid", 0.0) + sgn * rate * pos["qty"] * pos["entry"] * hours / 8


def clip_targets(targets, universe=UNIVERSE, lim=LIMITS):
    """Enforce the hard limits on Claude's target list. Returns (clean list, notes)."""
    notes, out = [], []
    for t in targets:
        if t["symbol"] not in universe:
            notes.append(f"{t['symbol']} is not in the universe: dropped")
            continue
        t = dict(t)
        if t["market"] == "spot" and t["side"] == "short":
            notes.append(f"{t['symbol']}: spot cannot short: dropped")
            continue
        t["leverage"] = 1.0 if t["market"] == "spot" else float(min(max(t["leverage"], 1.0), lim["max_leverage"]))
        t["stop_pct"] = float(min(max(t["stop_pct"], lim["stop_min_pct"]), lim["stop_max_pct"]))
        t["weight"] = float(max(t["weight"], 0.0))
        if t["weight"] > 0:
            out.append(t)
    out = sorted(out, key=lambda t: -t["weight"])[: lim["max_positions"]]
    spot = sum(t["weight"] for t in out if t["market"] == "spot")
    if spot > lim["max_spot_weight"]:
        for t in out:
            if t["market"] == "spot":
                t["weight"] *= lim["max_spot_weight"] / spot
        notes.append("spot weights scaled to sum to 1")
    gross = sum(t["weight"] * t["leverage"] for t in out)
    margin = sum(t["weight"] for t in out)
    k = min(1.0, lim["max_gross_notional"] / gross if gross else 1.0, 1.0 / margin if margin else 1.0)
    if k < 1.0:
        for t in out:
            t["weight"] *= k
        notes.append(f"weights scaled by {k:.2f} to respect the notional and margin caps")
    return out, notes


def rebalance(st, targets, prices, ts, lim=LIMITS):
    """Move the paper portfolio to the targets. Changes under `min_change` of equity are ignored."""
    eq = equity(st, prices)
    log = []
    want = {(t["symbol"], t["market"], t["side"]): t for t in targets}
    for pos in list(st["positions"]):
        key = (pos["symbol"], pos["market"], pos["side"])
        t = want.get(key)
        cur_w = value(pos, prices[pos["symbol"]]) / eq if eq > 0 else 0
        if t is None:
            g = close_pos(st, pos, prices[pos["symbol"]], ts, "rebalance")
            log.append(f"closed {pos['symbol']} {pos['market']} {pos['side']} ({g:+.2f})")
        elif abs(t["leverage"] - pos["lev"]) >= 0.5:
            g = close_pos(st, pos, prices[pos["symbol"]], ts, "releverage")    # new leverage = a new position
            log.append(f"re-leveraged {pos['symbol']} ({g:+.2f} realised)")
        elif abs(t["weight"] - cur_w) >= lim["min_change"]:
            g = adjust_pos(st, pos, t["weight"], prices[pos["symbol"]], eq, ts)
            log.append(f"resized {pos['symbol']} {cur_w:.0%} -> {t['weight']:.0%} ({g:+.2f} realised)")
            want.pop(key)
        else:
            pos["stop"] = pos["entry"] * (1 - (1 if pos["side"] == "long" else -1) * t["stop_pct"] / 100) \
                if abs(t["stop_pct"] - pos["stop_pct"]) >= 1 else pos["stop"]
            want.pop(key)                                   # kept as is
    held = {(p["symbol"], p["market"], p["side"]) for p in st["positions"]}
    for key, t in want.items():
        if key in held:
            continue
        p = open_pos(st, t["symbol"], t["market"], t["side"], t["weight"], t["leverage"], t["stop_pct"],
                     prices[t["symbol"]], eq, ts)
        if p:
            log.append(f"opened {t['symbol']} {t['market']} {t['side']} {t['weight']:.0%} x{t['leverage']:g}, "
                       f"stop {t['stop_pct']:g}%")
    return log


# ---------------------------------------------------------------- the daily run

def snapshot(tc, now=None):
    """Everything the skills can tell about the universe today."""
    snap, errors = {"coins": {}}, []
    sc = skill("scanner")
    for s in UNIVERSE:
        try:
            d = tc.klines(s, "1d", 250, "spot", now=now)
            c = np.array([b["c"] for b in d])
            on, sma = sma_band_state(c, 200, 0.02)
            atr = tc.atr(d[-40:], 14)[-1]
            snap["coins"][s] = {
                "price": float(c[-1]), "chg_1d_pct": round(100 * (c[-1] / c[-2] - 1), 2),
                "chg_7d_pct": round(100 * (c[-1] / c[-8] - 1), 2), "chg_30d_pct": round(100 * (c[-1] / c[-31] - 1), 2),
                "vs_200d_avg_pct": round(100 * (c[-1] / sma[-1] - 1), 2) if np.isfinite(sma[-1]) else None,
                "regime_200d": "on" if on[-1] else "off", "atr_pct": round(100 * atr / c[-1], 2) if atr else None,
                "setups": [f"{n} ({'long' if x > 0 else 'short'})" for n, x in sc.daily_setups(d[-60:])],
                "low_24h": float(d[-1]["l"]), "high_24h": float(d[-1]["h"])}
            try:
                snap["coins"][s]["funding_pct_8h"] = round(100 * tc.premium(s)["funding"], 4)
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            errors.append(f"{s}: {e}")
    an = skill("analyst")
    for s in PERP_ANALYST:
        try:
            r = an.interpret(an.read(s, "4h", 42))
            snap["coins"].setdefault(s, {})["positioning"] = {k: r.get(k) for k in (
                "funding_read", "oi_read", "positioning_read", "taker_read")}
        except Exception as e:  # noqa: BLE001
            errors.append(f"analyst {s}: {e}")
    return snap, errors


def ranges_since(tc, st, now=None):
    """Lowest low and highest high of each held coin since the last run (1h bars)."""
    out = {}
    if not st["last_ts"]:
        return out
    for pos in st["positions"]:
        s = pos["symbol"]
        if s in out:
            continue
        try:
            bars = tc.klines(s, "1h", 1000, "perp" if pos["market"] == "perp" else "spot", start=st["last_ts"], now=now)
            if bars:
                out[s] = (min(b["l"] for b in bars), max(b["h"] for b in bars))
        except Exception:  # noqa: BLE001
            pass
    return out


def ask_claude(payload, model=None, runner=None, timeout=300):
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--tools", "",
           "--no-session-persistence", "--strict-mcp-config", "--system-prompt", SYSTEM]
    if model:
        cmd += ["--model", model]
    cmd.append("Today's data (JSON):\n" + json.dumps(payload, default=str) + "\n\nAnswer with the JSON object only.")
    try:
        if runner is not None:
            out = runner(cmd)
        else:
            if not brain.available():
                return None, "claude CLI not found"
            with tempfile.TemporaryDirectory() as empty:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=empty)
            if p.returncode != 0:
                return None, f"claude exited {p.returncode}: {(p.stderr or p.stdout)[:300]}"
            out = p.stdout
        env = json.loads(out)
        if env.get("is_error"):
            return None, f"claude error: {str(env.get('result'))[:200]}"
        ans = env.get("structured_output")
        if ans is None:
            ans = json.loads(env["result"]) if isinstance(env.get("result"), str) else env.get("result")
        if ans.get("action") not in ("keep", "rebalance") or not isinstance(ans.get("positions"), list):
            return None, "answer outside the schema"
        return ans, None
    except subprocess.TimeoutExpired:
        return None, f"claude timed out after {timeout}s"
    except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as e:
        return None, f"unusable answer: {e}"
    except OSError as e:
        return None, f"could not run claude: {e}"


def run(tc, capital=1000.0, bot_ledger=None, news=None, whales=None, now=None, model=None, runner=None):
    """One daily step of the shadow trader. Returns a record for the journal and report."""
    st = load(tc, capital)
    ts = tc.now_ms(now)
    rec = {"errors": []}
    snap, errs = snapshot(tc, now)
    rec["errors"] += errs
    prices = {s: v["price"] for s, v in snap["coins"].items() if "price" in v}
    if any(p["symbol"] not in prices for p in st["positions"]):
        rec["errors"].append("missing prices for a held coin: no changes today")
        return rec
    if st["start_ts"] is None:
        st["start_ts"], st["start_btc"] = ts, prices.get("BTCUSDT")
    # 1. what happened since the last run: stops, funding
    hours = (ts - st["last_ts"]) / 3_600_000 if st["last_ts"] else 0
    rec["stops"] = check_stops(st, ranges_since(tc, st, now), ts)
    accrue_funding(st, {s: v.get("funding_pct_8h", 0) / 100 for s, v in snap["coins"].items()}, hours)
    eq_before = equity(st, prices)
    # 2. Claude decides
    port = [{"symbol": p["symbol"], "market": p["market"], "side": p["side"], "weight_now": round(value(p, prices[p["symbol"]]) / eq_before, 3),
             "entry": p["entry"], "price": prices[p["symbol"]], "stop": p["stop"], "leverage": p["lev"],
             "pnl_pct": round(100 * (value(p, prices[p["symbol"]]) / (p["margin"] if p["market"] == "perp" else p["cost_basis"]) - 1), 2)}
            for p in st["positions"]]
    hist = st["history"][-30:]
    payload = {"date": tc.fmt_ms(ts), "universe": snap["coins"], "news": news or {}, "whales_btc": whales or {},
               "portfolio": {"equity": round(eq_before, 2), "cash": round(st["cash"], 2), "positions": port,
                             "start_capital": st["capital"], "tax_paid": round(st["tax_paid"], 2),
                             "fees_paid": round(st["fees_paid"], 2), "closed_trades": len(st["trades"])},
               "benchmarks": scoreboard(st, prices, bot_ledger),
               "recent_equity": [round(h["equity"], 2) for h in hist], "your_lessons": st["lessons"][-10:],
               "stops_hit_since_last_run": rec["stops"]}
    ans, err = ask_claude(payload, model=model, runner=runner)
    if err:
        rec["errors"].append(f"claude trader: {err}")
        rec["decision"] = {"action": "keep (Claude unavailable)"}
    else:
        rec["decision"] = ans
        if ans["action"] == "rebalance":
            clean, notes = clip_targets(ans["positions"])
            rec["clipped"] = notes
            rec["changes"] = rebalance(st, clean, prices, ts)
        if ans.get("lesson"):
            st["lessons"].append({"ts": ts, "lesson": ans["lesson"][:300]})
    eq = equity(st, prices)
    st["history"].append({"ts": ts, "equity": eq})
    st["last_ts"] = ts
    rec["scoreboard"] = scoreboard(st, prices, bot_ledger)
    rec["positions"] = [{k: p[k] for k in ("symbol", "market", "side", "lev", "entry", "stop")} for p in st["positions"]]
    save(tc, st)
    return rec


def scoreboard(st, prices, bot_ledger=None):
    eq = equity(st, prices)
    out = {"claude_equity": round(eq, 2), "claude_return_pct": round(100 * (eq / st["capital"] - 1), 2),
           "claude_tax_paid": round(st["tax_paid"], 2), "claude_trades": len(st["trades"])}
    if st.get("start_btc") and prices.get("BTCUSDT"):
        out["btc_hold_return_pct"] = round(100 * (prices["BTCUSDT"] / st["start_btc"] - 1), 2)
    if bot_ledger:
        out["rule_bot_return_pct"] = round(bot_ledger.get("return_pct", 0.0), 2)
    if st["history"]:
        eqs = np.array([h["equity"] for h in st["history"]] + [eq])
        out["claude_max_drawdown_pct"] = round(float(100 * ((eqs - np.maximum.accumulate(eqs)) / np.maximum.accumulate(eqs)).min()), 2)
    return out
