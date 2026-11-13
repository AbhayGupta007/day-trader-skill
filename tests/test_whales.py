import unittest

from _load import load

wh = load("trader-whales", "whales")
TRADES = [
    {"a": 1, "T": 10, "p": "100", "q": "3000", "m": False},    # 300k market buy
    {"a": 2, "T": 11, "p": "100", "q": "10", "m": True},       # 1k market sell
    {"a": 3, "T": 12, "p": "100", "q": "5000", "m": True},     # 500k market sell
]


class Whales(unittest.TestCase):
    def test_big_prints_and_sides(self):
        big = wh.big_prints(TRADES, 250_000)
        self.assertEqual([(x["id"], x["side"]) for x in big], [(1, "buy"), (3, "sell")])

    def test_flow(self):
        buy, sell = wh.flow(TRADES)
        self.assertEqual((buy, sell), (300_000.0, 501_000.0))


if __name__ == "__main__":
    unittest.main()
