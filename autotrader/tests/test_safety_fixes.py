"""The safety fixes: no position without a stop, one position per coin, ordering of close/modify,
a timeout that works on a silent process, single-session locks, the Host check and the stop watchdog."""

import http.client
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from autotrader.bot import pro, pro_exec
from autotrader.bot.skills import tc as load_tc


class BinanceError(RuntimeError):
    def __init__(self, code, msg=""):
        super().__init__(msg)
        self.code = code


class Broker:
    BinanceError = BinanceError


class FakeFutures:
    """fail_algo: every conditional order is refused. reject: optional fn(params) -> True to refuse one.
    Like Binance, a second closePosition order in the same direction is refused (-4130)."""
    def __init__(self, held=0.0, fail_algo=False, liq=0.0, reject=None):
        self.calls, self.held, self.fail_algo, self.liq, self.reject = [], held, fail_algo, liq, reject
        self.algos = [{"algoId": 1, "orderType": "STOP_MARKET", "triggerPrice": "95", "closePosition": True},
                      {"algoId": 2, "orderType": "TAKE_PROFIT_MARKET", "triggerPrice": "110", "closePosition": True}] \
            if held else []
        self.next_id = 100

    def call(self, method, path, params):
        self.calls.append((method, path, dict(params)))
        if path == "/fapi/v2/positionRisk":
            return [{"positionAmt": str(self.held), "unRealizedProfit": "0", "liquidationPrice": str(self.liq)}]
        if path == "/fapi/v1/openAlgoOrders":
            return list(self.algos)
        if path == "/fapi/v1/algoOrder" and method == "POST":
            if self.fail_algo or (self.reject and self.reject(params)):
                raise BinanceError(-2021, "refused")
            if params.get("closePosition") and any(a.get("closePosition") and a["orderType"] == params["type"]
                                                   for a in self.algos):
                raise BinanceError(-4130, "An open stop or take profit order with GTE and closePosition exists")
            self.next_id += 1
            self.algos.append({"algoId": self.next_id, "orderType": params["type"], "triggerPrice": params["triggerPrice"],
                               "closePosition": bool(params.get("closePosition"))})
            return {"algoId": self.next_id}
        if path == "/fapi/v1/algoOrder" and method == "DELETE":
            self.algos = [a for a in self.algos if a["algoId"] != params["algoId"]]
            return {}
        if path == "/fapi/v1/order":
            if params.get("reduceOnly"):
                self.held = 0.0
            else:
                self.held = float(params["quantity"]) * (1 if params["side"] == "BUY" else -1)
            return {"executedQty": params["quantity"], "avgPrice": "100"}
        return {}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))      # never write test events/closes into the real trader/ folder
    tc = load_tc()
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 100.0)
    monkeypatch.setattr(pro_exec, "flt", lambda s, m: {"step": 0.001, "tick": 0.01, "min_notional": 5})
    monkeypatch.setattr(pro_exec, "crypto_perps", lambda: {"SOLUSDT", "BTCUSDT", "ETHUSDT"})
    box = {}

    def install(fu):
        box["fu"] = fu
        monkeypatch.setattr(pro_exec, "clients", lambda: (None, fu, Broker))
        return fu
    return install


OPEN = {"type": "open", "symbol": "SOLUSDT", "market": "perp", "side": "long", "margin_usdt": 100, "leverage": 3,
        "stop": 95, "target": 110}


def test_check_levels():
    assert pro_exec.check_levels("long", 100, 95, 110, 3) == []
    assert "wrong side" in pro_exec.check_levels("long", 100, 101, 110, 3)[0]
    assert "wrong side" in pro_exec.check_levels("short", 100, 105, 101, 3)[0]           # target above price
    assert "liquidated" in pro_exec.check_levels("long", 100, 85, None, 10)[0]           # 15% stop at 10x
    assert pro_exec.check_levels("long", 100, 85, None, 3) == []


def test_bad_stop_is_refused_before_any_order(fake):
    fu = fake(FakeFutures())
    r = pro_exec.execute(dict(OPEN, stop=101))
    assert not r["ok"] and "wrong side" in r["why"]
    assert not any(p == "/fapi/v1/order" for _, p, _ in fu.calls)


def test_failed_stop_closes_the_position_again(fake):
    fu = fake(FakeFutures(fail_algo=True))
    r = pro_exec.execute(OPEN)
    assert not r["ok"] and r["flattened"]
    orders = [c for c in fu.calls if c[1] == "/fapi/v1/order"]
    assert len(orders) == 2 and orders[1][2]["reduceOnly"] == "true" and fu.held == 0


def test_one_position_per_coin(fake):
    fu = fake(FakeFutures(held=1.0))
    r = pro_exec.execute(OPEN)
    assert not r["ok"] and "already holding" in r["why"]
    assert not any(p == "/fapi/v1/order" for _, p, _ in fu.calls)


def test_close_sells_before_removing_the_stop(fake):
    fu = fake(FakeFutures(held=1.0))
    r = pro_exec.execute({"type": "close", "symbol": "SOLUSDT", "market": "perp"})
    assert r["ok"]
    seq = [(m, p) for m, p, _ in fu.calls if p in ("/fapi/v1/order", "/fapi/v1/algoOrder")]
    assert seq[0] == ("POST", "/fapi/v1/order") and ("DELETE", "/fapi/v1/algoOrder") in seq[1:]


def test_modify_places_new_stop_before_removing_old(fake):
    fu = fake(FakeFutures(held=1.0))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 97, "target": 120})
    assert r["ok"]
    seq = [(m, p.get("reduceOnly"), p.get("algoId")) for m, path, p in fu.calls if path == "/fapi/v1/algoOrder"]
    assert seq[0] == ("POST", "true", None) and seq[1][0] == "POST"            # new reduce-only orders first
    assert {x[2] for x in seq if x[0] == "DELETE"} == {1, 2}                    # then the old ones go
    assert sorted(a["triggerPrice"] for a in fu.algos) == ["120.00", "97.00"]


def test_modify_stop_only_keeps_the_old_target(fake):
    fu = fake(FakeFutures(held=1.0))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 98, "target": None})
    assert r["ok"] and sorted(a["triggerPrice"] for a in fu.algos) == ["110.00", "98.00"]
    assert not any(a["closePosition"] for a in fu.algos)                 # both now the same (reduce-only) kind


def test_modify_without_a_stop_never_removes_the_current_stop(fake):
    """The third audit: a target-only modify used to cancel every old order, the stop included."""
    fu = fake(FakeFutures(held=1.0))
    before = sorted(a["triggerPrice"] for a in fu.algos)
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": None, "target": 125})
    assert not r["ok"] and "must include the stop" in r["why"]
    assert sorted(a["triggerPrice"] for a in fu.algos) == before                 # nothing changed on Binance


def test_open_clears_leftover_orders_first(fake):
    fu = fake(FakeFutures())
    fu.algos = [{"algoId": 7, "orderType": "TAKE_PROFIT_MARKET", "triggerPrice": "120", "closePosition": False}]
    r = pro_exec.execute(OPEN)
    assert r["ok"]
    assert all(a["algoId"] != 7 for a in fu.algos)
    i_del = next(i for i, c in enumerate(fu.calls) if c[0] == "DELETE")
    i_ord = next(i for i, c in enumerate(fu.calls) if c[1] == "/fapi/v1/order")
    assert i_del < i_ord                                                  # cleaned before the new order


def test_cancel_leftovers_only_without_a_position(fake):
    fu = fake(FakeFutures(held=1.0))
    assert pro_exec.cancel_leftovers(["SOLUSDT"]) == {}                   # position exists: untouched
    assert len(fu.algos) == 2
    fu.held = 0.0
    assert pro_exec.cancel_leftovers(["SOLUSDT"]) == {"SOLUSDT": 2} and fu.algos == []


def test_watchdog_cancels_leftovers_after_two_sightings(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot import pro_exec as pe
    from autotrader.dashboard import engine as eng_mod
    seen = []
    monkeypatch.setattr(pe, "cancel_leftovers", lambda syms: seen.append(syms) or {s: 1 for s in syms})
    e = eng_mod.Engine.__new__(eng_mod.Engine)
    e.tc, e.lock, e.data = load_tc(), threading.Lock(), {"last": {}}
    acct = {"errors": [], "perp": {"positions": [], "stops_and_targets": [
        {"symbol": "XRPUSDT", "type": "TAKE_PROFIT_MARKET"}]}, "spot": {"holdings": [], "open_orders": []}}
    e.stop_watchdog(acct)
    assert seen == []
    e.stop_watchdog(acct)
    assert seen == [["XRPUSDT"]]


def test_modify_falls_back_to_replace_when_reduce_only_is_refused(fake):
    fu = fake(FakeFutures(held=1.0, reject=lambda p: p.get("reduceOnly") == "true"))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 97, "target": 120})
    assert r["ok"] and "replaced" in r["did"]
    assert sorted(a["triggerPrice"] for a in fu.algos) == ["120.00", "97.00"]


def test_modify_puts_the_old_stop_back_when_the_new_one_is_refused(fake):
    fu = fake(FakeFutures(held=1.0, reject=lambda p: p["triggerPrice"] in ("97.00", "120.00")))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 97, "target": 120})
    assert not r["ok"] and "put back" in r["why"]
    assert sorted(a["triggerPrice"] for a in fu.algos) == ["110.00", "95.00"]      # protected as before


def test_modify_closes_the_position_if_nothing_can_be_placed(fake):
    fu = fake(FakeFutures(held=1.0, fail_algo=True))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 97, "target": None})
    assert not r["ok"] and r["flattened"] and fu.held == 0


def test_tradfi_perps_are_refused(fake):
    fu = fake(FakeFutures())
    r = pro_exec.execute(dict(OPEN, symbol="XAUUSDT", stop=3935, target=3780, side="short"))
    assert not r["ok"] and "not a crypto perpetual" in r["why"]
    assert not any(p == "/fapi/v1/order" for _, p, _ in fu.calls)


def test_modify_refuses_stop_beyond_liquidation(fake):
    fu = fake(FakeFutures(held=1.0, liq=90.0))
    r = pro_exec.execute({"type": "modify", "symbol": "SOLUSDT", "market": "perp", "stop": 89, "target": None})
    assert not r["ok"] and "liquidation" in r["why"]


def test_timeout_works_on_a_silent_process():
    t0 = time.time()
    with pytest.raises(RuntimeError, match="timed out"):
        pro._stream_claude([sys.executable, "-c", "import time; time.sleep(30)"], None, 1, lambda *a: None)
    assert time.time() - t0 < 10


def test_only_one_claude_session_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    first = pro.claude_lock(tc)
    with pytest.raises(pro.Busy):
        pro.claude_lock(tc)
    rec = pro.run_session("test", runner=lambda cmd: "")
    assert "already running" in rec["errors"][0]
    first.close()
    pro.claude_lock(tc).close()                                    # free again


def test_only_one_watcher(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    h = pro.instance_lock(tc, "a")
    with pytest.raises(SystemExit):
        pro.instance_lock(tc, "b")
    h.close()


def test_dashboard_refuses_foreign_host(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.dashboard import web as server

    class Eng:
        def get(self):
            return {"status": "running", "claude_busy": False, "last": {}}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(Eng()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/", headers={"Host": "evil.example:80"})
        assert c.getresponse().status == 403
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/")
        assert c.getresponse().status == 200
    finally:
        srv.shutdown()


def test_stop_watchdog_restores_the_planned_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.dashboard import engine as eng_mod
    (tmp_path / "trades.jsonl").write_text('{"ts": 1, "symbol": "SOLUSDT", "market": "perp", "side": "long", '
                                           '"stop": 95, "target": 110}\n')
    done = []
    monkeypatch.setattr(eng_mod, "execute", lambda a: done.append(a) or {"ok": True})
    e = eng_mod.Engine.__new__(eng_mod.Engine)
    e.tc, e.lock, e.data = load_tc(), threading.Lock(), {"last": {}}
    acct = {"errors": [], "perp": {"positions": [{"symbol": "SOLUSDT", "side": "long", "mark": 100.0}],
                                   "stops_and_targets": []}, "spot": {"holdings": [], "open_orders": []}}
    e.stop_watchdog(acct)
    assert done == []                                             # first sighting: maybe an order in flight
    e.stop_watchdog(acct)
    assert done and done[0]["type"] == "modify" and done[0]["stop"] == 95
    acct["perp"]["stops_and_targets"] = [{"symbol": "SOLUSDT", "type": "STOP_MARKET"}]
    e.stop_watchdog(acct)
    assert e.data["unprotected"] == []
