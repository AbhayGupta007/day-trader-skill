import json
import os
import shutil

import pytest

from autotrader.bot import guard, loop
from autotrader.bot.skills import skill, tc as load_tc

LIM = {"allowed_modes": ["watch", "demo"], "allowed_symbols": ["BTCUSDT"], "max_alloc_pct": 60,
       "disaster_stop_min_pct": 5, "disaster_stop_max_pct": 30, "max_order_pct": 60, "max_orders_per_day": 4,
       "max_drawdown_pct": 25, "max_leverage": 1, "brain_may_increase_size": False}
CTX = {"mode": "demo", "equity": 1000.0, "peak_equity": 1000.0, "orders_today": 0, "kill_switch": False}


def order(**kw):
    o = {"symbol": "BTCUSDT", "side": "buy", "value": 500.0, "market": "spot", "leverage": 1,
         "position_before_value": 0.0, "position_after_value": 500.0, "stop_pct": 15}
    o.update(kw)
    return o


# ---------------------------------------------------------------- guard

def test_guard_passes_a_normal_entry_and_blocks_each_violation():
    assert guard.check(order(), CTX, LIM) == (True, [])
    bad = {
        "live mode": (order(), dict(CTX, mode="live")),
        "symbol": (order(symbol="DOGEUSDT"), CTX),
        "leverage": (order(leverage=2), CTX),
        "perp": (order(market="perp"), CTX),
        "too big a position": (order(value=700, position_after_value=700), CTX),
        "no stop": (order(stop_pct=None), CTX),
        "stop too far": (order(stop_pct=50), CTX),
        "too many orders": (order(), dict(CTX, orders_today=4)),
        "kill switch": (order(), dict(CTX, kill_switch=True)),
        "drawdown": (order(), dict(CTX, equity=700.0, peak_equity=1000.0)),
    }
    for name, (o, c) in bad.items():
        ok, reasons = guard.check(o, c, LIM)
        assert not ok and reasons, name


def test_guard_never_blocks_an_exit():
    sell = order(side="sell", value=500, position_before_value=500, position_after_value=0, stop_pct=None)
    stressed = dict(CTX, kill_switch=True, orders_today=99, equity=100.0, peak_equity=1000.0)
    assert guard.check(sell, stressed, LIM)[0]


def test_guard_refuses_tampered_files(tmp_path, monkeypatch):
    g = tmp_path / "guard.py"
    lim = tmp_path / "limits.locked.json"
    shutil.copy(os.path.join(guard.HERE, "guard.py"), g)
    lim.write_text(json.dumps(LIM))
    monkeypatch.setattr(guard, "LOCKED_FILES", (str(g), str(lim)))
    monkeypatch.setattr(guard, "SEAL", str(tmp_path / "guard.sha256"))
    with pytest.raises(guard.GuardError):
        guard.verify()                                   # not sealed yet
    guard.seal()
    assert guard.verify()
    lim.write_text(json.dumps(dict(LIM, max_alloc_pct=100)))   # someone loosens a limit
    with pytest.raises(guard.GuardError):
        guard.verify()


def test_real_guard_is_sealed_and_matches():
    assert guard.verify()


# ---------------------------------------------------------------- rules, news veto, ledger

def ctx(on, price=100.0, veto=()):
    return {"price": price, "regime": {"on": on}, "news": {"veto_tags": list(veto)}}


def st(cash=1000.0, qty=0.0):
    return {"cash": cash, "qty": qty, "avg_cost": 0.0, "realised_pnl": 0.0}


def test_decide():
    cfg = dict(loop.DEFAULTS)
    a = loop.decide(cfg, ctx(True), st())
    assert a["kind"] == "buy" and abs(a["value"] - 500 / (1 + loop.FEE) * (1 + loop.FEE)) < 1
    assert loop.decide(cfg, ctx(True, veto=["hack"]), st())["kind"] == "hold"
    assert loop.decide(cfg, ctx(False), st())["kind"] == "hold"
    s = loop.decide(cfg, ctx(False), st(cash=500, qty=5))
    assert s["kind"] == "sell" and s.get("all")
    assert loop.decide(cfg, ctx(False, veto=["hack"]), st(cash=500, qty=5))["kind"] == "sell"   # news never blocks exits
    assert loop.decide(cfg, ctx(True), st(cash=500, qty=5.1))["kind"] == "hold"                # within the band


def test_decide_uses_the_target_fraction():
    cfg = dict(loop.DEFAULTS)
    c = ctx(True)
    c["regime"].update(target_fraction=0.5, trimmed=True)
    a = loop.decide(cfg, c, st(cash=500, qty=5))                       # holding 500 of 1000: target is 250
    assert a["kind"] == "sell" and abs(a["value"] - 250) < 1e-6 and "euphoria" in a["note"]


def test_cash_yield_is_paper_only_and_off_by_default():
    s = st()
    s["last_tick"] = 0
    assert loop.accrue_cash_yield(dict(loop.DEFAULTS), s, 365 * 86_400_000) == 0.0
    cfg = dict(loop.DEFAULTS, cash_yield_mode="paper", cash_yield_apy_pct=4.0)
    got = loop.accrue_cash_yield(cfg, s, 365 * 86_400_000)
    assert abs(got - 40.0) < 1e-6 and abs(s["cash"] - 1040.0) < 1e-6


def test_news_veto_is_strict():
    nw = skill("news")
    items = [
        {"title": "Tether mentioned in passing as USDT volumes rise", "tags": ["stablecoin"]},
        {"title": "DeFi protocol hacked for $3M", "tags": ["hack"]},
        {"title": "Bitcoin bridge exploit drains funds", "tags": ["hack"]},
        {"title": "USDC briefly loses peg after bank news", "tags": ["stablecoin"]},
    ]
    why = []
    v = loop.news_veto(items, "BTC", ["hack", "stablecoin", "outage"], nw, why)
    assert v == ["hack", "stablecoin depeg"]
    assert len(why) == 2 and not any("DeFi" in w for w in why)


def test_shadow_fill_books_fees_and_gains():
    s = st()
    loop.shadow_fill(s, {"kind": "buy", "value": 500.0}, 100.0)
    assert abs(s["qty"] - 5.0) < 1e-9 and abs(s["cash"] - (1000 - 500 * 1.001)) < 1e-9
    r = loop.shadow_fill(s, {"kind": "sell", "value": 600.0, "all": True}, 120.0)
    assert s["qty"] == 0 and r["gain"] > 0
    assert abs(s["realised_pnl"] - r["gain"]) < 1e-9 and "tax_estimate" not in s


# ---------------------------------------------------------------- one full tick, offline

def test_full_tick_in_watch_mode_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    (tmp_path / "bot").mkdir()
    (tmp_path / "bot" / "config.json").write_text(json.dumps({"notify": False}))   # no desktop pop-ups in tests
    tc = load_tc()
    monkeypatch.setattr(tc, "filters", lambda s, m="spot": {"tick": 0.01, "step": 0.00001, "min_qty": 0.00001,
                                                             "min_notional": 5.0, "status": "TRADING"})
    fake = {"price": 100.0, "regime": {"rule": "r", "on": True, "last_close": 100.0, "sma": 90.0, "distance_pct": 11.1,
                                       "flipped_today": True, "bar": "b"},
            "news": {"items_24h": 0, "headlines": [], "veto_tags": [], "veto_because": []}}
    monkeypatch.setattr(loop, "gather", lambda cfg, tc_, now=None: (fake, [], ["data"]))
    monkeypatch.setattr(loop, "shadow_basis", lambda st, tc_, now=None: None)
    rec, report = loop.tick(mode="watch")
    assert rec["final"]["kind"] == "buy" and rec["final"]["value"] == rec["rules"]["value"]   # rules only
    assert rec["guard_check"]["ok"] and rec["execution"]["shadow"]
    assert "shadow" not in rec["context"]                                    # logged only, never part of the rules
    assert os.path.exists(tmp_path / "bot" / "journal.jsonl") and "Bot report" in report
    st_ = json.load(open(tmp_path / "bot" / "state.json"))
    assert st_["qty"] > 0 and st_["cash"] < 1000
    rec2, _ = loop.tick(mode="watch")                        # at the target now
    assert rec2["final"]["kind"] == "hold"


def test_shadow_basis_logs_and_scores_without_trading(monkeypatch):
    tc = load_tc()
    day = 86_400_000
    n = 420

    def kl(sym, interval, limit, market, now=None, **kw):
        prem = [0.0001] * (n - 40) + [0.003] + [0.0001] * 39          # one spike 40 days ago
        return [{"t": i * day, "o": 100.0 + i, "h": 0, "l": 0, "c": (100.0 + i) * ((1 + prem[i]) if market == "perp" else 1),
                 "v": 1, "qv": 1} for i in range(n)]
    monkeypatch.setattr(tc, "klines", kl)
    st = {}
    # replay: the spike day, then 40 days later
    monkeypatch.setattr(tc, "klines", lambda *a, **k: kl(*a, **k)[: n - 39])
    first = loop.shadow_basis(st, tc)
    assert first["BTCUSDT"]["fired_today"] and first["events_total"] == 2      # BTC and ETH each logged once
    monkeypatch.setattr(tc, "klines", kl)
    later = loop.shadow_basis(st, tc)
    assert later["track_record"]["7d"]["n"] == 2 and later["track_record"]["30d"]["n"] == 2
    assert later["track_record"]["30d"]["avg_pct"] > 0


def test_full_tick_with_alerts_on_reaches_the_end(tmp_path, monkeypatch):
    """The alert step runs with notify ON (a leftover from the removed AI reviewer once crashed it here)."""
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    (tmp_path / "bot").mkdir()
    (tmp_path / "bot" / "config.json").write_text(json.dumps({"notify": True}))
    tc = load_tc()
    monkeypatch.setattr(tc, "filters", lambda s, m="spot": {"tick": 0.01, "step": 0.00001, "min_qty": 0.00001,
                                                             "min_notional": 5.0, "status": "TRADING"})
    sent = []

    class FakeAlerts:
        @staticmethod
        def notify(text):
            sent.append(text)

    monkeypatch.setattr(loop, "skill", lambda name: FakeAlerts)          # only the alerts skill is used here
    for on, flipped in ((True, True), (True, False)):          # a buy that alerts, then a quiet day (hold, no flip)
        fake = {"price": 100.0, "regime": {"rule": "r", "on": on, "last_close": 100.0, "sma": 90.0 if on else 110.0,
                                           "distance_pct": 1.0, "flipped_today": flipped, "bar": "b"},
                "news": {"items_24h": 0, "headlines": [], "veto_tags": [], "veto_because": []}}
        monkeypatch.setattr(loop, "gather", lambda cfg, tc_, now=None, f=fake: (f, [], ["data"]))
        monkeypatch.setattr(loop, "shadow_basis", lambda st, tc_, now=None: None)
        rec, report = loop.tick(mode="watch")
        assert "Bot report" in report
    assert rec["final"]["kind"] == "hold" and len(sent) == 1                # only the buy day alerted
