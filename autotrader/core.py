"""Shared types. Bars are columnar numpy arrays; timestamps are UTC ms."""

from dataclasses import dataclass

import numpy as np

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000,
    "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000,
}
MS_PER_YEAR = 365 * 86_400_000


@dataclass
class Bars:
    t: np.ndarray   # open time, UTC ms (int64)
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray
    interval: str = "1h"

    def __len__(self):
        return len(self.t)

    def slice(self, a, b):
        return Bars(self.t[a:b], self.o[a:b], self.h[a:b], self.l[a:b],
                    self.c[a:b], self.v[a:b], self.interval)

    @property
    def interval_ms(self):
        return INTERVAL_MS[self.interval]

    @property
    def bars_per_year(self):
        return MS_PER_YEAR / self.interval_ms


@dataclass
class Signals:
    """Per-bar decisions made using data up to and including that bar's close.

    side:        +1 long, -1 short, 0 nothing
    stop_dist:   absolute price distance of the stop from entry (must be > 0 where side != 0)
    target_dist: absolute price distance of the target (NaN = none)
    leverage:    leverage the strategy wants (clipped by the engine and risk guard)
    max_hold:    exit at close after this many bars (0 = no time stop)
    trail:       trailing-stop distance (NaN = fixed stop); ratchets from the best price
    """
    side: np.ndarray
    stop_dist: np.ndarray
    target_dist: np.ndarray
    leverage: np.ndarray
    max_hold: np.ndarray
    trail: np.ndarray = None

    def __post_init__(self):
        if self.trail is None:
            self.trail = np.full(len(self.side), np.nan)

    @staticmethod
    def empty(n):
        return Signals(np.zeros(n, np.int8), np.full(n, np.nan), np.full(n, np.nan),
                       np.ones(n), np.zeros(n, np.int64), np.full(n, np.nan))


def resample(b, interval):
    """Aggregate bars to a coarser interval aligned to UTC boundaries.
    Incomplete groups (missing bars, or the still-forming last one) are dropped."""
    step = INTERVAL_MS[interval]
    if step % b.interval_ms:
        raise ValueError(f"cannot resample {b.interval} to {interval}")
    per = step // b.interval_ms
    key = b.t // step
    starts = np.flatnonzero(np.diff(key, prepend=key[0] - 1))
    counts = np.diff(np.append(starts, len(key)))
    full = counts == per
    s = starts[full]
    e = s + per
    return Bars(key[s] * step, b.o[s], np.maximum.reduceat(b.h, starts)[full],
                np.minimum.reduceat(b.l, starts)[full], b.c[e - 1],
                np.add.reduceat(b.v, starts)[full], interval)
