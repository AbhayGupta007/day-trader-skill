"""Usage-limit pause, crossing-only watch levels, log housekeeping and the tool tally."""

import json
from datetime import datetime

from autotrader.bot import pro, review
from autotrader.bot.skills import tc as load_tc

NOW = int(datetime(2026, 11, 13, 14, 0).timestamp() * 1000)          # 14:00 local time


def test_usage_limit_parsing():
    assert pro.usage_limit_reset("Error: tool failed", NOW) is None
    assert pro.usage_limit_reset("Claude AI usage limit reached|1794600000", NOW) == 1794600000 * 1000 + 60_000
    at = pro.usage_limit_reset("5-hour limit reached ∙ resets 3pm", NOW)
    assert datetime.fromtimestamp(at / 1000).strftime("%H:%M") == "15:01"
    at = pro.usage_limit_reset("You've hit your limit · resets 9am (Asia/Calcutta)", NOW)
    assert (at - NOW) / 3_600_000 > 18                                   # tomorrow morning
    assert pro.usage_limit_reset("rate limit", NOW, hits=1) == NOW + 30 * 60_000
    assert pro.usage_limit_reset("rate limit", NOW, hits=3) == NOW + 120 * 60_000
    assert pro.usage_limit_reset("rate limit", NOW, hits=9) == NOW + 240 * 60_000


def test_session_pauses_on_the_usage_limit_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    snap = {"spot": {}, "perp": {"positions": []}, "errors": [], "equity_usdt": 10_000}
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 70_000.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    from autotrader.bot import ledger
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    limit = json.dumps({"type": "result", "is_error": True, "result": "Claude AI usage limit reached|4102444800"})
    rec = pro.run_session("test", runner=lambda cmd: limit)
    assert rec.get("usage_limit")
    st = pro.load_state(tc)
    assert st["paused_until"] == 4102444800 * 1000 + 60_000
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == []          # nothing wakes Claude while paused
    assert review.due(tc) is None
    events = [json.loads(x) for x in open(tmp_path / "events.jsonl")]
    assert any(e["kind"] == "limit" for e in events) and not any(e["kind"] == "error" for e in events)
    st["paused_until"] = st["next_check_at"] = 1                         # the reset time has passed
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {}) == ["resumed after the Claude usage limit"]
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "ideas": [], "watch": [],
           "actions": []}
    pro.save_state(tc, st)
    pro.run_session("resumed", runner=lambda cmd: json.dumps({"structured_output": ans}))
    st = pro.load_state(tc)
    assert "paused_until" not in st and st["limit_hits"] == 0


def test_watch_fires_only_when_crossing():
    tc = load_tc()
    st = {"next_check_at": tc.now_ms() + 3_600_000, "watch": pro.with_refs(
        [{"symbol": "BTC", "above": 70_800, "below": None, "why": "short zone"}], {"BTCUSDT": 69_400.0})}
    assert st["watch"][0]["ref"] == 69_400.0
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {"BTCUSDT": 70_000}) == []
    assert "crossed above" in pro.triggers(st, pro.DEFAULTS, tc, None, {"BTCUSDT": 70_900})[0]
    # Claude keeps the same level while the price is already above it: no repeat wake-ups
    st["watch"] = pro.with_refs(st["watch"], {"BTCUSDT": 70_900.0})
    assert pro.triggers(st, pro.DEFAULTS, tc, None, {"BTCUSDT": 71_000}) == []


def test_tail_and_rotation(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    p = tmp_path / "events.jsonl"
    with open(p, "w") as fh:
        for i in range(20_000):
            fh.write(json.dumps({"i": i, "pad": "x" * 300}) + "\n")
    assert [x["i"] for x in pro.tail_jsonl(str(p), 3)] == [19_997, 19_998, 19_999]
    assert pro.tail_jsonl(str(tmp_path / "missing.jsonl"), 5) == []
    monkeypatch.setitem(pro.ROTATE, "events.jsonl", (1_000_000, 1000))
    moved = pro.rotate_logs(tc)
    assert moved and sum(1 for _ in open(p)) == 1000
    arch = list((tmp_path / "archive").iterdir())
    assert len(arch) == 1 and sum(1 for _ in open(arch[0])) == 19_000          # archived, not deleted
    assert pro.rotate_logs(tc) == []


def test_tool_tally(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    pro.tally_tools(tc, [{"tool": "chart + patterns"}, {"tool": "chart"}], 5)
    d = pro.tally_tools(tc, [{"tool": "backtest"}], 9)
    assert d["sessions"] == 2 and d["tools"]["chart"] == {"calls": 2, "sessions": 1, "last": 5}
    from autotrader.dashboard.server import tool_usage_tally
    u = {t["tool"]: t for t in tool_usage_tally(tc, str(tmp_path))["tools"]}
    assert u["backtest"]["sessions"] == 1 and u["knowledge"]["sessions"] == 0
