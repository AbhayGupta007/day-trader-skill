#!/usr/bin/env python3
"""trader-exit (crypto): stop, target and time stop before you enter.

  exit.py plan                                   # trader/entry.json, stop at range midpoint, 2R target
  exit.py plan --stop or-far --target 1.5R --write
  exit.py plan --stop atr:1.5 --interval 15m
  exit.py plan --symbol SOL --side short --entry 83.2 --stop price:84.1 --target 2R --market perp
  exit.py show
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

FEES = {"spot": 0.001, "perp": 0.0005}      # taker, per side; config `fee_rate` overrides
MAX_COST_R = 0.25                           # refuse if round-trip fees exceed this share of the risk


class PlanError(ValueError):
    pass


def make_plan(*, symbol, market, side, entry, stop_rule, target_rule, tick, or_high=None, or_low=None,
              atr_value=None, fee_rate=None, entry_time=None, max_hold_hours=24, max_cost_r=MAX_COST_R):
    if side not in ("long", "short"):
        raise PlanError("side must be long or short")
    if side == "short" and market == "spot":
        raise PlanError("spot cannot be sold short; use a perp")
    sgn = 1 if side == "long" else -1
    kind, _, arg = stop_rule.partition(":")
    if kind in ("or-mid", "or-far"):
        if or_high is None or or_low is None:
            raise PlanError(f"{kind} needs the opening range (from trader/entry.json or --or-high/--or-low)")
        stop = (or_high + or_low) / 2 if kind == "or-mid" else (or_low if side == "long" else or_high)
    elif kind == "price":
        stop = float(arg)
    elif kind == "pct":
        stop = entry * (1 - sgn * float(arg) / 100)
    elif kind == "atr":
        if not atr_value:
            raise PlanError("atr stop needs bars to compute the ATR")
        stop = entry - sgn * float(arg or 1.5) * atr_value
    else:
        raise PlanError(f"unknown stop rule {stop_rule}")
    stop = tc.round_step(stop, tick, "down" if side == "long" else "up")   # round away from entry
    if sgn * (entry - stop) <= 0:
        raise PlanError(f"stop {tc.px(stop)} is on the wrong side of the {side} entry {tc.px(entry)}")
    risk = abs(entry - stop)
    if target_rule.upper().endswith("R"):
        r_mult = float(target_rule[:-1])
        target = tc.round_step(entry + sgn * r_mult * risk, tick, "nearest")
    elif target_rule.startswith("price:"):
        target = float(target_rule.split(":", 1)[1])
    else:
        raise PlanError(f"unknown target rule {target_rule}")
    if sgn * (target - entry) <= 0:
        raise PlanError(f"target {tc.px(target)} is on the wrong side of the {side} entry {tc.px(entry)}")
    fee = FEES[market] if fee_rate is None else fee_rate
    cost_r = (2 * fee * entry) / risk
    if risk < 3 * tick:
        raise PlanError(f"stop only {risk} away: less than 3 ticks ({tick}); any noise takes it out")
    if cost_r > max_cost_r:
        raise PlanError(f"stop too tight: round-trip fees ({2 * fee:.2%} of price) would be {cost_r:.0%} of the "
                        f"risk (max {max_cost_r:.0%}). Widen the stop or skip the trade.")
    plan = {
        "symbol": symbol, "market": market, "side": side, "entry": entry, "entry_time": entry_time,
        "stop": stop, "stop_rule": stop_rule, "target": target, "target_rule": target_rule,
        "risk_per_unit": risk, "reward_risk": abs(target - entry) / risk,
        "fee_rate": fee, "fees_in_R": cost_r, "tick": tick,
        "or_high": or_high, "or_low": or_low, "max_hold_hours": max_hold_hours,
        "exit_by": (entry_time + int(max_hold_hours * 3_600_000)) if entry_time and max_hold_hours else None,
    }
    return plan


def show(plan, cfg):
    s = plan["side"].upper()
    lines = [
        f"{plan['symbol']} {s} ({plan['market']}): entry {tc.px(plan['entry'])}",
        f"  stop    {tc.px(plan['stop'])}  ({plan['stop_rule']}; {tc.px(plan['risk_per_unit'])} a unit at risk,"
        f" {100 * plan['risk_per_unit'] / plan['entry']:.2f}% of price)",
        f"  target  {tc.px(plan['target'])}  ({plan['reward_risk']:.2f}R)",
        f"  fees    {plan['fees_in_R']:.2f}R round trip at {plan['fee_rate']:.3%} a side: a win nets "
        f"{plan['reward_risk'] - plan['fees_in_R']:.2f}R, a stop costs {1 + plan['fees_in_R']:.2f}R",
    ]
    if plan.get("exit_by"):
        lines.append(f"  exit by {tc.fmt_ms(plan['exit_by'], cfg)}  (time stop: {plan['max_hold_hours']}h)")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["plan", "show"])
    p.add_argument("--stop", default="or-mid", help="or-mid | or-far | price:X | pct:X | atr:K")
    p.add_argument("--target", default="2R", help="NR (e.g. 2R, 1.5R) | price:X")
    p.add_argument("--symbol")
    p.add_argument("--side", choices=["long", "short"])
    p.add_argument("--entry", type=float)
    p.add_argument("--or-high", type=float)
    p.add_argument("--or-low", type=float)
    p.add_argument("--market", choices=["spot", "perp"])
    p.add_argument("--interval", default="5m", help="bars for the ATR")
    p.add_argument("--max-hold-hours", type=float)
    p.add_argument("--tick", type=float, help="skip the exchange lookup (offline)")
    p.add_argument("--write", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    if a.cmd == "show":
        plan = tc.read_json(tc.tpath("plan.json"))
        tc.die(show(plan, cfg), 0) if plan else tc.die("No trader/plan.json yet.")
    e = tc.read_json(tc.tpath("entry.json"), {}) or {}
    if a.symbol and e.get("symbol") != tc.norm_symbol(a.symbol, cfg["quote"]):
        e = {}                      # a different pair: the saved entry does not apply
    symbol = tc.norm_symbol(a.symbol or e.get("symbol") or tc.die("No symbol: give --symbol or run /trader-entry --write"),
                            cfg["quote"])
    market = a.market or e.get("market") or cfg["market"]
    side = a.side or e.get("side") or "long"
    entry = a.entry if a.entry is not None else e.get("price")
    if entry is None:
        tc.die("No entry price: give --entry or run /trader-entry --write first.")
    try:
        tick = a.tick or tc.filters(symbol, market)["tick"]
        atr_v = None
        if a.stop.startswith("atr"):
            bars = tc.klines(symbol, a.interval, 200, market, now=a.now)
            if e.get("bar_t"):
                bars = [b for b in bars if b["t"] <= e["bar_t"]]
            atr_v = tc.atr(bars, 14)[-1]
        plan = make_plan(symbol=symbol, market=market, side=side, entry=float(entry), stop_rule=a.stop,
                         target_rule=a.target, tick=tick, or_high=a.or_high or e.get("or_high"),
                         or_low=a.or_low or e.get("or_low"), atr_value=atr_v, fee_rate=cfg.get("fee_rate"),
                         entry_time=e.get("time_ms") or tc.now_ms(a.now),
                         max_hold_hours=a.max_hold_hours if a.max_hold_hours is not None else cfg["max_hold_hours"])
    except (PlanError, tc.TCError) as err:
        tc.die(f"REFUSED: {err}")
    print(show(plan, cfg))
    if plan["reward_risk"] < cfg["min_reward_risk"]:
        print(f"  note: {plan['reward_risk']:.2f}R is under your minimum {cfg['min_reward_risk']}R; trader-risk will block it.")
    if a.write:
        tc.write_json(tc.tpath("plan.json"), plan)
        print(f"Wrote {tc.tpath('plan.json')} for /trader-timemachine, /trader-budget and /trader-alerts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
