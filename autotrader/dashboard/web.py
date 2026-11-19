"""The dashboard page: serves index.html, app.js, styles.css and /api/bars, in front of the API in server.py.

The engine (engine.py) and the API (server.py) sit next to this file.
Only the presentation layer is new, so there is still one account watcher,
one permission model, and one execution path.
"""

import mimetypes
import os
import re
import signal
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from ..bot import pro
from ..bot.skills import ROOT, tc as load_tc
from . import server as api
from .engine import Engine


HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = {"/app.js", "/styles.css"}
PAGES = {"/", "/command", "/markets", "/positions", "/brain", "/research", "/performance", "/system", "/strategies"}
BAR_INTERVALS = {"15m", "1h", "4h", "1d"}
SYMBOL = re.compile(r"^[A-Z0-9]{2,16}USDT$")


def live_bar(tc, symbol, interval, market):
    """The candle still forming now (klines() returns closed bars only), marked live=True; None if unavailable."""
    try:
        rows = tc.get(tc._api(market, "klines"), {"symbol": symbol, "interval": interval, "limit": 1})
        r = rows[-1]
        return {"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]),
                "v": float(r[5]), "qv": float(r[7]), "live": True}
    except Exception:  # noqa: BLE001 - the chart still works with closed bars
        return None


def make_handler(engine):
    """Add the new dashboard's static files and routes in front of the proven API handler."""
    base = api.make_handler(engine)
    chart_tc = load_tc()

    class ClaudeHandler(base):
        def _asset(self, name):
            path = os.path.realpath(os.path.join(HERE, name.lstrip("/")))
            if os.path.dirname(path) != os.path.realpath(HERE) or not os.path.isfile(path):
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            mode = "rb" if not ctype.startswith("text/") and "javascript" not in ctype else "r"
            with open(path, mode) as fh:
                body = fh.read()
            if isinstance(body, str):
                body = body.replace("__TOKEN__", api.TOKEN)
                ctype += "; charset=utf-8"
            return self._send(200, body, ctype)

        def do_GET(self):
            if not self._local():
                return self._send(403, {"error": "wrong host"})
            path = unquote(urlsplit(self.path).path)
            if path in PAGES:
                return self._asset("index.html")
            if path in ASSETS:
                return self._asset(path)
            if path == "/api/bars":
                query = parse_qs(urlsplit(self.path).query)
                symbol = str(query.get("symbol", ["BTCUSDT"])[0]).upper()
                interval = str(query.get("interval", ["4h"])[0])
                market = str(query.get("market", ["perp"])[0])
                try:
                    limit = min(500, max(50, int(query.get("limit", [320])[0])))
                except (TypeError, ValueError):
                    return self._send(400, {"error": "limit must be an integer"})
                if not SYMBOL.fullmatch(symbol):
                    return self._send(400, {"error": "invalid USDT symbol"})
                if interval not in BAR_INTERVALS or market not in {"spot", "perp"}:
                    return self._send(400, {"error": "invalid chart interval or market"})
                try:
                    bars = chart_tc.klines(symbol, interval, limit, market)
                except Exception as error:  # noqa: BLE001 - returned as a bounded local error
                    return self._send(502, {"error": f"market data unavailable: {str(error)[:160]}"})
                live = live_bar(chart_tc, symbol, interval, market)
                if live and (not bars or live["t"] > bars[-1]["t"]):
                    bars.append(live)
                snapshot = engine.get().get("account") or {}
                position = next((p for p in snapshot.get("perp", {}).get("positions", []) if p.get("symbol") == symbol), None)
                levels = []
                if position:
                    levels.append({"price": position.get("entry"), "label": "ENTRY", "kind": "entry"})
                    if position.get("liquidation"):
                        levels.append({"price": position["liquidation"], "label": "LIQ", "kind": "liquidation"})
                for order in snapshot.get("perp", {}).get("stops_and_targets", []):
                    if order.get("symbol") != symbol:
                        continue
                    is_target = "TAKE" in str(order.get("type", ""))
                    levels.append({"price": order.get("trigger"), "label": "TARGET" if is_target else "STOP",
                                   "kind": "target" if is_target else "stop"})
                return self._send(200, {"symbol": symbol, "interval": interval, "market": market,
                                        "bars": bars, "levels": levels})
            return super().do_GET()

    return ClaudeHandler


def serve(port=8766, open_browser=True):
    os.environ["TRADER_DIR"] = os.path.join(ROOT, "trader", "pro")
    os.makedirs(os.environ["TRADER_DIR"], exist_ok=True)
    tc = load_tc()
    instance_lock = pro.instance_lock(tc, "the Claude dashboard")  # noqa: F841 - held for process lifetime
    engine = Engine()
    engine.start()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(engine))
    url = f"http://127.0.0.1:{port}"
    print(f"Claude dashboard: {url}   (Ctrl+C to stop; positions remain protected on Binance)")
    pro.event(tc, "start", "Claude dashboard started")

    if open_browser:
        try:
            import webbrowser
            threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        except Exception:  # noqa: BLE001
            pass

    def stop(*_):
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, stop)
        except (ValueError, OSError, AttributeError):
            pass

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        shutdown(tc, engine, httpd)


def shutdown(tc, engine, httpd=None, limit_s=60):
    """Clean stop: cancel resting limit entries (nobody would protect a fill while the tool is off). A second
    Ctrl+C must not cut this short, so further signals are ignored while it runs; it gives up after limit_s."""
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, signal.SIG_IGN)
        except (ValueError, OSError, AttributeError):
            pass
    print("\nStopping the Claude dashboard: cancelling resting limit orders on Binance. Please wait "
          "(up to a minute); pressing Ctrl+C again is ignored.", flush=True)
    pro.event(tc, "stop", "Claude dashboard stopping: cancelling resting limit orders")
    engine.stop.set()
    result = {}
    worker = threading.Thread(target=lambda: result.update(msg=api.shutdown_pending(tc)), daemon=True)
    worker.start()
    worker.join(limit_s)
    msg = result.get("msg") or ("WARNING: cancelling resting limit orders did not finish in time; check them in "
                                "the Binance app (start the dashboard again and it resumes following them)")
    print(msg, flush=True)
    if httpd is not None:
        httpd.server_close()
    pro.event(tc, "stop", f"Claude dashboard stopped. {msg}")
    print("Stopped. Open positions keep their stops and targets on Binance.", flush=True)

