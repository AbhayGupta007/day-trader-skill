"""Claude's self-review: when it runs, what it changes, and that trading sessions read the playbook."""

import json

from autotrader.bot import ledger, pro, review
from autotrader.bot.skills import tc as load_tc

CFG = dict(pro.DEFAULTS)
DAY = 86_400_000


def test_review_due_rules():
    now = 100 * DAY
    assert review._due({}, CFG, 3, now) is None                                      # too few trades
    assert review._due({}, CFG, 5, now).startswith("weekly")                         # never reviewed, 5 trades
    st = {"last_review_at": now - 2 * DAY, "review_closed_at": 5}
    assert review._due(st, CFG, 12, now) is None                                     # reviewed 2 days ago
    assert review._due(st, CFG, 25, now).startswith("20 new")                        # 20 new trades: right away
    assert review._due(dict(st, last_review_at=now - 8 * DAY), CFG, 10, now).startswith("weekly")


ANS = {"playbook": "# Playbook\n- Trade breakdown shorts when BTC is down.",
       "lessons": [{"text": "Short resistance, not the middle of the range.", "supports": ["XRPUSDT-perp-1"],
                    "contradicts": []},
                   {"text": "Let winners reach the target.", "supports": [], "contradicts": []}],
       "setups": [{"setup_type": "breakdown", "verdict": "conviction", "conditions": "BTC down",
                   "evidence": "9 trades +0.6R"},
                  {"setup_type": "reversal", "verdict": "drop", "conditions": "any", "evidence": "7 trades -0.5R"}],
       "trade_notes": [{"id": "XRPUSDT-perp-1", "verdict": "bad_luck", "note": "sound short, stopped by a wick"}],
       "calibration": "My 45% calls hit 33%: subtract 10 points.",
       "summary": "Shorts in the downtrend paid; bounce longs did not."}


def _outcome(i):
    return {"id": f"XRPUSDT-perp-{i}", "symbol": "XRPUSDT", "market": "perp", "side": "short", "intent": "explore",
            "setup_type": "breakdown", "how": "target", "r": 1.5, "pnl_usdt": 75, "win": True, "probability": 0.45,
            "hours": 3, "closed": i, "market_label": "BTC down, coin 4h down"}


def test_review_runs_and_rewrites_playbook_and_lessons(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    with open(tmp_path / "outcomes.jsonl", "w") as fh:
        for i in range(6):
            fh.write(json.dumps(_outcome(i)) + "\n")
    st = pro.load_state(tc)
    st["lessons"] = [{"ts": 1, "lesson": "old lesson A"}, {"ts": 2, "lesson": "old lesson B"}]
    pro.save_state(tc, st)
    seen = {}

    def runner(cmd):
        seen["cmd"] = cmd
        return json.dumps({"structured_output": ANS, "num_turns": 9})

    rec = review.run_review("test", runner=runner)
    assert not rec["errors"]
    prompt = seen["cmd"][-1]
    assert "XRPUSDT-perp-5" in prompt and "old lesson A" in prompt and "BTC down, coin 4h down" in prompt
    assert "Write" not in " ".join(seen["cmd"]) and "pro_exec" not in " ".join(seen["cmd"])   # a review cannot trade
    assert "breakdown shorts" in (tmp_path / "playbook.md").read_text()
    st = pro.load_state(tc)
    assert [l["lesson"] for l in st["lessons"]] == [x["text"] for x in ANS["lessons"]]
    assert all(l["status"] == "hypothesis" for l in st["lessons"])           # 0-1 supporting trades: unproven
    assert st["review_closed_at"] == 6 and st["setup_verdicts"][1]["verdict"] == "drop"
    archived = [json.loads(x)["lesson"] for x in open(tmp_path / "lessons_archive.jsonl")]
    assert archived == ["old lesson A", "old lesson B"]                               # nothing is lost
    assert (tmp_path / "last_review.md").exists() and "bad_luck" in (tmp_path / "last_review.md").read_text()
    assert review.due(tc) is None                                                      # just reviewed


def test_failed_review_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    st = pro.load_state(tc)
    st["lessons"] = [{"ts": 1, "lesson": "keep me"}]
    pro.save_state(tc, st)
    rec = review.run_review("test", runner=lambda cmd: "not json")
    assert rec["errors"]
    st = pro.load_state(tc)
    assert st["lessons"][0]["lesson"] == "keep me" and st.get("last_review_attempt_at")
    assert not (tmp_path / "playbook.md").exists()


def test_trading_session_reads_playbook_and_verdicts(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    (tmp_path / "playbook.md").write_text("# Playbook\nONLY-SHORT-BREAKDOWNS-IN-DOWNTRENDS\n")
    st = pro.load_state(tc)
    st["setup_verdicts"] = ANS["setups"]
    pro.save_state(tc, st)
    snap = {"spot": {}, "perp": {"positions": []}, "errors": [], "equity_usdt": 10_000}
    monkeypatch.setattr(pro, "snapshot", lambda: snap)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 70_000.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    pro.set_permission(tc, trading=False)
    seen = {}
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "ideas": [], "watch": [],
           "actions": []}
    pro.run_session("test", runner=lambda cmd: seen.setdefault("p", cmd[-1]) and json.dumps({"structured_output": ans}))
    assert "ONLY-SHORT-BREAKDOWNS-IN-DOWNTRENDS" in seen["p"] and '"verdict": "drop"' in seen["p"]
    assert "reversal" in seen["p"] and "Your playbook" in seen["p"]


def test_review_without_claude_reports_it_and_changes_nothing(tmp_path, monkeypatch):
    """The real path (no test runner) must check for the claude CLI itself and fail cleanly."""
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    monkeypatch.setattr(review.shutil, "which", lambda name: None)
    rec = review.run_review("test")
    assert any("claude CLI not found" in e for e in rec["errors"])
    assert not (tmp_path / "playbook.md").exists()


def test_review_is_told_lessons_must_not_forbid_test_trades():
    from autotrader.bot import review
    assert "lessons must not forbid test trades" in review.SYSTEM
