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
import math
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


DEFAULT_COST_BUFFER_PCT = 0.15     # fees + slippage for entry and exit, as a % of the position (planned loss only)
EXIT_MARKETS = ("spot", "perp")    # what the executor can close: exits never depend on which markets allow ENTRIES
PROFILE_NUMBERS = {"max_leverage": 1, "max_position_pct": 0, "max_loss_per_trade_pct": 0, "daily_loss_limit_pct": 0,
                   "max_open_positions": 0, "cost_buffer_pct": 0}     # name: lowest valid value


def _num(x):
    """A finite float from an order or context value, or None for anything else (missing, text, NaN, infinity)."""
    if isinstance(x, bool):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _profile(raw):
    """The sealed pro_trader profile, checked and normalized once. Returns (profile, problems).
    Numbers must be real JSON numbers (not text, not true/false), finite and not below their lowest valid value;
    require_stop must be true or false; allowed_modes / allowed_markets must be lists of text. A bad value is a
    problem (new positions and stop changes are refused until a human fixes the file and re-seals), never a crash
    and never a silently disabled check."""
    prof, bad = {}, []
    for k, lo in PROFILE_NUMBERS.items():
        v = raw.get(k)
        if v is None:
            prof[k] = None
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < lo:
            bad.append(f"the sealed profile's {k} is invalid ({v!r}): fix limits.locked.json and re-seal")
            prof[k] = None
        else:
            prof[k] = float(v)
    rs = raw.get("require_stop", False)
    if not isinstance(rs, bool):
        bad.append(f"the sealed profile's require_stop must be true or false ({rs!r}): fix limits.locked.json and re-seal")
    prof["require_stop"] = rs is True
    for k, dflt in (("allowed_modes", ["demo"]), ("allowed_markets", ["spot", "perp"])):
        v = raw.get(k, dflt)
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            bad.append(f"the sealed profile's {k} must be a list of names ({v!r}): fix limits.locked.json and re-seal")
            v = []
        prof[k] = v
    return prof, bad


def _levels(side, price, stop, target, reasons):
    """Stop on the losing side and target on the winning side of a known price. Missing side or price: refused."""
    if stop is None and target is None:
        return
    if side not in ("long", "short") or price is None:
        reasons.append("the side and a known price are needed to check the stop/target: refused")
        return
    up = side == "long"
    if stop is not None and ((up and stop >= price) or (not up and stop <= price)):
        reasons.append(f"the stop {stop:g} is on the wrong side of the price {price:g} for a {side}")
    if target is not None and ((up and target <= price) or (not up and target >= price)):
        reasons.append(f"the target {target:g} is on the wrong side of the price {price:g} for a {side}")


def _level(order, key, reasons):
    """A stop or target from the order: None when absent, else a positive finite float (or a refusal reason)."""
    if order.get(key) in (None, ""):
        return None
    v = _num(order.get(key))
    if v is None or v <= 0:
        reasons.append(f"the {key} must be a positive number (got {order.get(key)!r})")
        return None
    return v


def _price(*values):
    for x in values:
        v = _num(x)
        if v is not None and v > 0:
            return v
    return None


def check_pro(order, ctx, lim=None):
    """Guard for Claude as the trader and for the strategies it deploys (profile `pro_trader`).
      close / cancel  always pass for a market the executor can close (spot, perp), in any mode: the account can
                      always get flat, whatever the profile allows for new entries
      modify          a protection change, allowed in any mode but checked: the stop (required when the profile
                      says so, since a modify replaces the current one) and the target must be positive numbers on
                      the right sides of a known price
      open            only the modes and markets the sealed profile permits, with valid numbers, and within every
                      limit set to a number in the profile
    order: {symbol, market, action, side, margin_usdt, leverage, stop, target, limit_price?}
    ctx:   {mode, equity, price, open_positions, day_loss_pct}
      open_positions counts perp positions, spot holdings and resting limit entries (each is exposure)
      day_loss_pct   today's loss so far as a % of equity (realized + open), 0 when the day is positive
    Everything fails closed: missing, non-finite, non-positive or wrong-side values, an unknown equity, price, side,
    daily loss or position count, or an invalid sealed profile refuse the order with a reason (never a crash).
    The loss at the stop is the PLANNED loss: the price-to-stop move on the whole position plus a cost buffer
    (cost_buffer_pct, default 0.15%) for fees and slippage; gaps through the stop, funding and price moves before
    the fill can make the real loss larger."""
    lim, bad_profile = _profile((lim or limits()).get("pro_trader", {}))
    action = order.get("action")
    reasons = []
    if action in ("close", "cancel"):
        if order.get("market") not in EXIT_MARKETS:
            return False, [f"market {order.get('market')!r} cannot be closed by this tool"]
        return True, []
    if action == "modify":
        if order.get("market") not in EXIT_MARKETS:
            return False, [f"market {order.get('market')!r} is not one this tool manages"]
        reasons += bad_profile
        stop, target = _level(order, "stop", reasons), _level(order, "target", reasons)
        if stop is None and lim["require_stop"] and not any("stop must be" in r for r in reasons):
            reasons.append("a stop is required: a modify replaces the current stop")
        _levels(order.get("side"), _price(ctx.get("price")), stop, target, reasons)
        return (not reasons), reasons
    if action != "open":
        return False, [f"unknown action {action!r}"]
    # ---- a new position: where it may trade, and its numbers
    reasons += bad_profile
    if ctx.get("mode") not in lim["allowed_modes"]:
        reasons.append(f"mode {ctx.get('mode')!r} is not allowed for the Claude trader")
    if order.get("market") not in lim["allowed_markets"]:
        reasons.append(f"market {order.get('market')!r} is not allowed for new positions")
    side = order.get("side")
    if side not in ("long", "short"):
        reasons.append(f"side must be long or short (got {side!r})")
    if order.get("market") == "spot" and side == "short":
        reasons.append("spot cannot be sold short (use market perp)")
    eq = _num(ctx.get("equity"))
    if eq is None or eq <= 0:
        reasons.append("the account equity is unknown or not positive: no new positions")
    margin = _num(order.get("margin_usdt"))
    if margin is None or margin <= 0:
        reasons.append(f"margin_usdt must be a positive number (got {order.get('margin_usdt')!r})")
    lev = 1.0
    if order.get("market") == "perp":
        lev = _num(order.get("leverage"))
        if lev is None or lev < 1:
            reasons.append(f"leverage must be a number of at least 1 (got {order.get('leverage')!r})")
    price = _price(ctx.get("price"), order.get("limit_price"))
    stop, target = _level(order, "stop", reasons), _level(order, "target", reasons)
    _levels(side, price, stop, target, reasons)
    if reasons:
        return False, reasons
    notional = margin * lev                                           # the exposure, not just the margin
    # ---- the owner's limits (a number in the profile = enforced; null = off)
    if lim["require_stop"] and stop is None:
        reasons.append("a stop is required")
    if lim["max_leverage"] is not None and lev > lim["max_leverage"]:
        reasons.append(f"leverage {lev:g}x is over {lim['max_leverage']:g}x")
    if lim["max_position_pct"] is not None and notional > eq * lim["max_position_pct"] / 100:
        reasons.append(f"position {notional:.2f} USDT is over {lim['max_position_pct']:g}% of equity")
    if lim["max_loss_per_trade_pct"] is not None:
        if stop is None or price is None:
            reasons.append("a stop and a known price are required to check the loss per trade")
        else:
            buffer = DEFAULT_COST_BUFFER_PCT if lim["cost_buffer_pct"] is None else lim["cost_buffer_pct"]
            loss = notional * (abs(price - stop) / price + buffer / 100)
            if loss > eq * lim["max_loss_per_trade_pct"] / 100:
                reasons.append(f"planned loss at the stop {loss:.2f} USDT (incl. {buffer:g}% costs) is over "
                               f"{lim['max_loss_per_trade_pct']:g}% of equity")
    if lim["max_open_positions"] is not None:
        n = _num(ctx.get("open_positions"))
        if n is None or n < 0:
            reasons.append("the number of open positions is unknown")
        elif n >= lim["max_open_positions"]:
            reasons.append(f"already {int(n)} open positions or resting entries")
    if lim["daily_loss_limit_pct"] is not None:
        day = _num(ctx.get("day_loss_pct"))
        if day is None:
            reasons.append("today's loss is unknown, so the daily loss limit cannot be checked")
        elif day >= lim["daily_loss_limit_pct"]:
            reasons.append(f"daily loss limit reached ({day:.2f}% today)")
    return (not reasons), reasons
