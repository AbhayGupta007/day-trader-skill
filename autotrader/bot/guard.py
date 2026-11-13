"""The locked guard. Every order the bot wants passes through `check()`.

LOCKED: the AI, the brain and any self-improvement code must never edit this
file or limits.locked.json. Both are fingerprinted (SHA-256) in guard.sha256;
`verify()` refuses to trade when the fingerprints do not match. A human
changes a limit by editing limits.locked.json and running
`python -m autotrader.bot seal`.

Rules (exits are always allowed, so the bot can always get flat):
  * mode must be allowed (watch / demo; live only if a human adds it)
  * symbol whitelist, spot only, no leverage
  * position after the order <= max_alloc_pct of equity
  * order value <= max_order_pct of equity
  * a disaster stop is required, between the min and max distance
  * at most max_orders_per_day orders per UTC day
  * kill switch: a STOP file in the bot's state folder blocks every entry
  * drawdown breaker: equity more than max_drawdown_pct below its peak blocks entries
"""

import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LIMITS = os.path.join(HERE, "limits.locked.json")
SEAL = os.path.join(HERE, "guard.sha256")
LOCKED_FILES = (os.path.join(HERE, "guard.py"), LIMITS)


class GuardError(RuntimeError):
    pass


def _digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def seal():
    doc = {os.path.basename(p): _digest(p) for p in LOCKED_FILES}
    with open(SEAL, "w") as fh:
        json.dump(doc, fh, indent=2)
    return doc


def verify():
    """Raise GuardError if guard.py or the limits changed since the last seal."""
    if not os.path.exists(SEAL):
        raise GuardError("guard is not sealed: run `python -m autotrader.bot seal` after reviewing the limits")
    with open(SEAL) as fh:
        want = json.load(fh)
    for p in LOCKED_FILES:
        name = os.path.basename(p)
        if want.get(name) != _digest(p):
            raise GuardError(f"{name} changed since it was sealed. Review it, then re-seal. Trading refused.")
    return True


def limits():
    with open(LIMITS) as fh:
        return json.load(fh)


def check(order, ctx, lim=None):
    """order: {symbol, side ('buy'|'sell'), value, position_after_value, stop_pct, market, leverage}
    ctx:   {mode, equity, peak_equity, orders_today, kill_switch}
    Returns (ok: bool, reasons: list)."""
    lim = lim or limits()
    reasons = []
    exit_order = order["side"] == "sell" and order.get("position_after_value", 0) <= order.get("position_before_value", 0)
    if ctx["mode"] not in lim["allowed_modes"]:
        reasons.append(f"mode {ctx['mode']!r} is not allowed (allowed: {lim['allowed_modes']})")
    if order["symbol"] not in lim["allowed_symbols"]:
        reasons.append(f"{order['symbol']} is not on the whitelist")
    if order.get("market", "spot") != "spot" or float(order.get("leverage", 1)) > lim["max_leverage"]:
        reasons.append("only unleveraged spot orders are allowed")
    if exit_order:
        return (not reasons), reasons                    # getting out is never blocked by the limits below
    eq = ctx["equity"]
    if ctx.get("kill_switch"):
        reasons.append("kill switch is on (STOP file present): no new entries")
    if ctx.get("peak_equity") and eq < ctx["peak_equity"] * (1 - lim["max_drawdown_pct"] / 100):
        reasons.append(f"drawdown breaker: equity {eq:.2f} is more than {lim['max_drawdown_pct']}% below the "
                       f"peak {ctx['peak_equity']:.2f}")
    if order["position_after_value"] > eq * lim["max_alloc_pct"] / 100 * 1.001:
        reasons.append(f"position would be {order['position_after_value']:.2f}, over {lim['max_alloc_pct']}% of equity")
    if order["value"] > eq * lim["max_order_pct"] / 100 * 1.001:
        reasons.append(f"order value {order['value']:.2f} is over {lim['max_order_pct']}% of equity")
    sp = order.get("stop_pct")
    if sp is None or not (lim["disaster_stop_min_pct"] <= sp <= lim["disaster_stop_max_pct"]):
        reasons.append(f"a disaster stop between {lim['disaster_stop_min_pct']}% and "
                       f"{lim['disaster_stop_max_pct']}% is required (got {sp})")
    if ctx["orders_today"] >= lim["max_orders_per_day"]:
        reasons.append(f"{ctx['orders_today']} orders today: limit {lim['max_orders_per_day']}")
    return (not reasons), reasons


def check_pro(order, ctx, lim=None):
    """Guard for Claude as the trader (profile `pro_trader`). The owner chose no
    trading limits; what remains is demo-only, known markets and isolated margin
    on perps. Any limit set to a number in the profile is enforced. Exits always pass.
    order: {symbol, market, action ('open'|'close'|'modify'), margin_usdt, leverage, stop}
    ctx:   {mode, equity, open_positions, day_loss_pct}"""
    lim = (lim or limits()).get("pro_trader", {})
    reasons = []
    if ctx["mode"] not in lim.get("allowed_modes", ["demo"]):
        reasons.append(f"mode {ctx['mode']!r} is not allowed for the Claude trader")
    if order.get("market") not in lim.get("allowed_markets", ["spot", "perp"]):
        reasons.append(f"market {order.get('market')!r} is not allowed")
    if order.get("action") != "open":
        return (not reasons), reasons
    if order.get("market") == "spot" and order.get("side") == "short":
        reasons.append("spot cannot be sold short (use market perp)")
    if lim.get("max_leverage") is not None and float(order.get("leverage", 1)) > lim["max_leverage"]:
        reasons.append(f"leverage over {lim['max_leverage']}x")
    if lim.get("max_position_pct") is not None and ctx["equity"] > 0 and \
            order.get("margin_usdt", 0) > ctx["equity"] * lim["max_position_pct"] / 100:
        reasons.append(f"position over {lim['max_position_pct']}% of equity")
    if lim.get("max_open_positions") is not None and ctx["open_positions"] >= lim["max_open_positions"]:
        reasons.append(f"already {ctx['open_positions']} open positions")
    if lim.get("daily_loss_limit_pct") is not None and ctx.get("day_loss_pct", 0) >= lim["daily_loss_limit_pct"]:
        reasons.append("daily loss limit reached")
    if lim.get("require_stop") and not order.get("stop"):
        reasons.append("a stop is required")
    return (not reasons), reasons
