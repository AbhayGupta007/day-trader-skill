"""On-disk cache (npz) with incremental update."""

import os
import time

import numpy as np

from ..core import INTERVAL_MS, Bars
from . import binance

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")


def _path(market, symbol, interval):
    return os.path.join(CACHE, f"{market}_{symbol}_{interval}.npz")


def _fpath(symbol):
    return os.path.join(CACHE, f"funding_{symbol}.npz")


def _save_bars(p, b):
    os.makedirs(CACHE, exist_ok=True)
    np.savez_compressed(p + ".tmp.npz", t=b.t, o=b.o, h=b.h, l=b.l, c=b.c, v=b.v)
    os.replace(p + ".tmp.npz", p)


def _load_bars(p, interval):
    z = np.load(p)
    return Bars(z["t"], z["o"], z["h"], z["l"], z["c"], z["v"], interval)


def merge(a, b):
    """Union of two Bars by timestamp (b wins on overlap), sorted, deduplicated."""
    t = np.concatenate([a.t, b.t])
    cols = {k: np.concatenate([getattr(a, k), getattr(b, k)]) for k in "ohlcv"}
    order = np.argsort(t, kind="stable")
    t = t[order]
    keep = np.ones(len(t), bool)
    keep[:-1] = t[1:] != t[:-1]            # on duplicates keep the later one (b)
    return Bars(t[keep], *(cols[k][order][keep] for k in "ohlcv"), interval=a.interval)


def get_bars(symbol, interval, start_ms=None, end_ms=None, market="spot", refresh=True,
             progress=None):
    """Cached bars for [start_ms, end_ms). Downloads only what is missing."""
    end_ms = end_ms or int(time.time() * 1000)
    start_ms = start_ms if start_ms is not None else end_ms - 5 * 365 * 86_400_000
    p = _path(market, symbol, interval)
    have = _load_bars(p, interval) if os.path.exists(p) else None
    if refresh:
        step = INTERVAL_MS[interval]
        pieces = []
        if have is None or len(have) == 0:
            pieces.append((start_ms, end_ms))
        else:
            if start_ms < int(have.t[0]):
                pieces.append((start_ms, int(have.t[0])))
            if end_ms > int(have.t[-1]) + step:
                pieces.append((int(have.t[-1]) + step, end_ms))
        for a, b in pieces:
            new = binance.fetch_klines(symbol, interval, a, b, market, progress=progress)
            if len(new):
                have = new if have is None or len(have) == 0 else merge(have, new)
        if have is not None and pieces:
            _save_bars(p, have)
    if have is None:
        raise binance.DataError(f"no cached data for {market} {symbol} {interval}; run fetch")
    a = int(np.searchsorted(have.t, start_ms, side="left"))
    b = int(np.searchsorted(have.t, end_ms, side="left"))
    return have.slice(a, b)


def get_funding(symbol, start_ms=None, end_ms=None, refresh=True):
    end_ms = end_ms or int(time.time() * 1000)
    start_ms = start_ms if start_ms is not None else end_ms - 5 * 365 * 86_400_000
    p = _fpath(symbol)
    if os.path.exists(p):
        z = np.load(p)
        t, f = z["t"], z["f"]
    else:
        t, f = np.array([], np.int64), np.array([])
    if refresh:
        pieces = []
        if len(t) == 0:
            pieces.append((start_ms, end_ms))
        else:
            if start_ms < int(t[0]) - 8 * 3_600_000:          # backfill older history
                pieces.append((start_ms, int(t[0])))
            if end_ms > int(t[-1]) + 8 * 3_600_000:           # and add newer records
                pieces.append((int(t[-1]) + 1, end_ms))
        changed = False
        for a, b in pieces:
            nt, nf = binance.fetch_funding(symbol, a, b)
            if len(nt):
                t, f = np.concatenate([t, nt]), np.concatenate([f, nf])
                changed = True
        if changed:
            order = np.argsort(t, kind="stable")
            t, f = t[order], f[order]
            keep = np.ones(len(t), bool)
            keep[1:] = t[1:] != t[:-1]
            t, f = t[keep], f[keep]
            os.makedirs(CACHE, exist_ok=True)
            np.savez_compressed(p + ".tmp.npz", t=t, f=f)
            os.replace(p + ".tmp.npz", p)
    m = (t >= start_ms) & (t < end_ms)
    return t[m], f[m]
