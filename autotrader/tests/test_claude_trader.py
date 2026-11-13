import json

from autotrader.bot import claude_trader as ct


def fresh(cash=1000.0):
    return {"cash": cash, "capital": cash, "positions": [], "trades": [], "history": [], "lessons": [],
            "start_ts": None, "start_btc": None, "last_ts": None, "fees_paid": 0.0}


def test_spot_round_trip_pays_fees_on_both_sides():
    st = fresh()
    ct.open_pos(st, "BTCUSDT", "spot", "long", 0.5, 1, 10, 100.0, 1000.0, 0)
    assert abs(st["cash"] - (1000 - 500 * 1.001)) < 1e-6
    g = ct.close_pos(st, st["positions"][0], 120.0, 1, "test")
    assert g > 0 and abs(st["cash"] - (1000 + g)) < 1e-9          # cash back = start + realised gain
    assert st["cash"] < 1000 + 100                                  # less than the gross 20% on 500 (fees, slippage)


def test_losing_trade_reduces_cash():
    st = fresh()
    ct.open_pos(st, "BTCUSDT", "spot", "long", 0.5, 1, 10, 100.0, 1000.0, 0)
    ct.close_pos(st, st["positions"][0], 80.0, 1, "test")
    assert st["cash"] < 900 and st["trades"][-1]["gain"] < 0


def test_perp_short_profits_when_price_falls_and_loss_is_capped_at_margin():
    st = fresh()
    ct.open_pos(st, "ETHUSDT", "perp", "short", 0.2, 2, 10, 100.0, 1000.0, 0)
    assert abs(ct.equity(st, {"ETHUSDT": 90.0}) - 1000) > 30          # short gained ~10% of 400 notional
    assert ct.equity(st, {"ETHUSDT": 90.0}) > ct.equity(st, {"ETHUSDT": 100.0})
    st2 = fresh()
    ct.open_pos(st2, "ETHUSDT", "perp", "long", 0.2, 3, 10, 100.0, 1000.0, 0)
    ct.close_pos(st2, st2["positions"][0], 1.0, 1, "crash")           # price collapses
    assert st2["cash"] >= 1000 - 200 - 1                              # lost at most the margin (+fees)


def test_stops_fire_on_the_touched_side():
    st = fresh()
    ct.open_pos(st, "BTCUSDT", "spot", "long", 0.3, 1, 10, 100.0, 1000.0, 0)
    ct.open_pos(st, "ETHUSDT", "perp", "short", 0.2, 1, 10, 100.0, 1000.0, 0)
    hits = ct.check_stops(st, {"BTCUSDT": (95.0, 105.0), "ETHUSDT": (99.0, 111.0)}, 1)
    assert len(hits) == 1 and "ETHUSDT" in hits[0]                    # the short's stop at ~110 was touched
    hits = ct.check_stops(st, {"BTCUSDT": (89.0, 101.0)}, 2)
    assert len(hits) == 1 and not st["positions"]


def test_funding_charges_longs_and_pays_shorts():
    st = fresh()
    ct.open_pos(st, "BTCUSDT", "perp", "long", 0.2, 1, 10, 100.0, 1000.0, 0)
    ct.open_pos(st, "ETHUSDT", "perp", "short", 0.2, 1, 10, 100.0, 1000.0, 0)
    ct.accrue_funding(st, {"BTCUSDT": 0.001, "ETHUSDT": 0.001}, hours=24)
    long_, short = st["positions"]
    assert long_["funding_paid"] > 0 > short["funding_paid"]


def test_limits_are_enforced_on_claudes_targets():
    raw = [{"symbol": "BTCUSDT", "market": "spot", "side": "long", "weight": 0.8, "leverage": 1, "stop_pct": 1, "why": ""},
           {"symbol": "ETHUSDT", "market": "spot", "side": "long", "weight": 0.6, "leverage": 1, "stop_pct": 50, "why": ""},
           {"symbol": "PEPEUSDT", "market": "spot", "side": "long", "weight": 0.1, "leverage": 1, "stop_pct": 10, "why": ""},
           {"symbol": "SOLUSDT", "market": "spot", "side": "short", "weight": 0.1, "leverage": 1, "stop_pct": 10, "why": ""},
           {"symbol": "XRPUSDT", "market": "perp", "side": "short", "weight": 0.3, "leverage": 9, "stop_pct": 10, "why": ""}]
    clean, notes = ct.clip_targets(raw)
    syms = {t["symbol"] for t in clean}
    assert "PEPEUSDT" not in syms and "SOLUSDT" not in syms             # not in universe / spot short
    assert all(2 <= t["stop_pct"] <= 30 for t in clean)
    assert max(t["leverage"] for t in clean) <= 3
    assert sum(t["weight"] for t in clean) <= 1.0 + 1e-9               # margin never above equity
    assert sum(t["weight"] * t["leverage"] for t in clean) <= 2.0 + 1e-9


def test_small_changes_are_ignored_to_save_fees():
    st = fresh()
    prices = {"BTCUSDT": 100.0}
    t = [{"symbol": "BTCUSDT", "market": "spot", "side": "long", "weight": 0.5, "leverage": 1, "stop_pct": 10}]
    ct.rebalance(st, t, prices, 0)
    n = len(st["trades"])
    t[0]["weight"] = 0.53
    log = ct.rebalance(st, t, prices, 1)
    assert not log and len(st["trades"]) == n and len(st["positions"]) == 1
    log = ct.rebalance(st, [], prices, 2)                               # empty target = all cash
    assert not st["positions"] and "closed" in log[0]


def test_unavailable_or_bad_answers_change_nothing():
    ans, err = ct.ask_claude({"x": 1}, runner=lambda cmd: "garbage")
    assert ans is None and err
    good = json.dumps({"is_error": False, "structured_output": {"action": "keep", "positions": [], "summary": "s"}})
    ans, err = ct.ask_claude({"x": 1}, runner=lambda cmd: good)
    assert err is None and ans["action"] == "keep"
    seen = {}

    def spy(cmd):
        seen["cmd"] = cmd
        return good
    ct.ask_claude({"x": 1}, runner=spy)
    assert seen["cmd"][seen["cmd"].index("--tools") + 1] == ""          # no tools: it can only answer


def test_trim_realises_only_the_trimmed_part_and_add_blends_the_entry():
    st = fresh()
    ct.open_pos(st, "BTCUSDT", "spot", "long", 0.6, 1, 10, 100.0, 1000.0, 0)
    prices = {"BTCUSDT": 150.0}
    eq = ct.equity(st, prices)
    full_gain = st["positions"][0]["qty"] * 150 * (1 - ct.SLIP) * (1 - ct.FEES["spot"]) - st["positions"][0]["cost_basis"]
    g = ct.adjust_pos(st, st["positions"][0], 0.3, 150.0, eq, 1)
    assert 0 < g < full_gain * 0.6 and len(st["positions"]) == 1        # only part of the gain was realised
    q0, e0 = st["positions"][0]["qty"], st["positions"][0]["entry"]
    ct.adjust_pos(st, st["positions"][0], 0.6, 150.0, ct.equity(st, prices), 2)
    p = st["positions"][0]
    assert p["qty"] > q0 and e0 < p["entry"] < 150 * (1 + ct.SLIP) + 1e-9
