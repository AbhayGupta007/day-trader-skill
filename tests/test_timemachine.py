import unittest

from _load import bars, load

tm = load("trader-timemachine", "timemachine")
PLAN = {"symbol": "X", "market": "perp", "side": "long", "entry": 100.0, "stop": 99.0, "target": 102.0,
        "reward_risk": 2.0, "fees_in_R": 0.1}


class TimeMachine(unittest.TestCase):
    def test_rising_market_hits_targets_for_longs_stops_for_shorts(self):
        b = bars([100 * 1.001 ** i for i in range(288 * 5)], start=0, spread=0.0002)
        table = tm.slot_table(b)
        mc = tm.simulate(PLAN, table, 0, 48, replays=500, seed=1)
        self.assertGreater(mc["target_first_pct"], 90)
        short = dict(PLAN, side="short", stop=101.0, target=98.0)
        mc = tm.simulate(short, table, 0, 48, replays=500, seed=1)
        self.assertGreater(mc["stop_first_pct"], 90)

    def test_seed_makes_it_repeatable_and_fees_cost(self):
        b = bars([100 + (i % 7) - 3 for i in range(288 * 4)], start=0)
        t = tm.slot_table(b)
        a1 = tm.simulate(PLAN, t, 10, 24, replays=300, seed=19)
        a2 = tm.simulate(PLAN, t, 10, 24, replays=300, seed=19)
        self.assertEqual(a1, a2)
        free = tm.simulate(dict(PLAN, fees_in_R=0.0), t, 10, 24, replays=300, seed=19)
        self.assertAlmostEqual(free["avg_r"] - a1["avg_r"], 0.1, places=6)

    def test_history_counts_days(self):
        b = bars([100 * 1.001 ** i for i in range(288 * 4)], start=0, spread=0.0002)
        h = tm.history(PLAN, b, 12, 48)
        self.assertGreaterEqual(h["days"], 3)
        self.assertEqual(h["target"], h["days"])

    def test_verdict_words(self):
        self.assertIn("coin flip", tm.verdict({"avg_r": 0.0}, {"avg_r": 0.0}))
        self.assertIn("against", tm.verdict({"avg_r": -0.5}, {"avg_r": None}))


if __name__ == "__main__":
    unittest.main()
