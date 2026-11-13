import unittest

from _load import load

ex = load("trader-exit", "exit")


def plan(**kw):
    base = dict(symbol="SOLUSDT", market="perp", side="long", entry=100.0, stop_rule="or-far", target_rule="2R",
                tick=0.01, or_high=99.5, or_low=97.0)
    base.update(kw)
    return ex.make_plan(**base)


class Exit(unittest.TestCase):
    def test_long_or_far_2r(self):
        p = plan()
        self.assertEqual((p["stop"], p["target"]), (97.0, 106.0))
        self.assertAlmostEqual(p["reward_risk"], 2.0)

    def test_short_mirror(self):
        p = plan(side="short", entry=96.0, stop_rule="or-far")
        self.assertEqual(p["stop"], 99.5)
        self.assertAlmostEqual(p["target"], 89.0)

    def test_stop_rounds_away_from_entry(self):
        self.assertEqual(plan(stop_rule="pct:1.234")["stop"], 98.76)            # 98.766 -> down
        self.assertEqual(plan(side="short", stop_rule="pct:1.234")["stop"], 101.24)  # 101.234 -> up

    def test_refusals(self):
        with self.assertRaises(ex.PlanError):
            plan(stop_rule="price:101")                                           # wrong side
        with self.assertRaises(ex.PlanError):
            plan(market="spot", side="short")
        with self.assertRaises(ex.PlanError):
            plan(stop_rule="pct:0.2", market="spot")                              # fees > 25% of risk
        with self.assertRaises(ex.PlanError):
            plan(target_rule="price:99")

    def test_fees_in_r_and_exit_by(self):
        p = plan(stop_rule="pct:2", entry_time=1_000, max_hold_hours=8)
        self.assertAlmostEqual(p["fees_in_R"], 2 * 0.0005 * 100 / 2.0)
        self.assertEqual(p["exit_by"], 1_000 + 8 * 3_600_000)

    def test_atr_stop(self):
        p = plan(stop_rule="atr:2", atr_value=1.5)
        self.assertEqual(p["stop"], 97.0)


if __name__ == "__main__":
    unittest.main()
