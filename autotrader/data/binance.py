"""Binance public market data (no API key). Stdlib only.

Spot klines come from data-api.binance.vision (market-data-only mirror).
Perp klines and funding come from fapi.binance.com; those need Futures
access from your location, so they fail soft with a clear message.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np

from ..core import INTERVAL_MS, Bars

SPOT_KLINES = "https://data-api.binance.vision/api/v3/klines"
PERP_KLINES = "https://fapi.binance.com/fapi/v1/klines"
PERP_FUNDING = "https://fapi.binance.com/fapi/v1/fundingRate"
UA = {"User-Agent": "autotrader-research/0.1"}


class DataError(RuntimeError):
    pass


def _get(url, params, retries=5):
    q = url + "?" + urllib.parse.urlencode(params)
    delay = 1.0
    last = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(q, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (418, 429):          # rate limited: back off
                time.sleep(delay * 5)
            elif e.code in (451, 403):        # geo / permission block: do not retry
                raise DataError(f"HTTP {e.code} from {url}: not available from this location") from e
            elif 400 <= e.code < 500:
                raise DataError(f"HTTP {e.code} from {url}: {e.read()[:200]!r}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        time.sleep(delay)
        delay = min(delay * 2, 30)
    raise DataError(f"failed after {retries} tries: {last}")


def fetch_klines(symbol, interval, start_ms, end_ms, market="spot", pause=0.05, progress=None):
    """Return Bars for [start_ms, end_ms). Only fully closed bars are kept."""
    if interval not in INTERVAL_MS:
        raise DataError(f"unknown interval {interval}")
    url = SPOT_KLINES if market == "spot" else PERP_KLINES
    step = INTERVAL_MS[interval]
    now = int(time.time() * 1000)
    rows = []
    cur = start_ms
    while cur < end_ms:
        batch = _get(url, {"symbol": symbol, "interval": interval, "startTime": cur,
                           "endTime": end_ms - 1, "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        nxt = int(batch[-1][0]) + step
        if nxt <= cur:
            break
        cur = nxt
        if progress:
            progress(len(rows))
        time.sleep(pause)
    rows = [r for r in rows if int(r[0]) + step <= now]   # drop the still-forming bar
    if not rows:
        return Bars(*(np.array([], dtype=np.int64),) + (np.array([]),) * 5, interval=interval)
    a = np.array([[float(x) for x in r[:6]] for r in rows])
    return Bars(a[:, 0].astype(np.int64), a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5], interval)


def fetch_funding(symbol, start_ms, end_ms, pause=0.05):
    """Perp funding history: returns (times_ms int64, rates float)."""
    rows = []
    cur = start_ms
    while cur < end_ms:
        batch = _get(PERP_FUNDING, {"symbol": symbol, "startTime": cur, "endTime": end_ms - 1,
                                    "limit": 1000})
        if not batch:
            break
        rows.extend(batch)
        nxt = int(batch[-1]["fundingTime"]) + 1
        if nxt <= cur:
            break
        cur = nxt
        time.sleep(pause)
    t = np.array([int(r["fundingTime"]) for r in rows], dtype=np.int64)
    f = np.array([float(r["fundingRate"]) for r in rows])
    return t, f
