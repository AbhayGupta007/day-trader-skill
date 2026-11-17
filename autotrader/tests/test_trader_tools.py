"""The trader's pattern tool, setup backtester, and the dashboard's tool-usage count."""

import numpy as np
import pytest

from autotrader.bot import pro
from autotrader.bot.patterns import detect_arrays
from autotrader.bot.setup_test import build, raw_signals, run_test, summarize
from autotrader.core import Bars
from autotrader.dashboard.server import tool_usage


def _bars(c, interval="4h"):
    c = np.asarray(c, float)
    n = len(c)
    t = np.arange(n, dtype=np.int64) * 14_400_000 + 1_600_000_000_000
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * 1.002
    l = np.minimum(o, c) * 0.998
    return Bars(t, o, h, l, c, np.ones(n), interval)


def _double_bottom():
    # fall to 90, bounce to 100, back to 90, then break above 100
    seg = [np.linspace(110, 90, 15), np.linspace(90, 100, 10), np.linspace(100, 90, 10),
           np.linspace(90, 104, 12), np.full(5, 104)]
    return np.concatenate(seg)


def test_patterns_find_double_bottom_and_structure():
    b = _bars(_double_bottom())
    d = detect_arrays(b.t, b.o, b.h, b.l, b.c, lookback=40)
    labels = [x["label"] for x in d["chart"]]
    assert "double bottom" in labels
    hit = next(x for x in d["chart"] if x["label"] == "double bottom")
    assert hit["side"] == "long" and hit["stop"] < hit["close"] < hit["target"]
    assert hit["status"] in ("still live", "target hit", "stopped out", "both hit")
    assert "trend" in d["structure"]


def test_breakout_trigger_and_side_filter():
    c = np.r_[np.full(30, 100.0), np.linspace(100, 120, 10), np.full(10, 120.0), np.linspace(120, 95, 10)]
    b = _bars(c)
    side, _, _ = raw_signals(b, "breakout:20")
    assert (side == 1).any() and (side == -1).any()
    s = build(b, "breakout:20", side="short", stop="pct:2", target="2R")
    assert (s.side >= 0).sum() == len(s.side) - (s.side < 0).sum() and not (s.side > 0).any()
    i = np.flatnonzero(s.side)[0]
    assert s.target_dist[i] == pytest.approx(2 * s.stop_dist[i])


def test_neutral_candle_needs_side():
    b = _bars(np.linspace(100, 110, 60))
    with pytest.raises(ValueError):
        build(b, "doji", side="both")
    with pytest.raises(ValueError):
        raw_signals(b, "nonsense")


def test_run_test_offline_with_given_bars(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    rng = np.random.default_rng(1)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1500)))
    b = _bars(c)
    r = run_test("BTC", "4h", "perp", "breakout:20", stop="atr:2", target="2R", bars=b, funding=None, nulls=10)
    assert r["trades"] > 10
    assert "expectancy_r" in r and "random_entries" in r and r["random_entries"]["runs"] == 10
    assert (tmp_path / "setup_tests.jsonl").exists()


def test_summarize_counts():
    class T:
        def __init__(self, r, side=1, ts=1_700_000_000_000):
            self.r, self.side, self.entry_t, self.entry_i, self.exit_i, self.reason = r, side, ts, 0, 3, "stop" if r < 0 else "target"
    b = _bars(np.linspace(100, 110, 50))
    s = summarize([T(2.0), T(-1.0), T(-1.0), T(2.0, -1)], b)
    assert s["trades"] == 4 and s["win_rate_pct"] == 50.0
    assert s["expectancy_r"] == pytest.approx(0.5)
    assert s["worst_losing_streak"] == 2
    assert s["by_side"]["short"]["trades"] == 1


def test_describe_tool_labels_new_tools():
    assert pro.describe_tool("Bash", {"command": "x -m autotrader.bot.patterns SOL --tf 4h"})[0] == "patterns"
    assert pro.describe_tool("Bash", {"command": "x -m autotrader.bot.setup_test SOL"})[0] == "backtest"
    assert pro.describe_tool("Read", {"file_path": "/a/autotrader/knowledge/05-chart-patterns.md"})[0] == "knowledge"
    assert any("autotrader.bot.setup_test" in a for a in pro.ALLOWED)
    assert any("autotrader.bot.patterns" in a for a in pro.ALLOWED)


def test_tool_usage_counts_sessions_and_chained_commands():
    sessions = [{"ts": 1, "tools": [{"tool": "quotes/clock + chart + analyst"}, {"tool": "looked at chart"}]},
                {"ts": 2, "tools": [{"tool": "chart"}, {"tool": "chart"}]},
                {"ts": 3, "tools": []}]
    u = tool_usage(sessions)
    by = {t["tool"]: t for t in u["tools"]}
    assert u["sessions"] == 3
    assert by["chart"]["sessions"] == 2 and by["chart"]["calls"] == 3 and by["chart"]["last"] == 2
    assert by["analyst"]["sessions"] == 1
    assert by["backtest"]["sessions"] == 0          # listed even when never used


# ---------------------------------------------------------------- demo = practice for live


class _TC:
    def __init__(self, mode):
        self.mode = mode

    def load_config(self):
        return {"mode": self.mode}


def test_practice_only_on_demo_with_trading_on():
    cfg = dict(pro.DEFAULTS)
    on = {"trading": True, "account": "demo"}
    assert pro.practice_on(cfg, on, _TC("demo"))
    assert not pro.practice_on(cfg, dict(on, trading=False), _TC("demo"))
    assert not pro.practice_on(cfg, dict(on, account="live"), _TC("demo"))
    assert not pro.practice_on(cfg, on, _TC("live"))
    assert not pro.practice_on(dict(cfg, practice=False), on, _TC("demo"))


def test_practice_text_has_no_quotas_and_no_system_trades():
    t = pro.PRACTICE
    assert "PRACTICE FOR LIVE" in t and '"test"' in t and "0.5-1%" in t
    assert "AT LEAST ONE" not in t and "the system will place" not in t
    assert not hasattr(pro, "fallback_trade") and not hasattr(pro, "explore_size")
    assert pro.SCHEMA["properties"]["actions"]["items"]["properties"]["intent"]["enum"] == ["conviction", "test"]


def test_risk_pct_of_a_trade():
    a = {"margin_usdt": 500, "leverage": 4, "stop": 98}          # 2,000 notional, stop 2% away -> 40 USDT
    assert pro.risk_pct(a, 100.0, 10_000) == 0.4
    assert pro.risk_pct(dict(a, stop=None), 100.0, 10_000) is None
    assert pro.risk_pct(a, None, 10_000) is None
