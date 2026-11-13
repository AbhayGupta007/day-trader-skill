import unittest

from _load import load

an = load("trader-analyst", "structure")


def data(**kw):
    d = {"symbol": "BTCUSDT", "period": "1h", "premium": {"mark": 100.1, "index": 100.0, "funding": 0.0001,
                                                          "next_funding": 0},
         "funding_hist": [0.0001] * 21, "oi": [1e9, 1.1e9], "global_ls": [1.5, 2.5], "global_long_pct": [0.6, 0.71],
         "top_ls": [1.0, 0.9], "taker": [1.1, 1.2], "price": [100.0, 105.0], "spot": 100.0}
    d.update(kw)
    return d


class Analyst(unittest.TestCase):
    def test_price_and_oi_quadrants(self):
        self.assertIn("new longs", an.interpret(data())["oi_read"])
        self.assertIn("new shorts", an.interpret(data(price=[100.0, 95.0]))["oi_read"])
        self.assertIn("covering", an.interpret(data(oi=[1e9, 0.9e9]))["oi_read"])
        self.assertIn("liquidated", an.interpret(data(oi=[1e9, 0.9e9], price=[100.0, 95.0]))["oi_read"])
        self.assertIn("flat", an.interpret(data(oi=[1e9, 1.005e9]))["oi_read"])

    def test_funding_reads(self):
        hi = data(premium={"mark": 1, "index": 1, "funding": 0.0008, "next_funding": 0})
        self.assertIn("crowded long", an.interpret(hi)["funding_read"])
        neg = data(premium={"mark": 1, "index": 1, "funding": -0.0003, "next_funding": 0})
        self.assertIn("crowded short", an.interpret(neg)["funding_read"])
        self.assertAlmostEqual(an.interpret(data())["funding_apr_pct"], 0.01 * 3 * 365)

    def test_crowd_vs_top_traders_and_basis(self):
        r = an.interpret(data())
        self.assertIn("retail accounts heavily long", r["positioning_read"])
        self.assertIn("against the crowd", r["positioning_read"])
        self.assertAlmostEqual(r["basis_pct"], 0.1)
        self.assertEqual(r["taker_read"], "aggressive buyers dominated")


if __name__ == "__main__":
    unittest.main()
