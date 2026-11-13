#!/usr/bin/env python3
"""trader-timemachine (crypto): replay a trade plan before risking anything.

  timemachine.py run                    # trader/plan.json, 10,000 replays, seed 19
  timemachine.py run --write --json
  timemachine.py run --hours 8          # replay window (default: the plan's max_hold_hours)

Two answers:
  1. Monte Carlo: rebuild the next N hours 10,000 times, each 5-minute bar
     drawn from the pair's own bars at the same time of day over the last 60
     days (+/- 2 bars). Count target first / stop first / neither.
  2. History: put the same bracket (same % stop and target distance, same
     side) on at the same time of day on each of the last 59 days and see
     what really happened.
Fees are charged in both. A simulation is not a prediction.
"""

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

STEP = 300_000
DAY = 86_400_000
SLOTS = DAY // STEP


def slot_table(bars):
    """slot -> list of (ret, up, dn): close/open-1, high/open-1, low/open-1."""
    table = {}
    for b in bars:
        if b["o"] <= 0:
            continue
        s = (b["t"] % DAY) // STEP
        table.setdefault(s, []).append((b["c"] / b["o"] - 1, b["h"] / b["o"] - 1, b["l"] / b["o"] - 1))
    return table


def simulate(plan, table, start_slot, n_bars, replays=10_000, seed=19, window=2):
    rng = random.Random(seed)
    sgn = 1 if plan["side"] == "long" else -1
    e, st, tg = plan["entry"], plan["stop"], plan["target"]
    risk = abs(e - st)
    fees_r = plan.get("fees_in_R", 0.0)
    pools = []
    for k in range(n_bars):
        s = (start_slot + k) % SLOTS
        pool = []
        for d in range(-window, window + 1):
            pool.extend(table.get((s + d) % SLOTS, []))
        pools.append(pool or [(0.0, 0.0, 0.0)])
    tgt = stp = neither = 0
    rs, finals = [], []
    for _ in range(replays):
        p = e
        outcome = None
        for pool in pools:
            ret, up, dn = pool[rng.randrange(len(pool))]
            hi, lo, nxt = p * (1 + up), p * (1 + dn), p * (1 + ret)
            hit_stop = lo <= st if sgn > 0 else hi >= st
            hit_tgt = hi >= tg if sgn > 0 else lo <= tg
            if hit_stop:                     # stop wins ties: pessimistic
                outcome = "stop"
                break
            if hit_tgt:
                outcome = "target"
                break
            p = nxt
        if outcome == "stop":
            stp += 1
            rs.append(-1.0 - fees_r)
        elif outcome == "target":
            tgt += 1
            rs.append(abs(tg - e) / risk - fees_r)
        else:
            neither += 1
            rs.append(sgn * (p - e) / risk - fees_r)
            finals.append(p)
    rs.sort()
    n = float(replays)
    pct = lambda q: rs[min(len(rs) - 1, int(q * len(rs)))]  # noqa: E731
    return {"replays": replays, "seed": seed, "bars": n_bars,
            "target_first_pct": 100 * tgt / n, "stop_first_pct": 100 * stp / n, "neither_pct": 100 * neither / n,
            "avg_r": sum(rs) / n, "r_p5": pct(0.05), "r_p50": pct(0.5), "r_p95": pct(0.95)}


def history(plan, bars, start_slot, n_bars):
    """Same bracket, same time of day, each past day."""
    sgn = 1 if plan["side"] == "long" else -1
    stop_pct = abs(plan["entry"] - plan["stop"]) / plan["entry"]
    tgt_pct = abs(plan["target"] - plan["entry"]) / plan["entry"]
    fees_r = plan.get("fees_in_R", 0.0)
    by_t = {b["t"]: i for i, b in enumerate(bars)}
    out = {"days": 0, "target": 0, "stop": 0, "neither": 0, "r": []}
    days = sorted({b["t"] - b["t"] % DAY for b in bars})
    for d in days:
        i0 = by_t.get(d + start_slot * STEP - STEP)        # entry at the close of the bar before the slot
        if i0 is None or i0 + n_bars >= len(bars):
            continue
        e = bars[i0]["c"]
        st, tg = e * (1 - sgn * stop_pct), e * (1 + sgn * tgt_pct)
        res = None
        for b in bars[i0 + 1:i0 + 1 + n_bars]:
            if (b["l"] <= st) if sgn > 0 else (b["h"] >= st):
                res = "stop"
                break
            if (b["h"] >= tg) if sgn > 0 else (b["l"] <= tg):
                res = "target"
                break
        out["days"] += 1
        if res == "stop":
            out["stop"] += 1
            out["r"].append(-1 - fees_r)
        elif res == "target":
            out["target"] += 1
            out["r"].append(tgt_pct / stop_pct - fees_r)
        else:
            out["neither"] += 1
            last = bars[i0 + n_bars]["c"]
            out["r"].append(sgn * (last - e) / (e * stop_pct) - fees_r)
    out["avg_r"] = sum(out["r"]) / len(out["r"]) if out["r"] else None
    del out["r"]
    return out


def verdict(mc, hist):
    a = mc["avg_r"]
    h = hist.get("avg_r")
    if a > 0.15 and (h is None or h > 0.1):
        v = "the replays and the history lean the plan's way. Still a simulation, not a promise."
    elif a < -0.15 or (h is not None and h < -0.15):
        v = "the odds lean against this plan after fees."
    else:
        v = "close to a coin flip after fees."
    return f"Verdict: {v}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["run"])
    p.add_argument("--plan", default=None)
    p.add_argument("--replays", type=int, default=10_000)
    p.add_argument("--seed", type=int, default=19)
    p.add_argument("--days", type=int, default=60)
    p.add_argument("--hours", type=float)
    p.add_argument("--window", type=int, default=2)
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    plan = tc.read_json(a.plan or tc.tpath("plan.json"))
    if not plan:
        tc.die("No trader/plan.json. Run /trader-exit plan --write first.")
    now = tc.now_ms(a.now)
    hours = a.hours or plan.get("max_hold_hours") or 24
    n_bars = max(1, int(hours * 3_600_000 // STEP))
    entry_t = plan.get("entry_time") or now
    start_slot = (entry_t % DAY) // STEP
    try:
        bars = tc.klines_range(plan["symbol"], "5m", now - a.days * DAY, now, plan["market"], now=a.now)
    except tc.TCError as e:
        tc.die(f"Could not run: {e}")
    if len(bars) < 2000:
        tc.die(f"Only {len(bars)} bars of history; need about {a.days} days of 5-minute bars.")
    mc = simulate(plan, slot_table(bars), start_slot, n_bars, a.replays, a.seed, a.window)
    hist = history(plan, bars, start_slot, n_bars)
    out = {"plan": {k: plan[k] for k in ("symbol", "market", "side", "entry", "stop", "target", "reward_risk")},
           "hours": hours, "mc": mc, "history": hist, "verdict": verdict(mc, hist)}
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"{plan['symbol']} {plan['side'].upper()} {tc.px(plan['entry'])}, stop {tc.px(plan['stop'])}, "
              f"target {tc.px(plan['target'])} ({plan['reward_risk']:.2f}R), next {hours:g}h, "
              f"from {len(bars)} five-minute bars ({a.days} days).")
        print(f"Monte Carlo ({mc['replays']:,} replays, seed {mc['seed']}): target first {mc['target_first_pct']:.1f}%, "
              f"stop first {mc['stop_first_pct']:.1f}%, neither {mc['neither_pct']:.1f}%.")
        print(f"  average {mc['avg_r']:+.2f}R after fees (5th {mc['r_p5']:+.2f}R, median {mc['r_p50']:+.2f}R, "
              f"95th {mc['r_p95']:+.2f}R)")
        if hist["days"]:
            print(f"History (same bracket, same time, last {hist['days']} days): target {hist['target']}, "
                  f"stop {hist['stop']}, neither {hist['neither']}; average {hist['avg_r']:+.2f}R after fees.")
        print(out["verdict"])
    if a.write:
        tc.write_json(tc.tpath("timemachine.json"), out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
