from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
import threading
from urllib.request import urlopen
import json

from autotrader.dashboard import web as server


class FakeEngine:
    def get(self):
        return {"status": "running", "claude_busy": False, "last": {}}


class Structure(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.pages = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            self.ids.append(values["id"])
        if "data-page" in values:
            self.pages.append(values["data-page"])


def test_dashboard_page_has_every_section():
    html = (server.HERE + "/index.html")
    with open(html) as fh:
        text = fh.read()
    parsed = Structure()
    parsed.feed(text)
    assert len(parsed.ids) == len(set(parsed.ids))
    assert set(parsed.pages) == {"command", "markets", "positions", "brain", "research", "performance", "system", "strategies"}
    assert "autotrader/dashboard" not in text


def test_dashboard_serves_assets_and_injects_post_token(monkeypatch, tmp_path):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(FakeEngine()))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        root = f"http://127.0.0.1:{httpd.server_address[1]}"
        page = urlopen(root + "/brain").read().decode()
        css = urlopen(root + "/styles.css").read().decode()
        js = urlopen(root + "/app.js").read().decode()
        assert server.api.TOKEN in page
        assert "__TOKEN__" not in page
        assert ".ai-orb" in css
        assert 'fetch("/api/state"' in js
        assert '"X-Token":TOKEN' in js
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_raw_bar_endpoint_validates_and_returns_closed_ohlc(monkeypatch, tmp_path):
    class MarketData:
        def klines(self, symbol, interval, limit, market):
            assert (symbol, interval, market) == ("BTCUSDT", "1h", "perp")
            assert limit == 120
            return [{"t": 1_700_000_000_000, "o": 100.0, "h": 102.0, "l": 99.0,
                     "c": 101.0, "v": 12.0, "qv": 1_212.0}]

    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    monkeypatch.setattr(server, "load_tc", lambda: MarketData())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(FakeEngine()))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        root = f"http://127.0.0.1:{httpd.server_address[1]}"
        data = json.loads(urlopen(root + "/api/bars?symbol=BTCUSDT&interval=1h&market=perp&limit=120").read())
        assert data["symbol"] == "BTCUSDT"
        assert data["bars"][0]["c"] == 101.0
        assert data["levels"] == []
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)



def test_live_bar_is_the_forming_candle_and_failures_are_harmless():
    class Market:
        def _api(self, market, name):
            return f"{market}/{name}"

        def get(self, url, params):
            assert url == "perp/klines" and params["limit"] == 1
            return [[1_700_003_600_000, "101", "103", "100", "102.5", "7", 0, "700"]]

    bar = server.live_bar(Market(), "BTCUSDT", "1h", "perp")
    assert bar["live"] is True and bar["c"] == 102.5 and bar["t"] == 1_700_003_600_000
    assert server.live_bar(object(), "BTCUSDT", "1h", "perp") is None


def test_shutdown_finishes_cleanup_and_ignores_more_ctrl_c(monkeypatch, tmp_path):
    import signal as sig_mod
    import time
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    ignored = []
    monkeypatch.setattr(server.signal, "signal", lambda s, h: ignored.append((s, h)))   # do not touch pytest's handlers
    monkeypatch.setattr(server.api, "shutdown_pending", lambda tc: "Cancelled 1 resting limit entry")

    class Eng:
        def __init__(self):
            self.stop = threading.Event()
    eng = Eng()
    server.shutdown(server.load_tc(), eng)
    assert eng.stop.is_set() and (sig_mod.SIGINT, sig_mod.SIG_IGN) in ignored
    events = (tmp_path / "events.jsonl").read_text()
    assert "stopping" in events and "stopped. Cancelled 1 resting limit entry" in events

    monkeypatch.setattr(server.api, "shutdown_pending", lambda tc: time.sleep(2) or "late")
    server.shutdown(server.load_tc(), Eng(), limit_s=0.2)                              # never hangs
    assert "did not finish in time" in (tmp_path / "events.jsonl").read_text()
