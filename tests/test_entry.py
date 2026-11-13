import unittest

from _load import bars, load

entry = load("trader-entry", "entry")
ANC = 1_794_441_600_000
STEP = 300_000


def ev(closes, **kw):
    kw.setdefault("setup", "orb")
    kw.setdefault("side", "auto")
    return entry.evaluate(bars(closes, start=ANC), step=STEP, anchor=ANC, or_bars=3, **kw)


class Entry(unittest.TestCase):
    def test_triggers_long_on_first_close_above(self):
        r = ev([100, 101, 100.5, 100.9, 101.5])
        self.assertEqual(r["status"], "TRIGGERED")
        self.assertEqual(r["side"], "long")
        self.assertEqual(r["time_ms"], ANC + 5 * STEP)                  # the bar's close time

    def test_wick_is_not_a_trigger(self):
        b = bars([100, 101, 100.5, 100.9], start=ANC)
        b[3]["h"] = 105                                                  # wick through, close inside
        r = entry.evaluate(b, setup="orb", side="auto", step=STEP, anchor=ANC, or_bars=3)
        self.assertEqual(r["status"], "WAITING")

    def test_short_only_when_asked(self):
        self.assertEqual(ev([100, 101, 100.5, 98.0], side="long")["status"], "WAITING")
        r = ev([100, 101, 100.5, 98.0], side="short")
        self.assertEqual((r["status"], r["side"]), ("TRIGGERED", "short"))

    def test_level_setup(self):
        r = ev([100, 100.2, 100.4, 100.6, 101.2], setup="level", level=101.0, side="long")
        self.assertEqual(r["status"], "TRIGGERED")
        self.assertEqual(ev([100, 100.2], setup="level", level=None)["status"], "NOT READY")

    def test_not_ready_and_expired(self):
        self.assertEqual(ev([100, 101])["status"], "NOT READY")
        r = ev([100, 101, 100.5, 100.6], window_ms=10 * STEP, now=ANC + 20 * STEP)
        self.assertEqual(r["status"], "EXPIRED")

    def test_volume_filter(self):
        closes = [100.0] * 30
        b = bars(closes, start=ANC - 25 * STEP)
        b += bars([100, 101, 100.5, 102], start=ANC)
        r = entry.evaluate(b, setup="orb", side="auto", step=STEP, anchor=ANC, or_bars=3, min_volume_x=1.5)
        self.assertEqual(r["status"], "WAITING")                          # breakout on average volume
        b[-1]["v"] = 500.0
        r = entry.evaluate(b, setup="orb", side="auto", step=STEP, anchor=ANC, or_bars=3, min_volume_x=1.5)
        self.assertEqual(r["status"], "TRIGGERED")


if __name__ == "__main__":
    unittest.main()
