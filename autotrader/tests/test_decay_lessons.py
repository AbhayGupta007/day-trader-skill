"""The decay monitor for Claude's live strategies, and lessons that need trade evidence."""
import json
import os

import pytest

from autotrader.bot import decay, lessons, pro, runner, strategies
from autotrader.tests.test_strategies import GOOD, _fake_backtest, write

BT = {"avg_r": 0.2, "std_r": 1.0, "trades": 200}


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


# ---------------------------------------------------------------- assess (pure)

def test_too_early_to_judge():
    h = decay.assess(BT, [-1.0] * 5)
    assert h["state"] == "learning" and h["size_factor"] == 1.0


def test_in_line_reduced_and_paused():
    assert decay.assess(BT, [0.3, -1, 1.5, 0.2, -1, 2, 0.1, -1, 1.2, 0.4])["state"] == "ok"
    reduced = decay.assess(BT, [-0.5] * 12)                 # z = (-0.5-0.2)/(1/sqrt12) = -2.4
    assert reduced["state"] == "reduced" and reduced["size_factor"] == 0.5
    paused = decay.assess(BT, [-0.8] * 12)                  # z = -3.5 (drawdown 9.6R also over the limit)
    assert paused["state"] == "paused" and paused["size_factor"] == 0.0


def test_recovery_needs_a_margin_and_pause_sticks():
    prev = {"state": "reduced"}
    assert decay.assess(BT, [-0.1] * 12, prev)["state"] == "reduced"      # z -1.04: not recovered yet
    assert decay.assess(BT, [0.0] * 12, prev)["state"] == "ok"            # z -0.69
    assert decay.assess(BT, [1.0] * 30, {"state": "paused", "reason": "x"})["state"] == "paused"


def test_deep_fast_loss_pauses_at_any_count():
    h = decay.assess(BT, [-1.0] * 8 + [-0.5])
    assert h["state"] == "paused" and "drawdown" in h["reason"]


# ---------------------------------------------------------------- the monitor on real files

def _outcomes(tc, name, rs, start=10**12):
    folder = os.path.join(pro.pdir(tc), runner.FOLDER)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "outcomes.jsonl"), "w") as fh:
        for k, r in enumerate(rs):
            fh.write(json.dumps({"id": f"BTCUSDT-perp-{start + k}", "symbol": "BTCUSDT", "side": "long",
                                 "setup_type": name, "how": "stop", "r": r, "win": r > 0, "pnl_usdt": r * 10,
                                 "opened": start + k, "closed": start + k + 1}) + "\n")


def test_check_pauses_wakes_claude_and_redeploy_clears(tc, monkeypatch):
    write(tc, "seventh_bar", GOOD)
    _fake_backtest(tc, "seventh_bar")
    reg = strategies.registry(tc)
    reg["seventh_bar"]["backtest"]["result"] = {"total": BT}
    strategies.save_registry(tc, reg)
    strategies.deploy(tc, "seventh_bar", 0.2, "passes the gate on BTC")
    events = []
    _outcomes(tc, "seventh_bar", [-0.8] * 12, start=strategies.registry(tc)["seventh_bar"]["deployed_at"])
    h = decay.check(tc, lambda k, t: events.append(t))
    assert h["seventh_bar"]["state"] == "paused" and strategies.live_strategies(tc) == []
    assert "decay monitor" in pro.load_state(tc)["wake_reason"] and events
    assert "decay monitor paused" in strategies.deploy(tc, "seventh_bar", 0.2, "same file again please")["why"]
    later = strategies.registry(tc)["seventh_bar"]["deployed_at"] + 3_600_000
    monkeypatch.setattr(tc, "now_ms", lambda now=None: later)
    strategies.set_owner_pause(tc, "seventh_bar", False)                         # the owner overrides, an hour later
    assert [n for n, _, _ in strategies.live_strategies(tc)] == ["seventh_bar"]
    assert decay.check(tc)["seventh_bar"]["state"] == "learning"                 # old losses no longer count
    open(strategies.path_of(tc, "seventh_bar"), "a").write("\n# changed\n")
    _fake_backtest(tc, "seventh_bar")
    strategies.deploy(tc, "seventh_bar", 0.2, "fixed and backtested again")
    assert "health" not in strategies.registry(tc)["seventh_bar"]                # judged afresh


def test_runner_trades_half_size_when_reduced(tc, monkeypatch):
    write(tc, "seventh_bar", GOOD)
    _fake_backtest(tc, "seventh_bar")
    strategies.deploy(tc, "seventh_bar", 0.2, "passes the gate on BTC")
    reg = strategies.registry(tc)
    reg["seventh_bar"]["health"] = {"state": "reduced", "size_factor": 0.5, "reason": "x"}
    strategies.save_registry(tc, reg)
    monkeypatch.setattr(decay, "check", lambda *a, **k: {"seventh_bar": {"state": "reduced", "size_factor": 0.5}})
    sent = []
    pro.set_permission(tc, trading=True)
    monkeypatch.setattr("autotrader.bot.pro_exec.snapshot", lambda *a, **k: {
        "equity_usdt": 10_000, "perp": {"positions": [], "unrealized_pnl": 0}, "spot": {"holdings": []}})
    monkeypatch.setattr(tc, "price", lambda *a, **k: 100.0)
    monkeypatch.setattr(runner.Runner, "positions", lambda self: {})
    monkeypatch.setattr(runner, "execute", lambda a: sent.append(a) or {"ok": True, "did": "done"})
    sig = {"BTCUSDT": {"side": "long", "stop": 99.0, "target": 102.0, "why": "t", "close": 100.0, "bar_t": 0}}
    monkeypatch.setattr(runner.Runner, "signals", lambda self, *a: {"ok": True, "signals": sig})
    st = runner.Runner(tc, lambda k, t: None).step(10_000, True, now=10 * 3_600_000)
    assert st["open"]["BTCUSDT"]["risk_pct"] == 0.1                              # 0.2% halved
    qty = sent[0]["margin_usdt"] * sent[0]["leverage"] / 100
    assert abs(qty * (1 + 100 * runner.ROUND_TRIP_COST) - 10.0) < 0.05        # loses 10 USDT (0.1%) at the stop


# ---------------------------------------------------------------- lessons with evidence

def test_status_rules():
    assert lessons.status_of(["a", "b"], []) == "hypothesis"
    assert lessons.status_of(["a", "b", "c"], ["x"]) == "established"
    assert lessons.status_of(["a", "b", "c"], ["x", "y"]) == "hypothesis"          # not twice as many for
    assert lessons.status_of(["a"], ["x", "y", "z"]) == "disproved"


def test_invented_evidence_is_dropped():
    l = lessons.make("tight stops get wicked", ["t1", "t2", "fake"], ["t3"], ids={"t1", "t2", "t3"})
    assert l["supports"] == ["t1", "t2"] and l["dropped_ids"] == 1 and l["status"] == "hypothesis"


def test_old_lessons_become_hypotheses_and_prompt_separates_them(tc):
    old = [{"ts": 1, "lesson": "short only when 4h is down", "from": "review"}]
    got = lessons.refresh(tc, old)
    assert got[0]["status"] == "hypothesis" and got[0]["supports"] == []
    est = lessons.make("stack less", ["a", "b", "c"], [], now=2)
    txt = lessons.prompt_text([est] + got)
    assert txt.index("Established") < txt.index("stack less") < txt.index("Unproven") < txt.index("short only")
    assert "never by themselves a reason to skip" in txt


def test_review_keeps_evidence_and_archives_disproved_lessons(tc, monkeypatch):
    from autotrader.bot import review
    monkeypatch.setattr(lessons, "valid_ids", lambda tc: {"a", "b", "c", "x", "y", "z"})
    st = {"lessons": [{"ts": 1, "lesson": "old one"}]}
    ans = {"playbook": "pb", "setups": [], "lessons": [
        {"text": "backed", "supports": ["a", "b", "c"], "contradicts": []},
        {"text": "wrong", "supports": [], "contradicts": ["x", "y", "z"]},
        {"text": "new idea", "supports": ["a", "made-up"], "contradicts": []}]}
    review.apply(tc, st, ans, 5, 10)
    assert [(l["lesson"], l["status"]) for l in st["lessons"]] == [("backed", "established"), ("new idea", "hypothesis")]
    archived = [json.loads(x)["lesson"] for x in open(os.path.join(pro.pdir(tc), "lessons_archive.jsonl"))]
    assert "old one" in archived and "wrong" in archived
