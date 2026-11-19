"""The owner's controls for Claude, set on the dashboard (trader/pro/controls.json).

  claude_pace   normal: Claude looks every 15-60 min; fast: at least every 15 min (uses the Claude plan faster)
  strategies    the owner's limits on the strategies Claude writes and runs by itself:
                enabled (master switch), max_risk_pct per trade, daily_loss_pct (all strategies together),
                max_open positions, max_live strategies, max_leverage
Claude cannot change these. Every value is clamped to BOUNDS.
"""

import os

PACES = ("normal", "fast")
DEFAULTS = {"enabled": True, "max_risk_pct": 0.25, "daily_loss_pct": 1.0, "max_open": 3, "max_live": 3,
            "max_leverage": 5}
BOUNDS = {"max_risk_pct": (0.02, 1.0), "daily_loss_pct": (0.2, 5.0), "max_open": (1, 10), "max_live": (1, 10),
          "max_leverage": (1, 10)}
INTS = {"max_open", "max_live", "max_leverage"}


def _file(tc):
    from .pro import pdir
    return os.path.join(pdir(tc), "controls.json")


def load(tc):
    d = tc.read_json(_file(tc), None) or {}
    return {"claude_pace": d.get("claude_pace") if d.get("claude_pace") in PACES else "normal",
            "strategies": {**DEFAULTS, **(d.get("strategies") or {})}, "updated": d.get("updated")}


def set_pace(tc, pace):
    if pace not in PACES:
        raise ValueError(f"pace must be one of {', '.join(PACES)}")
    d = load(tc)
    d.update(claude_pace=pace, updated=tc.now_ms())
    tc.write_json(_file(tc), d)
    return d


def clean(changes):
    """Validate and clamp strategy limits. Returns (accepted, problems)."""
    ok, bad = {}, []
    for k, v in (changes or {}).items():
        if k not in DEFAULTS:
            bad.append(f"unknown setting {k!r}")
        elif k == "enabled":
            ok[k] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        else:
            try:
                x = float(v)
            except (TypeError, ValueError):
                bad.append(f"{k}: a number")
                continue
            lo, hi = BOUNDS[k]
            x = min(max(x, lo), hi)
            ok[k] = int(round(x)) if k in INTS else round(x, 4)
    return ok, bad


def update_strategy_limits(tc, changes):
    ok, bad = clean(changes)
    if ok:
        d = load(tc)
        d["strategies"].update(ok)
        d["updated"] = tc.now_ms()
        tc.write_json(_file(tc), d)
    return load(tc)["strategies"], bad
