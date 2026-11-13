"""Combined risk of open positions, stacking in the trade record, and market calls in the scorecard."""

import json

import pytest

from autotrader.bot import exposure, ledger, pro
from autotrader.bot.skills import tc as load_tc

SNAP = {"equity_usdt": 10_000,
        "perp": {"positions": [
            {"symbol": "ETHUSDT", "side": "short", "qty": 1.0, "entry": 2000.0, "mark": 1950.0},
            {"symbol": "BNBUSDT", "side": "short", "qty": 2.0, "entry": 640.0, "mark": 630.0},
            {"symbol": "SOLUSDT", "side": "long", "qty": 10.0, "entry": 80.0, "mark": 82.0}],
            "stops_and_targets": [
                {"symbol": "ETHUSDT", "type": "STOP_MARKET", "trigger": "2050"},
                {"symbol": "ETHUSDT", "type": "TAKE_PROFIT_MARKET", "trigger": "1900"},
                {"symbol": "BNBUSDT", "type": "STOP_MARKET", "trigger": "655"}]},
        "spot": {"holdings": [], "open_orders": []}}


def test_open_risk_adds_up_by_direction():
    r = exposure.open_risk(SNAP, fee_rate=0.0)
    eth = next(x for x in r["positions"] if x["symbol"] == "ETHUSDT")
    assert eth["at_stop_usdt"] == pytest.approx(-50) and eth["give_back_usdt"] == pytest.approx(100)
    assert r["short"]["positions"] == 2 and r["short"]["at_stop_usdt"] == pytest.approx(-50 - 30)
    assert r["long"]["no_stop"] == ["SOLUSDT"]
    assert "ONE bet on the market going down" in r["text"] and "NO STOP on: SOLUSDT" in r["text"]
    assert exposure.open_risk({"equity_usdt": 1000, "perp": {}, "spot": {}})["text"].startswith("No open")


def test_stack_before_excludes_the_new_trade():
    s = exposure.stack_before(SNAP, "BNBUSDT", "short")
    assert s["same_direction_open"] == 1 and s["total_open"] == 2


def test_market_calls_count_overlapping_same_direction_trades_once():
    H = 3_600_000
    def O(sym, side, a, b, pnl):
        return {"id": sym + str(a), "symbol": sym, "side": side, "opened": a * H, "closed": b * H, "pnl_usdt": pnl,
                "r": pnl / 50, "win": pnl > 0, "how": "target" if pnl > 0 else "stop", "intent": "explore"}
    outs = [O("ETH", "short", 0, 5, 60), O("BNB", "short", 1, 6, 50), O("XRP", "short", 2, 4, -50),   # one call
            O("SOL", "long", 3, 7, -50),                                                                # another
            O("BTC", "short", 10, 12, 40)]                                                              # later, separate
    mc = ledger.market_calls(outs)
    assert mc["calls"] == 3 and mc["won"] == 2 and mc["stacked_calls"] == 1
    assert ledger.stack_label({"same_direction_open": 0}) == "alone"
    assert ledger.stack_label({"same_direction_open": 3}) == "with 3+ same-direction"
    sc = ledger.scorecard(outs)
    assert "independent market calls" in ledger.render(sc)


def test_session_prompt_includes_combined_risk(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    tc = load_tc()
    monkeypatch.setattr(pro, "snapshot", lambda: SNAP)
    monkeypatch.setattr(tc, "price", lambda s, m="spot": 70_000.0)
    monkeypatch.setattr(tc, "load_config", lambda path=None: {"mode": "demo"})
    monkeypatch.setattr(ledger, "update", lambda tc=None, on_close=None: [])
    seen = {}
    ans = {"market_view": "v", "summary": "s", "lesson": "", "next_check_minutes": 60, "ideas": [], "watch": [],
           "actions": []}
    pro.run_session("t", runner=lambda cmd: seen.setdefault("p", cmd[-1]) and json.dumps({"structured_output": ans}))
    assert "Combined risk of the open positions: 3 open positions, 2 long / 1 short" not in seen["p"]
    assert "Combined risk of the open positions: 3 open positions, 1 long / 2 short" in seen["p"]
