"""Binance error -1021 (clock drift) re-syncs the clock and retries once; other errors are not retried."""
import pytest

from autotrader.bot.skills import skill


def _client(responses):
    broker = skill("broker")
    b = object.__new__(broker.Binance)
    b.market, b.offset, b.calls = "perp", 0, []

    def raw(method, path, params, signed=True):
        b.calls.append(path)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    b._raw = raw
    return b, broker


def test_clock_drift_resyncs_and_retries_once():
    b, broker = _client([broker_err(-1021), {"serverTime": 0}, {"ok": True}])
    assert b.call("GET", "/fapi/v2/account", {}) == {"ok": True}
    assert b.calls == ["/fapi/v2/account", "/fapi/v1/time", "/fapi/v2/account"]


def test_other_errors_are_not_retried():
    b, broker = _client([broker_err(-2019)])
    with pytest.raises(broker.BinanceError):
        b.call("POST", "/fapi/v1/order", {})
    assert b.calls == ["/fapi/v1/order"]


def broker_err(code):
    return skill("broker").BinanceError(code, "x")
