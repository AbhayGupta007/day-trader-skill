"""The pre-trade check, research findings in every session, the honest tool panel, and account-read retries."""

import json

import numpy as np
import pytest

from autotrader.bot import ledger, pretrade, pro, pro_exec


def test_plan_math():
    p = pretrade.plan("short", 100.0, 102.0, 94.0, "perp", risk_pct=0.5, equity=10_000)
    assert p["problems"] == [] and p["rr"] == 3.0
    assert p["rr_after_costs"] < 3.0 and 20 < p["breakeven_win_rate_pct"] < 30
    assert p["loss_at_stop_usdt"] == 50.0
    assert p["leverage"] * p["margin_usdt"] == pytest.approx(p["notional_usdt"], rel=1e-3)
    assert p["risk_pct_dist"] < 0.8 * p["liquidation_pct_away"]                  # stop well before liquidation
    bad = pretrade.plan("long", 100.0, 101.0, 110.0)
    assert "wrong side" in bad["problems"][0] and "rr" not in bad
    thin = pretrade.plan("long", 100.0, 99.0, 100.5)
    assert any("only" in x for x in thin["problems"])                             # reward under the risk after costs


def test_odds_counts_first_touch():
    c = np.array([100.0, 100, 100, 100])
    h = np.array([100.0, 106, 100, 100])                                          # bar 1 reaches +6% first
    l = np.array([100.0, 99, 97, 100])
    o = pretrade.odds(h, l, c, risk_d=0.02, rew_d=0.05, side="long", horizon=3)
    assert o["target_first_pct"] > 0 and o["starts"] == 3
    o2 = pretrade.odds(h, l, c, risk_d=0.005, rew_d=0.05, side="long", horizon=3)  # stop 0.5%: hit in the same bar
    assert o2["target_first_pct"] == 0.0                                           # ties count as the stop


def test_entry_state():
    lim = pretrade.entry_state("short", 101.0, 100.0, [99, 100], [100])
    assert lim["how"].startswith("limit") and "closed_beyond_entry_1h" not in lim
    brk = pretrade.entry_state("long", 101.0, 100.8, [99, 101.5, 100.8], [99, 100.8])   # breakout entry above price
    assert "above the price" in brk["how"] and brk["closed_beyond_entry_1h"] == "1 bars ago"
    assert brk["closed_beyond_entry_4h"].startswith("no")


def test_knowledge_sections_and_cards():
    k = pretrade.knowledge("pullback")
    assert any(x.startswith("06-strategies.md adx_pullback") for x in k)
    assert any(x.startswith("research card adx_pullback") for x in k)
    assert pretrade.knowledge("news")[0].startswith("07-crypto.md")


def test_pretrade_is_a_claude_tool_and_required_before_trades():
    assert any("autotrader.bot.pretrade" in a for a in pro.ALLOWED)
    assert pro.describe_tool("Bash", {"command": "x -m autotrader.bot.pretrade ETH short"})[0] == "pre-trade check"
    assert "Before placing ANY new trade" in pro.SYSTEM


def test_findings_reach_every_session(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = pro.load_tc()
    monkeypatch.setattr(pro, "snapshot", lambda: {"spot": {}, "perp": {"positions": []}, "errors": [],
                                                   "equity_usdt": 1e4})
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 1.0)
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    seen = {}
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "ideas": [], "watch": [],
           "actions": [], "open_reviews": []}
    pro.run_session("t", runner=lambda cmd: seen.setdefault("p", cmd[-1]) and json.dumps({"structured_output": ans}))
    assert "What the research measured" in seen["p"] and "random entries lose" in seen["p"]


def test_tool_panel_marks_auto_fed_and_pretrade_parts(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.dashboard.server import tool_usage_tally
    u = {t["tool"]: t for t in tool_usage_tally(pro.load_tc(), str(tmp_path))["tools"]}
    assert u["scanner"]["auto"] and u["news"]["auto"] and u["whales"]["auto"] and u["track record"]["auto"]
    assert u["exit plan"]["inside"] == "pre-trade check" and u["time machine"]["inside"] == "pre-trade check"


def test_snapshot_retries_a_failed_part(monkeypatch):
    calls = []

    def once():
        calls.append(1)
        bad = len(calls) < 3
        return {"errors": ["perp: The read operation timed out"] if bad else [], "equity_usdt": 4993 if bad else 9998}
    monkeypatch.setattr(pro_exec, "_snapshot_once", once)
    monkeypatch.setattr(pro_exec.time, "sleep", lambda s: None)
    assert pro_exec.snapshot()["equity_usdt"] == 9998 and len(calls) == 3
