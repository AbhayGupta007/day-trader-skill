"""The strategy runner: trades Claude's live strategies by itself, between Claude's looks (code is fast; Claude
designed the strategies). Runs inside the dashboard engine every ~10 seconds.

  - each live strategy is asked for a signal a few seconds after each of its bars closes, in the restricted
    sandbox process (strategy_sandbox.py), on fresh Binance bars
  - entries go through the same executor as Claude's trades: market order, stop and target on Binance from the
    start, isolated margin, crypto perps only, closed again if the stop cannot be placed
  - risk per trade = the strategy's risk (capped by the owner); the trade closes by its stop, its target, or its
    time limit (MAX_HOLD_BARS)
  - it never touches a coin that already has a position or resting entry (Claude's or another strategy's)
  - the decay monitor (decay.py) halves a strategy's size or pauses it when its live trades fall clearly below
    its backtest; it is checked after every closed trade
  - every entry passes the owner's locked guard (guard.check_pro), like Claude's own trades
  - the owner's limits: master switch, max open positions, daily loss stop for all strategies together
  - it trades only while the owner's trading permission is ON
Trades are recorded in trader/pro/bots/strategies/ and scored per strategy by the same ledger (Binance fills).
"""

import json
import math
import os

from . import controls, decay, ledger, strategies
from .pro_exec import execute

FOLDER = os.path.join("bots", "strategies")
SETTLE_MS = 3_000          # wait this long after a bar closes before asking for its signal


def folder(tc):
    from .pro import pdir
    p = os.path.join(pdir(tc), FOLDER)
    os.makedirs(p, exist_ok=True)
    return p


def load_state(tc):
    return tc.read_json(os.path.join(folder(tc), "state.json"), None) or {
        "open": {}, "last_bar": {}, "day": None, "stopped_day": None}


def save_state(tc, st):
    tc.write_json(os.path.join(folder(tc), "state.json"), st)


ROUND_TRIP_COST = 2 * (0.05 + 0.02) / 100      # fee + slippage per side, as in the backtest
MARGIN_SHARE = 0.2                              # aim to tie up at most this share of equity per position


def size(equity, risk_pct, entry, stop, max_leverage):
    """Quantity so that a stop-out INCLUDING fees and slippage loses risk_pct of equity, with the lowest leverage
    that keeps the margin under MARGIN_SHARE of equity (never above the owner's max). Returns (margin, leverage, qty)."""
    qty = equity * risk_pct / 100 / (abs(entry - stop) + entry * ROUND_TRIP_COST)
    notional = qty * entry
    lev = min(max(1, int(max_leverage)), max(1, math.ceil(notional / (equity * MARGIN_SHARE))))
    return round(notional / lev, 2), lev, qty


def today_result(tc, day, unrealized=0.0):
    return sum(o["pnl_usdt"] for o in ledger.read_outcomes(tc, FOLDER) if tc.utc_day(o["closed"]) == day) + unrealized


def due_bar(tf, now):
    """The open time of the latest bar that has closed at least SETTLE_MS ago."""
    step = strategies.TF_MS[tf]
    return (now - SETTLE_MS) // step * step - step


class Runner:
    def __init__(self, tc, event):
        self.tc, self.event = tc, event

    def positions(self):
        from .pro_exec import clients
        _, fu, _ = clients()
        return {p["symbol"]: p for p in fu.call("GET", "/fapi/v2/positionRisk", {}) if float(p["positionAmt"]) != 0}

    def signals(self, name, path, meta, coins):
        tc = self.tc
        from .strategy_sandbox import live_window
        data = strategies.as_data({s: tc.klines(s, meta["timeframe"], live_window(meta["lookback"]), "perp")
                                   for s in coins})
        return strategies.run_sandbox("live", path, data, timeout=60)

    def step(self, equity, trading_on, now=None):
        tc = self.tc
        now = now or tc.now_ms()
        lim = controls.load(tc)["strategies"]
        st = load_state(tc)
        day = tc.utc_day(now)
        st["day"] = day
        live = strategies.live_strategies(tc) if lim["enabled"] else []
        if not st["open"] and not live:
            save_state(tc, st)
            return st
        held = self.positions()
        # 1. our open trades: closed on Binance -> scored; past the time limit -> closed at market
        if st["open"]:
            ledger.update(tc, folder=FOLDER, on_close=lambda o: self.event(
                "closed", f"strategy {o.get('setup_type')} trade closed: {o['symbol']} {o['side']} -> {o['how']}, "
                          f"{o['pnl_usdt']:+.2f} USDT" + (f", {o['r']:+.2f}R" if o.get("r") is not None else "")))
        closed_one = False
        for sym, t in list(st["open"].items()):
            if sym not in held:
                del st["open"][sym]
                closed_one = True
            elif now >= t["deadline"]:
                r = execute({"type": "close", "symbol": sym, "market": "perp", "by": f"strategy {t['setup_type']} time limit"})
                self.event("order" if r.get("ok") else "error",
                           f"strategy {t['setup_type']}: {sym} reached its time limit: {r.get('did') or r.get('why')}")
        if closed_one or st.get("decay_checked_day") != day:     # after each closed trade, and once a day
            health = decay.check(tc, self.event, now)
            st["decay_checked_day"] = day
            live = [x for x in live if (health.get(x[0]) or {}).get("state") != "paused"]
        if not (trading_on and lim["enabled"] and live) or st.get("stopped_day") == day or not equity:
            save_state(tc, st)
            return st
        # 2. the owner's daily loss stop, for all strategies together
        unreal = sum(float(held[x]["unRealizedProfit"]) for x in st["open"] if x in held)
        if today_result(tc, day, unreal) <= -equity * lim["daily_loss_pct"] / 100:
            self.flatten(st, "daily loss stop")
            st["stopped_day"] = day
            self.event("error", f"strategies stopped for today: their result reached -{lim['daily_loss_pct']}% of equity")
            save_state(tc, st)
            return st
        # 3. each live strategy, once per newly closed bar
        from . import pending
        resting = pending.symbols(tc)
        for name, e, path in live:
            bar = due_bar(e["timeframe"], now)
            if st["last_bar"].get(name, 0) >= bar:
                continue
            st["last_bar"][name] = bar
            free = [s for s in e["coins"] if s not in held and s not in resting and s not in st["open"]]
            if not free or len(st["open"]) >= lim["max_open"]:
                continue
            try:
                ans = self.signals(name, path, e, free)
            except Exception as ex:  # noqa: BLE001
                self.event("error", f"strategy {name}: bars failed: {ex}")
                continue
            if not ans.get("ok"):
                self.event("error", f"strategy {name} failed live: {ans.get('error')}")
                continue
            for sym, sig in (ans.get("signals") or {}).items():
                if not sig or len(st["open"]) >= lim["max_open"]:
                    continue
                factor = ((strategies.registry(tc).get(name) or {}).get("health") or {}).get("size_factor", 1.0)
                risk = round(min(e.get("risk_pct") or 0.1, lim["max_risk_pct"]) * factor, 4)
                margin, lev, _ = size(equity, risk, sig["close"], sig["stop"], lim["max_leverage"])
                from .pro import permission
                if not permission(tc).get("trading") or not controls.load(tc)["strategies"]["enabled"]:
                    break                                 # switched off while this cycle was running
                act = {"type": "open", "symbol": sym, "market": "perp", "side": sig["side"], "margin_usdt": margin,
                       "leverage": lev, "stop": sig["stop"], "target": sig["target"]}
                from . import guard
                from .pro import guard_ctx
                from .pro_exec import snapshot
                ok, why = guard.check_pro({**act, "action": "open"}, guard_ctx(tc, snapshot(), act))
                if not ok:                                    # the owner's locked limits apply to strategies too
                    self.event("error", f"strategy {name}: {sym} {sig['side']} refused by the guard: {'; '.join(why)}")
                    continue
                ts = tc.now_ms()
                r = execute(act)
                if not r.get("ok"):
                    self.event("error", f"strategy {name}: {sym} {sig['side']} refused: {r.get('why')}")
                    continue
                t = {"id": f"{sym}-perp-{ts}", "ts": ts, "symbol": sym, "market": "perp", "side": sig["side"],
                     "intent": "strategy", "setup_type": name, "setup": sig.get("why"), "stop": sig["stop"],
                     "target": sig["target"], "risk_pct": risk,
                     "deadline": ts + e["max_hold_bars"] * strategies.TF_MS[e["timeframe"]]}
                with open(os.path.join(folder(tc), "trades.jsonl"), "a") as fh:
                    fh.write(json.dumps(t) + "\n")
                st["open"][sym] = t
                self.event("order", f"strategy {name} ({e['timeframe']}) {sig['side']} {sym}: {r.get('did')}; "
                                    f"stop {sig['stop']:.6g}, target {sig['target']:.6g}. {sig.get('why') or ''}")
        save_state(tc, st)
        return st

    def flatten(self, st=None, why="stopped"):
        tc = self.tc
        st = st or load_state(tc)
        done = []
        for sym in list(st["open"]):
            r = execute({"type": "close", "symbol": sym, "market": "perp", "by": f"strategy runner ({why})"})
            done.append(f"{sym}: {r.get('did') or r.get('why')}")
        if done:
            self.event("order", f"strategy positions closed ({why}): " + "; ".join(done))
        save_state(tc, st)
        return done
