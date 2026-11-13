import unittest

from _load import load

al = load("trader-alerts", "alerts")


class Alerts(unittest.TestCase):
    def test_stop_and_target_know_the_side(self):
        long_stop = {"symbol": "X", "kind": "stop", "level": 95, "side": "long"}
        self.assertTrue(al.evaluate(long_stop, price=94.9))
        self.assertFalse(al.evaluate(long_stop, price=96))
        short_stop = dict(long_stop, level=105, side="short")
        self.assertTrue(al.evaluate(short_stop, price=105.1))
        self.assertFalse(al.evaluate(short_stop, price=94))
        short_tgt = {"symbol": "X", "kind": "target", "level": 90, "side": "short"}
        self.assertTrue(al.evaluate(short_tgt, price=89))

    def test_levels_pct_and_time(self):
        self.assertTrue(al.evaluate({"symbol": "X", "kind": "above", "level": 10}, price=10))
        self.assertFalse(al.evaluate({"symbol": "X", "kind": "below", "level": 10}, price=10.01))
        self.assertTrue(al.evaluate({"symbol": "X", "kind": "pct", "level": 5}, change_pct=-5.2))
        r = {"kind": "at", "at_ms": 1000, "at_txt": "t", "label": "x"}
        self.assertFalse(al.evaluate(r, now=999))
        self.assertTrue(al.evaluate(r, now=1000))

    def test_funding_rings_once_per_funding_time(self):
        r = {"id": "b-f", "symbol": "BTCUSDT", "kind": "funding", "level": 15}
        self.assertTrue(al.evaluate(r, now=0, next_funding=10 * 60_000))
        self.assertFalse(al.evaluate(r, now=0, next_funding=20 * 60_000))
        self.assertNotEqual(al.ring_key(r, 1), al.ring_key(r, 2))

    def test_next_time_utc_and_ist(self):
        day = 1_794_441_600_000
        self.assertEqual(al.next_time(day + 3_600_000, "21:30"), day + 21 * 3_600_000 + 1_800_000)
        self.assertEqual(al.next_time(day + 3_600_000, "21:30", ist=True), day + 16 * 3_600_000)
        self.assertEqual(al.next_time(day + 22 * 3_600_000, "21:30"), day + 86_400_000 + 21 * 3_600_000 + 1_800_000)


if __name__ == "__main__":
    unittest.main()
