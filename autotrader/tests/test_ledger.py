"""The trade ledger: matching Binance fills to Claude's trades, and the scorecard."""

import pytest

from autotrader.bot import ledger, pro


def F(t, side, price, qty, com=0.0, realized=None):
    return {"time": t, "side": side, "price": price, "qty": qty, "commission": com, "realized": realized}


def test_perp_short_hits_target():
    tr = {"ts": 1000, "symbol": "BTCUSDT", "market": "perp", "side": "short", "stop": 71900, "target": 66000,
          "intent": "explore", "setup_type": "breakdown", "probability": 0.45}
    fills = [F(500, "BUY", 69000, 1, realized=0),                     # an older, unrelated fill
             F(1000, "SELL", 69400, 0.02, com=0.7, realized=0.0),
             F(9_000_000, "BUY", 66000, 0.02, com=0.66, realized=68.0)]
    o = ledger.match(tr, fills, funding=-0.5)
    assert o["how"] == "target" and o["win"]
    assert o["pnl_usdt"] == pytest.approx(68.0 - 1.36 - 0.5)
    assert o["r"] == pytest.approx(o["pnl_usdt"] / (0.02 * 2500), rel=1e-3)
    assert o["entry"] == 69400 and o["exit"] == 66000 and o["intent"] == "test"   # old label counts as test


def test_spot_long_hits_stop_with_base_fee_dust():
    tr = {"ts": 0, "symbol": "SOLUSDT", "market": "spot", "side": "long", "stop": 76, "target": 90}
    fills = [F(10, "BUY", 80, 1.0, com=0.08), F(50, "SELL", 75.9, 0.999, com=0.076)]
    o = ledger.match(tr, fills)
    assert o["how"] == "stop" and not o["win"]
    assert o["pnl_usdt"] == pytest.approx((75.9 - 80) * 0.999 - 0.156)
    assert o["r"] == pytest.approx(o["pnl_usdt"] / 4.0, rel=1e-3)


def test_still_open_and_early_close():
    tr = {"ts": 0, "symbol": "ETHUSDT", "market": "perp", "side": "long", "stop": 1900, "target": 2100}
    assert ledger.match(tr, [F(1, "BUY", 2000, 1, realized=0)]) is None
    o = ledger.match(tr, [F(1, "BUY", 2000, 1, realized=0), F(2, "SELL", 2030, 0.5, realized=15),
                          F(3, "SELL", 2040, 0.5, realized=20)])
    assert o["how"] == "closed early" and o["pnl_usdt"] == pytest.approx(35) and o["exit"] == pytest.approx(2035)


def test_scorecard_groups_and_calibration():
    def O(intent, st, how, r, p):
        return {"id": f"{intent}{st}{how}{r}", "symbol": "BTCUSDT", "side": "long", "intent": intent, "setup_type": st,
                "how": how, "r": r, "pnl_usdt": 10 * r, "win": r > 0, "probability": p, "hours": 1, "closed": 1}
    outs = [O("explore", "breakout", "target", 2.0, 0.5), O("explore", "breakout", "stop", -1.0, 0.5),
            O("conviction", "pullback", "stop", -1.0, 0.55), O("conviction", "pullback", "target", 1.5, 0.2)]
    sc = ledger.scorecard(outs, open_trades=2)
    assert sc["closed"] == 4 and sc["open"] == 2
    assert sc["by_intent"]["test"]["trades"] == 2 and sc["by_intent"]["test"]["avg_r"] == 0.5
    assert sc["by_setup_type"]["pullback"]["win_rate_pct"] == 50
    cal = {c["you_said"]: c for c in sc["calibration"]}
    assert cal["45-60%"]["trades"] == 3 and cal["45-60%"]["target_hit_pct"] == 33
    assert "4 finished trades" in ledger.render(sc)


def test_ledger_tool_is_allowed_and_labelled():
    assert pro.describe_tool("Bash", {"command": "x -m autotrader.bot.ledger --trades 5"})[0] == "track record"
    assert any(a.endswith("autotrader.bot.ledger)") for a in pro.ALLOWED)
    assert "setup_type" in pro.SCHEMA["properties"]["actions"]["items"]["required"]


def test_concurrent_updates_record_each_close_once(tmp_path, monkeypatch):
    """A Claude session and the engine both running ledger.update at the same moment."""
    import json
    import threading
    import time
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot import pro_exec
    from autotrader.bot.skills import tc as load_tc
    tc = load_tc()
    (tmp_path / "trades.jsonl").write_text(json.dumps({"id": "ETHUSDT-perp-1000", "ts": 1000, "symbol": "ETHUSDT",
                                                       "market": "perp", "side": "short", "stop": 2100}) + "\n")
    monkeypatch.setattr(pro_exec, "clients", lambda: (None, None, None))

    def slow_fills(fu, sym, start, now):
        time.sleep(0.2)                                    # both threads are inside update at the same time
        return [F(1000, "SELL", 2000, 1, realized=0), F(2000, "BUY", 1950, 1, realized=50)]
    monkeypatch.setattr(ledger, "_fills_perp", slow_fills)
    monkeypatch.setattr(ledger, "_funding_perp", lambda fu, sym, a, b: 0.0)
    ts = [threading.Thread(target=ledger.update, args=(tc,)) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len((tmp_path / "outcomes.jsonl").read_text().splitlines()) == 1
    # an old file with duplicates is read once per trade
    with open(tmp_path / "outcomes.jsonl", "a") as fh:
        fh.write((tmp_path / "outcomes.jsonl").read_text())
    assert len(ledger.read_outcomes(tc)) == 1 and ledger.load_scorecard(tc)["closed"] == 1


def test_closed_by_owner_or_claude():
    o = {"symbol": "ETHUSDT", "how": "closed early", "closed": 1_000_000}
    closes = [{"ts": 1_100_000, "symbol": "ETHUSDT", "by": "owner (emergency stop)"}]
    assert ledger.closed_by(dict(o), closes)["how"] == "closed by owner (emergency stop)"
    assert ledger.closed_by(dict(o), [dict(closes[0], by="claude")])["how"] == "closed by Claude"
    assert ledger.closed_by(dict(o), [dict(closes[0], ts=9_000_000)])["how"] == "closed early"   # too far apart
    assert ledger.closed_by(dict(o, how="stop"), closes)["how"] == "stop"
    # a close sent a few ticks before a tight stop is Claude's close, not the stop
    near = dict(o, how="stop", stop=1813, exit=1806.17)
    assert ledger.closed_by(dict(near), [dict(closes[0], by="claude")])["how"] == "closed by Claude"
    assert ledger.closed_by(dict(near, exit=1813.5), [dict(closes[0], by="claude")])["how"] == "stop"


def test_finished_trade_carries_its_management_history(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot import pro_exec
    from autotrader.bot.skills import tc as load_tc
    tc = load_tc()
    (tmp_path / "trades.jsonl").write_text(json.dumps({"id": "ETHUSDT-perp-1000", "ts": 1000, "symbol": "ETHUSDT",
                                                       "market": "perp", "side": "short", "stop": 2100,
                                                       "time_limit_hours": 24}) + "\n")
    (tmp_path / "position_reviews.jsonl").write_text("".join(json.dumps(
        {"ts": t, "ref": "ETHUSDT-perp-1000", "decision": d, "idea_still_valid": True, "note": n, "pnl_usdt": p,
         "age_hours": a, "overdue": False}) + "\n" for t, d, n, p, a in
        [(1500, "keep", "on track", 10, 1), (1800, "adjust", "stop to breakeven", 30, 2)]))
    monkeypatch.setattr(pro_exec, "clients", lambda: (None, None, None))
    monkeypatch.setattr(ledger, "_fills_perp", lambda fu, s, a, b: [F(1000, "SELL", 2000, 1, realized=0),
                                                                      F(2000, "BUY", 1950, 1, realized=50)])
    monkeypatch.setattr(ledger, "_funding_perp", lambda fu, s, a, b: 0.0)
    o = ledger.update(tc)[0]
    assert o["time_limit_hours"] == 24 and [m["decision"] for m in o["management"]] == ["keep", "adjust"]


def test_exit_at_a_moved_stop_is_a_trailed_stop_not_closed_early():
    o = {"symbol": "ETHUSDT", "market": "perp", "side": "short", "how": "closed early", "exit": 1776.4,
         "closed": 2_000_000, "entry": 1815.0}
    journal = [{"ts": 1_100_000, "actions": [{"type": "modify", "symbol": "ETHUSDT", "market": "perp", "stop": 1803}],
                "results": [{"ok": True}]},
               {"ts": 1_500_000, "actions": [{"type": "modify", "symbol": "ETHUSDT", "market": "perp", "stop": 1776}],
                "results": [{"ok": True}]},
               {"ts": 1_600_000, "actions": [{"type": "modify", "symbol": "ETHUSDT", "market": "perp", "stop": 1760}],
                "results": [{"ok": False}]}]                                    # a refused move does not count
    out = ledger.trailed(o, journal, 1_000_000)
    assert out["how"] == "trailed stop" and out["final_stop"] == 1776
    assert ledger.trailed(dict(o, exit=1760.0), journal, 1_000_000)["how"] == "closed early"   # closed by hand below it
    assert ledger.trailed(dict(o, exit=1790.0), journal, 1_000_000)["how"] == "trailed stop"   # gapped through it
    assert ledger.trailed(dict(o, how="target"), journal, 1_000_000)["how"] == "target"         # others untouched


def test_exit_at_a_moved_stop_near_the_original_is_still_a_trailed_stop():
    # BNB short: stop 588 moved to 586, exit 586.32 is within 0.4% of 588 too, so it was first called "stop"
    journal = [{"ts": 2_000_000, "actions": [{"type": "modify", "symbol": "BNBUSDT", "market": "perp", "stop": 586}],
                "results": [{"ok": True}]}]
    o = {"symbol": "BNBUSDT", "market": "perp", "side": "short", "how": "stop", "stop": 588, "exit": 586.32,
         "closed": 3_000_000}
    assert ledger.trailed(o, journal, 1_000_000)["how"] == "trailed stop"
    assert ledger.trailed(dict(o, exit=588.1), journal, 1_000_000)["how"] == "stop"            # the original stop fired
