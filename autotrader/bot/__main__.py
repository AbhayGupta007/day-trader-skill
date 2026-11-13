"""python -m autotrader.bot <command>

  tick [--mode watch|demo] [--no-brain]   run one decision cycle (rule bot + Claude shadow trader)
  trader                                  run only the Claude shadow trader (paper portfolio)
  research [--topic "..."]                a Claude research session (sandbox + lab only)
  pro run | pro session | pro status      Claude as the trader on Binance Demo (see bot/pro.py)
  status                                  the bot's ledger and last decision
  journal [-n 10]                         recent decisions
  seal                                    fingerprint the locked guard after a human reviewed the limits
  stop | resume                           kill switch: block (or allow) new entries
"""

import argparse
import json
import os
import sys

from . import guard
from .loop import bot_dir, load_cfg, load_state, tick
from .skills import tc as load_tc


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["tick", "trader", "research", "pro", "status", "journal", "seal", "stop", "resume"])
    p.add_argument("sub", nargs="?", choices=["run", "session", "status", "review"], help="for pro")
    p.add_argument("--topic")
    p.add_argument("--mode", choices=["watch", "demo"])
    p.add_argument("--no-brain", action="store_true")
    p.add_argument("-n", type=int, default=10)
    a = p.parse_args(argv)
    if a.cmd == "pro":
        os.environ["TRADER_DIR"] = os.path.join(os.path.dirname(os.path.dirname(guard.HERE)), "trader", "pro")
        from . import pro
        if a.sub == "run":
            try:
                pro.run_forever()
            except KeyboardInterrupt:
                print("\nStopped. Open positions keep their stops/targets on Binance.")
            return 0
        if a.sub == "review":
            from . import review
            rec = review.run_review("manual request")
            p = os.path.join(os.environ["TRADER_DIR"], "last_review.md")
            print(open(p).read() if not rec.get("errors") and os.path.exists(p) else rec)
            return 1 if rec.get("errors") else 0
        if a.sub == "session":
            rec = pro.run_session("manual request")
            print(open(os.path.join(os.environ["TRADER_DIR"], "last_report.md")).read()
                  if not rec.get("errors") or rec.get("summary") else rec)
            return 1 if rec.get("errors") else 0
        print(pro.status())
        return 0
    os.environ.setdefault("TRADER_DIR", os.path.join(os.path.dirname(os.path.dirname(guard.HERE)), "trader"))
    tc = load_tc()
    d = bot_dir(tc)
    if a.cmd == "seal":
        print(json.dumps(guard.seal(), indent=2))
        print("Sealed. The bot refuses to trade if guard.py or limits.locked.json change without a new seal.")
        return 0
    if a.cmd in ("stop", "resume"):
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "STOP")
        if a.cmd == "stop":
            open(path, "w").write("kill switch on\n")
            print("Kill switch ON: the bot will not open or add to positions (it can still sell).")
        else:
            if os.path.exists(path):
                os.remove(path)
            print("Kill switch OFF.")
        return 0
    if a.cmd == "status":
        cfg = load_cfg(tc)
        st = load_state(tc, cfg)
        print(json.dumps({k: st[k] for k in ("cash", "qty", "avg_cost", "peak_equity", "realised_pnl",
                                             "regime_on", "stop_order_id") if k in st}, indent=2))
        rp = os.path.join(d, "last_report.md")
        if os.path.exists(rp):
            print("\n" + open(rp).read())
        return 0
    if a.cmd == "journal":
        path = os.path.join(d, "journal.jsonl")
        if not os.path.exists(path):
            print("No journal yet.")
            return 0
        for line in open(path).read().splitlines()[-a.n:]:
            r = json.loads(line)
            f = r["final"]
            print(tc.fmt_ms(r["ts"]), r["mode"], f["kind"].upper(), f"{f.get('value', 0):.2f}", "-", f.get("note", ""))
        return 0
    if a.cmd == "research":
        from . import researcher
        ans, err = researcher.run(topic=a.topic, model=load_cfg(tc).get("brain_model"))
        if err:
            print(f"Research session failed: {err}")
            return 1
        print(researcher.render(ans, "today"))
        return 0
    if a.cmd == "trader":
        from . import claude_trader
        cfg = load_cfg(tc)
        r = claude_trader.run(tc, capital=cfg["capital"], model=cfg.get("brain_model"))
        print(json.dumps({k: r.get(k) for k in ("decision", "changes", "stops", "clipped", "scoreboard", "errors")},
                         indent=2, default=str))
        return 1 if r.get("errors") else 0
    rec, report = tick(mode=a.mode, use_brain=not a.no_brain)
    print(report)
    return 1 if rec["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
