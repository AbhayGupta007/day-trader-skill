import unittest

from _load import load

tc = load("trader-common", "tc")
sz = load("trader-budget", "size")
FLT = {"step": 0.001, "tick": 0.01, "min_qty": 0.001, "min_notional": 5.0}


def cfg(**kw):
    c = dict(tc.DEFAULT_CONFIG)
    c.update(kw)
    return c


def plan(**kw):
    p = {"symbol": "SOLUSDT", "market": "spot", "side": "long", "entry": 100.0, "stop": 98.0, "target": 104.0,
         "reward_risk": 2.0, "fee_rate": 0.001, "max_hold_hours": 24}
    p.update(kw)
    return p


class Budget(unittest.TestCase):
    def test_max_loss_decides_and_includes_fees(self):
        s = sz.size(plan(), cfg(), FLT, 1000.0)
        self.assertEqual(s["binding_limit"], "max loss per trade")
        self.assertLessEqual(s["max_loss_at_stop"], 10.0)
        self.assertAlmostEqual(s["qty"], 4.448, places=3)          # 10 / (2.05 + 0.001*198.05): 0.05% slippage buffer

    def test_limit_orders_get_no_slippage_buffer(self):
        s = sz.size(plan(), cfg(), FLT, 1000.0, market_order=False)
        self.assertAlmostEqual(s["qty"], 4.549, places=3)          # 10 / (2 + 0.001*198)

    def test_position_cap_decides_when_stop_is_tight(self):
        s = sz.size(plan(stop=99.5, target=101.0), cfg(), FLT, 1000.0)
        self.assertEqual(s["binding_limit"], "position cap")
        self.assertLessEqual(s["notional"], 500.0)

    def test_too_small_is_refused_not_shrunk(self):
        with self.assertRaises(sz.SizeError):
            sz.size(plan(stop=50.0), cfg(max_loss_per_trade=1.0), {**FLT, "min_notional": 50.0}, 1000.0)

    def test_perp_auto_leverage_is_lowest_that_fits(self):
        p = plan(market="perp", fee_rate=0.0005, stop=99.0, target=102.0)
        s = sz.size(p, cfg(), FLT, 1000.0)
        self.assertEqual(s["leverage"], 2.0)                       # 909 notional on 500 margin room -> 2x
        s1 = sz.size(plan(market="perp", fee_rate=0.0005), cfg(), FLT, 1000.0)
        self.assertEqual(s1["leverage"], 1.0)

    def test_leverage_ceiling_and_liquidation_guard(self):
        p = plan(market="perp", fee_rate=0.0005)
        with self.assertRaises(sz.SizeError):
            sz.size(p, cfg(), FLT, 1000.0, leverage=5)
        far = plan(market="perp", fee_rate=0.0005, stop=80.0, target=140.0)
        with self.assertRaises(sz.SizeError):
            sz.size(far, cfg(max_loss_per_trade=100, max_loss_per_trade_pct=10), FLT, 1000.0, leverage=3)

    def test_liquidation_estimate_both_sides(self):
        self.assertAlmostEqual(sz.liq_price("long", 100, 2), 100 * (0.5 + 0.005))
        self.assertAlmostEqual(sz.liq_price("short", 100, 2), 100 * (1.5 - 0.005))

    def test_binance_requests_spot_and_perp(self):
        s = sz.size(plan(), cfg(), FLT, 1000.0)
        reqs = sz.binance_requests(plan(), s, "MARKET", FLT)
        self.assertEqual([r["path"] for r in reqs], ["/api/v3/order", "/api/v3/orderList/oco"])
        self.assertEqual(reqs[1]["params"]["belowType"], "STOP_LOSS")
        pp = plan(market="perp", side="short", stop=102.0, target=96.0, fee_rate=0.0005)
        s = sz.size(pp, cfg(), FLT, 1000.0)
        reqs = sz.binance_requests(pp, s, "MARKET", FLT)
        self.assertEqual(reqs[2]["params"]["side"], "SELL")
        algo = [r for r in reqs if r["path"] == "/fapi/v1/algoOrder"]
        self.assertEqual(len(algo), 2)
        self.assertTrue(all(r["params"]["algoType"] == "CONDITIONAL" and r["params"]["side"] == "BUY" for r in algo))
        self.assertEqual(algo[0]["params"]["triggerPrice"], "102.00")

    def test_fingerprint_changes_with_the_order(self):
        o = {"symbol": "A", "market": "spot", "side": "long", "qty": 1, "entry": 1, "stop": 0.9, "target": 1.2,
             "leverage": 1}
        self.assertNotEqual(sz.fingerprint(o), sz.fingerprint(dict(o, qty=2)))


if __name__ == "__main__":
    unittest.main()
