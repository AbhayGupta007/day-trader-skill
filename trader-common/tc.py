"""Shared helpers for the crypto trader skills. Python 3.8+, stdlib only.

Every skill does:  sys.path.insert(0, <skill dir>/../trader-common); import tc

Data: Binance public endpoints, no key needed.
  spot market data  https://data-api.binance.vision   (market-data-only mirror)
  USD-M perps       https://fapi.binance.com
Time: everything is stored in UTC (ms). Shown in UTC and your display zone
(config `display_tz_offset`, default +05:30 IST).

Offline / tests: set TC_OFFLINE=<dir> to answer every request from saved
files (TC_RECORD=1 also saves live answers there). Same request -> same file.
"""

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SPOT_DATA = "https://data-api.binance.vision"
PERP_DATA = "https://fapi.binance.com"
TRADE_HOSTS = {
    ("demo", "spot"): "https://demo-api.binance.com",
    ("demo", "perp"): "https://demo-fapi.binance.com",
    ("live", "spot"): "https://api.binance.com",
    ("live", "perp"): "https://fapi.binance.com",
}
INTERVAL_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
               "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000,
               "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000}
QUOTES = ("USDT", "USDC", "FDUSD", "BTC", "ETH", "BNB")
UA = {"User-Agent": "trader-skills/3.0"}

DEFAULT_CONFIG = {
    "mode": "demo",                      # demo | live  (live only by your own edit)
    "market": "spot",                    # spot | perp
    "quote": "USDT",
    "budget": 1000.0,                    # account size the sizing assumes, in quote currency
    "max_loss_per_trade": 10.0,          # quote currency lost if the stop fills
    "max_loss_per_trade_pct": 1.0,       # ...or this % of budget, whichever is smaller
    "daily_loss_limit": 30.0,            # per UTC day
    "max_trades_per_day": 5,
    "min_reward_risk": 1.5,
    "max_position_pct": 50.0,            # notional cap as % of budget (x leverage on perps)
    "max_leverage": 3.0,                 # hard ceiling for perps
    "liq_safety": 0.5,                   # stop must sit within this share of the distance to liquidation
    "cash_buffer_pct": 10.0,
    "max_hold_hours": 24,                # time stop: crypto never closes, so you pick one
    "slippage_buffer_pct": 0.05,         # market orders are sized as if they fill this much worse
    "blocked_symbols": [],
    "allow_short": True,                 # perps only; spot is long-only
    "display_tz_offset": "+05:30",
}


class TCError(RuntimeError):
    pass


# ---------------------------------------------------------------- files

def trader_dir():
    return os.environ.get("TRADER_DIR", os.path.join(os.getcwd(), "trader"))


def tpath(*parts):
    return os.path.join(trader_dir(), *parts)


def read_json(path, default=None):
    try:
        with open(path) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as e:
        raise TCError(f"{path} is not valid JSON: {e}") from e


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=2, default=str)
    os.replace(tmp, path)


def load_config(path=None):
    cfg = dict(DEFAULT_CONFIG)
    user = read_json(path or tpath("config.json"), {}) or {}
    cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    if cfg["market"] not in ("spot", "perp"):
        raise TCError("config market must be spot or perp")
    if cfg["mode"] not in ("demo", "live"):
        raise TCError("config mode must be demo or live")
    return cfg


# ---------------------------------------------------------------- time

def _tz(offset):
    sign = -1 if offset.startswith("-") else 1
    hh, mm = offset.lstrip("+-").split(":")
    return timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))


def now_ms(now=None):
    """`now` is an optional 'YYYY-MM-DD HH:MM' in UTC (pins the clock for replays/tests)."""
    if now:
        return int(datetime.strptime(now, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp() * 1000)
    env = os.environ.get("TC_NOW")
    if env:
        return now_ms(env)
    return int(time.time() * 1000)


def fmt_ms(ms, cfg=None, both=True):
    u = datetime.fromtimestamp(ms / 1000, timezone.utc)
    s = u.strftime("%Y-%m-%d %H:%M UTC")
    if both:
        off = (cfg or DEFAULT_CONFIG).get("display_tz_offset", "+05:30")
        if off not in ("+00:00", "00:00"):
            s += " (" + u.astimezone(_tz(off)).strftime("%H:%M") + f" {'IST' if off == '+05:30' else off})"
    return s


def utc_day(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- symbols

def norm_symbol(s, quote="USDT"):
    s = s.strip().upper().replace("/", "").replace("-", "")
    return s if any(s.endswith(q) and len(s) > len(q) for q in QUOTES) else s + quote


def base_asset(sym):
    for q in QUOTES:
        if sym.endswith(q) and len(sym) > len(q):
            return sym[: -len(q)]
    return sym


# ---------------------------------------------------------------- http

def _offline_file(url):
    d = os.environ.get("TC_OFFLINE")
    if not d:
        return None
    return os.path.join(d, hashlib.sha1(url.encode()).hexdigest()[:16] + ".json")


def get(url, params=None, retries=4, raw=False):
    """GET JSON (or text with raw=True). Honors TC_OFFLINE / TC_RECORD."""
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    off = _offline_file(full)
    if off and os.path.exists(off):
        with open(off) as fh:
            data = json.load(fh)
        return data["text"] if raw else data["json"]
    if off and not os.environ.get("TC_RECORD"):
        raise TCError(f"offline: no saved answer for {full}")
    delay, last = 1.0, None
    for _ in range(retries):
        try:
            req = urllib.request.Request(full, headers=dict(UA, **{"User-Agent": "Mozilla/5.0 trader-skills"}))
            with urllib.request.urlopen(req, timeout=20) as r:
                text = r.read().decode("utf-8", "replace")
            out = text if raw else json.loads(text)
            if off:
                os.makedirs(os.path.dirname(off), exist_ok=True)
                with open(off, "w") as fh:
                    json.dump({"url": full, "text": text} if raw else {"url": full, "json": out}, fh)
            return out
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (403, 451):
                raise TCError(f"HTTP {e.code}: {url} is not available from this location") from e
            if e.code in (418, 429):
                time.sleep(delay * 5)
            elif 400 <= e.code < 500:
                raise TCError(f"HTTP {e.code} from {url}: {e.read()[:200]!r}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            last = e
        time.sleep(delay)
        delay = min(delay * 2, 20)
    raise TCError(f"request failed: {last}")


def data_host(market):
    return SPOT_DATA if market == "spot" else PERP_DATA


def _api(market, path):
    return data_host(market) + ("/api/v3/" if market == "spot" else "/fapi/v1/") + path


# ---------------------------------------------------------------- market data

def klines(symbol, interval, limit=500, market="spot", start=None, end=None, now=None):
    """Closed bars only, oldest first: dicts t,o,h,l,c,v,qv (qv = quote volume)."""
    p = {"symbol": symbol, "interval": interval, "limit": min(limit, 1000 if market == "spot" else 1500)}
    if start is not None:
        p["startTime"] = int(start)
    if end is not None:
        p["endTime"] = int(end)
    rows = get(_api(market, "klines"), p)
    step = INTERVAL_MS[interval]
    cut = now_ms(now)
    out = []
    for r in rows:
        t = int(r[0])
        if t + step <= cut:
            out.append({"t": t, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]),
                        "v": float(r[5]), "qv": float(r[7])})
    return out


def klines_range(symbol, interval, start, end, market="spot", now=None):
    out, cur = [], int(start)
    step = INTERVAL_MS[interval]
    while cur < end:
        batch = klines(symbol, interval, 1000, market, cur, end - 1, now)
        if not batch:
            break
        out.extend(batch)
        nxt = batch[-1]["t"] + step
        if nxt <= cur:
            break
        cur = nxt
    return out


def ticker_24h(market="spot", symbols=None):
    """All symbols in one request (or the given list)."""
    if symbols and len(symbols) == 1:
        return [get(_api(market, "ticker/24hr"), {"symbol": symbols[0]})]
    rows = get(_api(market, "ticker/24hr"))
    if symbols:
        want = set(symbols)
        rows = [r for r in rows if r["symbol"] in want]
    return rows


def price(symbol, market="spot"):
    return float(get(_api(market, "ticker/price"), {"symbol": symbol})["price"])


def exchange_info(market="spot", symbol=None):
    p = {"symbol": symbol} if symbol and market == "spot" else None
    return get(_api(market, "exchangeInfo"), p)


def filters(symbol, market="spot"):
    """tick, step, min_qty, min_notional for a symbol."""
    info = exchange_info(market, symbol)
    for s in info["symbols"]:
        if s["symbol"] == symbol:
            f = {x["filterType"]: x for x in s["filters"]}
            lot = f.get("MARKET_LOT_SIZE") if market == "perp" else None
            lot = f.get("LOT_SIZE") or lot
            notional = f.get("NOTIONAL") or f.get("MIN_NOTIONAL") or {}
            return {
                "status": s.get("status"),
                "tick": float(f["PRICE_FILTER"]["tickSize"]),
                "step": float(lot["stepSize"]),
                "min_qty": float(lot["minQty"]),
                "min_notional": float(notional.get("minNotional", notional.get("notional", 5.0))),
            }
    raise TCError(f"{symbol} not found on Binance {market}")


def premium(symbol):
    """Perp mark price, index price, last funding rate, next funding time."""
    r = get(PERP_DATA + "/fapi/v1/premiumIndex", {"symbol": symbol})
    return {"mark": float(r["markPrice"]), "index": float(r["indexPrice"]),
            "funding": float(r["lastFundingRate"]), "next_funding": int(r["nextFundingTime"])}


# ---------------------------------------------------------------- rounding

def _dec(step):
    s = f"{step:.12f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def round_step(x, step, mode="down"):
    import math
    n = x / step
    n = math.floor(n + 1e-9) if mode == "down" else math.ceil(n - 1e-9) if mode == "up" else round(n)
    return round(n * step, _dec(step))


# ---------------------------------------------------------------- indicators (lists in, lists out)

def sma(xs, n):
    out = [None] * len(xs)
    s = 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(xs, n):
    out = [None] * len(xs)
    if len(xs) < n:
        return out
    out[n - 1] = sum(xs[:n]) / n
    a = 2 / (n + 1)
    for i in range(n, len(xs)):
        out[i] = out[i - 1] + a * (xs[i] - out[i - 1])
    return out


def _rma(xs, n, first):
    out = [None] * len(xs)
    if len(xs) < first + n:
        return out
    out[first + n - 1] = sum(xs[first:first + n]) / n
    for i in range(first + n, len(xs)):
        out[i] = out[i - 1] + (xs[i] - out[i - 1]) / n
    return out


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return [None] * len(closes)
    d = [0.0] + [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    ag = _rma([max(x, 0) for x in d], n, 1)
    al = _rma([max(-x, 0) for x in d], n, 1)
    out = []
    for g, l in zip(ag, al):
        if g is None:
            out.append(None)
        elif l == 0:
            out.append(100.0 if g > 0 else 50.0)
        else:
            out.append(100 - 100 / (1 + g / l))
    return out


def atr(bars, n=14):
    tr = []
    for i, b in enumerate(bars):
        pc = bars[i - 1]["c"] if i else b["c"]
        tr.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)) if i else b["h"] - b["l"])
    return _rma(tr, n, 0)


# ---------------------------------------------------------------- misc

def money(x, quote="USDT"):
    return f"{x:,.2f} {quote}"


def px(x):
    """Price with sensible precision for anything from 0.00001 to 100000."""
    if x == 0:
        return "0"
    a = abs(x)
    d = 2 if a >= 100 else 4 if a >= 1 else 6 if a >= 0.01 else 8
    return f"{x:,.{d}f}"


def die(msg, code=1):
    print(msg)
    sys.exit(code)
