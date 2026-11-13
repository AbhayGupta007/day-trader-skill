import os
import tempfile
import unittest

from _load import load

tc = load("trader-common", "tc")


class Common(unittest.TestCase):
    def test_norm_symbol(self):
        self.assertEqual(tc.norm_symbol("sol"), "SOLUSDT")
        self.assertEqual(tc.norm_symbol("BTC/USDT"), "BTCUSDT")
        self.assertEqual(tc.norm_symbol("ethbtc"), "ETHBTC")
        self.assertEqual(tc.base_asset("1000PEPEUSDT"), "1000PEPE")

    def test_round_step(self):
        self.assertEqual(tc.round_step(0.248799, 0.0001, "down"), 0.2487)
        self.assertEqual(tc.round_step(83.191, 0.01, "up"), 83.2)
        self.assertEqual(tc.round_step(83.19, 0.01, "up"), 83.19)       # already on the grid
        self.assertEqual(tc.round_step(17.9499999, 0.01, "down"), 17.94)

    def test_rsi_and_atr(self):
        up = [float(x) for x in range(1, 40)]
        self.assertEqual(tc.rsi(up, 14)[-1], 100.0)
        self.assertEqual(tc.rsi([5.0] * 30, 14)[-1], 50.0)
        b = [{"h": 11.0, "l": 9.0, "c": 10.0} for _ in range(40)]
        self.assertAlmostEqual(tc.atr(b, 14)[-1], 2.0)

    def test_time_and_ist(self):
        ms = tc.now_ms("2026-11-12 00:00")
        self.assertEqual(ms % 86_400_000, 0)
        self.assertIn("05:30 IST", tc.fmt_ms(ms))
        self.assertEqual(tc.utc_day(ms), "2026-11-12")

    def test_config_defaults_are_demo_and_spot(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["TRADER_DIR"] = d
            try:
                cfg = tc.load_config()
            finally:
                del os.environ["TRADER_DIR"]
        self.assertEqual(cfg["mode"], "demo")
        self.assertEqual(cfg["market"], "spot")
        self.assertLessEqual(cfg["max_leverage"], 3)

    def test_offline_mode_refuses_unrecorded_requests(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["TC_OFFLINE"] = d
            try:
                with self.assertRaises(tc.TCError):
                    tc.get("https://example.invalid/x")
            finally:
                del os.environ["TC_OFFLINE"]


if __name__ == "__main__":
    unittest.main()
