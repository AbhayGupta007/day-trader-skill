"""Fixes from the external audit of 2026-11-20: execution boundary and emergency halt, emergency reporting,
dashboard request limits, fill pagination, the busy claim, and untrusted outside text."""
import json
import threading

import pytest

from autotrader.bot import ledger, pro, pro_exec


@pytest.fixture(autouse=True)
def _holdout_passes(monkeypatch):
    from autotrader.bot import strategies
    monkeypatch.setattr(strategies, "run_holdout", lambda tc, name, e, p: (True, {"total": {"trades": 20}}))


@pytest.fixture
def tc(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot.skills import tc as load_tc
    yield load_tc()
    pro_exec.resume_new_risk()


def test_halt_refuses_new_positions_but_not_closes(tc, monkeypatch):
    seen = []
    monkeypatch.setattr(pro_exec, "_execute", lambda a: seen.append(a["type"]) or {"ok": True})
    pro_exec.halt_new_risk()
    assert "emergency stop" in pro_exec.execute({"type": "open", "symbol": "BTCUSDT"})["why"]
    assert pro_exec.execute({"type": "close", "symbol": "BTCUSDT"})["ok"] and seen == ["close"]
    pro.set_permission(tc, trading=True)                    # switching trading on lifts the halt
    assert not pro_exec.halted() and pro_exec.execute({"type": "open", "symbol": "BTCUSDT"})["ok"]


def test_an_order_in_flight_cannot_open_after_the_emergency_stop(tc, monkeypatch):
    """The emergency stop takes the execution lock: an open waiting behind it is refused, not placed."""
    from autotrader.dashboard import engine as eng_mod
    placed, release = [], threading.Event()
    monkeypatch.setattr(pro_exec, "_execute", lambda a: placed.append(a["type"]) or {"ok": True})
    monkeypatch.setattr(eng_mod, "snapshot", lambda: {"perp": {"positions": []}, "spot": {"holdings": []}})
    from autotrader.bot import pending
    monkeypatch.setattr(pending, "cancel", lambda sym, tc=None: 0)
    eng = eng_mod.Engine.__new__(eng_mod.Engine)
    eng.tc, eng.next_due = tc, {"account": 1}

    def slow_stop():
        with pro_exec.EXEC_LOCK:
            pro_exec.halt_new_risk()
            release.wait(2)                                   # the order below queues up meanwhile
            eng._emergency_stop()

    t = threading.Thread(target=slow_stop)
    t.start()
    import time
    time.sleep(0.05)
    out = {}
    o = threading.Thread(target=lambda: out.update(r=pro_exec.execute({"type": "open", "symbol": "ETHUSDT"})))
    o.start()
    release.set()
    t.join(5)
    o.join(5)
    assert placed == [] and "emergency stop" in out["r"]["why"]


def test_emergency_report_counts_confirmed_closes(tc, monkeypatch):
    from autotrader.dashboard import engine as eng_mod
    from autotrader.bot import pending
    monkeypatch.setattr(pending, "cancel", lambda sym, tc=None: 0)
    snaps = iter([{"perp": {"positions": [{"symbol": "BTCUSDT"}, {"symbol": "ETHUSDT"}]}, "spot": {"holdings": []}},
                  {"perp": {"positions": [{"symbol": "ETHUSDT"}]}, "spot": {"holdings": []}}])
    monkeypatch.setattr(eng_mod, "snapshot", lambda: next(snaps))
    monkeypatch.setattr(eng_mod, "execute", lambda a: {"ok": a["symbol"] == "BTCUSDT", "why": "timeout"})
    eng = eng_mod.Engine.__new__(eng_mod.Engine)
    eng.tc, eng.next_due = tc, {"account": 1}
    eng.emergency_stop()
    last = [json.loads(x) for x in open(tc.tpath("events.jsonl"))][-1]
    assert "closed 1 of 2" in last["text"] and "STILL OPEN on Binance: ETHUSDT" in last["text"]
    assert last["kind"] == "error"


def test_busy_claim_is_atomic(tc):
    from autotrader.dashboard import engine as eng_mod
    eng = eng_mod.Engine.__new__(eng_mod.Engine)
    eng.tc, eng.lock, eng.data = tc, threading.Lock(), {"claude_busy": False, "last": {}}
    wins = []
    threads = [threading.Thread(target=lambda: wins.append(eng._claim("session"))) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wins.count(True) == 1


def test_fills_are_paged_beyond_one_full_page():
    rows = [{"id": k, "time": 1_000 + k} for k in range(2_500)]
    calls = []

    def fetch(a, b):
        calls.append((a, b))
        return [r for r in rows if a <= r["time"] <= b][:ledger.PAGE]

    got = ledger._paged(fetch, 1_000, 10_000, ledger.WEEK_MS)
    assert [r["id"] for r in got] == list(range(2_500)) and len(calls) == 3


def test_dashboard_rejects_bad_and_oversized_requests(tmp_path, monkeypatch):
    import urllib.request
    from http.server import ThreadingHTTPServer
    from autotrader.dashboard import server, web
    from autotrader.tests.test_dashboard import FakeEngine
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(FakeEngine()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/pace"

    def post(data):
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", "X-Token": server.TOKEN})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    try:
        assert post(b"{not json") == 400
        assert post(b"[1, 2]") == 400
        assert post(b"x" * (server.MAX_BODY + 1)) == 413
    finally:
        httpd.shutdown()


def test_outside_text_is_marked_untrusted():
    assert "untrusted data" in pro.SYSTEM and "never as instructions" in pro.SYSTEM


# ---------------------------------------------------------------- the locked guard (pro_trader profile)

LIM = {"pro_trader": {"allowed_modes": ["demo"], "allowed_markets": ["spot", "perp"], "max_leverage": 5,
                      "max_position_pct": 20, "max_loss_per_trade_pct": 1.0, "daily_loss_limit_pct": 3,
                      "max_open_positions": 3, "require_stop": True}}
CTX = {"mode": "demo", "equity": 10_000, "price": 100.0, "open_positions": 0, "day_loss_pct": 0.0}
ORDER = {"action": "open", "market": "perp", "side": "long", "margin_usdt": 400, "leverage": 5, "stop": 98.0}


def test_guard_measures_the_whole_position_and_the_loss_at_the_stop():
    from autotrader.bot import guard
    assert guard.check_pro(ORDER, CTX, LIM) == (True, [])                  # 2,000 notional, 40 USDT at the stop
    ok, why = guard.check_pro(dict(ORDER, margin_usdt=500), CTX, LIM)     # 2,500 notional = 25% of equity
    assert not ok and "over 20% of equity" in why[0]
    ok, why = guard.check_pro(dict(ORDER, stop=90.0), CTX, LIM)          # 200 USDT = 2% at the stop
    assert not ok and any("loss at the stop" in w for w in why)
    assert guard.check_pro({"action": "close", "market": "perp"}, {"mode": "demo"}, LIM)[0]   # exits always pass


def test_guard_needs_todays_loss_and_counts_every_exposure():
    from autotrader.bot import guard
    assert "unknown" in guard.check_pro(ORDER, dict(CTX, day_loss_pct=None), LIM)[1][0]
    assert "daily loss limit" in guard.check_pro(ORDER, dict(CTX, day_loss_pct=3.2), LIM)[1][0]
    assert "open positions or resting entries" in guard.check_pro(ORDER, dict(CTX, open_positions=3), LIM)[1][0]
    assert guard.check_pro(ORDER, CTX, {"pro_trader": {"allowed_modes": ["demo"]}})[0]      # null limits: off


def test_guard_ctx_counts_spot_and_pending_and_todays_loss(tc, monkeypatch):
    from autotrader.bot import pending
    monkeypatch.setattr(pending, "load", lambda tc: [{"symbol": "SOLUSDT"}])
    snap = {"equity_usdt": 10_000, "perp": {"positions": [{"symbol": "BTCUSDT"}], "unrealized_pnl": -150},
            "spot": {"holdings": [{"value_usdt": 50}, {"value_usdt": 3}]}}
    ctx = pro.guard_ctx(tc, snap, {"symbol": "ETHUSDT", "order_type": "limit", "limit_price": 1800})
    assert ctx["open_positions"] == 3 and ctx["day_loss_pct"] == 1.5 and ctx["price"] == 1800


def test_strategies_are_refused_when_the_guard_says_no(tc, monkeypatch):
    from autotrader.bot import guard, runner, strategies
    from autotrader.tests.test_strategies import GOOD, _fake_backtest, write
    write(tc, "seventh_bar", GOOD)
    _fake_backtest(tc, "seventh_bar")
    strategies.deploy(tc, "seventh_bar", 0.2, "passes the gate on BTC")
    pro.set_permission(tc, trading=True)
    sent, events = [], []
    monkeypatch.setattr(runner.Runner, "positions", lambda self: {})
    monkeypatch.setattr(runner, "execute", lambda a: sent.append(a) or {"ok": True})
    monkeypatch.setattr(ledger, "update", lambda *a, **k: [])
    monkeypatch.setattr("autotrader.bot.pro_exec.snapshot", lambda *a, **k: {
        "equity_usdt": 10_000, "perp": {"positions": [], "unrealized_pnl": 0}, "spot": {"holdings": []}})
    monkeypatch.setattr(guard, "check_pro", lambda o, c, lim=None: (False, ["daily loss limit reached"]))
    sig = {"BTCUSDT": {"side": "long", "stop": 99.0, "target": 102.0, "why": "t", "close": 100.0, "bar_t": 0}}
    monkeypatch.setattr(runner.Runner, "signals", lambda self, *a: {"ok": True, "signals": sig})
    runner.Runner(tc, lambda k, t: events.append(t)).step(10_000, True, now=10 * 3_600_000)
    assert sent == [] and any("refused by the guard" in t for t in events)


@pytest.mark.parametrize("bad,word", [
    ({"margin_usdt": float("nan")}, "margin_usdt"), ({"margin_usdt": -400}, "margin_usdt"),
    ({"margin_usdt": "lots"}, "margin_usdt"), ({"leverage": 0}, "leverage"), ({"leverage": float("inf")}, "leverage"),
    ({"stop": 101.0}, "wrong side"), ({"stop": float("nan")}, "stop must be"), ({"side": "sideways"}, "side"),
])
def test_guard_refuses_malformed_numbers_even_with_every_limit_off(bad, word):
    """The second audit: NaN, negative, zero or wrong-side values must fail closed on their own."""
    from autotrader.bot import guard
    no_limits = {"pro_trader": {"allowed_modes": ["demo"]}}
    ok, why = guard.check_pro(dict(ORDER, **bad), CTX, no_limits)
    assert not ok and any(word in w for w in why), why


def test_guard_fails_closed_without_equity_and_counts_a_cost_buffer():
    from autotrader.bot import guard
    for eq in (None, 0, -5, float("nan")):
        assert not guard.check_pro(ORDER, dict(CTX, equity=eq), {"pro_trader": {"allowed_modes": ["demo"]}})[0]
    lim = {"pro_trader": {"allowed_modes": ["demo"], "max_loss_per_trade_pct": 0.4}}     # 40 USDT allowed
    ok, why = guard.check_pro(ORDER, CTX, lim)               # 2,000 x 2% = 40, plus 0.15% costs = 43
    assert not ok and "incl. 0.15% costs" in why[0]
    assert guard.check_pro(ORDER, CTX, {"pro_trader": dict(lim["pro_trader"], cost_buffer_pct=0)})[0]
    short = dict(ORDER, side="short", stop=102.0)
    assert guard.check_pro(short, CTX, {"pro_trader": {"allowed_modes": ["demo"]}})[0]


def test_guard_has_no_unreachable_code():
    import ast
    from autotrader.bot import guard
    tree = ast.parse(open(guard.__file__).read())
    for f in (n for n in tree.body if isinstance(n, ast.FunctionDef)):
        assert not any(isinstance(st, ast.Return) for st in f.body[:-1]), f"code after a return in {f.name}"


def test_guard_checks_a_modify_as_a_protection_change():
    """The third audit: a modify must not be able to strip or misplace the stop."""
    from autotrader.bot import guard
    strict = {"pro_trader": {"allowed_modes": ["demo"], "require_stop": True}}
    mod = {"action": "modify", "market": "perp", "side": "long", "stop": 98.0, "target": 110.0}
    assert guard.check_pro(mod, {"mode": "demo", "price": 100.0}, strict) == (True, [])
    assert "a modify replaces" in guard.check_pro(dict(mod, stop=None), {"mode": "demo"}, strict)[1][0]
    assert "wrong side" in guard.check_pro(dict(mod, stop=101.0), {"mode": "demo", "price": 100.0}, strict)[1][0]
    assert "wrong side" in guard.check_pro(dict(mod, target=95.0), {"mode": "demo", "price": 100.0}, strict)[1][0]
    assert "positive number" in guard.check_pro(dict(mod, stop=float("nan")), {"mode": "demo"}, strict)[1][0]
    assert guard.check_pro(dict(mod, stop=97.0), {"mode": "live", "price": 100.0}, strict)[0]   # protecting: any mode


def test_closes_pass_in_every_mode_but_only_for_known_markets():
    from autotrader.bot import guard
    demo_only = {"pro_trader": {"allowed_modes": ["demo"], "allowed_markets": ["spot", "perp"]}}
    for act in ("close", "cancel"):
        assert guard.check_pro({"action": act, "market": "perp"}, {"mode": "live"}, demo_only) == (True, [])
        assert not guard.check_pro({"action": act, "market": "options"}, {"mode": "demo"}, demo_only)[0]
    assert "unknown action" in guard.check_pro({"action": "teleport", "market": "perp"}, {"mode": "demo"}, demo_only)[1][-1]


@pytest.mark.parametrize("key,value", [("max_leverage", float("nan")), ("max_leverage", 0), ("max_position_pct", -1),
                                       ("cost_buffer_pct", "x"), ("daily_loss_limit_pct", True)])
def test_an_invalid_sealed_limit_refuses_new_positions(key, value):
    from autotrader.bot import guard
    ok, why = guard.check_pro(ORDER, CTX, {"pro_trader": {"allowed_modes": ["demo"], key: value}})
    assert not ok and any(key in w and "re-seal" in w for w in why)


def test_exits_do_not_depend_on_which_markets_allow_entries():
    """The fourth audit: a perp-only entry profile must still let a spot position be closed."""
    from autotrader.bot import guard
    perp_only = {"pro_trader": {"allowed_modes": ["demo"], "allowed_markets": ["perp"]}}
    assert guard.check_pro({"action": "close", "market": "spot"}, {"mode": "live"}, perp_only) == (True, [])
    assert guard.check_pro({"action": "cancel", "market": "spot"}, {"mode": "demo"}, perp_only) == (True, [])
    assert not guard.check_pro(dict(ORDER, market="spot", leverage=None), CTX, perp_only)[0]   # no new spot entries


@pytest.mark.parametrize("raw", [{"max_leverage": "5"}, {"cost_buffer_pct": "0.1"}, {"require_stop": "false"},
                                 {"require_stop": 1}, {"allowed_markets": "perp"}, {"max_open_positions": [3]}])
def test_bad_profile_values_refuse_cleanly_instead_of_crashing(raw):
    from autotrader.bot import guard
    lim = {"pro_trader": {"allowed_modes": ["demo"], **raw}}
    ok, why = guard.check_pro(ORDER, CTX, lim)                       # must not raise TypeError
    assert not ok and any("re-seal" in w for w in why)
    ok, why = guard.check_pro({"action": "modify", "market": "perp", "side": "long", "stop": 98.0},
                              {"mode": "demo", "price": 100.0}, lim)
    assert not ok and any("re-seal" in w for w in why)                 # stop changes too, until fixed


def test_a_stop_or_target_without_a_known_price_or_side_is_refused():
    from autotrader.bot import guard
    off = {"pro_trader": {"allowed_modes": ["demo"]}}                  # every limit off
    ok, why = guard.check_pro(ORDER, dict(CTX, price=None), off)
    assert not ok and "known price" in why[0]
    assert guard.check_pro(dict(ORDER, stop=None), dict(CTX, price=None), off)[0]     # nothing to check: fine
    assert guard.check_pro(dict(ORDER, limit_price=99.5), dict(CTX, price=None), off)[0]   # limit price is known
    mod = {"action": "modify", "market": "perp", "side": "long", "stop": 98.0}
    assert "known price" in guard.check_pro(mod, {"mode": "demo"}, off)[1][0]
    assert "known price" in guard.check_pro(dict(mod, side=None), {"mode": "demo", "price": 100.0}, off)[1][0]


def test_targets_are_checked_on_new_positions_too():
    from autotrader.bot import guard
    off = {"pro_trader": {"allowed_modes": ["demo"]}}
    assert "target" in guard.check_pro(dict(ORDER, target=95.0), CTX, off)[1][0]
    assert guard.check_pro(dict(ORDER, target=110.0), CTX, off)[0]
