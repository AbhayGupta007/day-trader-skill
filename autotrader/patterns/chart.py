"""Chart patterns with objective, testable rules.

Each detector returns PatternHits: per-bar side (+1/-1/0) on the BREAKOUT bar,
plus the pattern's own stop and target prices (absolute). All detectors walk
forward bar by bar and only use pivots whose confirm bar is <= the current bar.
"""

from dataclasses import dataclass

import numpy as np

from .swings import alternate, swings


@dataclass
class PatternHits:
    side: np.ndarray
    stop: np.ndarray
    target: np.ndarray
    name: str = ""
    meta: dict = None          # breakout bar -> {"pivots": [...], "neckline": price} for drawing/explaining

    @staticmethod
    def empty(n, name=""):
        return PatternHits(np.zeros(n, np.int8), np.full(n, np.nan), np.full(n, np.nan), name, {})


def _walk(n, piv):
    """Yield (i, zigzag-so-far) each time a new pivot confirms."""
    j = 0
    known = []
    for i in range(n):
        changed = False
        while j < len(piv) and piv[j].confirm <= i:
            known.append(piv[j])
            j += 1
            changed = True
        yield i, alternate(known) if changed else None


def double_top_bottom(h, l, c, k=5, tol=0.015, min_depth=0.03, max_wait=60):
    """Double bottom: L1, H, L2 with L1 ~ L2 and H at least min_depth above them;
    long when close breaks above H. Double top is the mirror (short)."""
    n = len(c)
    out = PatternHits.empty(n, "double_top_bottom")
    piv = swings(h, l, k)
    armed = None   # (side, neckline, stop, target, expires)
    zz = []
    for i, new in _walk(n, piv):
        if new is not None:
            zz = new
            if len(zz) >= 3:
                a, m, b = zz[-3], zz[-2], zz[-1]
                if a.kind == "L" and b.kind == "L" and abs(b.price - a.price) / a.price <= tol \
                        and (m.price - max(a.price, b.price)) / m.price >= min_depth:
                    lo = min(a.price, b.price)
                    armed = (1, m.price, lo, m.price + (m.price - lo), i + max_wait, [a, m, b])
                elif a.kind == "H" and b.kind == "H" and abs(b.price - a.price) / a.price <= tol \
                        and (min(a.price, b.price) - m.price) / m.price >= min_depth:
                    hi = max(a.price, b.price)
                    armed = (-1, m.price, hi, m.price - (hi - m.price), i + max_wait, [a, m, b])
        if armed is not None:
            side, neck, stop, tgt, exp, pivs = armed
            if i > exp or (side > 0 and c[i] < stop) or (side < 0 and c[i] > stop):
                armed = None
            elif (side > 0 and c[i] > neck) or (side < 0 and c[i] < neck):
                out.side[i], out.stop[i], out.target[i] = side, stop, tgt
                out.meta[i] = {"pivots": pivs, "neckline": neck}
                armed = None
    return out


def head_and_shoulders(h, l, c, k=5, shoulder_tol=0.03, max_wait=60):
    """H&S top: highs S1 < Head > S2 with S1 ~ S2, troughs T1, T2 form the neckline;
    short on a close below the neckline. Inverse H&S is the mirror (long)."""
    n = len(c)
    out = PatternHits.empty(n, "head_and_shoulders")
    piv = swings(h, l, k)
    armed = None
    for i, zz in _walk(n, piv):
        if zz is not None and len(zz) >= 5:
            s1, t1, hd, t2, s2 = zz[-5:]
            if s1.kind == "H" and hd.price > max(s1.price, s2.price) \
                    and abs(s1.price - s2.price) / hd.price <= shoulder_tol:
                neck = (t1.price + t2.price) / 2
                armed = (-1, neck, s2.price, neck - (hd.price - neck), i + max_wait, [s1, t1, hd, t2, s2])
            elif s1.kind == "L" and hd.price < min(s1.price, s2.price) \
                    and abs(s1.price - s2.price) / hd.price <= shoulder_tol:
                neck = (t1.price + t2.price) / 2
                armed = (1, neck, s2.price, neck + (neck - hd.price), i + max_wait, [s1, t1, hd, t2, s2])
        if armed is not None:
            side, neck, stop, tgt, exp, pivs = armed
            if i > exp or (side > 0 and c[i] < stop) or (side < 0 and c[i] > stop):
                armed = None
            elif (side > 0 and c[i] > neck) or (side < 0 and c[i] < neck):
                out.side[i], out.stop[i], out.target[i] = side, stop, tgt
                out.meta[i] = {"pivots": pivs, "neckline": neck}
                armed = None
    return out


def triangle(h, l, c, k=5, max_wait=40, flat_tol=0.005):
    """Converging swings: last two highs not rising and last two lows not falling
    (symmetrical, ascending or descending). Trade the first close outside."""
    n = len(c)
    out = PatternHits.empty(n, "triangle")
    piv = swings(h, l, k)
    armed = None
    for i, zz in _walk(n, piv):
        if zz is not None and len(zz) >= 4:
            hs = [p for p in zz[-4:] if p.kind == "H"]
            ls = [p for p in zz[-4:] if p.kind == "L"]
            if len(hs) == 2 and len(ls) == 2:
                h1, h2 = hs
                l1, l2 = ls
                highs_ok = h2.price <= h1.price * (1 + flat_tol)
                lows_ok = l2.price >= l1.price * (1 - flat_tol)
                converging = (h2.price - l2.price) < (h1.price - l1.price)
                if highs_ok and lows_ok and converging:
                    height = h1.price - l1.price
                    armed = (h2.price, l2.price, height, i + max_wait, [h1, h2, l1, l2])
        if armed is not None:
            top, bot, height, exp, pivs = armed
            if i > exp:
                armed = None
            elif c[i] > top:
                out.side[i], out.stop[i], out.target[i] = 1, bot, c[i] + height
                out.meta[i] = {"pivots": pivs}
                armed = None
            elif c[i] < bot:
                out.side[i], out.stop[i], out.target[i] = -1, top, c[i] - height
                out.meta[i] = {"pivots": pivs}
                armed = None
    return out


def flag(h, l, c, atr, impulse_bars=8, impulse_atr=4.0, flag_bars=6, flag_frac=0.5):
    """Bull flag: a strong impulse (>= impulse_atr ATRs over impulse_bars),
    then a tight pause (range <= flag_frac of the impulse), then a close above
    the pause's high. Bear flag is the mirror."""
    h, l, c, atr = (np.asarray(x, float) for x in (h, l, c, atr))
    n = len(c)
    out = PatternHits.empty(n, "flag")
    for i in range(impulse_bars + flag_bars + 1, n):
        a = atr[i - flag_bars - 1]
        if not np.isfinite(a) or a <= 0:
            continue
        fs, fe = i - flag_bars, i            # flag bars [fs, fe)
        imp = c[fs - 1] - c[fs - 1 - impulse_bars]
        fh, fl = h[fs:fe].max(), l[fs:fe].min()
        if abs(imp) < impulse_atr * a or (fh - fl) > flag_frac * abs(imp):
            continue
        if imp > 0 and c[i] > fh:
            out.side[i], out.stop[i], out.target[i] = 1, fl, c[i] + abs(imp)
        elif imp < 0 and c[i] < fl:
            out.side[i], out.stop[i], out.target[i] = -1, fh, c[i] - abs(imp)
        if out.side[i]:
            out.meta[i] = {"impulse": (fs - 1 - impulse_bars, fs - 1), "flag": (fs, fe - 1, fh, fl)}
    return out


CHART_PATTERNS = {
    "double_top_bottom": double_top_bottom,
    "head_and_shoulders": head_and_shoulders,
    "triangle": triangle,
    "flag": flag,
}
