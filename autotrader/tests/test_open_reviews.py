"""Every open position and resting order gets a decision each session; time limits wake Claude."""

import json

from autotrader.bot import ledger, pending, pro
from autotrader.bot.skills import tc as load_tc

H = 3_600_000
SNAP = {"equity_usdt": 10_000, "errors": [], "spot": {"holdings": [], "open_orders": []},
        "perp": {"positions": [{"symbol": "ETHUSDT", "side": "short", "qty": 1, "entry": 2000.0, "mark": 1950.0,
                                "pnl_usdt": 50.0}],
                 "stops_and_targets": [{"symbol": "ETHUSDT", "type": "STOP_MARKET", "trigger": "2050"}]}}


def _setup(tmp_path, monkeypatch, now):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    (tmp_path / "trades.jsonl").write_text(json.dumps({
        "id": "ETHUSDT-perp-1000", "ts": now - 30 * H, "symbol": "ETHUSDT", "market": "perp", "side": "short",
        "intent": "test", "setup_type": "pullback", "setup": "short the bounce", "reason": "downtrend, crowded longs",
        "stop": 2050, "target": 1900, "probability": 0.4, "time_limit_hours": 24}) + "\n")
    pending._save(tc, [{"cid": "pro-lim-1", "symbol": "SOLUSDT", "side": "long", "price": 75.0, "stop": 72,
                        "target": 82, "leverage": 3, "qty": "4", "placed_at": now - 2 * H, "expires_at": now + 2 * H,
                        "filled_qty": 0, "protected": False,
                        "action": {"intent": "test", "strategy": "dip buy", "reason": "support", "time_limit_hours": 12}}])
    return tc


def test_open_book_has_the_plan_and_flags_overdue(tmp_path, monkeypatch):
    now = 100 * H
    tc = _setup(tmp_path, monkeypatch, now)
    st = pro.load_state(tc)
    book = pro.open_book(tc, SNAP, st, now)
    pos = next(b for b in book if b["kind"] == "position")
    assert pos["why_opened"] == "downtrend, crowded longs" and pos["age_hours"] == 30 and pos["overdue"]
    assert pos["stop_now"] == "2050" and pos["intent"] == "test"
    order = next(b for b in book if b["kind"] == "order")
    assert order["why_placed"] == "support" and order["expires_in_minutes"] == 120
    assert pro.deadlines(book) == {"ETHUSDT-perp-1000": now - 6 * H}


def test_reviews_are_recorded_and_problems_found(tmp_path, monkeypatch):
    now = 100 * H
    tc = _setup(tmp_path, monkeypatch, now)
    st = pro.load_state(tc)
    book = pro.open_book(tc, SNAP, st, now)
    reviews = [{"kind": "position", "symbol": "ETH", "decision": "keep", "idea_still_valid": True,
                "new_time_limit_hours": 12, "note": "trend intact, give it 12h more"}]
    probs = pro.record_reviews(tc, st, book, reviews, [], [], now)
    assert probs == ["Claude did not review the open SOLUSDT order"]
    assert st["deadline_override"]["ETHUSDT-perp-1000"] == now + 12 * H                # extended
    assert not pro.open_book(tc, SNAP, st, now)[0]["overdue"]
    row = json.loads((tmp_path / "position_reviews.jsonl").read_text().splitlines()[0])
    assert row["ref"] == "ETHUSDT-perp-1000" and row["pnl_usdt"] == 50.0 and row["overdue"]
    reviews = [{"kind": "position", "symbol": "ETHUSDT", "decision": "close", "idea_still_valid": False,
                "new_time_limit_hours": None, "note": "broken"},
               {"kind": "order", "symbol": "SOLUSDT", "decision": "close", "idea_still_valid": False,
                "new_time_limit_hours": None, "note": "no longer wanted"}]
    probs = pro.record_reviews(tc, st, book, reviews, [{"type": "cancel", "symbol": "SOLUSDT"}], [{"ok": True}], now)
    assert probs == ["Claude decided to close the ETHUSDT position but sent no close action"]


def test_time_limit_wakes_claude_once(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    now = tc.now_ms()
    st = {"next_check_at": now + 10 * H, "deadlines": {"ETHUSDT-perp-1": now - 1000, "SOLUSDT-perp-2": now + H}}
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == ["the ETHUSDT trade passed the time limit you set for it"]
    st["deadlines_fired"] = pro.due_deadlines(st, now)
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == []
    st["deadlines"]["ETHUSDT-perp-1"] = now - 500                                          # extended, passed again
    assert len(pro.triggers(st, pro.DEFAULTS, tc, None, {})) == 1


def test_session_asks_for_and_stores_reviews(tmp_path, monkeypatch):
    now_real = load_tc().now_ms()
    tc = _setup(tmp_path, monkeypatch, now_real)
    monkeypatch.setattr(pro, "snapshot", lambda: SNAP)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 1950.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    done = []
    monkeypatch.setattr(pro, "execute", lambda a: done.append((a["type"], a["symbol"])) or {"ok": True, "did": "x"})
    pro.set_permission(tc, trading=True)
    base = {"market": "perp", "side": None, "margin_usdt": None, "leverage": None, "stop": None, "target": None,
            "strategy": "", "reason": "r", "intent": "conviction", "setup_type": "other", "order_type": "market",
            "limit_price": None, "expires_minutes": None, "time_limit_hours": None}
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "watch": [], "ideas": [],
           "open_reviews": [{"kind": "position", "symbol": "ETHUSDT", "decision": "close", "idea_still_valid": False,
                             "new_time_limit_hours": None, "note": "overdue and stalled"},
                            {"kind": "order", "symbol": "SOLUSDT", "decision": "keep", "idea_still_valid": True,
                             "new_time_limit_hours": None, "note": "support still there"}],
           "actions": [dict(base, type="close", symbol="ETHUSDT")]}
    seen = {}

    def runner(cmd):
        seen["p"], seen["sys"] = cmd[-1], cmd[cmd.index("--system-prompt") + 1]
        return json.dumps({"structured_output": ans})
    rec = pro.run_session("t", runner=runner)
    assert "downtrend, crowded longs" in seen["p"] and "why_placed" in seen["p"]          # the plans are shown
    assert "open_reviews" in seen["sys"] and "time_limit_hours" in seen["sys"]
    assert rec["practice"] and pro.LESSONS_PRACTICE_NOTE in seen["p"]          # lessons filter conviction trades only
    assert done == [("close", "ETHUSDT")] and rec["review_problems"] == []
    assert len((tmp_path / "position_reviews.jsonl").read_text().splitlines()) == 2
    assert "Open trades and orders: decisions" in (tmp_path / "last_report.md").read_text()
    assert "open_reviews" in pro.SCHEMA["required"]


def test_idea_skip_reasons_must_match_taken():
    ok = [{"symbol": "ETHUSDT", "side": "short", "taken": True, "skip_reason": "taken"},
          {"symbol": "SOLUSDT", "side": "long", "taken": False, "skip_reason": "reward_risk_below_1_5"}]
    assert pro.idea_problems(ok) == []
    bad = [{"symbol": "ETHUSDT", "side": "short", "taken": True, "skip_reason": "no_real_level"},
           {"symbol": "SOLUSDT", "side": "long", "taken": False, "skip_reason": "taken"}]
    assert len(pro.idea_problems(bad)) == 2
    assert "waiting" not in " ".join(pro.SKIP_REASONS)            # waiting for a price is a limit order, not a skip


def test_working_now_counts_positions_and_resting_orders(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot import pending
    from autotrader.bot.skills import tc as load_tc
    monkeypatch.setattr(pending, "load", lambda tc: [{"symbol": "ETHUSDT"}])
    snap = {"perp": {"positions": [{"symbol": "XRPUSDT"}]}, "spot": {"holdings": [{"value_usdt": 3}]}}
    assert pro.working_now(snap, load_tc()) == (1, 1)
