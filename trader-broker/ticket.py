#!/usr/bin/env python3
"""trader-broker (crypto): send approved orders to Binance. Demo by default.

  ticket.py show                               # every ticket, READY or not
  ticket.py approve --index 1 --reply "yes"    # record the user's yes, word for word
  ticket.py place --index 1                    # send it (needs PASS + yes + your Allow on the command)
  ticket.py protect --index 1                  # spot limit entry filled? place its stop/target OCO
  ticket.py status [--symbol SOL]              # open orders, positions, balances
  ticket.py flatten --symbol SOL --reply "yes" # cancel exits and close the position at market
  ticket.py closed --index 1 --pnl -9.12       # record a closed trade's P&L (feeds the daily limit)
  ticket.py sync                               # perps: pull today's realised P&L from Binance
  ticket.py account [--write]                  # check keys, show balances (--write -> trader/portfolio.json)
  ticket.py log

Keys come ONLY from environment variables:
  demo: BINANCE_DEMO_API_KEY / BINANCE_DEMO_API_SECRET   (mode "demo", the default)
  live: BINANCE_API_KEY / BINANCE_API_SECRET             (mode "live" + i_accept_live_trading_risk)
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "trader-common"))
import tc  # noqa: E402

YES = {"yes", "y", "yes place it", "yes, place it", "confirm", "yes go", "place it"}
APPROVAL_TTL_MS = 15 * 60_000


# ---------------------------------------------------------------- state

def state_path():
    return tc.tpath("state", "broker.json")


def load_state():
    return tc.read_json(state_path(), {"events": []})


def log_event(ev):
    st = load_state()
    ev.setdefault("ts", tc.now_ms())
    st["events"].append(ev)
    tc.write_json(state_path(), st)
    return ev


def orders():
    doc = tc.read_json(tc.tpath("orders.json"))
    if not doc or not doc.get("orders"):
        tc.die("No trader/orders.json. Run /trader-budget --write, then /trader-risk.")
    return doc["orders"]


def pick(idx):
    os_ = orders()
    if not 1 <= idx <= len(os_):
        tc.die(f"No order #{idx}; there are {len(os_)}.")
    return os_[idx - 1]


def risk_pass(o, now):
    st = tc.read_json(tc.tpath("state", "risk.json"), {"verdicts": []})
    day = tc.utc_day(now)
    vs = [v for v in st["verdicts"] if v.get("fingerprint") == o.get("fingerprint") and v.get("day") == day]
    return bool(vs) and vs[-1]["verdict"] == "PASS"


def approved(o, now):
    for e in reversed(load_state()["events"]):
        if e.get("fingerprint") == o.get("fingerprint") and e.get("event") in ("approved", "declined"):
            return e["event"] == "approved" and now - e["ts"] <= APPROVAL_TTL_MS
    return False


def is_yes(reply):
    r = reply.strip().lower().rstrip(".!")
    return r in YES


# ---------------------------------------------------------------- tickets

def ticket(o, i, cfg, now):
    q = cfg["quote"]
    verb = ("BUY" if o["side"] == "long" else "SELL SHORT") if not o.get("close") else "CLOSE"
    lines = [f"Order #{i}  [{('READY' if risk_pass(o, now) else 'NOT READY: no PASS from /trader-risk today')}]"
             f"  ({cfg['mode'].upper()} account)",
             f"  {verb} {o['qty']:g} {tc.base_asset(o['symbol'])} on Binance {o['market']} ({o['symbol']})"
             f" at {('limit ' + tc.px(o['entry'])) if o.get('entry_type') == 'LIMIT' else 'market'}"]
    if not o.get("close"):
        lines += [f"  stop-loss {tc.px(o['stop'])}   take-profit {tc.px(o['target'])}   ({o['reward_risk']:.2f}R)",
                  f"  you lose about {tc.money(o['max_loss_at_stop'], q)} if the stop fills (fees included)"]
        if o["market"] == "perp":
            lines.append(f"  {o['leverage']:g}x isolated, margin {tc.money(o['margin'], q)},"
                         f" est. liquidation {tc.px(o['liq_price_est'])}")
        if o.get("exit_by"):
            lines.append(f"  exit by {tc.fmt_ms(o['exit_by'], cfg)}")
    lines.append(f"  fingerprint {o.get('fingerprint')}")
    return "\n".join(lines)


# ---------------------------------------------------------------- signed client

def load_env_file():
    """Read KEY=VALUE lines from a .env file into os.environ (never overriding
    variables already set). Looks at $TRADER_ENV_FILE, ./.env, then the pack's
    root .env. Only BINANCE_* keys are taken. Values are never printed."""
    here = os.path.dirname(os.path.abspath(__file__))
    pinned = os.environ.get("TRADER_ENV_FILE")
    for path in ([pinned] if pinned else [os.path.join(os.getcwd(), ".env"), os.path.join(here, "..", ".env")]):
        if not path or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[len("export "):].strip()
                v = v.strip().strip("'\"")
                if k.startswith("BINANCE_") and v and k not in os.environ:
                    os.environ[k] = v
        return path
    return None


class Binance:
    def __init__(self, cfg, market):
        load_env_file()
        self.mode, self.market = cfg["mode"], market
        if self.mode == "live" and not cfg.get("i_accept_live_trading_risk"):
            tc.die('Refusing: mode is "live" but config lacks "i_accept_live_trading_risk": true.')
        self.host = cfg.get(f"{self.mode}_{market}_host") or tc.TRADE_HOSTS[(self.mode, market)]
        pre = "BINANCE_DEMO_" if self.mode == "demo" else "BINANCE_"
        self.key, self.secret = os.environ.get(pre + "API_KEY"), os.environ.get(pre + "API_SECRET")
        if not self.key or not self.secret:
            tc.die(f"No keys: put {pre}API_KEY and {pre}API_SECRET in the .env file at the pack's root "
                   f"(git-ignored), or export them in your shell. Never paste keys into the chat.")
        self.offset = 0
        self._sync_time()

    def _sync_time(self):
        """Offset between this PC's clock and Binance's (signed requests are refused when they drift apart)."""
        try:
            path = "/api/v3/time" if self.market == "spot" else "/fapi/v1/time"
            self.offset = self._raw("GET", path, {}, signed=False)["serverTime"] - int(time.time() * 1000)
        except Exception:  # noqa: BLE001
            pass

    def _raw(self, method, path, params, signed=True):
        params = {k: v for k, v in params.items() if v is not None}
        if signed:
            params["timestamp"] = int(time.time() * 1000) + self.offset
            params["recvWindow"] = 5000
            qs = urllib.parse.urlencode(params)
            qs += "&signature=" + hmac.new(self.secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        else:
            qs = urllib.parse.urlencode(params)
        url = self.host + path + ("?" + qs if qs else "")
        req = urllib.request.Request(url, method=method, headers={"X-MBX-APIKEY": self.key or ""})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                j = json.loads(body)
            except json.JSONDecodeError:
                j = {"code": e.code, "msg": body[:300]}
            raise BinanceError(j.get("code"), j.get("msg")) from e

    def call(self, method, path, params):
        try:
            return self._raw(method, path, dict(params))
        except BinanceError as e:
            if e.code != -1021:
                raise
            # -1021: the timestamp was outside recvWindow (clock drift, e.g. after sleep or a network drop).
            # Binance rejected the request without acting on it, so re-sync the clock and send it once more.
            self._sync_time()
            return self._raw(method, path, dict(params))


class BinanceError(RuntimeError):
    def __init__(self, code, msg):
        super().__init__(f"Binance error {code}: {msg}")
        self.code = code


# ---------------------------------------------------------------- actions

def spot_exit_qty(fill, flt, base):
    """Quantity actually received: executed minus any commission paid in the base asset."""
    qty = float(fill.get("executedQty", 0))
    for f in fill.get("fills", []):
        if f.get("commissionAsset") == base:
            qty -= float(f.get("commission", 0))
    return tc.round_step(qty, flt["step"], "down")


def pretrade_check(o, cfg, live_price):
    """Last look right before a market entry is sent: the price may have moved
    since the ticket was built and approved. Returns a reason to refuse, or None."""
    if o.get("close") or o.get("entry_type") == "LIMIT":
        return None
    side, stop, target, qty = o["side"], o["stop"], o["target"], float(o["qty"])
    sgn = 1 if side == "long" else -1
    if sgn * (live_price - stop) <= 0:
        return f"price {tc.px(live_price)} is already through the stop {tc.px(stop)}"
    if sgn * (target - live_price) <= 0:
        return f"price {tc.px(live_price)} is already past the target {tc.px(target)}"
    fee = 0.001 if o["market"] == "spot" else 0.0005
    slip = cfg.get("slippage_buffer_pct", 0.05) / 100
    fill = live_price * (1 + sgn * slip)
    loss = qty * (abs(fill - stop) + fee * (fill + stop))
    max_loss = min(cfg["max_loss_per_trade"], cfg["budget"] * cfg["max_loss_per_trade_pct"] / 100)
    if loss > max_loss * 1.001:
        return (f"price moved to {tc.px(live_price)} since the ticket was built (plan {tc.px(o['entry'])}): "
                f"the loss at the stop would be about {loss:.2f} > your max {max_loss:.2f}")
    rr = abs(target - fill) / abs(fill - stop)
    if rr < cfg["min_reward_risk"]:
        return f"at {tc.px(live_price)} the reward:risk is {rr:.2f} < your minimum {cfg['min_reward_risk']}"
    return None


def place(o, cfg, i):
    bx = Binance(cfg, o["market"])
    flt = tc.filters(o["symbol"], o["market"])
    live = tc.price(o["symbol"], o["market"])
    why = pretrade_check(o, cfg, live)
    if why:
        log_event({"event": "refused_at_send", "fingerprint": o["fingerprint"], "symbol": o["symbol"], "why": why})
        print(f"  NOT SENT: {why}. Rebuild the ticket: /trader-exit, /trader-budget, /trader-risk.")
        return 1
    print(f"  last look: {o['symbol']} at {tc.px(live)}, still inside your limits")
    sent = []
    for r in o["binance"]:
        step, params = r["step"], dict(r["params"])
        if o["market"] == "spot" and step.startswith("exits"):
            entry_res = sent[-1][1] if sent else {}
            if entry_res.get("status") != "FILLED":
                print("  entry is resting (limit). When it fills, run: ticket.py protect --index", i)
                break
            params["quantity"] = f"{spot_exit_qty(entry_res, flt, tc.base_asset(o['symbol'])):.{tc._dec(flt['step'])}f}"
        if step == "entry":
            params["newOrderRespType"] = "FULL" if o["market"] == "spot" else "RESULT"
        try:
            res = bx.call(r["method"], r["path"], params)
        except Exception as e:  # noqa: BLE001 - a Binance refusal or a network failure
            if isinstance(e, BinanceError) and step == "margin mode" and e.code == -4046:   # already isolated
                res = {"msg": "already ISOLATED"}
            else:
                log_event({"event": "failed", "fingerprint": o["fingerprint"], "step": step, "error": str(e),
                           "symbol": o["symbol"], "mode": cfg["mode"]})
                print(f"  FAILED at {step}: {e}")
                if step in ("stop-loss", "exits (after the entry fills)"):
                    # the entry is in without a stop: close it again unless the owner turned this off
                    if cfg.get("flatten_if_unprotected", True):
                        print("  !! The entry is IN but its STOP is not. Closing the position again (fail-safe) ...")
                        try:
                            flatten(o["symbol"], cfg, o["market"])
                            log_event({"event": "flattened_unprotected", "fingerprint": o["fingerprint"],
                                       "symbol": o["symbol"], "mode": cfg["mode"]})
                        except Exception as e2:  # noqa: BLE001
                            print(f"  !! CLOSING FAILED TOO ({e2}). The position has NO STOP: close it now in the "
                                  f"Binance app, or run: ticket.py flatten --symbol {o['symbol']} --reply yes")
                    else:
                        print("  !! The entry is IN but its stop is not. Fix it now:"
                              f" ticket.py protect --index {i}  or  ticket.py flatten --symbol {o['symbol']} --reply yes")
                elif step == "take-profit":
                    print("  The stop is in place but the target is not: the position is protected. Add a target with"
                          " your next ticket, or close it by hand at your target.")
                return 1
        sent.append((step, res))
        print(f"  {step}: OK {short(res)}")
    log_event({"event": "placed", "fingerprint": o["fingerprint"], "symbol": o["symbol"], "market": o["market"],
               "side": o["side"], "qty": o["qty"], "entry": o["entry"], "stop": o["stop"], "target": o["target"],
               "max_loss_at_stop": o.get("max_loss_at_stop", 0), "mode": cfg["mode"],
               "responses": [[s, short(r)] for s, r in sent], "close": bool(o.get("close"))})
    return 0


def short(res):
    if isinstance(res, dict):
        keep = ("orderId", "algoId", "orderListId", "status", "algoStatus", "executedQty", "avgPrice", "leverage", "msg")
        return {k: res[k] for k in keep if k in res}
    return res


def protect(o, cfg, i):
    bx = Binance(cfg, o["market"])
    if o["market"] != "spot":
        tc.die("protect is for spot limit entries; perp stops are placed with the entry.")
    placed = [e for e in load_state()["events"] if e.get("fingerprint") == o["fingerprint"] and e["event"] == "placed"]
    if not placed:
        tc.die("This order was not placed.")
    oid = next((r[1].get("orderId") for r in placed[-1]["responses"] if r[0] == "entry"), None)
    res = bx.call("GET", "/api/v3/order", {"symbol": o["symbol"], "orderId": oid})
    if res.get("status") != "FILLED":
        tc.die(f"Entry is {res.get('status')} ({res.get('executedQty')} filled). Exits go on once it is FILLED.", 1)
    flt = tc.filters(o["symbol"], "spot")
    trades = bx.call("GET", "/api/v3/myTrades", {"symbol": o["symbol"], "orderId": oid})
    fill = {"executedQty": res["executedQty"],
            "fills": [{"commission": t["commission"], "commissionAsset": t["commissionAsset"]} for t in trades]}
    exits = next(r for r in o["binance"] if r["step"].startswith("exits"))
    params = dict(exits["params"], quantity=f"{spot_exit_qty(fill, flt, tc.base_asset(o['symbol'])):.{tc._dec(flt['step'])}f}")
    out = bx.call("POST", exits["path"], params)
    log_event({"event": "protected", "fingerprint": o["fingerprint"], "symbol": o["symbol"], "response": short(out)})
    print(f"Stop and target OCO placed: {short(out)}")
    return 0


def flatten(sym, cfg, market):
    bx = Binance(cfg, market)
    flt = tc.filters(sym, market)
    if market == "spot":
        try:
            bx.call("DELETE", "/api/v3/openOrders", {"symbol": sym})
        except BinanceError as e:
            if e.code != -2011:                                    # nothing open
                raise
        acct = bx.call("GET", "/api/v3/account", {})
        base = tc.base_asset(sym)
        free = next((float(b["free"]) for b in acct["balances"] if b["asset"] == base), 0.0)
        qty = tc.round_step(free, flt["step"], "down")
        if qty * tc.price(sym) < flt["min_notional"]:
            print(f"Nothing to sell: {free} {base} is under the minimum order.")
            return 0
        res = bx.call("POST", "/api/v3/order", {"symbol": sym, "side": "SELL", "type": "MARKET",
                                                "quantity": f"{qty:.{tc._dec(flt['step'])}f}"})
    else:
        for path in ("/fapi/v1/allOpenOrders", "/fapi/v1/algoOpenOrders"):
            try:
                bx.call("DELETE", path, {"symbol": sym})
            except BinanceError as e:
                print(f"  note: cancel via {path}: {e}")
        pos = bx.call("GET", "/fapi/v2/positionRisk", {"symbol": sym})
        amt = sum(float(p["positionAmt"]) for p in pos)
        if amt == 0:
            print("No open position.")
            return 0
        res = bx.call("POST", "/fapi/v1/order", {"symbol": sym, "side": "SELL" if amt > 0 else "BUY", "type": "MARKET",
                                                 "quantity": f"{abs(amt):.{tc._dec(flt['step'])}f}", "reduceOnly": "true"})
    log_event({"event": "flattened", "symbol": sym, "market": market, "response": short(res), "close": True})
    print(f"Closed {sym}: {short(res)}. Record the P&L: ticket.py closed --symbol {sym} --pnl X (or sync on perps)")
    return 0


def status(cfg, market, sym=None):
    bx = Binance(cfg, market)
    p = {"symbol": sym} if sym else {}
    if market == "spot":
        oo = bx.call("GET", "/api/v3/openOrders", p)
        acct = bx.call("GET", "/api/v3/account", {})
        bal = [b for b in acct["balances"] if float(b["free"]) + float(b["locked"]) > 0]
        print(f"Open orders: {len(oo)}")
        for x in oo:
            print(f"  {x['symbol']} {x['side']} {x['type']} {x['origQty']} @ {x.get('price')} stop {x.get('stopPrice')}")
        print("Balances: " + ", ".join(f"{b['asset']} {float(b['free']) + float(b['locked']):g}" for b in bal[:15]))
    else:
        oo = bx.call("GET", "/fapi/v1/openOrders", p)
        try:
            algo = bx.call("GET", "/fapi/v1/openAlgoOrders", p)
            algo = algo.get("orders", algo) if isinstance(algo, dict) else algo
        except BinanceError as e:
            algo = []
            print(f"  note: algo orders: {e}")
        pos = [x for x in bx.call("GET", "/fapi/v2/positionRisk", p) if float(x["positionAmt"]) != 0]
        print(f"Open orders: {len(oo)}, conditional (stop/target): {len(algo)}")
        for x in algo:
            print(f"  {x.get('symbol')} {x.get('side')} {x.get('orderType', x.get('type'))} trigger {x.get('triggerPrice')}")
        for x in pos:
            print(f"  POSITION {x['symbol']} {x['positionAmt']} entry {x['entryPrice']} mark {x['markPrice']}"
                  f" uPnL {float(x['unRealizedProfit']):+.2f} liq {x['liquidationPrice']} {x.get('marginType')}"
                  f" {x.get('leverage')}x")
    return 0


def account(cfg, market, write):
    bx = Binance(cfg, market)
    q = cfg["quote"]
    if market == "spot":
        acct = bx.call("GET", "/api/v3/account", {})
        cash = next((float(b["free"]) for b in acct["balances"] if b["asset"] == q), 0.0)
        print(f"Keys work ({cfg['mode']} spot, {bx.host}). canTrade={acct.get('canTrade')}  "
              f"canWithdraw={acct.get('canWithdraw')}  {q} free {cash:,.2f}")
        if acct.get("canWithdraw") and cfg["mode"] == "live":
            print("WARNING: this key can WITHDRAW. Create a key with withdrawals disabled and an IP whitelist.")
    else:
        bal = bx.call("GET", "/fapi/v2/balance", {})
        cash = next((float(b["availableBalance"]) for b in bal if b["asset"] == q), 0.0)
        print(f"Keys work ({cfg['mode']} perps, {bx.host}). {q} available {cash:,.2f}")
    if write:
        port = tc.read_json(tc.tpath("portfolio.json"), {}) or {}
        port.update(cash=cash, cash_source=f"binance {cfg['mode']} {market}", updated=tc.now_ms())
        tc.write_json(tc.tpath("portfolio.json"), port)
        print(f"Wrote cash to {tc.tpath('portfolio.json')}")
    return 0


def sync(cfg):
    bx = Binance(cfg, "perp")
    now = tc.now_ms()
    start = now - now % 86_400_000
    inc = bx.call("GET", "/fapi/v1/income", {"incomeType": "REALIZED_PNL", "startTime": start, "limit": 1000})
    fees = bx.call("GET", "/fapi/v1/income", {"incomeType": "COMMISSION", "startTime": start, "limit": 1000})
    fund = bx.call("GET", "/fapi/v1/income", {"incomeType": "FUNDING_FEE", "startTime": start, "limit": 1000})
    total = sum(float(x["income"]) for x in inc + fees + fund)
    st = load_state()
    st["events"] = [e for e in st["events"] if not (e.get("event") == "closed" and e.get("source") == "sync"
                                                   and tc.utc_day(e["ts"]) == tc.utc_day(now))]
    st["events"].append({"event": "closed", "source": "sync", "ts": now, "pnl": total})
    tc.write_json(state_path(), st)
    print(f"Today's realised perp P&L (UTC day, incl. fees and funding): {total:+.2f} {cfg['quote']}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["show", "approve", "place", "protect", "status", "flatten", "closed", "sync",
                                   "account", "log"])
    p.add_argument("--index", type=int, default=1)
    p.add_argument("--reply")
    p.add_argument("--symbol")
    p.add_argument("--market", choices=["spot", "perp"])
    p.add_argument("--pnl", type=float)
    p.add_argument("--write", action="store_true")
    a = p.parse_args(argv)
    cfg = tc.load_config()
    now = tc.now_ms()
    market = a.market or cfg["market"]
    try:
        if a.cmd == "show":
            for i, o in enumerate(orders(), 1):
                print(ticket(o, i, cfg, now))
                print("  exact Binance requests: " + "; ".join(f"{r['step']}: {r['method']} {r['path']}" for r in o["binance"]))
            return 0
        if a.cmd == "approve":
            o = pick(a.index)
            if a.reply is None:
                tc.die("Pass the user's reply word for word: --reply \"...\"")
            ok = is_yes(a.reply)
            log_event({"event": "approved" if ok else "declined", "fingerprint": o["fingerprint"],
                       "reply": a.reply, "symbol": o["symbol"]})
            print(f"Recorded {'YES' if ok else 'NOT a yes'} for order #{a.index}: {a.reply!r}")
            return 0 if ok else 1
        if a.cmd == "place":
            o = pick(a.index)
            if not risk_pass(o, now):
                tc.die("NOT SENT: /trader-risk has not passed this exact order today.")
            if not approved(o, now):
                tc.die("NOT SENT: no recorded yes for this order in the last 15 minutes (ticket.py approve).")
            print(ticket(o, a.index, cfg, now))
            return place(o, cfg, a.index)
        if a.cmd == "protect":
            return protect(pick(a.index), cfg, a.index)
        if a.cmd == "status":
            return status(cfg, market, tc.norm_symbol(a.symbol, cfg["quote"]) if a.symbol else None)
        if a.cmd == "flatten":
            if not a.symbol or not a.reply or not is_yes(a.reply):
                tc.die("flatten needs --symbol and the user's explicit yes: --reply \"yes\"")
            return flatten(tc.norm_symbol(a.symbol, cfg["quote"]), cfg, market)
        if a.cmd == "closed":
            if a.pnl is None:
                tc.die("Give --pnl (negative for a loss).")
            sym = tc.norm_symbol(a.symbol, cfg["quote"]) if a.symbol else pick(a.index)["symbol"]
            st = load_state()
            for e in reversed(st["events"]):
                if e.get("event") == "placed" and e.get("symbol") == sym and not e.get("closed"):
                    e["closed"] = True
                    break
            st["events"].append({"event": "closed", "symbol": sym, "pnl": a.pnl, "ts": now})
            tc.write_json(state_path(), st)
            print(f"Recorded {sym} closed at {a.pnl:+.2f} {cfg['quote']}.")
            return 0
        if a.cmd == "sync":
            return sync(cfg)
        if a.cmd == "account":
            return account(cfg, market, a.write)
        for e in load_state()["events"][-30:]:
            print(tc.fmt_ms(e["ts"], cfg), e.get("event"), e.get("symbol", ""), e.get("pnl", ""), e.get("error", ""))
        return 0
    except (tc.TCError, BinanceError) as e:
        tc.die(f"Could not run: {e}")


if __name__ == "__main__":
    sys.exit(main())
