"""Failure drills: every way an order can go wrong must end protected or flat,
never with a double order and never with an unprotected position."""

import fcntl
import json
import os
import urllib.error

import pytest

from autotrader.bot import loop
from autotrader.bot.skills import skill, tc as load_tc

BinanceError = skill("broker").BinanceError
PRICE = 50_000.0
FLT = {"tick": 0.01, "step": 0.00001, "min_qty": 0.00001, "min_notional": 5.0, "status": "TRADING"}


class FakeBinance:
    """Enough of Binance spot to drill the bot's order logic."""

    def __init__(self, usdt=10_000.0, btc=0.0):
        self.bal = {"USDT": usdt, "BTC": btc}
        self.orders, self.by_client, self.next_id = {}, {}, 1
        self.network_fail_after_fill = False       # request reaches Binance, the answer is lost
        self.network_fail_before = False           # request never reaches Binance
        self.reject_stops = 0                      # reject this many stop placements
        self.posts = []

    def _new(self, params, status, executed=0.0, quote=0.0, fills=()):
        oid = self.next_id
        self.next_id += 1
        o = {"orderId": oid, "clientOrderId": params.get("newClientOrderId"), "symbol": params["symbol"],
             "side": params["side"], "type": params["type"], "status": status, "origQty": params["quantity"],
             "executedQty": f"{executed}", "cummulativeQuoteQty": f"{quote}", "fills": list(fills),
             "stopPrice": params.get("stopPrice", "0")}
        self.orders[oid] = o
        self.by_client[o["clientOrderId"]] = oid
        return o

    def call(self, method, path, params):
        if path == "/api/v3/order" and method == "POST":
            self.posts.append(dict(params))
            if self.network_fail_before:
                raise urllib.error.URLError("network down")
            if params["type"] == "STOP_LOSS":
                if self.reject_stops > 0:
                    self.reject_stops -= 1
                    raise BinanceError(-2010, "Stop price would trigger immediately")
                return dict(self._new(params, "NEW"))
            q = float(params["quantity"])
            if params["side"] == "BUY":
                fee = q * 0.001
                self.bal["USDT"] -= q * PRICE
                self.bal["BTC"] += q - fee
                fills = [{"price": f"{PRICE}", "qty": f"{q}", "commission": f"{fee}", "commissionAsset": "BTC"}]
            else:
                fee = q * PRICE * 0.001
                self.bal["BTC"] -= q
                self.bal["USDT"] += q * PRICE - fee
                fills = [{"price": f"{PRICE}", "qty": f"{q}", "commission": f"{fee}", "commissionAsset": "USDT"}]
            o = self._new(params, "FILLED", q, q * PRICE, fills)
            if self.network_fail_after_fill:
                self.network_fail_after_fill = False
                raise urllib.error.URLError("connection reset after send")
            return dict(o)
        if path == "/api/v3/order" and method == "GET":
            oid = params.get("orderId") or self.by_client.get(params.get("origClientOrderId"))
            if oid not in self.orders:
                raise BinanceError(-2013, "Order does not exist.")
            o = dict(self.orders[oid])
            o.pop("fills")                                   # GET answers carry no fills
            return o
        if path == "/api/v3/order" and method == "DELETE":
            o = self.orders.get(params["orderId"])
            if not o or o["status"] != "NEW":
                raise BinanceError(-2011, "Unknown order sent.")
            o["status"] = "CANCELED"
            return dict(o)
        if path == "/api/v3/myTrades":
            o = self.orders[params["orderId"]]
            return [{"price": f["price"], "qty": f["qty"], "commission": f["commission"],
                     "commissionAsset": f["commissionAsset"]} for f in o["fills"]]
        if path == "/api/v3/account":
            return {"balances": [{"asset": k, "free": f"{v}", "locked": "0"} for k, v in self.bal.items()]}
        raise AssertionError(f"unexpected call {method} {path}")

    def buys(self):
        return [p for p in self.posts if p["side"] == "BUY"]

    def open_stops(self):
        return [o for o in self.orders.values() if o["type"] == "STOP_LOSS" and o["status"] == "NEW"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    (tmp_path / "bot").mkdir()
    (tmp_path / "bot" / "config.json").write_text(json.dumps({"notify": False, "_retry_pause": 0.0, "claude_trader": False}))
    tc = load_tc()
    monkeypatch.setattr(tc, "filters", lambda s, m="spot": dict(FLT))
    monkeypatch.setattr(tc, "price", lambda s, m="spot": PRICE)
    state = {"on": True}

    def fake_gather(cfg, tc_, now=None):
        return ({"price": PRICE, "regime": {"rule": "r", "on": state["on"], "last_close": PRICE, "sma": 45_000.0,
                                            "distance_pct": 11.0, "flipped_today": False, "bar": "b"},
                 "news": {"items_24h": 0, "headlines": [], "veto_tags": [], "veto_because": []}}, [], ["data"])
    monkeypatch.setattr(loop, "gather", fake_gather)
    monkeypatch.setattr(loop, "shadow_basis", lambda st, tc_, now=None: None)   # no network in drills
    return tmp_path, state


def run(fx, mode="demo"):
    return loop.tick(mode=mode, use_brain=False, exchange=fx)[0]


def ledger(tmp):
    return json.load(open(tmp / "bot" / "state.json"))


def test_normal_buy_is_protected(env):
    tmp, _ = env
    fx = FakeBinance()
    rec = run(fx)
    assert rec["final"]["kind"] == "buy" and not rec["errors"]
    st = ledger(tmp)
    assert st["qty"] > 0 and st["stop_order_id"] == fx.open_stops()[0]["orderId"]
    assert abs(st["qty"] - fx.bal["BTC"]) < 1e-9                       # ledger matches the exchange


def test_network_error_after_fill_is_recovered_without_a_double_order(env):
    tmp, _ = env
    fx = FakeBinance()
    fx.network_fail_after_fill = True
    rec = run(fx)
    assert rec["execution"]["recovered_after_network_error"]
    assert len(fx.buys()) == 1                                         # no second buy
    st = ledger(tmp)
    assert abs(st["qty"] - fx.bal["BTC"]) < 1e-9 and fx.open_stops()   # booked from Binance's records, protected


def test_network_down_before_send_leaves_nothing_behind(env):
    tmp, _ = env
    fx = FakeBinance()
    fx.network_fail_before = True
    rec = run(fx)
    assert "failed" in rec["execution"]
    st = ledger(tmp)
    assert st["qty"] == 0 and fx.bal["BTC"] == 0 and not fx.open_stops()


def test_stop_rejected_three_times_means_sell_back(env):
    tmp, _ = env
    fx = FakeBinance()
    fx.reject_stops = 3
    rec = run(fx)
    ex = rec["execution"]
    assert "stop_failed" in ex and ex["failsafe_sale"]["filled_qty"] > 0
    st = ledger(tmp)
    assert st["qty"] < 1e-4 and not fx.open_stops()                     # flat (dust at most), not unprotected


def test_stop_rejected_once_is_retried(env):
    tmp, _ = env
    fx = FakeBinance()
    fx.reject_stops = 1
    rec = run(fx)
    assert rec["execution"].get("stop_order_id") and "failsafe_sale" not in rec["execution"]


def test_stop_filled_while_away_is_booked(env):
    tmp, state = env
    fx = FakeBinance()
    run(fx)
    stop = fx.open_stops()[0]
    held = ledger(tmp)["qty"]
    stop.update(status="FILLED", executedQty=f"{held}", cummulativeQuoteQty=f"{held * 42_000}")   # crash overnight
    fx.bal["BTC"] -= held
    state["on"] = False                                                  # regime now off: nothing to sell
    rec = run(fx)
    assert any("FILLED while the bot was off" in e for e in rec["reconcile"]["events"])
    st = ledger(tmp)
    assert st["qty"] == 0 and st["realised_pnl"] < 0 and st["stop_order_id"] is None
    assert rec["final"]["kind"] == "hold"


def test_stop_cancelled_outside_the_bot_is_replaced(env):
    tmp, _ = env
    fx = FakeBinance()
    run(fx)
    fx.open_stops()[0]["status"] = "CANCELED"                          # someone cancelled it in the app
    rec = run(fx)
    assert any("must be re-placed" in e for e in rec["reconcile"]["events"])
    assert len(fx.open_stops()) == 1 and ledger(tmp)["stop_order_id"] == fx.open_stops()[0]["orderId"]


def test_coins_sold_outside_the_bot_halt_trading(env):
    tmp, state = env
    fx = FakeBinance()
    run(fx)
    fx.bal["BTC"] = 0.0                                                  # sold by hand in the app
    state["on"] = False                                                  # the rules would now want to sell
    posts_before = len(fx.posts)
    rec = run(fx)
    assert rec["reconcile"]["halt"] and rec["mode"] == "watch"
    assert len(fx.posts) == posts_before                                 # nothing sent to the exchange


def test_only_one_tick_at_a_time(env):
    tmp, _ = env
    with open(tmp / "bot" / "tick.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rec, msg = loop.tick(mode="demo", use_brain=False, exchange=FakeBinance())
    assert "already running" in msg


def test_regime_off_sells_and_cancels_the_stop(env):
    tmp, state = env
    fx = FakeBinance()
    run(fx)
    state["on"] = False
    rec = run(fx)
    assert rec["final"]["kind"] == "sell" and not rec["errors"]
    assert not fx.open_stops() and ledger(tmp)["qty"] < 1e-4
