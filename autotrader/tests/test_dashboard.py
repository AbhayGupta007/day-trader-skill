import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from autotrader.dashboard import server
from autotrader.dashboard import web as page_server


class FakeEngine:
    def __init__(self):
        self.calls = []

    def get(self):
        return {"status": "running", "claude_busy": False, "last": {}}

    def run_claude(self, reason):
        self.calls.append(("session", reason))

    def emergency_stop(self):
        self.calls.append(("emergency",))
        return []


@pytest.fixture
def srv(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADER_DIR", str(tmp_path))
    eng = FakeEngine()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), page_server.make_handler(eng))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", eng, tmp_path
    httpd.shutdown()


def call(url, body=None, token=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST",
                                 headers={"Content-Type": "application/json", **({"X-Token": token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_page_carries_the_token_and_state_loads(srv):
    url, _, _ = srv
    code, html = call(url + "/")
    assert code == 200 and server.TOKEN in html
    code, body = call(url + "/api/state")
    d = json.loads(body)
    assert code == 200 and d["permission"]["trading"] is False and d["permission"]["account"] == "demo"


def test_buttons_need_the_token(srv):
    url, eng, _ = srv
    assert call(url + "/api/emergency", {})[0] == 403
    assert call(url + "/api/permission", {"trading": True})[0] == 403
    assert eng.calls == []


def test_permission_toggle_on_demo(srv):
    url, _, tmp = srv
    code, body = call(url + "/api/permission", {"trading": True, "account": "demo"}, server.TOKEN)
    assert code == 200 and json.loads(body)["trading"] is True
    assert json.loads((tmp / "permission.json").read_text())["trading"] is True
    events = (tmp / "events.jsonl").read_text()
    assert "trading ON on DEMO" in events


def test_live_needs_typed_confirmation_and_readiness(srv):
    url, _, tmp = srv
    code, body = call(url + "/api/permission", {"trading": True, "account": "live", "confirm": "yes"}, server.TOKEN)
    assert code == 400 and "type LIVE" in json.loads(body)["error"]
    code, body = call(url + "/api/permission", {"trading": True, "account": "live", "confirm": "LIVE"}, server.TOKEN)
    assert code == 400 and json.loads(body)["missing"]                    # guard profile does not allow live yet
    assert not (tmp / "permission.json").exists() or json.loads((tmp / "permission.json").read_text())["account"] == "demo"


def test_session_and_emergency_buttons(srv):
    url, eng, _ = srv
    assert call(url + "/api/session", {}, server.TOKEN)[0] == 200
    assert call(url + "/api/emergency", {}, server.TOKEN)[0] == 200
    import time
    time.sleep(0.2)
    assert ("emergency",) in eng.calls and any(c[0] == "session" for c in eng.calls)


def test_no_file_can_be_fetched_outside_the_page(srv):
    url, _, _ = srv
    assert call(url + "/charts/..%2F..%2F.env")[0] == 404
    assert call(url + "/..%2F..%2F.env")[0] == 404
