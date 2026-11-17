"""Fixes from the second audit: benchmark isolation, half-read accounts, guard backoff, shutdown, bounded review,
LIVE refused until built."""

import json
import os
import threading

from autotrader.bot import guard, ledger, pending, pro, review
from autotrader.bot.skills import tc as load_tc


def test_benchmark_runs_in_its_own_process(monkeypatch):
    seen = {}

    class R:
        returncode, stdout, stderr = 0, "hold - regime off\n", ""
    monkeypatch.setattr(pro.subprocess, "run", lambda cmd, **kw: seen.update(cmd=cmd, **kw) or R())
    before = os.environ.get("TRADER_DIR")
    said = []
    pro._benchmark_tick(said.append)
    assert os.environ.get("TRADER_DIR") == before                          # this program's folder never changes
    assert seen["env"]["TRADER_DIR"].endswith(os.path.join("trader")) and "tick" in seen["cmd"]
    assert said and "done" in said[0]


def _session_env(tmp_path, monkeypatch, snap):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 1.0)
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    return tc


def test_session_postponed_on_a_half_read_account(tmp_path, monkeypatch):
    tc = _session_env(tmp_path, monkeypatch, {"errors": ["perp: The read operation timed out"], "equity_usdt": 4993,
                                               "spot": {}, "perp": {}})
    called = []
    rec = pro.run_session("t", runner=lambda cmd: called.append(1))
    assert not called and "postponed" in rec["errors"][0]                 # Claude was not run on it
    st = pro.load_state(tc)
    assert st["next_check_at"] - st["last_session_at"] == 10 * 60_000


def test_guard_failure_backs_off_an_hour(tmp_path, monkeypatch):
    tc = _session_env(tmp_path, monkeypatch, {"errors": [], "equity_usdt": 1e4, "spot": {}, "perp": {}})

    def bad():
        raise guard.GuardError("limits changed")
    monkeypatch.setattr(guard, "verify", bad)
    pro.run_session("t", runner=lambda cmd: None)
    st = pro.load_state(tc)
    assert st["next_check_at"] - st["last_session_at"] == 60 * 60_000
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == []


def test_engine_keeps_the_last_good_account(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.dashboard import engine as eng_mod
    e = eng_mod.Engine.__new__(eng_mod.Engine)
    e.tc, e.lock, e.data, e.next_due = load_tc(), threading.Lock(), {"last": {}}, {}
    good = {"errors": [], "equity_usdt": 9998, "spot": {"holdings": [], "open_orders": []},
            "perp": {"positions": [{"symbol": "ETHUSDT", "side": "short", "qty": 1, "entry": 2000, "mark": 1990}],
                     "stops_and_targets": [{"symbol": "ETHUSDT", "type": "STOP_MARKET", "trigger": "2050"}]}}
    half = {"errors": ["perp: timeout"], "equity_usdt": 4993, "spot": {"holdings": []}, "perp": {}}
    seq = [good, half]
    monkeypatch.setattr(eng_mod, "snapshot", lambda: seq.pop(0))
    e.refresh("account")
    e.refresh("account")
    d = e.get()
    assert d["account"]["equity_usdt"] == 9998 and "timeout" in d["account_error"]
    assert pro.position_key(d["account"]) == pro.position_key(good)        # no false 'positions changed'


def test_stopping_cancels_resting_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.dashboard import server
    monkeypatch.setattr(pending, "cancel", lambda sym, tc=None: 2 if sym == "*" else 0)
    assert "Cancelled 2 resting limit entries" in server.shutdown_pending(load_tc())


def test_review_prompt_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    with open(tmp_path / "outcomes.jsonl", "w") as fh:
        for i in range(75):
            fh.write(json.dumps({"id": f"T-{i:03d}", "symbol": "ETHUSDT", "side": "short", "intent": "test",
                                 "setup_type": "pullback", "how": "stop", "r": -1, "pnl_usdt": -50, "win": False,
                                 "probability": 0.4, "hours": 3, "closed": i, "opened": i}) + "\n")
    seen = {}
    review.run_review("t", runner=lambda cmd: seen.setdefault("p", cmd[-1]) and "garbage")
    p = seen["p"]
    assert '"T-074"' in p and '"T-015"' in p and '"T-014"' not in p and "15 older ones" in p


def test_live_cannot_be_switched_on_yet():
    from autotrader.dashboard import server
    assert any("not built yet" in m for m in server.live_requirements(load_tc()))
