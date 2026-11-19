"""Hindsight: skipped ideas followed on bars, and how far finished trades went (MFE/MAE)."""
from autotrader.bot import hindsight as h
from autotrader.bot import ledger


def bar(t, lo, hi, c=None):
    return {"t": t, "o": lo, "h": hi, "l": lo, "c": c if c is not None else (lo + hi) / 2}


def test_follow_short_target_first_after_fill():
    # short at 100, stop 102, target 96 (2R); first bar never reaches 100, then it fills and falls to 96
    bars = [bar(0, 97, 99), bar(1, 99, 100.5), bar(2, 97, 99.5), bar(3, 95.5, 98)]
    r = h.follow("short", 100, 102, 96, bars)
    assert r["status"] == "target" and r["filled_t"] == 1 and r["done_t"] == 3
    assert abs(r["r"] - (2 - h.cost_r(100, 102))) < 1e-3


def test_follow_bar_touching_both_counts_as_stop():
    r = h.follow("long", 100, 99, 102, [bar(0, 99.5, 100.5), bar(1, 98.9, 102.2)])
    assert r["status"] == "stop" and r["both_in_bar"] and r["r"] < -1


def test_follow_no_fill_and_open():
    assert h.follow("long", 100, 99, 102, [bar(0, 100.5, 101)])["status"] == "no_fill"
    r = h.follow("long", 100, 98, 104, [bar(0, 99.5, 100.5), bar(1, 100, 101, c=101)])
    assert r["status"] == "open" and abs(r["r"] - (0.5 - h.cost_r(100, 98))) < 1e-3


def test_valid_levels():
    assert h.valid_levels("long", 100, 99, 102) and h.valid_levels("short", 100, 101, 98)
    assert not h.valid_levels("long", 100, 101, 102) and not h.valid_levels("short", 100, 101, None)


def test_excursion_short():
    # short 100, stop 102 (risk 2), target 96: low 97 = +1.5R best, high 101 = -0.5R worst, 75% to target
    x = h.excursion("short", 100, 102, 96, [bar(0, 99, 101), bar(1, 97, 100)])
    assert x["mfe_r"] == 1.5 and x["mae_r"] == 0.5 and x["target_reach_pct"] == 75 and x["mfe_price"] == 97


def test_repeats_are_counted_once():
    first = {"symbol": "BTCUSDT", "side": "short", "entry": 100, "stop": 102, "target": 96, "ts": 0}
    same = dict(first, entry=100.2)
    assert h.is_repeat(same, 3_600_000, [first])
    assert not h.is_repeat(same, (h.HORIZON_H + 1) * 3_600_000, [first])         # the first copy has finished
    assert not h.is_repeat(dict(first, side="long", stop=98, target=104), 1, [first])


def test_summary_and_scorecard_text():
    rows = [{"skip_reason": "same_bet_risk_full", "status": "target", "r": 1.8},
            {"skip_reason": "same_bet_risk_full", "status": "stop", "r": -1.1},
            {"skip_reason": "same_bet_risk_full", "status": "no_fill", "r": None},
            {"skip_reason": "no_real_level", "status": "stop", "r": -1.05}]
    s = h.summary(rows)
    assert s["same_bet_risk_full"] == {"ideas": 3, "filled": 2, "target_first": 1, "stop_first": 1, "still_open": 0,
                                       "avg_r": 0.35}
    outs = [{"symbol": "ETHUSDT", "side": "short", "how": "stop", "r": -1, "win": False, "pnl_usdt": -10,
             "mfe_r": 0.8, "mae_r": 1.1, "target_reach_pct": 40}]
    sc = ledger.scorecard(outs, 0, rows)
    assert sc["excursions"]["losers_first_up_half_r"] == 1 and "same bet risk full: 3 ideas" in ledger.render(sc)
    assert "ahead by 1R" in ledger.render(sc)


def test_update_skipped_follows_only_skipped_ideas(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    from autotrader.bot.skills import tc as load_tc
    tc = load_tc()
    monkeypatch.setattr(h, "_path", lambda tc, name: str(tmp_path / name))
    idea = {"symbol": "BTCUSDT", "market": "perp", "side": "long", "entry": 100, "stop": 99, "target": 102,
            "taken": False, "skip_reason": "reward_risk_below_1_5"}
    (tmp_path / "journal.jsonl").write_text("\n".join(json.dumps(x) for x in [
        {"ts": 0, "ideas": [idea, dict(idea, taken=True, skip_reason="taken", symbol="ETHUSDT")]},
        {"ts": 60_000, "ideas": [idea]}]) + "\n")                       # a repeat of the first
    monkeypatch.setattr(h, "_bars", lambda *a: [bar(0, 99.5, 100.5), bar(1, 100, 102.5)])
    new = h.update_skipped(tc, now=10 * 3_600_000)
    assert [(r["symbol"], r["status"]) for r in new] == [("BTCUSDT", "target")]
    assert h.update_skipped(tc, now=10 * 3_600_000) == []                 # recorded once


def test_excursion_uses_only_minutes_inside_the_trade():
    # long 100 / stop 98 opened at 30s, stopped at 98 at 150s; the first and last minutes hold wicks outside the trade
    o = {"opened": 30_000, "closed": 150_000, "entry": 100, "exit": 98}
    bars = [bar(0, 95, 110), bar(60_000, 99, 101), bar(120_000, 96, 100)]
    x = h.excursion("long", 100, 98, 104, h.inside(bars, o))
    assert x["mae_r"] == 1.0 and x["mfe_r"] == 0.5
