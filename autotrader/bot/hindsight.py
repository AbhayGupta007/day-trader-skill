"""Hindsight: what the price did around Claude's decisions, measured on real Binance bars.

  python -m autotrader.bot.hindsight            update both, then print the summary
  python -m autotrader.bot.hindsight --show     print the summary only

1. Skipped ideas (the counterfactual). Every idea Claude wrote but did not take is followed on 5m bars for
   HORIZON_H hours from the session that wrote it: did price reach the entry, and then the target or the stop first?
   The result is in R of the idea's own risk, after estimated costs. Written to hindsight.jsonl.
   - Repeats are counted once: the same coin, side and levels (within 0.5%) while an earlier copy is still running.
   - A bar that touches both the stop and the target counts as the stop (we cannot see the order inside a bar).
   - Paper results only: no slippage beyond the cost estimate and no partial fills.

2. Finished trades (excursions). For every closed trade, from 1m bars between its entry and exit: the best price in
   its favour (MFE) and the worst against it (MAE), in R of the planned risk, and how much of the way to the target
   it got. Added to outcomes.jsonl (mfe_r, mae_r, target_reach_pct).

Both feed the scorecard Claude reads every session and in its self-review.
"""

import argparse
import json
import os
import sys

from .skills import tc as load_tc

HORIZON_H = 24
COST_PCT = {"perp": 0.07, "spot": 0.15}       # per side, fees + slippage (as told to Claude in the session prompt)
SAME_LEVEL = 0.005


# ---------------------------------------------------------------- pure functions (tested)

def valid_levels(side, entry, stop, target):
    if not all(isinstance(x, (int, float)) and x > 0 for x in (entry, stop, target)):
        return False
    return stop < entry < target if side == "long" else target < entry < stop


def cost_r(entry, stop, market="perp"):
    """Round-trip costs as a fraction of the risk (R)."""
    return 2 * COST_PCT.get(market, 0.07) / 100 * entry / abs(entry - stop)


def follow(side, entry, stop, target, bars, market="perp"):
    """Walk the bars after an idea was written. Returns {status, r, ...}; status is
    no_fill (entry never reached), target, stop, or open (none hit yet; r = marked at the last close)."""
    risk = abs(entry - stop)
    rr = abs(target - entry) / risk
    costs = cost_r(entry, stop, market)
    filled_at = None
    for i, b in enumerate(bars):
        if filled_at is None:
            if b["l"] <= entry <= b["h"]:
                filled_at = i
            else:
                continue
        hit_stop = b["l"] <= stop if side == "long" else b["h"] >= stop
        hit_tgt = b["h"] >= target if side == "long" else b["l"] <= target
        if hit_stop:
            return {"status": "stop", "r": round(-1 - costs, 3), "both_in_bar": hit_tgt, "filled_t": bars[filled_at]["t"],
                    "done_t": b["t"]}
        if hit_tgt:
            return {"status": "target", "r": round(rr - costs, 3), "filled_t": bars[filled_at]["t"], "done_t": b["t"]}
    if filled_at is None:
        return {"status": "no_fill", "r": None}
    last = bars[-1]["c"]
    move = (last - entry) if side == "long" else (entry - last)
    return {"status": "open", "r": round(move / risk - costs, 3), "filled_t": bars[filled_at]["t"]}


def excursion(side, entry, stop, target, bars):
    """Best and worst price while a trade was open, in R of the planned risk."""
    if not bars or not stop or entry == stop:
        return {}
    risk = abs(entry - stop)
    hi, lo = max(b["h"] for b in bars), min(b["l"] for b in bars)
    best, worst = (hi - entry, entry - lo) if side == "long" else (entry - lo, hi - entry)
    out = {"mfe_r": round(max(best, 0) / risk, 2), "mae_r": round(max(worst, 0) / risk, 2),
           "mfe_price": hi if side == "long" else lo, "mae_price": lo if side == "long" else hi}
    if target and target != entry:
        out["target_reach_pct"] = round(100 * max(best, 0) / abs(target - entry))
    return out


def inside(bars, o):
    """Only the minutes fully inside the trade, plus its entry and exit prices: the first and last 1m bars also hold
    prices from before the entry and after the exit (a stop-out wick would otherwise read as worse than -1R)."""
    full = [b for b in bars if b["t"] >= o["opened"] and b["t"] + 60_000 <= o["closed"]]
    return full + [{"h": p, "l": p} for p in (o["entry"], o["exit"]) if p]


def is_repeat(idea, ts, earlier):
    """The same idea again while an earlier copy (same coin, side, levels within 0.5%) is still being followed."""
    for e in earlier:
        if (e["symbol"] == idea["symbol"] and e["side"] == idea["side"] and ts - e["ts"] < HORIZON_H * 3_600_000
                and all(abs(idea[k] - e[k]) / e[k] <= SAME_LEVEL for k in ("entry", "stop", "target"))):
            return True
    return False


def summary(rows):
    """Skipped ideas by skip reason: how many filled, hit target / stop first, and the average R after costs."""
    out = {}
    for reason in sorted({r.get("skip_reason") or "unknown" for r in rows}):
        g = [r for r in rows if (r.get("skip_reason") or "unknown") == reason]
        filled = [r for r in g if r["status"] != "no_fill"]
        rs = [r["r"] for r in filled if r.get("r") is not None]
        out[reason] = {"ideas": len(g), "filled": len(filled),
                       "target_first": sum(r["status"] == "target" for r in g),
                       "stop_first": sum(r["status"] == "stop" for r in g),
                       "still_open": sum(r["status"] == "open" for r in g),
                       "avg_r": round(sum(rs) / len(rs), 2) if rs else None}
    return out


def excursion_summary(outcomes):
    rows = [o for o in outcomes if o.get("mfe_r") is not None]
    if not rows:
        return {}
    n = len(rows)
    losers = [o for o in rows if not o.get("win")]
    return {"trades": n, "avg_mfe_r": round(sum(o["mfe_r"] for o in rows) / n, 2),
            "avg_mae_r": round(sum(o["mae_r"] for o in rows) / n, 2),
            "reached_1r": sum(o["mfe_r"] >= 1 for o in rows),
            "got_80pct_to_target": sum((o.get("target_reach_pct") or 0) >= 80 for o in rows),
            "losers_first_up_half_r": sum(o["mfe_r"] >= 0.5 for o in losers), "losers": len(losers)}


def render(skipped_summary, exc):
    L = []
    if exc:
        L.append(f"how far finished trades went (in R of the planned risk): on average +{exc['avg_mfe_r']}R in your "
                 f"favour at best and -{exc['avg_mae_r']}R against at worst; {exc['reached_1r']} of {exc['trades']} were "
                 f"ahead by 1R at some point; {exc['got_80pct_to_target']} got 80% of the way to the target; "
                 f"{exc['losers_first_up_half_r']} of {exc['losers']} losers had first been ahead by 0.5R or more")
    if skipped_summary:
        L.append(f"skipped ideas in hindsight (followed {HORIZON_H}h on 5m bars, R after costs; a bar touching both "
                 "counts as the stop): " + "; ".join(
                     f"{k.replace('_', ' ')}: {v['ideas']} ideas, {v['filled']} reached the entry, {v['target_first']} "
                     f"target first, {v['stop_first']} stop first, avg {v['avg_r']}R"
                     for k, v in skipped_summary.items()))
    return "\n".join(L)


# ---------------------------------------------------------------- files and Binance bars

def _path(tc, name):
    from .pro import pdir
    return os.path.join(pdir(tc), name)


def read_rows(tc):
    from .ledger import read_jsonl
    return read_jsonl(_path(tc, "hindsight.jsonl"))


def _bars(tc, symbol, market, interval, start, end):
    return tc.klines_range(symbol, interval, start, end, "spot" if market == "spot" else "perp")


def update_skipped(tc, now=None, max_new=200):
    """Follow skipped ideas whose outcome is decided (or whose time is up). Returns the new rows."""
    from .ledger import read_jsonl
    now = now or tc.now_ms()
    rows = read_rows(tc)
    done = {r["id"] for r in rows}
    followed = [dict(r) for r in rows]            # for the repeat check
    new = []
    for s in read_jsonl(_path(tc, "journal.jsonl")):
        ts = int(s.get("ts", 0))
        for i in s.get("ideas") or []:
            if i.get("taken") or i.get("skip_reason") == "taken":
                continue
            side, sym = i.get("side"), tc.norm_symbol(i.get("symbol", ""))
            if not valid_levels(side, i.get("entry"), i.get("stop"), i.get("target")):
                continue
            iid = f"{ts}-{sym}-{side}"
            if iid in done:
                continue
            idea = {"symbol": sym, "side": side, "entry": float(i["entry"]), "stop": float(i["stop"]),
                    "target": float(i["target"])}
            if is_repeat(idea, ts, followed):
                continue
            end = ts + HORIZON_H * 3_600_000
            market = i.get("market") or "perp"
            try:
                bars = _bars(tc, sym, market, "5m", ts, min(end, now))
            except Exception as e:  # noqa: BLE001
                print(f"hindsight: {sym}: {e}", file=sys.stderr)
                continue
            res = follow(side, idea["entry"], idea["stop"], idea["target"], bars, market) if bars else None
            if res is None or (res["status"] in ("open", "no_fill") and now < end):
                followed.append(dict(idea, ts=ts))     # still running: later copies are repeats of it
                continue
            row = {"id": iid, "ts": ts, **idea, "market": market, "setup_type": i.get("setup_type"),
                   "skip_reason": i.get("skip_reason"), "probability": i.get("probability"),
                   "expected_r": i.get("expected_r"), "why": (i.get("why") or "")[:200], **res}
            new.append(row)
            followed.append(row)
            done.add(iid)
            if len(new) >= max_new:
                break
        if len(new) >= max_new:
            break
    if new:
        with open(_path(tc, "hindsight.jsonl"), "a") as fh:
            for r in new:
                fh.write(json.dumps(r) + "\n")
    return new


def add_excursion(tc, o):
    """Fill mfe_r / mae_r / target_reach_pct on one finished trade (in place). Returns True when added."""
    if o.get("mfe_r") is not None or not o.get("opened") or not o.get("closed") or not o.get("stop"):
        return False
    bars = _bars(tc, o["symbol"], o.get("market"), "1m", int(o["opened"]) // 60_000 * 60_000, int(o["closed"]))
    ex = excursion(o["side"], o["entry"], o["stop"], o.get("target"), inside(bars, o))
    o.update(ex)
    return bool(ex)


def backfill_excursions(tc):
    """Add excursions to finished trades that lack them (rewrites outcomes.jsonl under the ledger lock)."""
    import fcntl

    from .ledger import read_jsonl
    p = _path(tc, "outcomes.jsonl")
    with open(_path(tc, "ledger.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = read_jsonl(p)
        changed = 0
        for o in rows:
            try:
                changed += add_excursion(tc, o)
            except Exception as e:  # noqa: BLE001
                print(f"hindsight: {o.get('symbol')}: {e}", file=sys.stderr)
        if changed:
            with open(p + ".tmp", "w") as fh:
                fh.write("".join(json.dumps(o) + "\n" for o in rows))
            os.replace(p + ".tmp", p)
    return changed


def update(tc=None):
    """Both updates, under their own lock so the engine and a manual run never write twice."""
    import fcntl
    tc = tc or load_tc()
    with open(_path(tc, "hindsight.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        new = update_skipped(tc)
    return new, backfill_excursions(tc)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--show", action="store_true")
    a = p.parse_args(argv)
    tc = load_tc()
    if not a.show:
        new, ex = update(tc)
        print(f"{len(new)} skipped ideas followed, {ex} trades given excursions")
    from .ledger import read_outcomes
    print(render(summary(read_rows(tc)), excursion_summary(read_outcomes(tc))) or "nothing yet")


if __name__ == "__main__":
    main()
