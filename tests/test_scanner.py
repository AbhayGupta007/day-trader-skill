import unittest

from _load import bars, load

scan = load("trader-scanner", "scan")


def daily(closes, qv=None):
    b = bars(closes, step=86_400_000)
    if qv:
        for x, q in zip(b, qv):
            x["qv"] = q
    return b


class Scanner(unittest.TestCase):
    def test_breakout_and_breakdown(self):
        up = daily([100.0] * 40 + [110.0])
        self.assertIn(("breakout_20d", 1), scan.daily_setups(up))
        dn = daily([100.0] * 40 + [90.0])
        self.assertIn(("breakdown_20d", -1), scan.daily_setups(dn))

    def test_oversold_and_overbought(self):
        falling = daily([200 - 2.0 * i for i in range(40)])
        self.assertIn(("oversold", 1), scan.daily_setups(falling))
        rising = daily([100 + 2.0 * i for i in range(40)])
        self.assertIn(("overbought", -1), scan.daily_setups(rising))

    def test_bull_flag(self):
        closes = [100.0] * 25 + [100 + 2.0 * i for i in range(1, 11)] + [120, 121, 120.5, 121.5, 121]
        self.assertIn(("bull_flag", 1), scan.daily_setups(daily(closes)))

    def test_volume_surge(self):
        closes = [100.0] * 40 + [101.0]
        qv = [1e6] * 40 + [5e6]
        self.assertIn(("volume_surge", 1), scan.daily_setups(daily(closes, qv)))

    def test_too_short_history_gives_nothing(self):
        self.assertEqual(scan.daily_setups(daily([100.0] * 10)), [])

    def test_orb_first_close_outside_range_long_and_short(self):
        anc = 1_794_441_600_000
        b = bars([100, 101, 100.5, 100.8, 102, 103], start=anc)       # range = first 3 bars
        hit, rng = scan.orb_check(b, anc, 3, 300_000)
        self.assertEqual(hit["side"], "long")
        self.assertEqual(hit["bar"]["c"], 102)
        b = bars([100, 101, 100.5, 99.0, 98.0], start=anc)
        hit, _ = scan.orb_check(b, anc, 3, 300_000)
        self.assertEqual(hit["side"], "short")

    def test_orb_range_incomplete(self):
        anc = 1_794_441_600_000
        hit, rng = scan.orb_check(bars([100, 101], start=anc), anc, 3, 300_000)
        self.assertIsNone(hit)
        self.assertIsNone(rng)

    def test_anchor_for(self):
        now = 1_794_441_600_000 + 10 * 3_600_000                        # 10:00 UTC
        self.assertEqual(scan.anchor_for(now, "utc"), 1_794_441_600_000)
        self.assertEqual(scan.anchor_for(now, "london"), 1_794_441_600_000 + 7 * 3_600_000)
        self.assertEqual(scan.anchor_for(now, "ny"), 1_794_441_600_000 + 13 * 3_600_000 + 1_800_000 - 86_400_000)


if __name__ == "__main__":
    unittest.main()
