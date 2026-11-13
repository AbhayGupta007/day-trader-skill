"""Sanity checks on a Bars series. Bad data silently ruins backtests."""

import numpy as np


def check_bars(b, max_wick_pct=0.30):
    n = len(b)
    if n == 0:
        return {"bars": 0, "ok": False, "problems": ["empty"]}
    step = b.interval_ms
    dt = np.diff(b.t)
    gaps = np.where(dt > step)[0]
    problems = []
    dup = int((dt == 0).sum())
    if dup:
        problems.append(f"{dup} duplicate timestamps")
    if (dt < 0).any():
        problems.append("timestamps not sorted")
    bad_ohlc = int(((b.h < b.l) | (b.h < np.maximum(b.o, b.c)) | (b.l > np.minimum(b.o, b.c))).sum())
    if bad_ohlc:
        problems.append(f"{bad_ohlc} bars with inconsistent OHLC")
    nonpos = int((b.c <= 0).sum() + (b.o <= 0).sum())
    if nonpos:
        problems.append(f"{nonpos} non-positive prices")
    wick = int(((b.h - b.l) / np.where(b.c > 0, b.c, 1) > max_wick_pct).sum())
    missing = int(((dt[gaps] // step) - 1).sum()) if len(gaps) else 0
    return {
        "bars": n,
        "first": int(b.t[0]), "last": int(b.t[-1]),
        "gaps": int(len(gaps)), "missing_bars": missing,
        "extreme_range_bars": wick,
        "zero_volume_bars": int((b.v == 0).sum()),
        "problems": problems,
        "ok": not problems,
    }
