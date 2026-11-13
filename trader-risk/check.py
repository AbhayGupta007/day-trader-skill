#!/usr/bin/env python3
"""trader-risk (crypto): PASS or BLOCK every proposed order against your limits.

  check.py                 # trader/orders.json -> verdicts in trader/state/risk.json
  check.py --json
  check.py --no-write      # look without recording
  check.py --offline       # skip the exchange lookups (status, lot step, fresh price)

Closing orders (`"close": true`) are never blocked by a day limit: getting out
must always be possible.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

MMR = 0.005


def today_activity(broker, day):
    """Trades opened today (UTC), realised loss today, open risk from today's entries."""
    opened, realised, open_risk, fps = 0, 0.0, 0.0, set()
    for e in (broker or {}).get("events", []):
        if tc.utc_day(e.get("ts", 0)) != day:
            continue
        if e.get("event") == "placed" and not e.get("close"):
            opened += 1
            fps.add(e.get("fingerprint"))
            if not e.get("closed"):
                open_risk += float(e.get("max_loss_at_stop", 0))
        if e.get("event") == "closed":
            realised += float(e.get("pnl", 0))
    return opened, -min(realised, 0.0) if realised < 0 else 0.0, realised, open_risk, fps


def check_order(o, cfg, *, cash, fresh=None, flt=None, activity=(0, 0.0, 0.0, 0.0, set()), now=None):
    """Return (verdict, reasons, notes). Pure: every input is passed in."""
    reasons, notes = [], []
    opened, loss_today, realised, open_risk, fps = activity
    sym, market, side = o.get("symbol"), o.get("market"), o.get("side")
    closing = bool(o.get("close"))

    if cfg["mode"] == "live" and not cfg.get("i_accept_live_trading_risk"):
        reasons.append('mode is "live" but config lacks "i_accept_live_trading_risk": true')
    if sym in cfg.get("blocked_symbols", []):
        reasons.append(f"{sym} is on your blocked list")
    if market not in ("spot", "perp"):
        reasons.append(f"unknown market {market!r}")
    if side not in ("long", "short"):
        reasons.append(f"unknown side {side!r}")
    if side == "short" and market == "spot" and not closing:
        reasons.append("spot cannot be sold short")
    if side == "short" and market == "perp" and not cfg.get("allow_short", True) and not closing:
        reasons.append("shorts are off in your config (allow_short)")
    if flt:
        if flt.get("status") not in (None, "TRADING"):
            reasons.append(f"{sym} status is {flt['status']} on Binance, not TRADING")
    qty = float(o.get("qty") or 0)
    if qty <= 0:
        reasons.append("quantity must be positive")
    if closing:
        return ("BLOCK" if reasons else "PASS"), reasons, ["closing order: day limits do not apply"]

    entry, stop, target = o.get("entry"), o.get("stop"), o.get("target")
    if stop is None:
        reasons.append("no stop-loss: every entry needs one")
        return "BLOCK", reasons, notes
    sgn = 1 if side == "long" else -1
    if fresh and o.get("entry_type", "MARKET") == "MARKET":     # a limit order cannot fill worse than its price
        worse = max(entry, fresh) if side == "long" else min(entry, fresh)
        if worse != entry:
            notes.append(f"fresh price {tc.px(fresh)} is worse than the plan's {tc.px(entry)}: risk measured from it")
        entry = worse
    if sgn * (entry - stop) <= 0:
        reasons.append(f"stop {tc.px(stop)} is on the wrong side of the entry {tc.px(entry)} (price already through it?)")
        return "BLOCK", reasons, notes
    if target is None or sgn * (target - entry) <= 0:
        reasons.append("target missing or on the wrong side")
    fee = 0.001 if market == "spot" else 0.0005
    loss = qty * (abs(entry - stop) + fee * (entry + stop))
    max_loss = min(cfg["max_loss_per_trade"], cfg["budget"] * cfg["max_loss_per_trade_pct"] / 100)
    if loss > max_loss * 1.001:
        reasons.append(f"loss at the stop {loss:.2f} > your max loss per trade {max_loss:.2f}")
    if target is not None:
        rr = abs(target - entry) / abs(entry - stop)
        if rr < cfg["min_reward_risk"]:
            reasons.append(f"reward:risk {rr:.2f} < your minimum {cfg['min_reward_risk']}")
    if loss_today + open_risk + loss > cfg["daily_loss_limit"]:
        reasons.append(f"day's risk {loss_today:.2f} lost + {open_risk:.2f} open + {loss:.2f} this trade "
                       f"> daily loss limit {cfg['daily_loss_limit']:.2f} (UTC day)")
    if opened >= cfg["max_trades_per_day"]:
        reasons.append(f"{opened} trades opened today (UTC): limit is {cfg['max_trades_per_day']}")
    if o.get("fingerprint") in fps:
        reasons.append("this exact order was already placed today (duplicate)")
    notional = qty * entry
    lev = float(o.get("leverage") or 1)
    margin = notional / lev
    if market == "perp":
        if lev > float(cfg["max_leverage"]):
            reasons.append(f"leverage {lev:g}x > your ceiling {cfg['max_leverage']}x")
        if o.get("margin_type") != "ISOLATED":
            reasons.append("perp orders must use ISOLATED margin")
        liq = entry * (1 - 1 / lev + MMR) if side == "long" else entry * (1 + 1 / lev - MMR)
        if lev > 1 and abs(entry - stop) > cfg["liq_safety"] * abs(entry - liq):
            reasons.append(f"stop is not safely inside the est. liquidation {tc.px(liq)} at {lev:g}x")
    elif lev != 1:
        reasons.append("spot orders cannot use leverage")
    cap = cfg["budget"] * cfg["max_position_pct"] / 100
    if margin > cap * 1.001:
        reasons.append(f"{'margin' if market == 'perp' else 'position'} {margin:.2f} > your cap {cap:.2f}")
    spendable = cash * (1 - cfg["cash_buffer_pct"] / 100)
    if margin > spendable * 1.001:
        reasons.append(f"needs {margin:.2f}, only {spendable:.2f} available after the {cfg['cash_buffer_pct']}% buffer")
    if flt:
        if notional < flt["min_notional"]:
            reasons.append(f"order value {notional:.2f} < Binance minimum {flt['min_notional']}")
        if abs(qty / flt["step"] - round(qty / flt["step"])) > 1e-6:
            reasons.append(f"quantity {qty} is not a multiple of the lot step {flt['step']}")
    if o.get("exit_by") and now and o["exit_by"] <= now:
        reasons.append("the plan's exit-by time has already passed")
    return ("BLOCK" if reasons else "PASS"), reasons, notes


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--orders", default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    doc = tc.read_json(a.orders or tc.tpath("orders.json"))
    if not doc or not doc.get("orders"):
        tc.die("No orders in trader/orders.json. Run /trader-budget --write first.")
    now = tc.now_ms(a.now)
    day = tc.utc_day(now)
    port = tc.read_json(tc.tpath("portfolio.json"), {}) or {}
    cash = float(port.get("cash", cfg["budget"]))
    prices = tc.read_json(tc.tpath("prices.json"), {}) or {}
    act = today_activity(tc.read_json(tc.tpath("state", "broker.json"), {}), day)
    out, rc = [], 0
    for i, o in enumerate(doc["orders"], 1):
        flt, fresh = None, (prices.get(o.get("symbol"), {}) or {}).get("price")
        if not a.offline:
            try:
                flt = tc.filters(o["symbol"], o["market"])
                fresh = tc.price(o["symbol"], o["market"])
            except tc.TCError as e:
                print(f"note: exchange lookup failed ({e}); checking without it")
        verdict, reasons, notes = check_order(o, cfg, cash=cash, fresh=fresh, flt=flt, activity=act, now=now)
        rc = rc or (verdict != "PASS")
        out.append({"index": i, "fingerprint": o.get("fingerprint"), "symbol": o.get("symbol"), "day": day,
                    "verdict": verdict, "reasons": reasons, "notes": notes, "checked": now, "mode": cfg["mode"]})
        if not a.json:
            what = f"{'CLOSE' if o.get('close') else o.get('side', '?').upper()} {o.get('qty')} {o.get('symbol')} ({o.get('market')})"
            print(f"#{i} {what}: {verdict}")
            for r in reasons:
                print(f"   BLOCK: {r}")
            for n in notes:
                print(f"   note: {n}")
    if a.json:
        print(json.dumps(out, indent=2))
    if not a.no_write:
        path = tc.tpath("state", "risk.json")
        st = tc.read_json(path, {"verdicts": []})
        st["verdicts"] = [v for v in st["verdicts"] if v.get("day") == day] + out
        tc.write_json(path, st)
    return rc


if __name__ == "__main__":
    sys.exit(main())
