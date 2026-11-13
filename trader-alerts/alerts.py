#!/usr/bin/env python3
"""trader-alerts (crypto): rings once when a price, stop, target or time hits.

  alerts.py clock                                   # UTC / IST now, next daily close, next funding
  alerts.py add --from-plan                         # stop, target and exit-by from trader/plan.json
  alerts.py add --symbol SOL --above 90             # also --below, --stop, --target (+ --side short)
  alerts.py add --symbol BTC --pct 5                # 24h move of 5% either way
  alerts.py add --at 21:30 --label "check trades"   # time today/tomorrow (UTC; --ist for IST)
  alerts.py add --symbol BTC --funding 15           # 15 min before each funding (perps)
  alerts.py check [--notify]                        # exit 0 = something rang
  alerts.py watch --every 30 --minutes 240
  alerts.py quote SOL ETH --write                   # -> trader/prices.json
  alerts.py quote --holdings --write
  alerts.py list | reset ID | remove ID
"""

import argparse
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

DAY = 86_400_000
FUND = 8 * 3_600_000


def rules_path():
    return tc.tpath("alerts.json")


def load_rules():
    return tc.read_json(rules_path(), {"rules": []})


def save_rules(doc):
    tc.write_json(rules_path(), doc)


def add_rule(doc, rule):
    doc["rules"] = [r for r in doc["rules"] if r["id"] != rule["id"]] + [rule]
    return rule


def next_time(now, hhmm, ist=False):
    hh, mm = (int(x) for x in hhmm.split(":"))
    mins = hh * 60 + mm - (330 if ist else 0)
    t = now - now % DAY + (mins % 1440) * 60_000
    return t if t > now else t + DAY


def evaluate(rule, price=None, change_pct=None, now=None, next_funding=None):
    """Return a message if the rule rings now, else None. Pure."""
    k = rule["kind"]
    lv = rule.get("level")
    short = rule.get("side") == "short"
    if k == "above" and price is not None and price >= lv:
        return f"{rule['symbol']} {tc.px(price)} is at or above {tc.px(lv)}"
    if k == "below" and price is not None and price <= lv:
        return f"{rule['symbol']} {tc.px(price)} is at or below {tc.px(lv)}"
    if k == "stop" and price is not None and ((price >= lv) if short else (price <= lv)):
        return f"STOP {rule['symbol']} {tc.px(price)} reached your {'short' if short else 'long'} stop {tc.px(lv)}"
    if k == "target" and price is not None and ((price <= lv) if short else (price >= lv)):
        return f"TARGET {rule['symbol']} {tc.px(price)} reached your target {tc.px(lv)}"
    if k == "pct" and change_pct is not None and abs(change_pct) >= lv:
        return f"{rule['symbol']} moved {change_pct:+.2f}% in 24h (alert at {lv}%)"
    if k in ("at", "exit_by") and now is not None and now >= rule["at_ms"]:
        return f"{rule.get('label') or 'time'}: {rule['at_txt']}"
    if k == "funding" and now is not None and next_funding and 0 <= next_funding - now <= lv * 60_000:
        return f"{rule['symbol']} funding in {(next_funding - now) // 60_000} min"
    return None


def ring_key(rule, next_funding=None):
    return f"{rule['id']}@{next_funding}" if rule["kind"] == "funding" else rule["id"]


def notify(msg):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "trader-alerts", msg], check=False)


def cmd_check(a, cfg):
    doc = load_rules()
    st = tc.read_json(tc.tpath("state", "alerts.json"), {"rang": {}})
    now = tc.now_ms(a.now)
    rang = []
    cache = {}
    for r in doc["rules"]:
        price = change = nf = None
        try:
            if r["kind"] in ("above", "below", "stop", "target", "pct"):
                key = (r["symbol"], r.get("market", "spot"))
                if key not in cache:
                    cache[key] = tc.ticker_24h(r.get("market", "spot"), [r["symbol"]])[0]
                t = cache[key]
                price, change = float(t["lastPrice"]), float(t["priceChangePercent"])
            if r["kind"] == "funding":
                nf = tc.premium(r["symbol"])["next_funding"]
        except tc.TCError as e:
            print(f"note: {r['id']}: {e}")
            continue
        k = ring_key(r, nf)
        if k in st["rang"]:
            continue
        msg = evaluate(r, price, change, now, nf)
        if msg:
            st["rang"][k] = now
            rang.append(msg)
            print(f"RING {tc.fmt_ms(now, cfg)}  {msg}")
            if a.notify:
                notify(msg)
    tc.write_json(tc.tpath("state", "alerts.json"), st)
    if not rang:
        print(f"Nothing rang ({len(doc['rules'])} rules) at {tc.fmt_ms(now, cfg)}.")
    return 0 if rang else 1


def cmd_add(a, cfg):
    doc = load_rules()
    now = tc.now_ms(a.now)
    added = []
    mk = a.market or cfg["market"]
    if a.from_plan:
        plan = tc.read_json(tc.tpath("plan.json")) or tc.die("No trader/plan.json.")
        sym, side, mk = plan["symbol"], plan["side"], plan["market"]
        base = sym.lower()
        added.append(add_rule(doc, {"id": f"{base}-plan-stop", "symbol": sym, "market": mk, "kind": "stop",
                                    "level": plan["stop"], "side": side}))
        added.append(add_rule(doc, {"id": f"{base}-plan-target", "symbol": sym, "market": mk, "kind": "target",
                                    "level": plan["target"], "side": side}))
        if plan.get("exit_by"):
            added.append(add_rule(doc, {"id": f"{base}-plan-exit-by", "kind": "exit_by", "at_ms": plan["exit_by"],
                                        "label": f"exit by: close {sym} (time stop)",
                                        "at_txt": tc.fmt_ms(plan["exit_by"], cfg)}))
    if a.symbol:
        sym = tc.norm_symbol(a.symbol, cfg["quote"])
        for kind in ("above", "below", "stop", "target", "pct", "funding"):
            v = getattr(a, kind)
            if v is not None:
                added.append(add_rule(doc, {"id": f"{sym.lower()}-{kind}-{v:g}", "symbol": sym,
                                            "market": "perp" if kind == "funding" else mk, "kind": kind,
                                            "level": v, "side": a.side}))
    if a.at:
        t = next_time(now, a.at, a.ist)
        added.append(add_rule(doc, {"id": f"at-{a.at.replace(':', '')}{'-ist' if a.ist else ''}", "kind": "at",
                                    "at_ms": t, "label": a.label or "time", "at_txt": tc.fmt_ms(t, cfg)}))
    if not added:
        tc.die("Nothing to add. See --help.")
    save_rules(doc)
    st = tc.read_json(tc.tpath("state", "alerts.json"), {"rang": {}})
    for r in added:
        st["rang"].pop(r["id"], None)
        print(f"added {r['id']}: {describe(r)}")
    tc.write_json(tc.tpath("state", "alerts.json"), st)
    return 0


def describe(r):
    k = r["kind"]
    if k in ("at", "exit_by"):
        return f"{r.get('label')} at {r['at_txt']}"
    if k == "pct":
        return f"{r['symbol']} 24h move >= {r['level']}%"
    if k == "funding":
        return f"{r['symbol']} {r['level']:g} min before each funding"
    return f"{r['symbol']} ({r.get('market')}) {k} {tc.px(r['level'])}{' (short)' if r.get('side') == 'short' else ''}"


def cmd_clock(a, cfg):
    now = tc.now_ms(a.now)
    nxt_day = now - now % DAY + DAY
    nxt_f = now - now % FUND + FUND
    print(f"Now          {tc.fmt_ms(now, cfg)}. Crypto trades 24/7: no open, no close, no holidays.")
    print(f"Daily close  {tc.fmt_ms(nxt_day, cfg)} (in {(nxt_day - now) / 3_600_000:.1f}h): daily candles, "
          f"UTC-day loss limit resets")
    print(f"Next funding {tc.fmt_ms(nxt_f, cfg)} (in {(nxt_f - now) / 60_000:.0f} min): perps pay/receive every 8h")
    for name, hhmm in (("London open", "07:00"), ("New York open", "13:30")):
        t = next_time(now, hhmm)
        print(f"{name:12s} {tc.fmt_ms(t, cfg)}")
    return 0


def cmd_quote(a, cfg):
    syms = [tc.norm_symbol(s, cfg["quote"]) for s in a.symbols]
    if a.holdings:
        port = tc.read_json(tc.tpath("portfolio.json"), {}) or {}
        plan = tc.read_json(tc.tpath("plan.json"), {}) or {}
        syms += list((port.get("holdings") or {}).keys()) + ([plan["symbol"]] if plan.get("symbol") else [])
    syms = list(dict.fromkeys(syms))
    if not syms:
        tc.die("No symbols.")
    mk = a.market or cfg["market"]
    rows = tc.ticker_24h(mk, syms)
    prices = tc.read_json(tc.tpath("prices.json"), {}) or {}
    now = tc.now_ms(a.now)
    for r in rows:
        p = float(r["lastPrice"])
        print(f"{r['symbol']:12s} {tc.px(p):>14s}  {float(r['priceChangePercent']):+6.2f}% 24h  ({mk}, {tc.fmt_ms(now, cfg)})")
        prices[r["symbol"]] = {"price": p, "market": mk, "ts": now, "change_pct_24h": float(r["priceChangePercent"])}
    if a.write:
        tc.write_json(tc.tpath("prices.json"), prices)
        print(f"Wrote {tc.tpath('prices.json')}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["clock", "add", "check", "watch", "quote", "list", "reset", "remove"])
    p.add_argument("symbols", nargs="*")
    p.add_argument("--from-plan", action="store_true")
    p.add_argument("--symbol")
    p.add_argument("--market", choices=["spot", "perp"])
    p.add_argument("--side", choices=["long", "short"], default="long")
    for k in ("above", "below", "stop", "target", "pct"):
        p.add_argument(f"--{k}", type=float)
    p.add_argument("--funding", type=float, help="minutes before each funding")
    p.add_argument("--at", help="HH:MM (UTC unless --ist)")
    p.add_argument("--ist", action="store_true")
    p.add_argument("--label")
    p.add_argument("--holdings", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--notify", action="store_true", help="desktop notification (notify-send)")
    p.add_argument("--every", type=int, default=30)
    p.add_argument("--minutes", type=int, default=60)
    p.add_argument("--now")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    try:
        if a.cmd == "clock":
            return cmd_clock(a, cfg)
        if a.cmd == "add":
            return cmd_add(a, cfg)
        if a.cmd == "check":
            return cmd_check(a, cfg)
        if a.cmd == "watch":
            end = time.time() + a.minutes * 60
            while time.time() < end:
                cmd_check(a, cfg)
                time.sleep(a.every)
            return 0
        if a.cmd == "quote":
            return cmd_quote(a, cfg)
        doc = load_rules()
        if a.cmd == "list":
            st = tc.read_json(tc.tpath("state", "alerts.json"), {"rang": {}})
            for r in doc["rules"]:
                print(f"{r['id']:28s} {'RANG' if r['id'] in st['rang'] else 'armed'}  {describe(r)}")
            return 0
        rid = a.symbols[0] if a.symbols else tc.die("Give the rule id.")
        if a.cmd == "reset":
            st = tc.read_json(tc.tpath("state", "alerts.json"), {"rang": {}})
            st["rang"] = {k: v for k, v in st["rang"].items() if not k.startswith(rid)}
            tc.write_json(tc.tpath("state", "alerts.json"), st)
        else:
            doc["rules"] = [r for r in doc["rules"] if r["id"] != rid]
            save_rules(doc)
        print(f"{a.cmd} {rid}: done")
        return 0
    except tc.TCError as e:
        tc.die(f"Could not run: {e}")


if __name__ == "__main__":
    sys.exit(main())
