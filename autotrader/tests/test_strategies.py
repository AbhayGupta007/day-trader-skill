"""Claude's own strategies (sandbox, backtest, gate, deploy, runner), code proposals, and the owner's controls."""
import json
import math
import os

import pytest

from autotrader.bot import controls, ledger, pro, proposals, runner, strategies
from autotrader.bot import strategy_sandbox as sb


@pytest.fixture
def tc(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot.skills import tc as load_tc
    return load_tc()


@pytest.fixture(autouse=True)
def _holdout_passes(monkeypatch):
    """Deploying runs the hidden holdout test on real data; tests use a passing fake unless they replace it."""
    from autotrader.bot import strategies as _s
    monkeypatch.setattr(_s, "run_holdout", lambda tc, name, e, p: (True, {"total": {"trades": 20}}))


GOOD = '''
import numpy as np
from autotrader.indicators import ema
NAME = "{name}"
DESCRIPTION = "test"
TIMEFRAME = "1h"
COINS = ["BTCUSDT"]
MAX_HOLD_BARS = 10
LOOKBACK = 50

def prepare(d):
    return {{"e": ema(d["c"], 10)}}

def signal(d, x, i):
    c = d["c"][i]
    if int(d["t"][i] // 3600000) % 7 == 0 and not np.isnan(x["e"][i]):
        return {{"side": "long", "stop": c * 0.99, "target": c * 1.02, "why": "every 7th bar"}}
    return None
'''
PEEK = GOOD.replace('if int(d["t"][i] // 3600000) % 7 == 0 and not np.isnan(x["e"][i]):', 'if i + 1 < len(d["c"]) and d["c"][i + 1] > c:')


def write(tc, name, src):
    p = strategies.path_of(tc, name)
    open(p, "w").write(src.format(name=name))
    return p


def data(n=600, seed=1):
    import random
    r = random.Random(seed)
    rows, p = [], 100.0
    for i in range(n):
        o = p
        p = max(1.0, p * (1 + r.gauss(0, 0.01)))
        rows.append({"t": i * 3_600_000, "o": o, "h": max(o, p) * 1.003, "l": min(o, p) * 0.997, "c": p, "v": 1.0})
    return rows


# ---------------------------------------------------------------- the sandbox

@pytest.mark.parametrize("src,word", [
    ("def g():\n    yield 1\nx = g().gi_frame.f_back.f_globals", ".gi_frame"),
    ("import os", "import os"), ("import subprocess", "subprocess"), ("x = open('f')", None),
    ("import statistics\nx = statistics.sys", ".sys"), ("import numpy as np\nnp.save('f', 1)", ".save"),
    ("x = (1).__class__", "__class__"), ("import autotrader.indicators", "import ... as name"),
    ("from autotrader.bot import pro_exec", "not allowed"),
])
def test_static_check_blocks_escapes(src, word):
    bad = sb.static_check(src)
    if word is None:                                        # open is caught at run time: not a safe builtin
        assert bad == []
    else:
        assert bad and any(word.split()[-1] in b for b in bad)


def test_open_is_not_available_at_run_time(tmp_path):
    p = tmp_path / "s.py"
    p.write_text(GOOD.format(name="x").replace("return {\"e\"", "open('x')\n    return {\"e\""))
    r = strategies.run_sandbox("backtest", str(p), strategies.as_data({"BTCUSDT": data()}), timeout=120)
    assert not r["ok"] and "open" in r["error"]


def test_check_and_backtest_a_causal_strategy(tc):
    write(tc, "seventh_bar", GOOD)
    assert strategies.check(tc, "seventh_bar")["ok"]
    r = strategies.run_sandbox("backtest", strategies.path_of(tc, "seventh_bar"), strategies.as_data({"BTCUSDT": data()}))
    assert r["ok"], r
    t = r["result"]["total"]
    assert t["trades"] > 30 and t["avg_r"] < t["gross_avg_r"] and 0 <= t["beats_random_pct"] <= 100
    assert "out_of_sample" in r["result"] and r["result"]["per_coin"]["BTCUSDT"]["trades"] == t["trades"]


def test_look_ahead_is_caught(tc):
    write(tc, "peeker", PEEK)
    r = strategies.run_sandbox("backtest", strategies.path_of(tc, "peeker"), strategies.as_data({"BTCUSDT": data()}))
    assert not r["ok"] and "look-ahead" in r["error"]


def test_live_signal_on_the_last_bar(tc):
    write(tc, "seventh_bar", GOOD)
    rows = data(701)                                       # last index 700 = 7 * 100
    r = strategies.run_sandbox("live", strategies.path_of(tc, "seventh_bar"), strategies.as_data({"BTCUSDT": rows}))
    s = r["signals"]["BTCUSDT"]
    assert r["ok"] and s["side"] == "long" and math.isclose(s["stop"], rows[-1]["c"] * 0.99)


def test_strategy_needing_more_history_than_its_lookback_is_refused(tc):
    slow = GOOD.replace('{{"e": ema(d["c"], 10)}}', '{{"e": ema(d["c"], 400)}}').replace(
        'if int(d["t"][i] // 3600000) % 7 == 0 and not np.isnan(x["e"][i]):', 'if c > x["e"][i] and d["c"][i - 1] <= x["e"][i - 1]:')
    write(tc, "slow_ema", slow)
    r = strategies.run_sandbox("backtest", strategies.path_of(tc, "slow_ema"), strategies.as_data({"BTCUSDT": data(1500)}))
    assert not r["ok"] and "raise LOOKBACK" in r["error"]


def test_name_in_file_must_match(tc):
    open(strategies.path_of(tc, "abc_one"), "w").write(GOOD.format(name="other"))
    assert "must be" in strategies.check(tc, "abc_one")["error"]


# ---------------------------------------------------------------- gate and deployment

PASSING = {"total": {"trades": 120, "avg_r": 0.12, "profit_factor": 1.4, "beats_random_pct": 96, "coins": 2,
                     "coins_positive": 2}, "out_of_sample": {"trades": 30, "avg_r": 0.08}}


def test_gate():
    assert strategies.gate(PASSING) == []
    bad = strategies.gate({"total": {"trades": 10, "avg_r": -0.1, "profit_factor": 0.8, "beats_random_pct": 40,
                                     "coins": 4, "coins_positive": 1}, "out_of_sample": {"trades": 2, "avg_r": -1}})
    assert len(bad) == 6


def _fake_backtest(tc, name, passes=True):
    reg = strategies.registry(tc)
    reg[name] = {"status": "backtested", "timeframe": "1h", "coins": ["BTCUSDT"], "max_hold_bars": 10, "lookback": 50,
                 "backtest": {"hash": strategies.file_hash(strategies.path_of(tc, name)), "passes": passes,
                              "gate_failures": [] if passes else ["too few trades"], "result": PASSING}}
    strategies.save_registry(tc, reg)


def test_deploy_needs_a_passing_backtest_of_the_current_file(tc):
    write(tc, "seventh_bar", GOOD)
    assert "backtest it first" in strategies.deploy(tc, "seventh_bar", 0.2, "a good reason here")["why"]
    _fake_backtest(tc, "seventh_bar", passes=False)
    assert "does not pass" in strategies.deploy(tc, "seventh_bar", 0.2, "a good reason here")["why"]
    _fake_backtest(tc, "seventh_bar")
    assert "why" in strategies.deploy(tc, "seventh_bar", 0.2, "")["why"]
    r = strategies.deploy(tc, "seventh_bar", 5.0, "passes the gate on BTC")
    assert r["ok"] and strategies.registry(tc)["seventh_bar"]["risk_pct"] == 0.25        # capped by the owner
    assert [n for n, _, _ in strategies.live_strategies(tc)] == ["seventh_bar"]
    open(strategies.path_of(tc, "seventh_bar"), "a").write("\n# edited\n")                 # file changed: stops
    assert strategies.live_strategies(tc) == []
    assert "changed" in strategies.view(tc)[0]["status"]


def test_backtests_never_see_the_hidden_holdout(tc, monkeypatch):
    write(tc, "seventh_bar", GOOD)
    rows = data(1000)
    monkeypatch.setattr(strategies, "bars", lambda tc, s, tf, days, now=None: rows)
    seen = {}
    real = strategies.run_sandbox
    def spy(mode, p, d=None, timeout=960):
        if d:
            seen["last_t"] = max(d["coins"]["BTCUSDT"]["t"])
        return real(mode, p, d, timeout)
    monkeypatch.setattr(strategies, "run_sandbox", spy)
    r = strategies.backtest(tc, "seventh_bar")
    cut = strategies.holdout_cut({"BTCUSDT": rows})
    assert r["ok"] and seen["last_t"] < cut and r["result"]["research_until"] == cut
    assert cut == rows[-1]["t"] - 0.2 * (rows[-1]["t"] - rows[0]["t"])


def test_holdout_result_is_hidden_and_checks_are_limited(tc, monkeypatch):
    write(tc, "seventh_bar", GOOD)
    _fake_backtest(tc, "seventh_bar")
    monkeypatch.setattr(strategies, "run_holdout", lambda tc, n, e, p: (False, {"total": {"trades": 30, "avg_r": -0.2}}))
    r = strategies.deploy(tc, "seventh_bar", 0.2, "passes the gate on BTC")
    assert not r["ok"] and "FAILED the hidden holdout" in r["why"] and "-0.2" not in r["why"]   # no numbers
    e = strategies.registry(tc)["seventh_bar"]
    assert e["holdout_checks"] == 1 and "-0.2" not in json.dumps(e)            # nothing in what Claude can read
    assert json.load(open(strategies._holdout_file(tc)))["seventh_bar"][0]["result"]["total"]["avg_r"] == -0.2
    assert "already failed" in strategies.deploy(tc, "seventh_bar", 0.2, "same code, try again")["why"]
    write(tc, "copycat", GOOD)                                                   # same code under a new name
    open(strategies.path_of(tc, "copycat"), "w").write(open(strategies.path_of(tc, "seventh_bar")).read())
    _fake_backtest(tc, "copycat")
    assert "already failed" in strategies.deploy(tc, "copycat", 0.2, "a new name for it")["why"]
    def rebacktest():                                                            # keep the record, new hash
        reg = strategies.registry(tc)
        reg["seventh_bar"]["backtest"]["hash"] = strategies.file_hash(strategies.path_of(tc, "seventh_bar"))
        strategies.save_registry(tc, reg)
    for k in range(2):                                                           # two more real changes
        open(strategies.path_of(tc, "seventh_bar"), "a").write(f"\n# change {k}\n")
        rebacktest()
        strategies.deploy(tc, "seventh_bar", 0.2, "changed the idea a bit")
    open(strategies.path_of(tc, "seventh_bar"), "a").write("\n# change 3\n")
    rebacktest()
    assert "all 3 hidden holdout checks" in strategies.deploy(tc, "seventh_bar", 0.2, "one more go")["why"]


def test_owner_pause_and_live_limit(tc):
    for n in ("aaa", "bbb"):
        write(tc, n, GOOD)
        _fake_backtest(tc, n)
    controls.update_strategy_limits(tc, {"max_live": 1})
    assert strategies.deploy(tc, "aaa", 0.1, "first strategy ok")["ok"]
    assert "limit" in strategies.deploy(tc, "bbb", 0.1, "second strategy ok")["why"]
    strategies.set_owner_pause(tc, "aaa", True)
    assert strategies.live_strategies(tc) == []


# ---------------------------------------------------------------- the runner (exchange faked)

@pytest.fixture
def run(tc, monkeypatch):
    write(tc, "seventh_bar", GOOD)
    _fake_backtest(tc, "seventh_bar")
    strategies.deploy(tc, "seventh_bar", 0.2, "passes the gate on BTC")
    sent, events, held = [], [], {}
    pro.set_permission(tc, trading=True)
    monkeypatch.setattr("autotrader.bot.pro_exec.snapshot", lambda *a, **k: {
        "equity_usdt": 10_000, "perp": {"positions": [], "unrealized_pnl": 0}, "spot": {"holdings": []}})
    monkeypatch.setattr(tc, "price", lambda *a, **k: 100.0)
    monkeypatch.setattr(runner.Runner, "positions", lambda self: dict(held))
    monkeypatch.setattr(runner, "execute", lambda a: sent.append(a) or {"ok": True, "did": "done"})
    monkeypatch.setattr(ledger, "update", lambda *a, **k: [])
    sig = {"BTCUSDT": {"side": "long", "stop": 99.0, "target": 102.0, "why": "t", "close": 100.0, "bar_t": 0}}
    monkeypatch.setattr(runner.Runner, "signals", lambda self, *a: {"ok": True, "signals": dict(sig)})
    return runner.Runner(tc, lambda k, t: events.append((k, t))), sent, events, held


def test_runner_trades_live_strategies_with_the_owners_limits(tc, run):
    bot, sent, _, held = run
    bot.step(10_000, False, now=10 * 3_600_000)
    assert sent == []                                                          # trading OFF
    st = bot.step(10_000, True, now=10 * 3_600_000)
    assert len(sent) == 1 and sent[0]["stop"] == 99.0 and sent[0]["leverage"] == 1     # lowest leverage needed
    qty = sent[0]["margin_usdt"] * sent[0]["leverage"] / 100
    assert abs(qty * ((100 - 99) + 100 * runner.ROUND_TRIP_COST) - 10_000 * 0.2 / 100) < 0.05   # 0.2% incl. costs
    t = st["open"]["BTCUSDT"]
    assert t["setup_type"] == "seventh_bar" and t["deadline"] == t["ts"] + 10 * 3_600_000
    held["BTCUSDT"] = {"unRealizedProfit": "0"}
    sent.clear()
    bot.step(10_000, True, now=11 * 3_600_000)
    assert sent == []                                                          # coin busy: no second trade
    bot.step(10_000, True, now=t["deadline"] + 1)
    assert sent[0]["type"] == "close"                                          # time limit


def test_runner_stops_when_trading_is_switched_off_mid_cycle(tc, run):
    bot, sent, _, _ = run
    pro.set_permission(tc, trading=False)
    bot.step(10_000, True, now=10 * 3_600_000)          # the caller still thinks trading is on
    assert sent == []


def test_size_uses_the_lowest_leverage_and_counts_costs():
    margin, lev, qty = runner.size(10_000, 0.25, 100.0, 99.5, 5)      # tight stop: big position
    assert qty * (0.5 + 100 * runner.ROUND_TRIP_COST) == pytest.approx(25.0)
    assert lev == 2 and margin <= 10_000 * runner.MARGIN_SHARE                   # 2x is enough, not the max 5x
    assert runner.size(10_000, 0.25, 100.0, 90.0, 5)[1] == 1                     # wide stop: 1x


def test_runner_switch_and_daily_stop(tc, run, monkeypatch):
    bot, sent, events, _ = run
    controls.update_strategy_limits(tc, {"enabled": False})
    bot.step(10_000, True, now=10 * 3_600_000)
    assert sent == []
    controls.update_strategy_limits(tc, {"enabled": True})
    monkeypatch.setattr(runner, "today_result", lambda *a: -120.0)
    st = bot.step(10_000, True, now=10 * 3_600_000)
    assert sent == [] and st["stopped_day"] and any("stopped for today" in t for _, t in events)


def test_claude_sees_strategy_positions_as_its_own(tc, run):
    bot, _, _, _ = run
    bot.step(10_000, True, now=10 * 3_600_000)
    snap = {"perp": {"positions": [{"symbol": "BTCUSDT", "side": "long", "entry": 100, "mark": 101, "pnl_usdt": 1}],
                     "stops_and_targets": []}, "spot": {}}
    item = pro.open_book(tc, snap, {}, 10 * 3_600_000)[0]
    assert "YOUR strategy seventh_bar" in item["plan"] and item["intent"] == "strategy"


# ---------------------------------------------------------------- code proposals

def test_protected_paths():
    for p in ("autotrader/bot/guard.py", "autotrader/bot/pro_exec.py", "autotrader/bot/strategies.py",
              "autotrader/bot/proposals.py", ".env", "trader/pro/permission.json", "../x.py", ".git/config",
              "autotrader/bot/limits.locked.json", "autotrader/bot/pro.py", "autotrader/bot/runner.py",
              "autotrader/bot/ledger.py", "autotrader/bot/decay.py", "autotrader/bot/lessons.py",
              "autotrader/dashboard/engine.py", "autotrader/dashboard/web.py", "trader-common/tc.py"):
        assert proposals.path_problem(p), p
    assert proposals.path_problem("trader-scanner/scan.py") is None


def test_submit_and_approve(tc, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text("x = 1\n")
    monkeypatch.setattr(proposals, "ROOT", str(repo))
    monkeypatch.setattr(proposals, "run_tests", lambda changes: (True, "300 passed"))
    draft = os.path.join(proposals.pdir(tc), "drafts", "better_a")
    os.makedirs(os.path.join(draft, "pkg"))
    open(os.path.join(draft, "pkg", "a.py"), "w").write("x = 2\n")
    os.makedirs(os.path.join(draft, "tests"))
    open(os.path.join(draft, "tests", "test_a.py"), "w").write("def test_x():\n    pass\n")
    r = proposals.submit(tc, "better_a", "Make x two", "because two is what the scanner needs here")
    assert r["ok"] and r["tests_passed"] and not os.path.exists(draft)
    assert proposals.read_all(tc)[0]["changes_tests"] == ["tests/test_a.py"]          # flagged for the owner
    assert (repo / "pkg" / "a.py").read_text() == "x = 1\n"                    # nothing changes before approval
    p = proposals.read_all(tc)[0]
    assert "-x = 1" in p["diff"] and "+x = 2" in p["diff"]
    proposals.decide(tc, p["id"], True)
    assert (repo / "pkg" / "a.py").read_text() == "x = 2\n"
    with pytest.raises(ValueError):
        proposals.decide(tc, p["id"], True)                                    # already decided


def test_submit_refuses_protected_files_and_stale_approvals(tc, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text("x = 1\n")
    monkeypatch.setattr(proposals, "ROOT", str(repo))
    monkeypatch.setattr(proposals, "run_tests", lambda changes: (True, "ok"))
    d = os.path.join(proposals.pdir(tc), "drafts", "evil")
    os.makedirs(os.path.join(d, "autotrader", "bot"))
    open(os.path.join(d, "autotrader", "bot", "guard.py"), "w").write("")
    assert "protected" in proposals.submit(tc, "evil", "Loosen the guard", "a long enough reason for it")["why"]
    d = os.path.join(proposals.pdir(tc), "drafts", "ok")
    os.makedirs(os.path.join(d, "pkg"))
    open(os.path.join(d, "pkg", "a.py"), "w").write("x = 3\n")
    pid = proposals.submit(tc, "ok", "Make x three", "a long enough reason for it")["id"]
    (repo / "pkg" / "a.py").write_text("x = 9\n")                              # changed meanwhile
    with pytest.raises(ValueError, match="changed after"):
        proposals.decide(tc, pid, True)


def test_claude_may_write_only_strategies_and_drafts():
    writes = [a for a in pro.ALLOWED if a.startswith(("Write(", "Edit("))]
    assert writes and all("trader/pro/strategies/" in a or "trader/pro/proposals/drafts/" in a for a in writes)


# ---------------------------------------------------------------- owner controls and the dashboard

def test_controls_clamp(tc):
    new, bad = controls.update_strategy_limits(tc, {"max_risk_pct": 9, "max_open": 0.2, "enabled": "false", "x": 1})
    assert new["max_risk_pct"] == 1.0 and new["max_open"] == 1 and new["enabled"] is False and bad
    controls.set_pace(tc, "fast")
    assert pro.cfg_of(tc)["min_gap_minutes"] == 5
    with pytest.raises(ValueError):
        controls.set_pace(tc, "hft")


def test_dashboard_endpoints(tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    from autotrader.dashboard import server, web
    from autotrader.tests.test_dashboard import FakeEngine, call
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot.skills import tc as load_tc
    t = load_tc()

    class Eng(FakeEngine):
        def set_pace(self, pace):
            return controls.set_pace(t, pace)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(Eng()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert call(url + "/api/pace", {"pace": "fast"})[0] == 403
        assert call(url + "/api/pace", {"pace": "fast"}, server.TOKEN)[0] == 200
        assert call(url + "/api/pace", {"pace": "hft"}, server.TOKEN)[0] == 400
        code, body = call(url + "/api/strategy-limits", {"settings": {"max_risk_pct": "0.5"}}, server.TOKEN)
        assert code == 200 and json.loads(body)["settings"]["max_risk_pct"] == 0.5
        assert call(url + "/api/strategy", {"name": "nope", "action": "pause"}, server.TOKEN)[0] == 400
        assert call(url + "/api/proposal", {"id": "nope", "action": "approve"}, server.TOKEN)[0] == 400
        d = json.loads(call(url + "/api/state")[1])
        assert d["controls"]["claude_pace"] == "fast" and d["strategies"]["gate"]["min_trades"] == 60
        assert d["proposals"] == []
    finally:
        httpd.shutdown()
