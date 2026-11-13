import unittest

from _load import load

nw = load("trader-news", "news")
RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Solana exploit drains $5M from lending app</title><link>https://x/1</link>
<pubDate>Thu, 12 Nov 2026 10:00:00 +0000</pubDate><description>&lt;p&gt;SOL fell&lt;/p&gt;</description></item>
<item><title>Fed holds rates; bitcoin flat</title><link>https://x/2</link>
<pubDate>Thu, 12 Nov 2026 11:00:00 +0000</pubDate></item>
</channel></rss>"""


class News(unittest.TestCase):
    def test_parse_rss(self):
        items = nw.parse_rss(RSS, "T")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["summary"], "SOL fell")
        self.assertEqual(items[0]["ts"], 1_794_477_600_000)

    def test_tags(self):
        a, b = nw.parse_rss(RSS, "T")
        self.assertIn("hack", nw.tag(a))
        self.assertIn("macro", nw.tag(b))
        self.assertIn("delisting", nw.tag({"source": "Binance delisting", "title": "Notice of Removal", "summary": ""}))
        self.assertNotIn("india", nw.tag({"source": "T", "title": "Indiana bank adds bitcoin", "summary": ""}))
        self.assertIn("india", nw.tag({"source": "T", "title": "RBI comments on crypto TDS", "summary": ""}))

    def test_coin_matching_by_ticker_and_name(self):
        a, b = nw.parse_rss(RSS, "T")
        self.assertEqual(nw.coins_in(a, ["SOL", "BTC"]), ["SOL"])
        self.assertEqual(nw.coins_in(b, ["SOL", "BTC"]), ["BTC"])
        self.assertEqual(nw.coins_in({"title": "SOLO token launches", "summary": ""}, ["SOL"]), [])

    def test_ids_are_stable(self):
        a, _ = nw.parse_rss(RSS, "T")
        self.assertEqual(nw.item_id(a), nw.item_id(dict(a)))


if __name__ == "__main__":
    unittest.main()
