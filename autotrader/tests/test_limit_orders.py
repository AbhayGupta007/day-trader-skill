"""Limit entries: placement rules, protection on fill, expiry, cancel, and the one-per-coin rule."""

import json

import pytest

from autotrader.bot import pending, pro, pro_exec
from autotrader.bot.skills import tc as load_tc


class BinanceError(RuntimeError):
    def __init__(self, code, msg=""):
        super().__init__(msg)
        self.code = code


class Broker:
    BinanceError = BinanceError


class FakeFu:
    def __init__(self, fail_algo=False):
        self.calls, self.orders, self.algos, self.held, self.fail_algo = [], {}, [], 0.0, fail_algo

    def call(self, method, path, p):
        self.calls.append((method, path, dict(p)))
        if path == "/fapi/v2/positionRisk":
            return [{"positionAmt": str(self.held), "unRealizedProfit": "0", "liquidationPrice": "0"}]
        if path == "/fapi/v1/openAlgoOrders":
            return list(self.algos)
        if path == "/fapi/v1/algoOrder" and method == "POST":
            if self.fail_algo:
                raise BinanceError(-2021, "refused")
            self.algos.append({"algoId": len(self.algos) + 1, "orderType": p["type"], "triggerPrice": p["triggerPrice"]})
            return {"algoId": len(self.algos)}
        if path == "/fapi/v1/algoOrder" and method == "DELETE":
            self.algos = [a for a in self.algos if a["algoId"] != p["algoId"]]
            return {}
        if path == "/fapi/v1/order" and method == "POST":
            if p["type"] == "LIMIT":
                self.orders[p["newClientOrderId"]] = {"status": "NEW", "executedQty": "0", "orderId": 5, "p": p}
                return {"orderId": 5, "status": "NEW"}
            self.held = 0.0 if p.get("reduceOnly") else self.held
            return {"executedQty": p["quantity"], "avgPrice": "100"}
        if path == "/fapi/v1/order" and method == "GET":
            return dict(self.orders[p["origClientOrderId"]], updateTime=1_000)
        if path == "/fapi/v1/order" and method == "DELETE":
            self.orders[p["origClientOrderId"]]["status"] = "CANCELED"
            return {}
        return {}

    def fill(self, qty, status="FILLED"):
        for o in self.orders.values():
            o.update(status=status, executedQty=str(qty), avgPrice="95")
        self.held = -qty if any(o["p"]["side"] == "SELL" for o in self.orders.values()) else qty


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 100.0)
    monkeypatch.setattr(pro_exec, "flt", lambda s, m: {"step": 0.001, "tick": 0.01, "min_notional": 5})
    monkeypatch.setattr(pro_exec, "crypto_perps", lambda: {"SOLUSDT", "ETHUSDT"})
    monkeypatch.setattr(pro, "snapshot", lambda: {"equity_usdt": 10_000, "perp": {}, "spot": {}})
    fu = FakeFu()
    monkeypatch.setattr(pro_exec, "clients", lambda: (None, fu, Broker))
    return tc, fu, tmp_path


LIM = {"type": "open", "symbol": "SOLUSDT", "market": "perp", "side": "long", "margin_usdt": 100, "leverage": 3,
       "stop": 90, "target": 110, "order_type": "limit", "limit_price": 95, "expires_minutes": 60,
       "intent": "test", "setup_type": "pullback", "_idea": {"symbol": "SOLUSDT", "side": "long", "probability": 0.4,
                                                                   "expected_r": 0.1, "setup_type": "pullback"}}


def test_limit_rules(env):
    tc, fu, _ = env
    assert "would fill at once" in pro_exec.execute(dict(LIM, limit_price=101))["why"]          # long above price
    assert "wrong side" in pro_exec.execute(dict(LIM, stop=96))["why"]                         # stop vs LIMIT price
    assert not any(c[1] == "/fapi/v1/order" for c in fu.calls)
    r = pro_exec.execute(LIM)
    assert r["ok"] and r["pending"]
    placed = [c[2] for c in fu.calls if c[1] == "/fapi/v1/order"][0]
    assert placed["type"] == "LIMIT" and placed["timeInForce"] == "GTX" and placed["price"] == "95.00"
    assert "already a pending" in pro_exec.execute(LIM)["why"]                                  # one per coin
    mkt = dict(LIM, order_type="market", limit_price=None)
    assert "pending limit entry" in pro_exec.execute(mkt)["why"]


def test_fill_gets_protected_and_recorded(env):
    tc, fu, tmp = env
    pro_exec.execute(LIM)
    assert pending.check(tc) == [] and len(pending.load(tc)) == 1                              # still resting
    fu.fill(3.157)
    ch = pending.check(tc)
    assert ch and "filled" in ch[0]
    assert sorted(a["orderType"] for a in fu.algos) == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
    assert pending.load(tc) == []                                                               # finished
    t = json.loads(open(tmp / "trades.jsonl").read().splitlines()[0])
    assert t["ts"] == 1_000 and t["intent"] == "test" and t["risk_pct"] is not None and t["probability"] == 0.4 and t["setup_type"] == "pullback"


def test_partial_fill_then_expiry_keeps_the_protected_part(env):
    tc, fu, _ = env
    pro_exec.execute(LIM)
    fu.fill(1.0, status="PARTIALLY_FILLED")
    pending.check(tc)
    assert len(fu.algos) == 2 and pending.load(tc)[0]["protected"]
    rows = pending.load(tc)
    rows[0]["expires_at"] = 0
    pending._save(tc, rows)
    ch = pending.check(tc)
    assert "partial fill" in ch[0] and pending.load(tc) == [] and len(fu.algos) == 2


def test_unfilled_expiry_and_cancel(env):
    tc, fu, _ = env
    pro_exec.execute(LIM)
    rows = pending.load(tc)
    rows[0]["expires_at"] = 0
    pending._save(tc, rows)
    assert "expired unfilled" in pending.check(tc)[0]
    pro_exec.execute(LIM)
    r = pro_exec.execute({"type": "cancel", "symbol": "SOL", "market": "perp"})
    assert r["ok"] and "cancelled 1" in r["did"] and pending.load(tc) == []


def test_fill_that_cannot_be_protected_is_closed(env):
    tc, fu, _ = env
    pro_exec.execute(LIM)
    fu.fail_algo = True
    fu.fill(3.157)
    ch = pending.check(tc)
    assert "closed it again" in ch[0] and fu.held == 0


def test_spot_limit_refused(env):
    tc, fu, _ = env
    monkey = dict(LIM, market="spot")
    r = pro_exec.execute(monkey)
    assert not r["ok"]


def test_schema_and_prompt_mention_limits():
    a = pro.SCHEMA["properties"]["actions"]["items"]
    assert "cancel" in a["properties"]["type"]["enum"] and "limit_price" in a["required"]
    assert "post-only" in pro.SYSTEM
