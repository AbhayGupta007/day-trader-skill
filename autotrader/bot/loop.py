"""One tick of the bot. Run once a day after the 00:00 UTC (05:30 IST) close.

Order of work, using the 11 skills:
  1. guard      verify the locked guard's fingerprint (else: watch only)
  2. data       BTC daily bars -> the tested regime rule (above/below the 200-day average, +/-2% band)
  3. scanner    daily setups on BTC and ETH (context only: patterns tested as coin flips)
  4. analyst    funding, open interest, long/short crowding
  5. whales     large prints and taker flow in the last minutes
  6. news       Binance announcements + crypto RSS; hack/depeg/outage news vetoes new entries
  7. rules      target allocation -> buy / sell / hold
  8. exit       the disaster stop (a far stop held on the exchange while the bot is off)
  9. brain      Claude may follow, reduce or veto an entry; never increase, never block an exit
 10. guard      locked limits: allocation, order size, stop, orders per day, kill switch, drawdown
 11. broker     watch: shadow fill only. demo: market order + exchange-side stop on Binance Demo
 12. alerts     desktop notification when something happens
 13. journal    every input, decision and result, for the learning loop

The bot runs its own small ledger (`capital` USDT plus the BTC it bought), so
it never touches positions opened by hand on the same account.
"""

import fcntl
import json
import os
import time

import numpy as np

from ..regime import regime_trim_target, sma_band_state
from . import brain, claude_trader, guard, safety
from .skills import skill, tc as load_tc

DEFAULTS = {
    "mode": "watch",                 # watch | demo  (live is not allowed by the locked guard)
    "symbol": "BTCUSDT",
    "capital": 1000.0,               # USDT the bot may use (its own ledger inside the account)
    "sma_n": 200,
    "band": 0.02,
    "alloc_fraction": 0.5,           # share of its capital in BTC when the regime is on
    "trim": True,                    # hold only half while BTC is euphoric (Mayer multiple > trim_hi)
    "trim_hi": 2.4,
    "trim_reset": 1.6,
    "trim_to": 0.5,
    "cash_yield_mode": "off",        # off | paper: simulated interest on the bot's idle USDT (demo has no Simple Earn)
    "cash_yield_apy_pct": 0.0,       # the rate to simulate; set it to Binance's current USDT rate yourself
    "min_rebalance_pct": 5.0,        # ignore changes smaller than this share of its equity
    "disaster_stop_pct": 15.0,
    "use_brain": True,
    "brain_daily_calls": 3,
    "brain_model": None,
    "notify": True,
    "news_veto_tags": ["hack", "stablecoin", "outage"],
    "claude_trader": True,           # run the Claude shadow trader (paper portfolio) in the same tick
}
FEE = 0.001


def bot_dir(tc):
    return tc.tpath("bot")


def load_cfg(tc):
    cfg = dict(DEFAULTS)
    cfg.update(tc.read_json(os.path.join(bot_dir(tc), "config.json"), {}) or {})
    return cfg


def load_state(tc, cfg):
    st = tc.read_json(os.path.join(bot_dir(tc), "state.json"), None)
    if not st:
        st = {"cash": float(cfg["capital"]), "qty": 0.0, "avg_cost": 0.0, "peak_equity": float(cfg["capital"]),
              "orders": {}, "brain_calls": {}, "regime_on": None, "stop_order_id": None,
              "realised_pnl": 0.0, "created": tc.now_ms()}
    return st


def save_state(tc, st):
    tc.write_json(os.path.join(bot_dir(tc), "state.json"), st)


def journal(tc, rec):
    path = os.path.join(bot_dir(tc), "journal.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(rec, default=str) + "\n")


# ---------------------------------------------------------------- 2-6: read the market with the skills

def gather(cfg, tc, now=None):
    ctx, errors, used = {}, [], []
    sym = cfg["symbol"]
    base = tc.base_asset(sym)
    daily = tc.klines(sym, "1d", 1000, "spot", now=now)
    closes = np.array([b["c"] for b in daily])
    on, sma = sma_band_state(closes, cfg["sma_n"], cfg["band"])
    price = tc.price(sym, "spot") if now is None else closes[-1]
    if cfg.get("trim", True):
        frac, mayer = regime_trim_target(closes, cfg["sma_n"], cfg["band"], cfg["trim_hi"], cfg["trim_reset"],
                                         cfg["trim_to"])
    else:
        frac, mayer = on.astype(float), closes / sma
    rule = (f"hold {base} while its close is above its {cfg['sma_n']}-day average "
            f"(enter > +{cfg['band']:.0%}, exit < -{cfg['band']:.0%})")
    if cfg.get("trim", True):
        rule += (f"; while on, hold only {cfg['trim_to']:.0%} once the price is over {cfg['trim_hi']}x the average, "
                 f"back to full below {cfg['trim_reset']}x")
    ctx["regime"] = {"rule": rule,
                     "on": bool(on[-1]), "last_close": float(closes[-1]), "sma": float(sma[-1]),
                     "target_fraction": float(frac[-1]), "mayer": float(mayer[-1]),
                     "trimmed": bool(on[-1] and frac[-1] < 1.0),
                     "distance_pct": float(100 * (closes[-1] / sma[-1] - 1)),
                     "flipped_today": bool(len(on) > 1 and on[-1] != on[-2]),
                     "bar": tc.fmt_ms(daily[-1]["t"])}
    ctx["price"] = float(price)
    used.append("data")
    try:
        sc = skill("scanner")
        setups = {}
        for s in (sym, "ETHUSDT"):
            bars = daily if s == sym else tc.klines(s, "1d", 60, "spot", now=now)
            setups[s] = [f"{n} ({'long' if d > 0 else 'short'})" for n, d in sc.daily_setups(bars[-60:])]
        ctx["scanner"] = setups
        used.append("scanner")
    except Exception as e:  # noqa: BLE001
        errors.append(f"scanner: {e}")
    try:
        an = skill("analyst")
        r = an.interpret(an.read(sym, "4h", 42))
        ctx["analyst"] = {k: r[k] for k in ("funding_pct_8h", "funding_read", "oi_change_pct", "oi_read",
                                             "global_long_pct", "positioning_read", "taker_read", "price_change_pct")
                          if k in r}
        used.append("analyst")
    except Exception as e:  # noqa: BLE001
        errors.append(f"analyst: {e}")
    try:
        wh = skill("whales")
        t_now = tc.now_ms(now)
        trades, complete = wh.agg_trades(sym, "perp", t_now - 10 * 60_000, t_now, max_pages=15)
        big = wh.big_prints(trades, 1_000_000)
        buy, sell = wh.flow(trades)
        ctx["whales"] = {"window_min": 10, "complete": complete, "taker_buy_musd": round(buy / 1e6, 1),
                         "taker_sell_musd": round(sell / 1e6, 1), "prints_over_1m": len(big),
                         "big_buy_musd": round(sum(x["usd"] for x in big if x["side"] == "buy") / 1e6, 2),
                         "big_sell_musd": round(sum(x["usd"] for x in big if x["side"] == "sell") / 1e6, 2)}
        used.append("whales")
    except Exception as e:  # noqa: BLE001
        errors.append(f"whales: {e}")
    try:
        nw = skill("news")
        items = []
        for cat, label in nw.BINANCE.items():
            try:
                items += nw.fetch_binance(cat, label)
            except Exception:  # noqa: BLE001
                pass
        for name, url in nw.RSS.items():
            try:
                items += nw.parse_rss(tc.get(url, raw=True), name)
            except Exception:  # noqa: BLE001
                pass
        cutoff = tc.now_ms(now) - 24 * 3_600_000
        rel = []
        for it in items:
            if it["ts"] and it["ts"] < cutoff:
                continue
            it["tags"], it["coins"] = nw.tag(it), nw.coins_in(it, [base])
            market_wide = set(it["tags"]) & {"hack", "regulation", "macro", "etf", "stablecoin", "outage"}
            if it["coins"] or market_wide:
                rel.append({"title": it["title"], "source": it["source"], "tags": it["tags"], "ts": it["ts"]})
        rel.sort(key=lambda x: -(x["ts"] or 0))
        why = []
        veto = news_veto(rel, base, cfg["news_veto_tags"], nw, why)
        ctx["news"] = {"items_24h": len(rel), "headlines": [f"[{','.join(x['tags']) or '-'}] {x['title']}" for x in rel[:12]],
                       "veto_tags": veto, "veto_because": why[:5]}
        used.append("news")
    except Exception as e:  # noqa: BLE001
        errors.append(f"news: {e}")
    return ctx, errors, used


SHADOW_COINS = ("BTCUSDT", "ETHUSDT")
SHADOW_H = (7, 14, 30)


def shadow_basis(st, tc, now=None):
    """Forward test of the one hint from the signal study: a perp premium in the
    top 5% of its past year. Logged and scored, never traded, never shown to
    the brain. Mutates st["shadow"]; returns a summary for the report."""
    sh = st.setdefault("shadow", {"events": []})
    out = {}
    for sym in SHADOW_COINS:
        spot = tc.klines(sym, "1d", 400, "spot", now=now)
        perp = tc.klines(sym, "1d", 400, "perp", now=now)
        pc = {b["t"]: b["c"] for b in perp}
        series = [(b["t"], pc[b["t"]] / b["c"] - 1, b["c"]) for b in spot if b["t"] in pc]
        if len(series) < 200:
            continue
        vals = np.array([x[1] for x in series])
        hist = vals[-365:]
        pct = float((hist < vals[-1]).mean())
        prev = float((vals[-366:-1] < vals[-2]).mean()) if len(vals) > 2 else 0.0
        t_last, close_last = series[-1][0], series[-1][2]
        closes = {x[0]: x[2] for x in series}
        fired = pct >= 0.95 and prev < 0.95
        last_ev = max((e["t"] for e in sh["events"] if e["coin"] == sym), default=0)
        if fired and t_last - last_ev >= 14 * 86_400_000:
            sh["events"].append({"coin": sym, "t": t_last, "entry": close_last, "premium_pct": 100 * vals[-1],
                                 "results": {}})
        for e in sh["events"]:
            if e["coin"] != sym:
                continue
            for h in SHADOW_H:
                key = str(h)
                tt = e["t"] + h * 86_400_000
                if key not in e["results"] and tt in closes:
                    e["results"][key] = 100 * (closes[tt] / e["entry"] - 1)
        out[sym] = {"premium_pct": round(100 * vals[-1], 4), "percentile": round(pct, 3), "fired_today": bool(fired)}
    done = {h: [e["results"][str(h)] for e in sh["events"] if str(h) in e["results"]] for h in SHADOW_H}
    out["track_record"] = {f"{h}d": {"n": len(v), "avg_pct": round(float(np.mean(v)), 2) if v else None}
                           for h, v in done.items()}
    out["events_total"] = len(sh["events"])
    return out


def news_veto(items, base, tags, nw, why=None):
    """Only substantial news blocks an entry: a hack or outage that names the
    coin or Binance, or a stablecoin that actually lost its peg. A headline that
    merely mentions USDT or "attack" in passing does not."""
    out = set()
    for it in items:
        title = it["title"]
        low = title.lower()
        names_us = bool(nw.coins_in({"title": title, "summary": ""}, [base])) or "binance" in low
        hit = None
        if "hack" in tags and "hack" in it["tags"] and names_us:
            hit = "hack"
        elif "outage" in tags and "outage" in it["tags"] and names_us:
            hit = "outage"
        elif "stablecoin" in tags and ("depeg" in low or "loses peg" in low or "lost its peg" in low):
            hit = "stablecoin depeg"
        if hit:
            out.add(hit)
            if why is not None:
                why.append(f"{hit}: {title}")
    return sorted(out)


# ---------------------------------------------------------------- 7: the rules

def decide(cfg, ctx, st):
    price = ctx["price"]
    equity = st["cash"] + st["qty"] * price
    frac = ctx["regime"].get("target_fraction", 1.0 if ctx["regime"]["on"] else 0.0)
    target = equity * cfg["alloc_fraction"] * frac
    cur = st["qty"] * price
    delta = target - cur
    act = {"equity": equity, "position_value": cur, "target_value": target, "price": price}
    if ctx["regime"]["on"] and abs(delta) < equity * cfg["min_rebalance_pct"] / 100:
        return dict(act, kind="hold", value=0.0, note="already at the target allocation")
    if not ctx["regime"]["on"] and st["qty"] <= 0:
        return dict(act, kind="hold", value=0.0, note="regime off and already in cash")
    if delta > 0:
        veto = (ctx.get("news") or {}).get("veto_tags") or []
        if veto:
            return dict(act, kind="hold", value=0.0, note=f"entry blocked by news: {', '.join(veto)}")
        return dict(act, kind="buy", value=min(delta, st["cash"] / (1 + FEE)), note="regime on: buy up to the target")
    if target == 0:
        return dict(act, kind="sell", value=cur, all=True, note="regime off: sell everything to USDT")
    why = "euphoria trim: BTC far above its average" if ctx["regime"].get("trimmed") else "trim back to the target"
    return dict(act, kind="sell", value=-delta, note=why)


def accrue_cash_yield(cfg, st, now_ms):
    """Simulated interest on the bot's idle USDT since the last tick (paper only;
    Binance Demo has no Simple Earn). Returns the interest added."""
    if cfg.get("cash_yield_mode") != "paper" or not cfg.get("cash_yield_apy_pct") or st.get("last_tick") is None:
        return 0.0
    days = max(0.0, (now_ms - st["last_tick"]) / 86_400_000)
    interest = st["cash"] * ((1 + cfg["cash_yield_apy_pct"] / 100) ** (days / 365) - 1)
    st["cash"] += interest
    st["interest_earned"] = st.get("interest_earned", 0.0) + interest
    return interest


# ---------------------------------------------------------------- 11: execution

def shadow_fill(st, act, price):
    """Watch mode: book the decision at the current price with fees, no order sent."""
    if act["kind"] == "buy":
        qty = act["value"] / price
        cost = qty * price * (1 + FEE)
        st["avg_cost"] = (st["avg_cost"] * st["qty"] + cost) / (st["qty"] + qty) if st["qty"] + qty else 0
        st["qty"] += qty
        st["cash"] -= cost
        return {"filled_qty": qty, "fill_price": price, "fee": qty * price * FEE}
    qty = st["qty"] if act.get("all") else min(st["qty"], act["value"] / price)
    proceeds = qty * price * (1 - FEE)
    gain = qty * (price * (1 - FEE) - st["avg_cost"])
    st["cash"] += proceeds
    st["qty"] -= qty
    st["realised_pnl"] += gain
    if st["qty"] <= 1e-12:
        st["qty"], st["avg_cost"] = 0.0, 0.0
    return {"filled_qty": qty, "fill_price": price, "fee": qty * price * FEE, "gain": gain}


def exchange_client(tc):
    """The real Binance Demo/live client (tests pass a fake instead)."""
    return skill("broker").Binance(tc.load_config(), "spot")


def demo_execute(cfg, st, act, stop_price, tc, bx=None, flt=None):
    """Demo mode: real orders on Binance, ending in a known, protected state.

    Buy: market buy (recovered by client id if the request fails in transit),
    then the disaster stop with retries; if the stop cannot be placed, the
    bought quantity is sold back so nothing is left unprotected.
    Sell: cancel the stop, market sell, re-protect any remainder.
    """
    broker = skill("broker")
    bx = bx or exchange_client(tc)
    sym = cfg["symbol"]
    base = tc.base_asset(sym)
    flt = flt or tc.filters(sym, "spot")
    dec, tdec = tc._dec(flt["step"]), tc._dec(flt["tick"])
    price = act["price"]
    out = {}
    if st.get("stop_order_id"):
        try:
            bx.call("DELETE", "/api/v3/order", {"symbol": sym, "orderId": st["stop_order_id"]})
        except broker.BinanceError as e:
            if e.code != -2011:                                   # -2011: already gone (filled or cancelled)
                raise
        st["stop_order_id"] = None
    stamp = int(time.time() * 1000)
    if act["kind"] == "buy":
        qty = tc.round_step(min(act["value"], st["cash"] / (1 + FEE)) / price, flt["step"], "down")
        if qty * price < flt["min_notional"]:
            return {"skipped": "below Binance's minimum order"}
        res = safety.post_order(bx, broker, {"symbol": sym, "side": "BUY", "type": "MARKET",
                                             "quantity": f"{qty:.{dec}f}", "newOrderRespType": "FULL",
                                             "newClientOrderId": f"atbot-buy-{stamp}"})
        fills = safety.fills_of(bx, res, sym)
        got = float(res["executedQty"]) - sum(float(f["commission"]) for f in fills if f["commissionAsset"] == base)
        spent = float(res["cummulativeQuoteQty"]) + sum(float(f["commission"]) for f in fills
                                                         if f["commissionAsset"] == cfg.get("quote", "USDT"))
        if got > 0:
            st["avg_cost"] = (st["avg_cost"] * st["qty"] + spent) / (st["qty"] + got)
            st["qty"] += got
            st["cash"] -= spent
        out = {"filled_qty": got, "fill_price": spent / max(got, 1e-12), "order_id": res.get("orderId"),
               "recovered_after_network_error": bool(res.get("_recovered"))}
    elif act["kind"] == "sell":
        want = st["qty"] if act.get("all") else min(st["qty"], act["value"] / price)
        qty = tc.round_step(want, flt["step"], "down")
        if qty * price < flt["min_notional"]:
            return {"skipped": "below Binance's minimum order"}
        res = safety.post_order(bx, broker, {"symbol": sym, "side": "SELL", "type": "MARKET",
                                             "quantity": f"{qty:.{dec}f}", "newOrderRespType": "FULL",
                                             "newClientOrderId": f"atbot-sell-{stamp}"})
        out = book_sale(st, res, safety.fills_of(bx, res, sym), cfg)
        out["recovered_after_network_error"] = bool(res.get("_recovered"))
    # protect whatever the bot now holds
    hold = tc.round_step(st["qty"], flt["step"], "down")
    if hold * stop_price >= flt["min_notional"]:
        sid, err = safety.place_stop(bx, broker, sym, f"{hold:.{dec}f}", f"{stop_price:.{tdec}f}",
                                     pause=cfg.get("_retry_pause", 1.0))
        if sid:
            st["stop_order_id"] = sid
            out["stop_order_id"] = sid
        else:
            out["stop_failed"] = str(err)
            res = safety.post_order(bx, broker, {"symbol": sym, "side": "SELL", "type": "MARKET",
                                                 "quantity": f"{hold:.{dec}f}", "newOrderRespType": "FULL",
                                                 "newClientOrderId": f"atbot-failsafe-{stamp}"})
            out["failsafe_sale"] = book_sale(st, res, safety.fills_of(bx, res, sym), cfg)
    st.pop("_needs_stop", None)
    return out


def book_sale(st, res, fills, cfg):
    sold = float(res["executedQty"])
    proceeds = float(res["cummulativeQuoteQty"]) - sum(float(f["commission"]) for f in fills
                                                        if f["commissionAsset"] == cfg.get("quote", "USDT"))
    gain = proceeds - sold * st["avg_cost"]
    st["cash"] += proceeds
    st["qty"] -= sold
    st["realised_pnl"] += gain
    if st["qty"] <= 1e-12:
        st["qty"], st["avg_cost"] = 0.0, 0.0
    return {"filled_qty": sold, "fill_price": proceeds / max(sold, 1e-12), "order_id": res.get("orderId"), "gain": gain}


# ---------------------------------------------------------------- the tick

def tick(mode=None, use_brain=None, now=None, brain_runner=None, exchange=None):
    """Run one cycle under a lock: two ticks at once could double an order."""
    tc = load_tc()
    os.makedirs(bot_dir(tc), exist_ok=True)
    with open(os.path.join(bot_dir(tc), "tick.lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            msg = "Another tick is already running. Nothing done."
            return {"errors": [msg], "final": {"kind": "hold"}}, msg + "\n"
        try:
            return _tick(mode, use_brain, now, brain_runner, exchange)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _tick(mode, use_brain, now, brain_runner, exchange):
    tc = load_tc()
    cfg = load_cfg(tc)
    if mode:
        cfg["mode"] = mode
    if use_brain is not None:
        cfg["use_brain"] = use_brain
    t0 = tc.now_ms(now)
    day = tc.utc_day(t0)
    st = load_state(tc, cfg)
    rec = {"ts": t0, "mode": cfg["mode"], "skills_used": [], "errors": []}

    # 1. guard integrity
    try:
        guard.verify()
        rec["guard"] = "sealed and unchanged"
    except guard.GuardError as e:
        rec["guard"] = f"NOT VERIFIED: {e}"
        if cfg["mode"] != "watch":
            rec["errors"].append(f"guard: {e} -> running in watch mode")
            cfg["mode"] = "watch"

    # 1b. reconcile the ledger with Binance (demo mode)
    bx = None
    if cfg["mode"] == "demo":
        try:
            bx = exchange or exchange_client(tc)
            flt0 = tc.filters(cfg["symbol"], "spot")
            px0 = tc.price(cfg["symbol"], "spot") if now is None else None
            events, halt = safety.reconcile(st, bx, skill("broker"), cfg["symbol"], tc.base_asset(cfg["symbol"]),
                                            flt0["min_notional"], px0 or 0.0)
            rec["reconcile"] = {"events": events, "halt": halt}
            if halt:
                rec["errors"].append(f"reconcile: {halt} -> watch mode for this run")
                cfg["mode"] = "watch"
        except Exception as e:  # noqa: BLE001
            rec["errors"].append(f"reconcile failed ({e}) -> watch mode for this run")
            cfg["mode"] = "watch"
    rec["mode"] = cfg["mode"]

    # 2-6. market
    ctx, errs, used = gather(cfg, tc, now)
    rec["errors"] += errs
    rec["skills_used"] += used
    rec["context"] = ctx

    # 6b. shadow forward test (logged only: not in the rules, not shown to the brain)
    try:
        rec["shadow"] = shadow_basis(st, tc, now)
    except Exception as e:  # noqa: BLE001
        rec["errors"].append(f"shadow: {e}")

    # 7. rules (after crediting any simulated interest on idle cash)
    rec["cash_interest"] = accrue_cash_yield(cfg, st, t0)
    act = decide(cfg, ctx, st)
    rec["rules"] = dict(act)

    # 8. disaster stop via trader-exit
    stop_price = None
    try:
        ex = skill("exit")
        plan = ex.make_plan(symbol=cfg["symbol"], market="spot", side="long", entry=ctx["price"],
                            stop_rule=f"pct:{cfg['disaster_stop_pct']}", target_rule="2R",
                            tick=tc.filters(cfg["symbol"], "spot")["tick"], max_cost_r=1.0)
        stop_price = plan["stop"]
        rec["skills_used"].append("exit")
    except Exception as e:  # noqa: BLE001
        rec["errors"].append(f"exit: {e}")
        stop_price = round(ctx["price"] * (1 - cfg["disaster_stop_pct"] / 100), 2)
    rec["disaster_stop"] = stop_price

    # 9. brain
    calls = st["brain_calls"].get(day, 0)
    review, why = None, "brain off"
    if cfg["use_brain"] and calls < cfg["brain_daily_calls"]:
        review, err = brain.ask({"proposal": act, "market": ctx, "bot": {
            "equity": act["equity"], "btc_value": act["position_value"], "cash": st["cash"],
            "mode": cfg["mode"]}}, model=cfg.get("brain_model"), runner=brain_runner)
        st["brain_calls"] = {day: calls + 1}
        if err:
            why = f"brain unavailable ({err}): rules only"
            rec["errors"].append(f"brain: {err}")
        else:
            rec["skills_used"].append("brain")
    elif cfg["use_brain"]:
        why = "brain call budget for today used up: rules only"
    final, applied = brain.apply(review, act) if review else (act, why)
    rec["brain"] = {"review": review, "effect": applied}
    rec["final"] = dict(final)

    # 10. locked guard
    lim = guard.limits()
    orders_today = st["orders"].get(day, 0)
    kill = os.path.exists(os.path.join(bot_dir(tc), "STOP"))
    if final["kind"] in ("buy", "sell"):
        after = final["position_value"] + (final["value"] if final["kind"] == "buy" else -final["value"])
        order = {"symbol": cfg["symbol"], "side": final["kind"], "value": final["value"], "market": "spot",
                 "leverage": 1, "position_before_value": final["position_value"], "position_after_value": max(after, 0),
                 "stop_pct": cfg["disaster_stop_pct"]}
        ok, reasons = guard.check(order, {"mode": cfg["mode"], "equity": final["equity"],
                                          "peak_equity": st["peak_equity"], "orders_today": orders_today,
                                          "kill_switch": kill}, lim)
        rec["guard_check"] = {"ok": ok, "reasons": reasons}
        rec["skills_used"].append("risk-guard")
        if not ok:
            final = dict(final, kind="hold", value=0.0, note="blocked by the locked guard: " + "; ".join(reasons))
    rec["final"] = dict(final)

    # 11. execute
    if final["kind"] in ("buy", "sell"):
        try:
            if cfg["mode"] == "demo":
                rec["execution"] = demo_execute(cfg, st, final, stop_price, tc, bx=bx)
                rec["skills_used"].append("broker")
            else:
                rec["execution"] = dict(shadow_fill(st, final, ctx["price"]), shadow=True)
            st["orders"] = {day: orders_today + 1}
        except Exception as e:  # noqa: BLE001
            rec["errors"].append(f"execution: {e}")
            rec["execution"] = {"failed": str(e)}
    elif cfg["mode"] == "demo" and st.get("_needs_stop"):
        try:                                                      # no trade today, but the position lost its stop
            rec["execution"] = demo_execute(cfg, st, dict(final, kind="protect", price=ctx["price"]), stop_price, tc, bx=bx)
            rec["skills_used"].append("broker")
        except Exception as e:  # noqa: BLE001
            rec["errors"].append(f"re-protect: {e}")
    st.pop("_needs_stop", None)

    equity = st["cash"] + st["qty"] * ctx["price"]
    st["peak_equity"] = max(st["peak_equity"], equity)
    st["regime_on"] = ctx["regime"]["on"]
    st["last_tick"] = t0
    rec["ledger"] = {"cash": st["cash"], "qty": st["qty"], "equity": equity, "peak_equity": st["peak_equity"],
                     "realised_pnl": st["realised_pnl"], "interest_earned": st.get("interest_earned", 0.0),
                     "return_pct": 100 * (equity / cfg["capital"] - 1)}

    # 12. alerts
    if cfg["notify"] and (final["kind"] != "hold" or ctx["regime"]["flipped_today"] or (review and review["decision"] != "follow")):
        try:
            skill("alerts").notify(headline(rec))
            rec["skills_used"].append("alerts")
        except Exception as e:  # noqa: BLE001
            rec["errors"].append(f"alerts: {e}")

    # 12b. Claude shadow trader: its own paper portfolio, scored against the rule bot and BTC
    if cfg.get("claude_trader"):
        try:
            rec["claude_trader"] = claude_trader.run(tc, capital=cfg["capital"], bot_ledger=rec["ledger"],
                                                     news=ctx.get("news"), whales=ctx.get("whales"), now=now,
                                                     model=cfg.get("brain_model"))
            rec["skills_used"].append("claude-trader")
            rec["errors"] += rec["claude_trader"].get("errors", [])
        except Exception as e:  # noqa: BLE001
            rec["errors"].append(f"claude trader: {e}")

    # 13. journal + report
    save_state(tc, st)
    journal(tc, rec)
    report = render(rec, cfg, tc)
    rdir = os.path.join(bot_dir(tc), "reports")
    os.makedirs(rdir, exist_ok=True)
    for p in (os.path.join(rdir, f"{day}.md"), os.path.join(bot_dir(tc), "last_report.md")):
        with open(p, "w") as fh:
            fh.write(report)
    return rec, report


def headline(rec):
    f = rec["final"]
    base = "BTC"
    if f["kind"] == "buy":
        return f"[{rec['mode']}] BUY {base} worth {f['value']:.2f} USDT: {f.get('note', '')}"
    if f["kind"] == "sell":
        return f"[{rec['mode']}] SELL {base} worth {f['value']:.2f} USDT: {f.get('note', '')}"
    return f"[{rec['mode']}] HOLD: {f.get('note', '')}"


def render(rec, cfg, tc):
    ctx, f, g = rec["context"], rec["final"], rec["context"]["regime"]
    L = [f"# Bot report {tc.fmt_ms(rec['ts'])}", "",
         f"**Mode:** {rec['mode']}{' (no orders sent)' if rec['mode'] == 'watch' else ''}  ",
         f"**Decision:** {headline(rec)}", "",
         "## Why", "",
         f"- Rule: {g['rule']}.",
         f"- BTC closed at {g['last_close']:,.2f}; its {cfg['sma_n']}-day average is {g['sma']:,.2f} "
         f"({g['distance_pct']:+.1f}%). Regime is **{'ON (hold BTC)' if g['on'] else 'OFF (hold USDT)'}**"
         f"{' and flipped today' if g['flipped_today'] else ''}.",
         f"- Mayer multiple (price / {cfg['sma_n']}-day average): {g.get('mayer', 0):.2f}. Target: "
         f"{g.get('target_fraction', 0):.0%} of the bot's BTC allocation"
         f"{' (euphoria trim active)' if g.get('trimmed') else ''}.",
         f"- Rules proposed: {rec['rules']['kind'].upper()} ({rec['rules'].get('note', '')}).", ""]
    rv = rec["brain"]["review"]
    L += ["## The brain", ""]
    if rv:
        L += [f"- **{rv['decision'].upper()}** ({rv['confidence']} confidence): {rv['reasoning']}"]
        L += [f"- Risk: {r}" for r in rv["risks"]]
        if rv.get("lesson"):
            L.append(f"- Lesson: {rv['lesson']}")
    L += [f"- Effect: {rec['brain']['effect']}", ""]
    if "guard_check" in rec:
        gc = rec["guard_check"]
        L += ["## Locked guard", "", "- PASS" if gc["ok"] else "- BLOCK: " + "; ".join(gc["reasons"]), ""]
    if rec.get("reconcile") and (rec["reconcile"]["events"] or rec["reconcile"]["halt"]):
        L += ["## Reconciliation with Binance", ""] + [f"- {e}" for e in rec["reconcile"]["events"]]
        if rec["reconcile"]["halt"]:
            L.append(f"- HALT: {rec['reconcile']['halt']}")
        L.append("")
    if rec.get("execution"):
        L += ["## Execution", "", f"- {json.dumps(rec['execution'], default=str)}",
              f"- Disaster stop: {rec['disaster_stop']:,.2f}", ""]
    a, w, n = ctx.get("analyst", {}), ctx.get("whales", {}), ctx.get("news", {})
    L += ["## Market context", ""]
    if a:
        L += [f"- Funding {a.get('funding_pct_8h', 0):+.4f}% per 8h: {a.get('funding_read', '')}",
              f"- Open interest: {a.get('oi_read', '')}", f"- Positioning: {a.get('positioning_read', '')}"]
    if w:
        L.append(f"- Whales (10 min): taker buys {w['taker_buy_musd']}M vs sells {w['taker_sell_musd']}M USD, "
                 f"{w['prints_over_1m']} prints over 1M")
    if ctx.get("scanner"):
        L.append("- Scanner: " + "; ".join(f"{k}: {', '.join(v) or 'none'}" for k, v in ctx["scanner"].items()))
    if n:
        L.append(f"- News (24h): {n['items_24h']} relevant items; entry veto: {', '.join(n['veto_tags']) or 'none'}")
        L += [f"  - veto because: {w_}" for w_ in n.get("veto_because", [])]
        L += [f"  - {h}" for h in n["headlines"][:6]]
    led = rec["ledger"]
    ct = rec.get("claude_trader")
    if ct:
        L += ["", "## Claude as trader (paper experiment)", ""]
        d = ct.get("decision", {})
        if d.get("summary"):
            L.append(f"- **{d.get('action', '').upper()}**: {d['summary']}")
        else:
            L.append(f"- {d.get('action', 'no decision')}")
        for p_ in d.get("positions", []) if d.get("action") == "rebalance" else []:
            L.append(f"  - {p_['symbol']} {p_['market']} {p_['side']} {p_['weight']:.0%} x{p_['leverage']:g}, "
                     f"stop {p_['stop_pct']:g}%: {p_.get('why', '')}")
        for x in ct.get("stops", []) + ct.get("changes", []) + ct.get("clipped", []):
            L.append(f"- {x}")
        if d.get("lesson"):
            L.append(f"- Lesson: {d['lesson']}")
        sb = ct.get("scoreboard", {})
        if sb:
            L.append(f"- Scoreboard since its start: Claude {sb.get('claude_return_pct', 0):+.2f}% "
                     f"(max drawdown {sb.get('claude_max_drawdown_pct', 0):.1f}%, {sb.get('claude_trades', 0)} trades, "
                     f"fees {sb.get('claude_fees_paid', 0):.2f}) | rule bot {sb.get('rule_bot_return_pct', 0):+.2f}% | "
                     f"BTC held {sb.get('btc_hold_return_pct', 0):+.2f}%")
    sh = rec.get("shadow")
    if sh:
        L += ["", "## Shadow forward test (perp premium, never traded)", ""]
        for coin in SHADOW_COINS:
            if coin in sh:
                x = sh[coin]
                L.append(f"- {coin}: premium {x['premium_pct']:+.4f}%, {x['percentile']:.0%} of its past year"
                         f"{' -> SIGNAL FIRED today (logged)' if x['fired_today'] else ''}")
        tr = sh["track_record"]
        L.append(f"- Events so far: {sh['events_total']}; results " +
                 ", ".join(f"{k}: {v['n']} done" + (f", avg {v['avg_pct']:+.2f}%" if v["avg_pct"] is not None else "")
                           for k, v in tr.items()))
    L += ["", "## The bot's ledger", "",
          f"- Equity {led['equity']:,.2f} USDT ({led['return_pct']:+.2f}% since start), cash {led['cash']:,.2f}, "
          f"BTC {led['qty']:.6f}",
          f"- Realised P&L {led['realised_pnl']:+.2f}"
          + (f"; simulated interest on idle USDT so far {led.get('interest_earned', 0):.2f} "
             f"({cfg['cash_yield_apy_pct']:g}%/yr, paper only)" if cfg.get("cash_yield_mode") == "paper" else ""), "",
          f"Guard: {rec['guard']}. Skills used: {', '.join(rec['skills_used'])}."]
    if rec["errors"]:
        L += ["", "## Problems", ""] + [f"- {e}" for e in rec["errors"]]
    return "\n".join(L) + "\n"
