"""The dashboard's engine: keeps a live picture of the market and the account,
and runs the watcher that wakes Claude.

Threads:
  overview  refreshes market data with the skills on staggered intervals
            (prices 1 min, account 1 min, whales 5 min, news/analyst/patterns 15 min,
            scanner 30 min, regime 30 min, equity 15 min)
  watcher   checks Claude's wake-up triggers every minute (pro.triggers) and runs
            a session when one fires; sessions follow the permission switch
  strategies  every ~10 s: Claude's live strategies trade on each newly closed bar (runner.py)
  pending   limit entries: protection on fill, expiry
"""

import json
import os
import threading
import time

from ..bot import controls, exposure, hindsight, ledger, pro, review, runner
from ..bot.patterns import detect
from ..bot.pro_exec import crypto_perps, execute, snapshot
from ..bot.skills import skill, tc as load_tc
from ..regime import regime_trim_target

INTERVALS = {"prices": 60, "account": 60, "whales": 300, "news": 900, "analyst": 900, "scanner": 1800,
             "regime": 1800, "equity": 900, "patterns": 900, "ledger": 300, "hindsight": 900}


class Engine:
    def __init__(self):
        self.tc = load_tc()
        self.coins = pro.cfg_of(self.tc)["coins"]
        self.lock = threading.Lock()
        self.data = {"status": "starting", "claude_busy": False, "last": {}}
        self.next_due = {k: 0 for k in INTERVALS}
        self.stop = threading.Event()
        self.mode_lock = threading.Lock()
        self.runner = runner.Runner(self.tc, lambda k, t: pro.event(self.tc, k, t))

    # ------------------------------------------------------------ shared state
    def put(self, key, value):
        with self.lock:
            self.data[key] = value
            self.data["last"][key] = self.tc.now_ms()

    def get(self):
        with self.lock:
            return json.loads(json.dumps(self.data, default=str))

    # ------------------------------------------------------------ refreshers
    def refresh(self, key):
        tc = self.tc
        if key == "prices":
            ok = crypto_perps()
            rows = [r for r in tc.ticker_24h("perp") if r["symbol"] in ok]
            rows = sorted(rows, key=lambda r: -float(r["quoteVolume"]))[:15]
            self.put("prices", [{"symbol": r["symbol"], "price": float(r["lastPrice"]),
                                 "change_pct": float(r["priceChangePercent"]),
                                 "volume_musd": round(float(r["quoteVolume"]) / 1e6)} for r in rows])
        elif key == "account":
            acct = snapshot()
            if acct.get("errors"):
                # keep the last good account: a half-read one would look like 'positions changed' and wake Claude
                self.put("account_error", "; ".join(acct["errors"])[:200])
                if not self.get().get("account"):
                    self.put("account", acct)
                return
            self.put("account_error", None)
            self.put("account", acct)
            self.put("risk", exposure.open_risk(acct))
            self.stop_watchdog(acct)
        elif key == "regime":
            out = []
            for s in self.coins:
                try:
                    d = tc.klines(s, "1d", 1000, "spot")
                    closes = [b["c"] for b in d]
                    if len(closes) < 210:
                        continue
                    frac, mayer = regime_trim_target(closes)
                    sma = sum(closes[-200:]) / 200
                    out.append({"symbol": s, "close": closes[-1], "sma200": round(sma, 6),
                                "distance_pct": round(100 * (closes[-1] / sma - 1), 2), "on": bool(frac[-1] > 0),
                                "mayer": round(float(mayer[-1]), 2), "chg_7d_pct": round(100 * (closes[-1] / closes[-8] - 1), 2),
                                "chg_30d_pct": round(100 * (closes[-1] / closes[-31] - 1), 2),
                                "buy_above": round(sma * 1.02, 6), "sell_below": round(sma * 0.98, 6)})
                except Exception:  # noqa: BLE001
                    continue
            self.put("regimes", out)
            btc = next((r for r in out if r["symbol"] == "BTCUSDT"), None)
            if btc:
                self.put("regime", {"btc_close": btc["close"], "sma200": btc["sma200"], "distance_pct": btc["distance_pct"],
                                    "on": btc["on"], "mayer": btc["mayer"], "buy_above": btc["buy_above"],
                                    "sell_below": btc["sell_below"]})
        elif key == "scanner":
            sc = skill("scanner")
            rows = sorted(tc.ticker_24h("perp"), key=lambda r: -float(r["quoteVolume"]))
            ok = crypto_perps()
            syms = [r["symbol"] for r in rows if r["symbol"].endswith("USDT") and r["symbol"] in ok][:30]
            hits = []
            for s in syms:
                try:
                    bars = tc.klines(s, "1d", 60, "perp")
                    for name, side in sc.daily_setups(bars):
                        hits.append({"symbol": s, "setup": name, "side": "long" if side > 0 else "short",
                                     "close": bars[-1]["c"]})
                except Exception:  # noqa: BLE001
                    continue
            self.put("scanner", {"scanned": len(syms), "hits": hits})
        elif key == "news":
            nw = skill("news")
            items = []
            for cat, label in nw.BINANCE.items():
                try:
                    items += nw.fetch_binance(cat, label, 10)
                except Exception:  # noqa: BLE001
                    pass
            for name, url in nw.RSS.items():
                try:
                    items += nw.parse_rss(tc.get(url, raw=True), name)
                except Exception:  # noqa: BLE001
                    pass
            for it in items:
                it["tags"] = nw.tag(it)
                it["coins"] = nw.coins_in(it, ["BTC", "ETH", "SOL", "XRP", "BNB", "DOGE"])
            items = sorted(items, key=lambda x: -(x.get("ts") or 0))[:25]
            self.put("news", [{k: it.get(k) for k in ("ts", "title", "source", "link", "tags", "coins")} for it in items])
        elif key == "analyst":
            an = skill("analyst")
            out = []
            for s in self.coins:
                try:
                    r = an.interpret(an.read(s, "4h", 42))
                    out.append({k: r.get(k) for k in ("symbol", "funding_pct_8h", "funding_read", "oi_change_pct",
                                                       "oi_read", "global_long_pct", "positioning_read", "taker_read",
                                                       "price_change_pct")})
                except Exception:  # noqa: BLE001
                    continue
            self.put("analyst", out)
        elif key == "whales":
            wh = skill("whales")
            now = tc.now_ms()
            out = []
            for s in self.coins:
                big_usd = 1_000_000 if s in ("BTCUSDT", "ETHUSDT") else 250_000      # what counts as a whale scales with the coin
                try:
                    trades, complete = wh.agg_trades(s, "perp", now - 10 * 60_000, now, max_pages=10)
                except Exception:  # noqa: BLE001
                    continue
                big = wh.big_prints(trades, big_usd)
                buy, sell = wh.flow(trades)
                out.append({"symbol": s, "window_min": 10, "complete": complete, "buy_musd": round(buy / 1e6, 2),
                            "sell_musd": round(sell / 1e6, 2), "big_usd": big_usd, "prints": len(big),
                            "big_buy_musd": round(sum(x["usd"] for x in big if x["side"] == "buy") / 1e6, 2),
                            "big_sell_musd": round(sum(x["usd"] for x in big if x["side"] == "sell") / 1e6, 2)})
            self.put("whales", out)
        elif key == "patterns":
            out = []
            for s in self.coins:
                for tf in ("1h", "4h"):
                    try:
                        d = detect(s, tf, "perp", lookback=12)
                    except Exception:  # noqa: BLE001
                        continue
                    out.append({"symbol": s, "tf": tf, "structure": d["structure"]["trend"],
                                "last_high": d["structure"].get("last_high"), "last_low": d["structure"].get("last_low"),
                                "chart": [{k: x[k] for k in ("label", "side", "bars_ago", "close", "stop", "target", "status")}
                                          for x in d["chart"]],
                                "candles": [f"{x['pattern']} ({x['side']}, {x['bars_ago']} bars ago)" for x in d["candles"]
                                            if x["side"] != "neutral"]})
            self.put("patterns", out)
        elif key == "ledger":
            ledger.update(tc, on_close=lambda o: pro.event(tc, "closed", pro.ledger_line(o)))
            # the strategies' trades too: a close whose fills were not visible yet when the runner saw the
            # position disappear would otherwise never be scored
            late = ledger.update(tc, folder=runner.FOLDER, on_close=lambda o: pro.event(
                tc, "closed", f"strategy {o.get('setup_type')} trade closed: {o['symbol']} {o['side']} -> {o['how']}, "
                              f"{o['pnl_usdt']:+.2f} USDT"))
            if late:
                from ..bot import decay
                decay.check(tc, lambda k, t: pro.event(tc, k, t))
            self.put("ledger_checked", tc.now_ms())
        elif key == "hindsight":
            new, _ = hindsight.update(tc)
            if new:
                pro.event(tc, "housekeeping", f"hindsight: {len(new)} skipped ideas followed to their outcome")
        elif key == "equity":
            acct = self.get().get("account") or snapshot()
            btc = tc.price("BTCUSDT", "spot")
            path = os.path.join(pro.pdir(tc), "equity.jsonl")
            with open(path, "a") as fh:
                fh.write(json.dumps({"ts": tc.now_ms(), "equity": acct.get("equity_usdt"), "btc": btc}) + "\n")
            for m in pro.rotate_logs(tc):
                pro.event(tc, "housekeeping", m)
        if key in ("regime", "analyst", "whales", "scanner", "news", "prices", "patterns", "account"):
            self._write_overview()

    def stop_watchdog(self, acct):
        """Every open position must have a stop on Binance. A position seen without one on two checks in a row
        (so an order being placed right now is not mistaken for a problem) gets the stop recorded for that trade,
        if it is still on the right side of the price; otherwise the dashboard and Claude are warned."""
        tc = self.tc
        if acct.get("errors"):
            return
        stops = {o["symbol"] for o in acct.get("perp", {}).get("stops_and_targets", []) if "STOP" in str(o.get("type"))
                 and "TAKE" not in str(o.get("type"))}
        spot_stops = {o["symbol"] for o in acct.get("spot", {}).get("open_orders", []) if "STOP" in str(o.get("type"))}
        naked = [("perp", p["symbol"], p["side"], p["mark"]) for p in acct.get("perp", {}).get("positions", [])
                 if p["symbol"] not in stops]
        naked += [("spot", h["asset"] + "USDT", "long", h["price"]) for h in acct.get("spot", {}).get("holdings", [])
                  if h["value_usdt"] >= 10 and h["asset"] + "USDT" not in spot_stops]
        seen = getattr(self, "_naked", {})
        now_naked = {}
        warnings = []
        for market, sym, side, px in naked:
            key = (market, sym)
            now_naked[key] = seen.get(key, 0) + 1
            if now_naked[key] < 2:
                continue
            planned = sorted((t for f in ("", runner.FOLDER)
                              for t in ledger.read_jsonl(os.path.join(pro.pdir(tc), f, "trades.jsonl"))
                              if t["symbol"] == sym and t["market"] == market), key=lambda t: int(t["ts"]))
            stop = planned[-1].get("stop") if planned else None
            target = planned[-1].get("target") if planned else None
            from ..bot.pro_exec import check_levels
            if stop and not check_levels(side, px, stop, None, 1, "spot") and now_naked[key] == 2:
                r = execute({"type": "modify", "symbol": sym, "market": market, "stop": stop,
                             "target": target if target and not check_levels(side, px, None, target, 1, "spot") else None})
                pro.event(tc, "order" if r.get("ok") else "error",
                          f"stop watchdog: {sym} {market} had no stop on Binance; "
                          + (f"placed the planned stop {stop}" if r.get("ok") else f"could not place it: {r.get('why')}"))
            else:
                warnings.append(f"{sym} {market} {side} has NO stop on Binance")
                if now_naked[key] in (2, 30):                     # once, then again after ~30 minutes
                    pro.event(tc, "error", f"stop watchdog: {sym} {market} {side} has NO stop on Binance "
                                           "(no valid planned stop to restore); Claude will be told")
        self._naked = now_naked
        self.put("unprotected", warnings)
        # leftover stop/target orders on coins without a position (one side filled): seen twice, then cancelled
        held = {p["symbol"] for p in acct.get("perp", {}).get("positions", [])}
        left = {o["symbol"] for o in acct.get("perp", {}).get("stops_and_targets", []) if o.get("symbol") not in held}
        prev = getattr(self, "_leftover", set())
        ripe = left & prev
        self._leftover = left
        if ripe:
            try:
                from ..bot.pro_exec import cancel_leftovers
                for sym, n in cancel_leftovers(sorted(ripe)).items():
                    if n:
                        pro.event(tc, "housekeeping", f"{sym}: cancelled {n} leftover stop/target order(s) "
                                                      "(the position is closed)")
            except Exception as e:  # noqa: BLE001
                pro.event(tc, "error", f"leftover order cleanup failed: {e}")

    def _write_overview(self):
        """The market picture Claude receives at the start of every session."""
        d = self.get()
        ov = {"updated": self.tc.now_ms(), "WARNINGS": d.get("unprotected") or [],
              "combined_risk": (d.get("risk") or {}).get("text"), "coins": d.get("regimes", []), "crowding": d.get("analyst", []),
              "whales_10min": d.get("whales", []), "top_perps_24h": (d.get("prices") or [])[:12],
              "scanner_hits": (d.get("scanner") or {}).get("hits", [])[:40],
              "patterns_1h_4h": d.get("patterns", []),
              "news": [{k: n.get(k) for k in ("title", "tags", "coins", "source")} for n in (d.get("news") or [])[:15]]}
        self.tc.write_json(os.path.join(pro.pdir(self.tc), "overview.json"), ov)

    def overview_loop(self):
        while not self.stop.is_set():
            now = time.time()
            for key, every in INTERVALS.items():
                if now >= self.next_due[key]:
                    try:
                        self.refresh(key)
                    except Exception as e:  # noqa: BLE001
                        pro.event(self.tc, "error", f"overview {key} failed: {e}")
                    self.next_due[key] = now + every
            self.put("status", "running")
            self.stop.wait(5)

    # ------------------------------------------------------------ Claude
    def _claim(self, what):
        """Atomically mark Claude busy; False if a session or review is already running."""
        with self.lock:
            if self.data.get("claude_busy"):
                return False
            self.data["claude_busy"] = True
            self.data["busy_with"] = what
            self.data["last"]["claude_busy"] = self.tc.now_ms()
            return True

    def run_claude(self, reason):
        if not self._claim("session"):
            return False
        try:
            pro.run_session(reason)
        finally:
            self.put("claude_busy", False)
            self.put("busy_with", None)
            self.next_due["account"] = 0
        return True

    def run_review(self, reason):
        if not self._claim("review"):
            return False
        try:
            review.run_review(reason)
        finally:
            self.put("claude_busy", False)
            self.put("busy_with", None)
        return True

    def pending_loop(self):
        """Limit entries: protect fills within ~10 seconds, drop finished ones, cancel expired ones."""
        from ..bot import pending
        tc = self.tc
        while not self.stop.is_set():
            try:
                if pending.load(tc):
                    if pending.check(tc, lambda k, t: pro.event(tc, k, t)):
                        self.next_due["account"] = 0
            except Exception as e:  # noqa: BLE001
                pro.event(tc, "error", f"pending entries check failed: {e}")
            self.stop.wait(10)

    def watcher_loop(self):
        tc = self.tc
        while not self.stop.is_set():
            try:
                cfg = pro.cfg_of(tc)
                st = pro.load_state(tc)
                now = tc.now_ms()
                day = tc.utc_day(now)
                d = self.get()
                prices = {p["symbol"]: p["price"] for p in d.get("prices", [])}
                for w in st.get("watch", []):
                    s = tc.norm_symbol(w["symbol"])
                    if s not in prices:
                        try:
                            prices[s] = tc.price(s, "perp")
                        except Exception:  # noqa: BLE001
                            pass
                acct = d.get("account")
                key = pro.position_key(acct) if acct else None
                why = pro.triggers(st, cfg, tc, key, prices)
                gap_ok = now - st.get("last_session_at", 0) >= cfg["min_gap_minutes"] * 60_000 or bool(st.get("wake_reason"))
                budget_ok = st.get("sessions_per_day", {}).get(day, 0) < cfg["max_sessions_per_day"]
                if why and gap_ok and budget_ok and not d.get("claude_busy"):
                    self.run_claude("; ".join(why))
                rv = review.due(tc)
                retry_ok = now - st.get("last_review_attempt_at", 0) > 6 * 3_600_000   # a failed review waits 6h
                if rv and retry_ok and not self.get().get("claude_busy"):
                    self.run_review(rv)
                if cfg.get("benchmark_daily_tick") and st.get("last_benchmark_day") != day and now % 86_400_000 > 600_000:
                    pro._benchmark_tick(lambda m: pro.event(tc, "benchmark", m))
                    st = pro.load_state(tc)
                    st["last_benchmark_day"] = day
                    pro.save_state(tc, st)
            except Exception as e:  # noqa: BLE001
                pro.event(tc, "error", f"watcher: {e}")
            self.stop.wait(60)

    # ------------------------------------------------------------ Claude's own strategies
    def strategies_loop(self):
        """Every ~10 s: Claude's live strategies get a signal on each newly closed bar and trade within the owner's
        limits; open strategy trades are looked after (time limits, results) even when trading is switched off."""
        tc = self.tc
        while not self.stop.is_set():
            try:
                trading = bool(pro.permission(tc).get("trading"))
                equity = (self.get().get("account") or {}).get("equity_usdt")
                self.put("runner", self.runner.step(equity, trading))
            except Exception as e:  # noqa: BLE001
                pro.event(tc, "error", f"strategy runner: {e}")
            self.stop.wait(10)

    def set_pace(self, pace):
        tc = self.tc
        old = controls.load(tc)["claude_pace"]
        new = controls.set_pace(tc, pace)
        if pace != old:
            pro.event(tc, "permission", f"Claude's pace: {old} -> {pace}")
            if pace == "fast":
                st = pro.load_state(tc)
                st["next_check_at"] = min(st.get("next_check_at", 0), tc.now_ms() + pro.FAST_MAX_NEXT * 60_000)
                pro.save_state(tc, st)
        return new

    # ------------------------------------------------------------ controls
    def emergency_stop(self):
        """Trading OFF, cancel stops/targets and close every position at market. Holds the execution lock for the
        whole stop and halts new risk first, so no order in flight can open a position after it."""
        from ..bot.pro_exec import EXEC_LOCK, halt_new_risk
        with EXEC_LOCK:
            halt_new_risk()
            return self._emergency_stop()

    def _emergency_stop(self):
        tc = self.tc
        pro.set_permission(tc, trading=False, manage_open=False)
        from ..bot import pending
        try:
            n = pending.cancel("*", tc)                       # first: no new positions from resting entries
            if n:
                pro.event(tc, "emergency", f"cancelled {n} pending limit entries")
        except Exception as e:  # noqa: BLE001
            pro.event(tc, "error", f"could not cancel pending entries: {e}")
        acct = snapshot()
        done = []
        for p in acct.get("perp", {}).get("positions", []):
            done.append(execute({"type": "close", "symbol": p["symbol"], "market": "perp", "by": "owner (emergency stop)"}))
        for h in acct.get("spot", {}).get("holdings", []):
            if h["value_usdt"] >= 5:
                done.append(execute({"type": "close", "symbol": h["asset"] + "USDT", "market": "spot", "by": "owner (emergency stop)"}))
        ok = [r for r in done if r.get("ok")]
        failed = [r for r in done if not r.get("ok")]
        left = []
        try:                                             # confirm on Binance what is still open
            after = snapshot()
            left = [p["symbol"] for p in after.get("perp", {}).get("positions", [])]
            left += [h["asset"] for h in after.get("spot", {}).get("holdings", []) if h["value_usdt"] >= 5]
        except Exception as e:  # noqa: BLE001
            left = [f"(could not re-check the account: {e})"]
        pro.event(tc, "emergency" if not (failed or left) else "error",
                  f"EMERGENCY STOP: trading OFF, closed {len(ok)} of {len(done)} positions"
                  + (f"; STILL OPEN on Binance: {', '.join(left)} - close them in the Binance app" if left else
                     "; nothing left open on Binance"),
                  results=[r.get("did") or r.get("why") for r in done])
        self.next_due["account"] = 0
        return done

    def start(self):
        for target in (self.overview_loop, self.watcher_loop, self.pending_loop, self.strategies_loop):
            threading.Thread(target=target, daemon=True).start()
