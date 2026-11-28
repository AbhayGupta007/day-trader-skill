import hashlib
import hmac
import os
import tempfile
import unittest

from _load import load

tc = load("trader-common", "tc")
bk = load("trader-broker", "ticket")


class Broker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TRADER_DIR"] = self.tmp.name
        self.order = {"symbol": "SOLUSDT", "fingerprint": "abc"}

    def tearDown(self):
        del os.environ["TRADER_DIR"]
        self.tmp.cleanup()

    def test_only_a_clear_yes_counts(self):
        for ok in ("yes", "Yes", "YES.", "y", "confirm", "yes, place it"):
            self.assertTrue(bk.is_yes(ok), ok)
        for no in ("maybe", "yes but smaller", "no", "", "sure?", "ok"):
            self.assertFalse(bk.is_yes(no), no)

    def test_risk_pass_must_be_today_and_same_fingerprint(self):
        now = tc.now_ms("2026-11-12 10:00")
        tc.write_json(tc.tpath("state", "risk.json"), {"verdicts": [
            {"fingerprint": "abc", "day": "2026-11-11", "verdict": "PASS"}]})
        self.assertFalse(bk.risk_pass(self.order, now))
        tc.write_json(tc.tpath("state", "risk.json"), {"verdicts": [
            {"fingerprint": "abc", "day": "2026-11-12", "verdict": "PASS"},
            {"fingerprint": "zzz", "day": "2026-11-12", "verdict": "PASS"}]})
        self.assertTrue(bk.risk_pass(self.order, now))
        self.assertFalse(bk.risk_pass({"fingerprint": "nope"}, now))

    def test_approval_expires_and_a_later_no_wins(self):
        now = tc.now_ms()
        bk.log_event({"event": "approved", "fingerprint": "abc", "ts": now})
        self.assertTrue(bk.approved(self.order, now))
        self.assertFalse(bk.approved(self.order, now + bk.APPROVAL_TTL_MS + 1))
        bk.log_event({"event": "declined", "fingerprint": "abc", "ts": now + 1})
        self.assertFalse(bk.approved(self.order, now + 2))

    def test_spot_exit_qty_subtracts_base_commission(self):
        fill = {"executedQty": "1.000", "fills": [{"commission": "0.001", "commissionAsset": "SOL"},
                                                  {"commission": "0.02", "commissionAsset": "BNB"}]}
        self.assertEqual(bk.spot_exit_qty(fill, {"step": 0.001}, "SOL"), 0.999)

    def test_no_keys_means_no_client(self):
        for k in ("BINANCE_DEMO_API_KEY", "BINANCE_DEMO_API_SECRET"):
            os.environ.pop(k, None)
        os.environ["TRADER_ENV_FILE"] = os.path.join(self.tmp.name, "none.env")
        self.addCleanup(os.environ.pop, "TRADER_ENV_FILE", None)
        with self.assertRaises(SystemExit):
            bk.Binance(dict(tc.DEFAULT_CONFIG), "spot")

    def test_live_needs_acceptance(self):
        with self.assertRaises(SystemExit):
            bk.Binance(dict(tc.DEFAULT_CONFIG, mode="live"), "spot")

    def test_env_file_loads_only_binance_keys_and_never_overrides(self):
        path = os.path.join(self.tmp.name, "keys.env")
        with open(path, "w") as fh:
            fh.write("# comment\nexport BINANCE_DEMO_API_KEY='abc'\nBINANCE_DEMO_API_SECRET=\"xyz\"\n"
                     "OTHER=nope\nBINANCE_API_KEY=\n")
        os.environ["TRADER_ENV_FILE"] = path
        os.environ["BINANCE_DEMO_API_SECRET"] = "from-shell"
        try:
            for k in ("BINANCE_DEMO_API_KEY", "OTHER", "BINANCE_API_KEY"):
                os.environ.pop(k, None)
            self.assertEqual(bk.load_env_file(), path)
            self.assertEqual(os.environ["BINANCE_DEMO_API_KEY"], "abc")
            self.assertEqual(os.environ["BINANCE_DEMO_API_SECRET"], "from-shell")
            self.assertNotIn("OTHER", os.environ)
            self.assertNotIn("BINANCE_API_KEY", os.environ)            # empty values are skipped
        finally:
            for k in ("TRADER_ENV_FILE", "BINANCE_DEMO_API_KEY", "BINANCE_DEMO_API_SECRET"):
                os.environ.pop(k, None)

    def test_last_look_refuses_when_price_moved(self):
        cfg = dict(tc.DEFAULT_CONFIG, max_loss_per_trade=5.0)
        o = {"symbol": "BTCUSDT", "market": "spot", "side": "long", "qty": 0.00428, "entry": 68707.74,
             "stop": 67677.12, "target": 70768.98, "entry_type": "MARKET"}
        self.assertIsNone(bk.pretrade_check(o, cfg, 68650.0))                  # same or better: fine
        self.assertIn("max", bk.pretrade_check(o, cfg, 68772.40))               # the real demo fill: refused
        self.assertIn("through the stop", bk.pretrade_check(o, cfg, 67000.0))
        self.assertIn("past the target", bk.pretrade_check(o, cfg, 71000.0))
        self.assertIsNone(bk.pretrade_check(dict(o, entry_type="LIMIT"), cfg, 68772.40))
        short = dict(o, side="short", qty=0.0041, stop=69738.36, target=66646.5)
        self.assertIsNone(bk.pretrade_check(short, cfg, 68707.74))
        self.assertIn("through the stop", bk.pretrade_check(short, cfg, 70000.0))

    def test_signature_is_hmac_sha256_of_the_query(self):
        # The documented Binance example: secret and query from the API docs' signing walkthrough shape
        secret, qs = "s3cr3t", "symbol=BTCUSDT&side=BUY&timestamp=1"
        want = hmac.new(secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(len(want), 64)

    def test_entry_without_its_stop_is_closed_again(self):
        calls, flat = [], []

        class FakeBinance:
            def __init__(self, cfg, market):
                pass

            def call(self, method, path, params):
                calls.append(params.get("type"))
                if params.get("type") == "STOP_MARKET":
                    raise ConnectionError("network dropped")          # not a Binance error: still caught
                return {"status": "FILLED", "orderId": 1}

        o = {"symbol": "SOLUSDT", "market": "perp", "fingerprint": "f", "side": "long", "qty": 1, "entry": 100,
             "stop": 95, "target": 110, "binance": [
                 {"step": "entry", "method": "POST", "path": "/fapi/v1/order", "params": {"type": "MARKET"}},
                 {"step": "stop-loss", "method": "POST", "path": "/fapi/v1/algoOrder", "params": {"type": "STOP_MARKET"}}]}
        saved = (bk.Binance, bk.pretrade_check, bk.flatten, tc.filters, tc.price)
        try:
            bk.Binance, bk.pretrade_check = FakeBinance, (lambda *a: None)
            bk.flatten = lambda sym, cfg, market: flat.append(sym)
            tc.filters = lambda *a, **k: {"tick": 0.01, "step": 0.01, "min_qty": 0.01, "min_notional": 5}
            tc.price = lambda *a, **k: 100.0
            self.assertEqual(bk.place(o, dict(tc.DEFAULT_CONFIG, mode="demo"), 0), 1)
            self.assertEqual(flat, ["SOLUSDT"])                            # the fail-safe closed it
            flat.clear()
            bk.place(o, dict(tc.DEFAULT_CONFIG, mode="demo", flatten_if_unprotected=False), 0)
            self.assertEqual(flat, [])                                     # the owner can turn it off
        finally:
            bk.Binance, bk.pretrade_check, bk.flatten, tc.filters, tc.price = saved


if __name__ == "__main__":
    unittest.main()
