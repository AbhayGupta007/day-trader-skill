"""Swing highs and lows, the building block of every chart pattern.

A pivot high at bar j means h[j] is the highest high of bars j-k..j+k. That
can only be known k bars later, at bar j+k: the "confirm" bar. Detectors may
only use a pivot from its confirm bar onward. That is what keeps them causal.
"""

from dataclasses import dataclass

import numpy as np


@dataclass
class Pivot:
    confirm: int   # first bar at which this pivot is known
    at: int        # bar where the extreme happened
    price: float
    kind: str      # "H" or "L"


def swings(h, l, k=5):
    """All pivots, ordered by confirm bar."""
    h, l = np.asarray(h, float), np.asarray(l, float)
    n = len(h)
    out = []
    if n < 2 * k + 1:
        return out
    w = 2 * k + 1
    hmax = np.lib.stride_tricks.sliding_window_view(h, w).max(axis=1)
    lmin = np.lib.stride_tricks.sliding_window_view(l, w).min(axis=1)
    for j in range(k, n - k):
        if h[j] == hmax[j - k] and h[j] > h[j - 1]:
            out.append(Pivot(j + k, j, float(h[j]), "H"))
        if l[j] == lmin[j - k] and l[j] < l[j - 1]:
            out.append(Pivot(j + k, j, float(l[j]), "L"))
    out.sort(key=lambda p: (p.confirm, p.at))
    return out


def alternate(pivots):
    """Collapse runs of same-kind pivots to the most extreme one (zig-zag)."""
    zz = []
    for p in pivots:
        if zz and zz[-1].kind == p.kind:
            better = p.price > zz[-1].price if p.kind == "H" else p.price < zz[-1].price
            if better:
                zz[-1] = Pivot(p.confirm, p.at, p.price, p.kind)
        else:
            zz.append(p)
    return zz
