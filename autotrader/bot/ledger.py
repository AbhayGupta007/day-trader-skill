"""The trade ledger: what happened to every trade Claude opened, from Binance's own fills.

  python -m autotrader.bot.ledger              scorecard (what Claude sees each session)
  python -m autotrader.bot.ledger --trades 20  the last closed trades, one per line
  python -m autotrader.bot.ledger --update     also fetch new results from Binance first

trades.jsonl   one line per opened trade (written when the order is placed: intent, setup, stop, target, odds)
outcomes.jsonl one line per finished trade (written here): entry and exit prices, how it closed (stop / target /
               closed early), net result in USDT after fees and funding, and in R (multiples of the planned risk)

A trade is finished when the fills after its opening bring the position back to zero.
"""

import argparse
import json
import os
import sys

from .skills import tc as load_tc

WEEK_MS = 7 * 86_400_000
SETUP_TYPES = ["trend_continuation", "pullback", "breakout", "breakdown", "range", "reversal", "squeeze", "news", "other"]
BUCKETS = [(0.0, 0.3), (0.3, 0.45), (0.45, 0.6), (0.6, 1.01)]


def _path(tc, name, folder=None):
    """A ledger file. folder: a bot's own sub-folder (e.g. bots/strategies), so its trades never mix with Claude's."""
    from .pro import pdir
    return os.path.join(pdir(tc), folder, name) if folder else os.path.join(pdir(tc), name)


def read_jsonl(p):
    out = []
    if os.path.exists(p):
        for ln in open(p):
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
    return out


def trade_id(t):
    return t.get("id") or f"{t['symbol']}-{t['market']}-{t['ts']}"


# ---------------------------------------------------------------- matching fills (pure, testable)

def match(trade, fills, funding=0.0, price_of=None):
    """Walk the fills after the opening. Returns an outcome dict once the position is back to zero, else None.

    fills: dicts with time, side ('BUY'/'SELL'), price, qty, commission (in USDT, already converted),
           realized (perp realizedPnl or None for spot). funding: net funding in USDT over the trade (+ received).
    """
    open_side = "BUY" if trade.get("side", "long") == "long" else "SELL"
    net = bought = ent_q = ent_v = ex_q = ex_v = fees = realized = 0.0
    first = last = None
    started = False
    for f in sorted(fills, key=lambda x: x["time"]):
        q, p = float(f["qty"]), float(f["price"])
        if f["side"] == open_side:
            started = True
            first = first or f["time"]
            net += q
            bought += q
            ent_q += q
            ent_v += q * p
        elif started:
            net -= q
            ex_q += q
            ex_v += q * p
            if f.get("realized") is not None:
                realized += float(f["realized"])
        else:
            continue                                   # a fill from before this trade
        fees += float(f.get("commission") or 0.0)
        last = f["time"]
        if started and net <= max(1e-12, 0.02 * bought):   # spot keeps tiny dust after the base-asset fee
            break
    if not started or ex_q == 0 or net > max(1e-12, 0.02 * bought):
        return None
    entry, exit_ = ent_v / ent_q, ex_v / ex_q
    sign = 1 if open_side == "BUY" else -1
    gross = realized if trade.get("market") == "perp" and any(f.get("realized") is not None for f in fills) \
        else sign * (exit_ - entry) * ex_q
    pnl = gross - fees + funding
    stop, target = trade.get("stop"), trade.get("target")
    risk = ent_q * abs(entry - stop) if stop else None
    how = "closed early"
    if stop and abs(exit_ - stop) / stop <= 0.004:
        how = "stop"
    elif target and abs(exit_ - target) / target <= 0.004:
        how = "target"
    elif stop and sign * (exit_ - stop) < 0:
        how = "stop"                                    # gapped through the stop
    elif target and sign * (exit_ - target) > 0:
        how = "target"
    return {"id": trade_id(trade), "symbol": trade["symbol"], "market": trade.get("market"), "side": trade.get("side"),
            "intent": intent_of(trade), "risk_pct": trade.get("risk_pct"),
            "setup_type": trade.get("setup_type") or "unlabelled", "setup": trade.get("setup"),
            "probability": trade.get("probability"), "expected_r": trade.get("expected_r"),
            "context": trade.get("context") or {}, "market_label": market_label(trade.get("context")),
            "stack": trade.get("stack"), "stack_label": stack_label(trade.get("stack")),
            "opened": first, "closed": last, "hours": round((last - first) / 3_600_000, 1),
            "entry": round(entry, 8), "exit": round(exit_, 8), "qty": ent_q, "stop": stop, "target": target,
            "how": how, "fees": round(fees, 4), "funding": round(funding, 4), "pnl_usdt": round(pnl, 4),
            "r": round(pnl / risk, 3) if risk else None, "win": pnl > 0}


# ---------------------------------------------------------------- fetching from Binance

PAGE = 1000


def _paged(fetch, start, now, window):
    """Every trade between start and now. Binance returns at most PAGE rows per request and limits the time window
    (7 days on futures, 24 h on spot): a full page continues from its last trade's time inside the same window, and
    duplicates are dropped by trade id."""
    out, seen, cur = [], set(), start
    while cur < now:
        end = min(cur + window - 1, now)
        rows = fetch(cur, end)
        for r in rows:
            if r.get("id") is None or r["id"] not in seen:
                seen.add(r.get("id"))
                out.append(r)
        if len(rows) >= PAGE:
            last = max(int(r["time"]) for r in rows)
            cur = last if last > cur else cur + 1
            continue
        cur = end + 1
    return out


def _fills_perp(fu, sym, start, now):
    out = []
    rows_all = _paged(lambda a, b: fu.call("GET", "/fapi/v1/userTrades",
                                           {"symbol": sym, "startTime": a, "endTime": b, "limit": PAGE}),
                      start, now, WEEK_MS)
    for r in rows_all:
        com = float(r["commission"])
        out.append({"time": r["time"], "side": r["side"], "price": float(r["price"]), "qty": float(r["qty"]),
                    "commission": com if r["commissionAsset"] in ("USDT", "USDC") else 0.0,
                    "realized": float(r["realizedPnl"])})
    return out


def _funding_perp(fu, sym, start, end):
    rows = fu.call("GET", "/fapi/v1/income", {"symbol": sym, "incomeType": "FUNDING_FEE", "startTime": start,
                                              "endTime": end, "limit": 1000})
    return sum(float(r["income"]) for r in rows)


def _fills_spot(sp, tc, sym, start, now):
    out = []
    rows_all = _paged(lambda a, b: sp.call("GET", "/api/v3/myTrades",
                                           {"symbol": sym, "startTime": a, "endTime": b, "limit": PAGE}),
                      start, now, 86_400_000)
    for r in rows_all:
        p, com, asset = float(r["price"]), float(r["commission"]), r["commissionAsset"]
        if asset in ("USDT", "USDC", "FDUSD"):
            com_usdt = com
        elif sym.startswith(asset):
            com_usdt = com * p
        else:
            try:
                com_usdt = com * tc.price(asset + "USDT", "spot")
            except Exception:  # noqa: BLE001
                com_usdt = 0.0
        out.append({"time": r["time"], "side": "BUY" if r["isBuyer"] else "SELL", "price": p, "qty": float(r["qty"]),
                    "commission": com_usdt, "realized": None})
    return out


def closed_by(o, closes):
    """Turn 'closed early' into who closed it, from closes.jsonl (written when a close order is sent).
    A close order also wins over a 'stop'/'target' guess when the exit was not right at that level: an exit
    within 0.4% of a tight stop can be Claude closing a few ticks early (ETH 1798 short: closed 1806, stop 1813)."""
    how = o.get("how")
    if how in ("stop", "target"):
        level = o.get(how)
        if o.get("exit") is None or not level or abs(o["exit"] - level) / level <= 0.001:
            return o                                     # the order on Binance fired
    elif how not in ("closed early", "trailed stop"):
        return o
    hit = [c for c in closes if c["symbol"] == o["symbol"] and abs(c["ts"] - o["closed"]) <= 300_000]
    if hit:
        o["closed_by"] = hit[-1]["by"]
        o["how"] = "closed by Claude" if hit[-1]["by"] == "claude" else f"closed by {hit[-1]['by']}"
    return o


def read_outcomes(tc, folder=None):
    """Finished trades, each once (the first record of an id wins)."""
    seen, out = set(), []
    for o in read_jsonl(_path(tc, "outcomes.jsonl", folder)):
        if o.get("id") not in seen:
            seen.add(o.get("id"))
            out.append(o)
    return out


def update(tc=None, on_close=None, folder=None):
    """Find trades that have finished since the last look and append their outcomes. Returns the new ones.
    Holds a file lock, so a Claude session and the dashboard engine never record the same close twice."""
    import fcntl
    tc = tc or load_tc()
    os.makedirs(os.path.dirname(_path(tc, "ledger.lock", folder)), exist_ok=True)
    with open(_path(tc, "ledger.lock", folder), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _update(tc, on_close, folder)


def _update(tc, on_close, folder=None):
    from .pro_exec import clients
    trades = read_jsonl(_path(tc, "trades.jsonl", folder))
    done = {o["id"] for o in read_jsonl(_path(tc, "outcomes.jsonl", folder))}
    pending = [t for t in trades if trade_id(t) not in done]
    if not pending:
        return []
    sp, fu, _ = clients()
    now = tc.now_ms()
    new = []
    for t in pending:
        start = int(t["ts"]) - 120_000
        # a later trade on the same coin and market bounds this one's fills
        later = [int(x["ts"]) for x in trades if x["symbol"] == t["symbol"] and x["market"] == t["market"]
                 and int(x["ts"]) > int(t["ts"])]
        end = min(later) - 1 if later else now
        try:
            if t["market"] == "perp":
                fills = [f for f in _fills_perp(fu, t["symbol"], start, now) if f["time"] <= end or not later]
                o = match(t, fills)
                if o:
                    o["funding"] = round(_funding_perp(fu, t["symbol"], o["opened"], o["closed"] + 1), 4)
                    o["pnl_usdt"] = round(o["pnl_usdt"] + o["funding"], 4)
                    o = _rescore(o)
            else:
                o = match(t, [f for f in _fills_spot(sp, tc, t["symbol"], start, now) if f["time"] <= end or not later])
        except Exception as e:  # noqa: BLE001
            print(f"ledger: {t['symbol']}: {e}", file=sys.stderr)
            continue
        if o:
            o = closed_by(o, read_jsonl(_path(tc, "closes.jsonl", folder)))
            o = trailed(o, read_jsonl(_path(tc, "journal.jsonl", folder)), int(t["ts"]))
            o["time_limit_hours"] = t.get("time_limit_hours")
            try:                                          # how far it went for / against it while open
                from . import hindsight
                hindsight.add_excursion(tc, o)
            except Exception as e:  # noqa: BLE001
                print(f"ledger: excursion {t['symbol']}: {e}", file=sys.stderr)
            o["management"] = [{k: v.get(k) for k in ("ts", "decision", "idea_still_valid", "note", "pnl_usdt",
                                                      "age_hours", "overdue")}
                               for v in read_jsonl(_path(tc, "position_reviews.jsonl", folder))
                               if v.get("ref") == trade_id(t)][-10:]
            with open(_path(tc, "outcomes.jsonl", folder), "a") as fh:
                fh.write(json.dumps(o) + "\n")
            new.append(o)
            if on_close:
                on_close(o)
    return new


def stop_moves(journal, symbol, market, start, end):
    """Stops Claude moved to (successful modify actions) on this coin between start and end, oldest first."""
    out = []
    for s in journal:
        if not start <= int(s.get("ts", 0)) <= end:
            continue
        for a, r in zip(s.get("actions") or [], s.get("results") or []):
            if (a.get("type") == "modify" and a.get("symbol") == symbol and a.get("market", market) == market
                    and a.get("stop") and (r or {}).get("ok")):
                out.append(float(a["stop"]))
    return out


def trailed(o, journal, opened_ts):
    """A trade that left at a stop Claude had moved (not the original one) is a 'trailed stop', not 'closed early'.
    R stays measured against the original stop (the risk actually taken at entry)."""
    if o.get("how") not in ("closed early", "stop"):
        return o
    moves = stop_moves(journal, o["symbol"], o.get("market"), opened_ts, int(o["closed"]) + 60_000)
    if not moves:
        return o
    final = moves[-1]
    if o["how"] == "stop":            # a moved stop near the original one: whichever the exit is closer to
        if o.get("stop") and abs(o["exit"] - final) < abs(o["exit"] - o["stop"]):
            return dict(o, how="trailed stop", final_stop=final)
        return o
    sign = 1 if o.get("side") == "long" else -1
    if abs(o["exit"] - final) / final <= 0.004 or sign * (o["exit"] - final) < 0:
        o = dict(o, how="trailed stop", final_stop=final)
    return o


def _rescore(o):
    if o.get("stop"):
        risk = o["qty"] * abs(o["entry"] - o["stop"])
        o["r"] = round(o["pnl_usdt"] / risk, 3) if risk else None
    o["win"] = o["pnl_usdt"] > 0
    return o


def intent_of(t):
    """'conviction' or 'test' (trades from the old exploration mode count as tests)."""
    i = t.get("intent") or "conviction"
    return "test" if i == "explore" else i


def market_label(ctx):
    """A short name for the market a trade was opened in, e.g. 'BTC down, coin 4h down'."""
    if not ctx or ctx.get("btc_trend") is None:
        return "unknown"
    return f"BTC {ctx['btc_trend']}, coin 4h {ctx.get('structure_4h') or '?'}"


def stack_label(stack):
    if not stack:
        return "unknown"
    n = stack.get("same_direction_open", 0)
    return "alone" if n == 0 else "with 1-2 same-direction" if n <= 2 else "with 3+ same-direction"


def market_calls(outcomes):
    """Overlapping trades in the same direction are one call on the market, not separate evidence.
    Groups them and scores each group by its total result."""
    calls = []
    for o in sorted((o for o in outcomes if o.get("opened") is not None and o.get("closed") is not None),
                    key=lambda o: o["opened"]):
        c = next((c for c in calls if c["side"] == o["side"] and o["opened"] <= c["end"]), None)
        if c is None:
            calls.append({"side": o["side"], "start": o["opened"], "end": o["closed"], "trades": 1,
                          "pnl_usdt": o["pnl_usdt"], "symbols": [o["symbol"]]})
        else:
            c["end"] = max(c["end"], o["closed"])
            c["trades"] += 1
            c["pnl_usdt"] += o["pnl_usdt"]
            c["symbols"].append(o["symbol"])
    won = sum(c["pnl_usdt"] > 0 for c in calls)
    return {"calls": len(calls), "won": won, "win_rate_pct": round(100 * won / len(calls)) if calls else None,
            "stacked_calls": sum(c["trades"] > 1 for c in calls),
            "list": [{**c, "pnl_usdt": round(c["pnl_usdt"], 2)} for c in calls[-10:]]}


# ---------------------------------------------------------------- the scorecard

def _group(rows):
    n = len(rows)
    if not n:
        return {"trades": 0}
    rs = [o["r"] for o in rows if o.get("r") is not None]
    return {"trades": n, "wins": sum(o["win"] for o in rows), "win_rate_pct": round(100 * sum(o["win"] for o in rows) / n),
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None, "total_r": round(sum(rs), 2) if rs else None,
            "pnl_usdt": round(sum(o["pnl_usdt"] for o in rows), 2),
            "targets": sum(o["how"] == "target" for o in rows), "stops": sum(o["how"] == "stop" for o in rows),
            "trailed_stops": sum(o["how"] == "trailed stop" for o in rows),
            "avg_risk_pct": (round(sum(r) / len(r), 2) if (r := [o["risk_pct"] for o in rows if o.get("risk_pct")])
                             else None)}


def scorecard(outcomes, open_trades=0, skipped=None):
    from . import hindsight
    outcomes = [dict(o, intent=intent_of(o)) for o in outcomes]
    by = lambda key: {k: _group([o for o in outcomes if str(o.get(key)) == k])  # noqa: E731
                      for k in sorted({str(o.get(key)) for o in outcomes})}
    calib = []
    for lo, hi in BUCKETS:
        rows = [o for o in outcomes if o.get("probability") is not None and lo <= o["probability"] < hi
                and o["how"] in ("target", "stop", "trailed stop")]   # trailed stop: target not reached
        if rows:
            calib.append({"you_said": f"{int(lo * 100)}-{min(int(hi * 100), 100)}%",
                          "avg_said_pct": round(100 * sum(o["probability"] for o in rows) / len(rows)),
                          "target_hit_pct": round(100 * sum(o["how"] == "target" for o in rows) / len(rows)),
                          "trades": len(rows)})
    return {"closed": len(outcomes), "open": open_trades, "all": _group(outcomes),
            "by_intent": by("intent"), "by_setup_type": by("setup_type"), "by_side": by("side"),
            "by_symbol": by("symbol"), "by_market": by("market_label"), "by_stack": by("stack_label"),
            "market_calls": market_calls(outcomes), "calibration": calib,
            "excursions": hindsight.excursion_summary(outcomes), "skipped_ideas": hindsight.summary(skipped or []),
            "recent": [{k: o.get(k) for k in ("symbol", "side", "intent", "setup_type", "how", "r", "pnl_usdt", "hours",
                                               "probability", "closed")} for o in outcomes[-10:]][::-1]}


def load_scorecard(tc=None, folder=None):
    tc = tc or load_tc()
    outs = read_outcomes(tc, folder)
    done = {o["id"] for o in outs}
    open_n = sum(trade_id(t) not in done for t in read_jsonl(_path(tc, "trades.jsonl", folder)))
    from . import hindsight
    return scorecard(outs, open_n, [] if folder else hindsight.read_rows(tc))


def render(sc):
    from . import hindsight
    extra = hindsight.render(sc.get("skipped_ideas") or {}, sc.get("excursions") or {})
    if not sc["closed"]:
        return f"No finished trades yet ({sc['open']} still open)." + ("\n" + extra if extra else "")
    g = sc["all"]
    L = [f"{sc['closed']} finished trades ({sc['open']} open): win rate {g['win_rate_pct']}%, average {g['avg_r']}R, "
         f"total {g['total_r']}R, {g['pnl_usdt']:+.2f} USDT; {g['targets']} hit target, {g['stops']} hit stop, "
         f"{g.get('trailed_stops', 0)} left at a trailed stop"]
    for title, key in (("by intent", "by_intent"), ("by setup type", "by_setup_type"), ("by side", "by_side"),
                       ("by coin", "by_symbol"), ("by market when opened", "by_market"),
                       ("by stacking (same-direction trades already open)", "by_stack")):
        if not sc.get(key):
            continue
        L.append(f"{title}: " + "; ".join(f"{k} {v['trades']} trades {v['win_rate_pct']}% win avg {v['avg_r']}R"
                                         + (f" (risk {v['avg_risk_pct']}%/trade)" if v.get("avg_risk_pct") and key == "by_intent" else "")
                                         for k, v in sc[key].items()))
    mc = sc.get("market_calls") or {}
    if mc.get("calls"):
        L.append(f"independent market calls (overlapping same-direction trades counted once): {mc['calls']} calls, "
                 f"{mc['won']} won ({mc['win_rate_pct']}%), {mc['stacked_calls']} of them stacked several trades")
    if sc["calibration"]:
        L.append("calibration (your stated chance of hitting the target vs how often it did): " + "; ".join(
            f"said {c['you_said']} (avg {c['avg_said_pct']}%) -> hit {c['target_hit_pct']}% of {c['trades']}"
            for c in sc["calibration"]))
    if extra:
        L.append(extra)
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--update", action="store_true")
    p.add_argument("--trades", type=int, default=0)
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    tc = load_tc()
    if a.update:
        update(tc)
    if a.trades:
        for o in read_outcomes(tc)[-a.trades:][::-1]:
            r_txt = "" if o["r"] is None else f", {o['r']:+.2f}R"
            said = "n/a" if o.get("probability") is None else f"{o['probability']:.0%}"
            print(f"{tc.fmt_ms(o['closed'])}  {o['symbol']} {o['market']} {o['side']} [{o['intent']}, {o['setup_type']}] "
                  f"entry {o['entry']:g} exit {o['exit']:g} -> {o['how']}, {o['pnl_usdt']:+.2f} USDT{r_txt} "
                  f"after {o['hours']}h; you said {said}: {o.get('setup') or ''}")
        return
    sc = load_scorecard(tc)
    print(json.dumps(sc, indent=1) if a.json else render(sc))


if __name__ == "__main__":
    main()
