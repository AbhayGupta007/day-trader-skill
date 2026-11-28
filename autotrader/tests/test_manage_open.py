"""Trading OFF + 'manage open trades': close / modify / cancel allowed, nothing new."""

import json

from autotrader.bot import ledger, pro
from autotrader.bot.skills import tc as load_tc


def test_allowed_now():
    on, off = {"trading": True}, {"trading": False, "manage_open": False}
    man = {"trading": False, "manage_open": True}
    assert all(pro.allowed_now(on, t) for t in ("open", "close", "modify", "cancel"))
    assert not any(pro.allowed_now(off, t) for t in ("open", "close", "modify", "cancel"))
    assert pro.allowed_now(man, "close") and pro.allowed_now(man, "modify") and pro.allowed_now(man, "cancel")
    assert not pro.allowed_now(man, "open")


def test_revoking_resets_manage(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    pro.set_permission(tc, trading=True)
    p = pro.set_permission(tc, trading=False)
    assert p["manage_open"] is False
    p = pro.set_permission(tc, manage_open=True)
    assert p["manage_open"] and not p["trading"]
    assert "MANAGE OPEN TRADES" in pro.permission_text(p)
    pro.set_permission(tc, trading=True)
    assert pro.set_permission(tc, trading=False)["manage_open"] is False      # every revoke asks again


def _session(tmp_path, monkeypatch, perm):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    snap = {"spot": {}, "perp": {"positions": [{"symbol": "ETHUSDT", "side": "short", "qty": 1, "entry": 2000,
                                                 "mark": 1950}], "stops_and_targets": []},
            "errors": [], "equity_usdt": 10_000}
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 80.0 if s.startswith("SOL") else 1950.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    done = []
    monkeypatch.setattr(pro, "execute", lambda a: done.append(a["type"]) or {"ok": True, "did": "fake"})
    pro.set_permission(tc, **perm)
    base = {"symbol": "ETHUSDT", "market": "perp", "side": None, "margin_usdt": None, "leverage": None, "stop": None,
            "target": None, "strategy": "s", "reason": "r", "intent": "conviction", "setup_type": "other",
            "order_type": "market", "limit_price": None, "expires_minutes": None}
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "watch": [],
           "ideas": [{"symbol": "SOLUSDT", "market": "perp", "side": "long", "setup": "x", "setup_type": "other",
                      "entry": 80, "stop": 76, "target": 90, "probability": 0.5, "expected_r": 0.4, "taken": True,
                      "why": ""}],
           "actions": [dict(base, type="modify", stop=1960),
                       dict(base, type="open", symbol="SOLUSDT", side="long", margin_usdt=100, leverage=2, stop=76,
                            target=90),
                       dict(base, type="close")]}
    seen = {}

    def runner(cmd):
        seen["p"] = cmd[-1]
        seen["system"] = cmd[cmd.index("--system-prompt") + 1]
        return json.dumps({"structured_output": ans})
    rec = pro.run_session("t", runner=runner)
    rec["_system"] = seen["system"]
    return done, rec, seen["p"]


def test_session_manage_only(tmp_path, monkeypatch):
    done, rec, prompt = _session(tmp_path, monkeypatch, {"trading": False, "manage_open": True})
    assert done == ["modify", "close"]                                       # the new SOL trade was not placed
    assert rec["results"][1]["suggested"] and "MANAGE OPEN TRADES" in prompt
    assert not rec.get("practice")                                           # practice rules only while ON


def test_session_off_touches_nothing(tmp_path, monkeypatch):
    done, rec, prompt = _session(tmp_path, monkeypatch, {"trading": False, "manage_open": False})
    assert done == [] and all(r.get("suggested") for r in rec["results"])
    assert "Nothing you decide is placed" in prompt and "PRACTICE FOR LIVE" not in rec["_system"]


def test_session_on_does_everything(tmp_path, monkeypatch):
    done, rec, prompt = _session(tmp_path, monkeypatch, {"trading": True})
    assert done == ["modify", "open", "close"] and "Trading permission: ON" in prompt
    assert "PRACTICE FOR LIVE" in rec["_system"] and rec["practice"]


def test_granting_permission_wakes_claude(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    pro.set_permission(tc, trading=False)
    st = pro.load_state(tc)
    st.update(next_check_at=tc.now_ms() + 7_200_000, last_session_at=tc.now_ms() - 60_000)   # looked 1 min ago
    pro.save_state(tc, st)
    assert pro.triggers(pro.load_state(tc), pro.DEFAULTS, tc, None, {}) == []
    pro.set_permission(tc, trading=True)
    st = pro.load_state(tc)
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == ["the owner just granted trading permission"]
    pro.set_permission(tc, trading=True)                                   # already on: no new wake reason added
    pro.set_permission(tc, trading=False)                                  # revoking never wakes
    assert pro.load_state(tc)["wake_reason"] == "the owner just granted trading permission"
    # the session consumes it, even if Claude fails
    monkeypatch.setattr(pro, "snapshot", lambda: {"spot": {}, "perp": {"positions": []}, "errors": [], "equity_usdt": 1e4})
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 1.0)
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    pro.run_session("t", runner=lambda cmd: "garbage")
    assert "wake_reason" not in pro.load_state(tc)
    pro.set_permission(tc, manage_open=True)
    assert pro.load_state(tc)["wake_reason"].startswith("the owner just allowed you to manage")


def test_practice_prompt_tells_how_many_trades_are_working(tmp_path, monkeypatch):
    done, rec, prompt = _session(tmp_path, monkeypatch, {"trading": True})
    assert rec["practice"]
    assert "Trades working right now:" in prompt and "Practice aim: 3-5" in prompt
    assert rec["working"]["positions"] >= 0
