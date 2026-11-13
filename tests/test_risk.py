import unittest

from _load import load

tc = load("trader-common", "tc")
rk = load("trader-risk", "check")
FLT = {"status": "TRADING", "step": 0.001, "tick": 0.01, "min_qty": 0.001, "min_notional": 5.0}


def cfg(**kw):
    c = dict(tc.DEFAULT_CONFIG)
    c.update(kw)
    return c


def order(**kw):
    o = {"symbol": "SOLUSDT", "market": "spot", "side": "long", "qty": 4.5, "entry": 100.0, "stop": 98.0,
         "target": 104.0, "leverage": 1, "fingerprint": "f1", "entry_type": "MARKET"}
    o.update(kw)
    return o


def check(o, c=None, **kw):
    kw.setdefault("cash", 1000.0)
    kw.setdefault("flt", FLT)
    return rk.check_order(o, c or cfg(), **kw)


class Risk(unittest.TestCase):
    def test_clean_order_passes(self):
        v, reasons, _ = check(order())
        self.assertEqual(v, "PASS", reasons)

    def test_blocks(self):
        cases = {
            "no stop": order(stop=None),
            "wrong side": order(stop=101.0),
            "too much loss": order(qty=10),
            "low rr": order(target=101.0),
            "spot short": order(side="short", stop=102.0, target=96.0),
            "spot leverage": order(leverage=2),
            "blocked": order(symbol="BADUSDT"),
            "lot step": order(qty=4.5004),
            "perp not isolated": order(market="perp", leverage=2),
            "perp over ceiling": order(market="perp", leverage=5, margin_type="ISOLATED"),
        }
        for name, o in cases.items():
            v, reasons, _ = check(o, cfg(blocked_symbols=["BADUSDT"]))
            self.assertEqual(v, "BLOCK", name)

    def test_fresh_price_only_for_market_orders(self):
        v, _, notes = check(order(qty=4.5), fresh=100.5)
        self.assertTrue(any("fresh price" in n for n in notes))
        v, _, notes = check(order(qty=4.5, entry_type="LIMIT"), fresh=100.5)
        self.assertFalse(notes)

    def test_daily_limits_and_duplicates(self):
        act = (0, 25.0, -25.0, 0.0, set())
        v, reasons, _ = check(order(), activity=act)
        self.assertEqual(v, "BLOCK")
        self.assertTrue(any("daily loss" in r for r in reasons))
        act = (5, 0.0, 0.0, 0.0, set())
        self.assertEqual(check(order(), activity=act)[0], "BLOCK")
        act = (1, 0.0, 0.0, 0.0, {"f1"})
        self.assertTrue(any("duplicate" in r for r in check(order(), activity=act)[1]))

    def test_closing_order_ignores_day_limits(self):
        act = (99, 999.0, -999.0, 0.0, set())
        v, reasons, notes = check(order(close=True, stop=None), activity=act)
        self.assertEqual(v, "PASS", reasons)

    def test_live_mode_needs_written_acceptance(self):
        self.assertEqual(check(order(), cfg(mode="live"))[0], "BLOCK")
        self.assertEqual(check(order(), cfg(mode="live", i_accept_live_trading_risk=True))[0], "PASS")

    def test_perp_liquidation_rule(self):
        o = order(market="perp", leverage=3, margin_type="ISOLATED", qty=0.5, stop=80.0, target=140.0)
        v, reasons, _ = check(o, cfg(max_loss_per_trade=100, max_loss_per_trade_pct=20))
        self.assertTrue(any("liquidation" in r for r in reasons))

    def test_today_activity_counts_only_today(self):
        day_ms = tc.now_ms("2026-11-12 10:00")
        broker = {"events": [
            {"event": "placed", "ts": day_ms - 86_400_000, "fingerprint": "old", "max_loss_at_stop": 9},
            {"event": "placed", "ts": day_ms, "fingerprint": "a", "max_loss_at_stop": 9},
            {"event": "closed", "ts": day_ms, "pnl": -7.5},
        ]}
        opened, lost, realised, open_risk, fps = rk.today_activity(broker, "2026-11-12")
        self.assertEqual((opened, lost, fps), (1, 7.5, {"a"}))


if __name__ == "__main__":
    unittest.main()
