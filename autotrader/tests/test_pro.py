import json

from autotrader.bot import guard, pro
from autotrader.bot.skills import tc as load_tc


def test_guard_pro_profile_allows_free_trading_on_demo_only():
    lim = guard.limits()
    big = {"action": "open", "symbol": "DOGEUSDT", "market": "perp", "side": "short", "margin_usdt": 9_000,
           "leverage": 50, "stop": None}
    ctx = {"mode": "demo", "equity": 10_000, "open_positions": 12}
    assert guard.check_pro(big, ctx, lim) == (True, [])
    assert not guard.check_pro(big, dict(ctx, mode="live"), lim)[0]                 # never live
    assert not guard.check_pro(dict(big, market="spot"), ctx, lim)[0]                # spot cannot short
    assert guard.check_pro({"action": "close", "market": "perp", "symbol": "X"}, dict(ctx, mode="live"), lim)[0] is False
    tight = {"pro_trader": dict(lim["pro_trader"], max_leverage=3, require_stop=True)}
    ok, why = guard.check_pro(big, ctx, tight)
    assert not ok and len(why) == 2                                                   # numbers in the profile are enforced


def test_triggers():
    tc = load_tc()
    now = tc.now_ms()
    cfg = dict(pro.DEFAULTS)
    st = {"next_check_at": now + 3_600_000, "watch": [{"symbol": "SOL", "above": 100, "below": None, "why": "breakout"}],
          "last_positions": "A", "last_btc": 100.0}
    assert pro.triggers(st, cfg, tc, "A", {"SOLUSDT": 99, "BTCUSDT": 100.5}) == []
    why = pro.triggers(st, cfg, tc, "B", {"SOLUSDT": 101, "BTCUSDT": 102})
    assert len(why) == 3                                                              # level, positions, BTC move
    assert pro.triggers(dict(st, next_check_at=0), cfg, tc, "A", {})[0].startswith("the time")


def test_session_permissions_are_tools_not_orders():
    allowed = " ".join(pro.ALLOWED)
    assert "ticket.py" not in allowed and "pro_exec positions" in allowed           # orders only via our executor
    assert all(not a.startswith(("Write", "Edit")) for a in pro.ALLOWED)
    assert "Read(.env)" in pro.DENIED and "Read(trader/bot/**)" in pro.DENIED


def test_session_executes_claudes_actions_through_the_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    snap = {"spot": {"usdt": 5000, "holdings": [], "value_usdt": 5000, "open_orders": []},
            "perp": {"wallet_usdt": 5000, "available_usdt": 5000, "unrealized_pnl": 0, "positions": [],
                     "stops_and_targets": []}, "errors": [], "equity_usdt": 10_000}
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    done = []
    monkeypatch.setattr(pro, "execute", lambda a: done.append(a) or {"ok": True, "did": "fake"})
    tc = load_tc()
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 70_000.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    pro.set_permission(tc, trading=True)
    ans = {"market_view": "v", "summary": "s", "lesson": "l", "next_check_minutes": 30,
           "watch": [{"symbol": "BTC", "above": 75000, "below": None, "why": "breakout"}],
           "actions": [{"type": "open", "symbol": "BTCUSDT", "market": "perp", "side": "short", "margin_usdt": 500,
                        "leverage": 5, "stop": 72000, "target": 65000, "strategy": "trend", "reason": "r"},
                       {"type": "open", "symbol": "ETHUSDT", "market": "spot", "side": "short", "margin_usdt": 100,
                        "leverage": 1, "stop": None, "target": None, "strategy": "x", "reason": "r"}]}
    rec = pro.run_session("test", runner=lambda cmd: json.dumps({"structured_output": ans, "num_turns": 7}))
    assert len(done) == 1 and done[0]["symbol"] == "BTCUSDT"                          # the spot short was refused
    assert rec["results"][1]["why"].startswith("guard")
    st = pro.load_state(tc)
    assert st["watch"][0]["above"] == 75000 and st["next_check_at"] > tc.now_ms()
    assert (tmp_path / "last_report.md").exists() and (tmp_path / "journal.jsonl").exists()


def test_permission_off_means_suggestions_only(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    snap = {"spot": {}, "perp": {"positions": []}, "errors": [], "equity_usdt": 10_000}
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    called = []
    monkeypatch.setattr(pro, "execute", lambda a: called.append(a) or {"ok": True})
    tc = load_tc()
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 70_000.0)
    assert pro.permission(tc)["trading"] is False                                   # OFF by default
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 30, "watch": [],
           "actions": [{"type": "open", "symbol": "BTCUSDT", "market": "perp", "side": "long", "margin_usdt": 100,
                        "leverage": 2, "stop": None, "target": None, "strategy": "t", "reason": "r"}]}
    stream = "\n".join(json.dumps(x) for x in (
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                      "input": {"command": "python3 trader-scanner/scan.py daily"}}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read",
                                                      "input": {"file_path": "/x/trader/pro/charts/BTC.png"}}]}},
        {"type": "result", "structured_output": ans, "num_turns": 4, "is_error": False}))
    rec = pro.run_session("test", runner=lambda cmd: stream)
    assert called == [] and rec["results"][0]["suggested"]
    assert [t["tool"] for t in rec["tools"]] == ["scanner", "looked at chart"]
    events = [json.loads(x)["kind"] for x in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert "suggestion" in events and "tool" in events
