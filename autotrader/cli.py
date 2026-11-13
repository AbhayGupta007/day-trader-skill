"""Command line: fetch data, check it, backtest, walk-forward, look-ahead test.

  python -m autotrader fetch --symbol BTCUSDT --interval 1h --years 5
  python -m autotrader check --symbol BTCUSDT --interval 1h
  python -m autotrader backtest --strategy ema_cross --symbol BTCUSDT --interval 1h
  python -m autotrader walkforward --strategy ema_cross --symbol BTCUSDT --interval 1h
  python -m autotrader lookahead --strategy ema_cross --symbol BTCUSDT --interval 1h
  python -m autotrader baseline --symbol BTCUSDT --interval 1h
"""

import argparse
import json
import sys
import time

from . import results
from .backtest import Config, Costs, check_lookahead, compute_metrics, run, walk_forward
from .core import INTERVAL_MS
from .data import get_bars, get_funding
from .data.quality import check_bars
from .strategies import REGISTRY

YEAR_MS = 365 * 86_400_000
DEFAULT_GRIDS = {
    "ema_cross": {"fast": [10, 20, 30], "slow": [50, 100, 200], "atr_mult": [1.5, 2.5]},
    "donchian_breakout": {"n": [20, 55, 100], "atr_mult": [1.5, 2.5]},
    "rsi2_reversion": {"lo": [5, 10, 15], "atr_mult": [1.5, 2.5]},
}


def _cfg(a):
    fee = 0.0005 if a.market == "perp" else 0.001
    return Config(market=a.market, start_equity=a.equity, risk_pct=a.risk, max_leverage=a.max_leverage,
                  costs=Costs(fee_rate=fee))


def _load(a, refresh=True):
    end = int(time.time() * 1000)
    bars = get_bars(a.symbol, a.interval, end - int(a.years * YEAR_MS), end, a.market, refresh=refresh)
    funding = None
    if a.market == "perp":
        try:
            funding = get_funding(a.symbol, end - int(a.years * YEAR_MS), end, refresh=refresh)
        except Exception as e:  # noqa: BLE001
            print(f"warning: no funding history ({e}); using an assumed rate", file=sys.stderr)
    return bars, funding


def _fmt(m):
    return "  ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in m.items())


def cmd_fetch(a):
    n = [0]

    def prog(k):
        n[0] = k
        print(f"\r  {k} bars", end="", file=sys.stderr)
    end = int(time.time() * 1000)
    b = get_bars(a.symbol, a.interval, end - int(a.years * YEAR_MS), end, a.market, progress=prog)
    print(f"\n{a.market} {a.symbol} {a.interval}: {len(b)} bars cached")
    if a.market == "perp":
        t, _ = get_funding(a.symbol, end - int(a.years * YEAR_MS), end)
        print(f"funding records: {len(t)}")


def cmd_check(a):
    b, _ = _load(a, refresh=False)
    print(json.dumps(check_bars(b), indent=2))


def _strategy(a):
    params = json.loads(a.params) if a.params else {}
    return REGISTRY[a.strategy], params


def cmd_backtest(a):
    bars, funding = _load(a)
    factory, params = _strategy(a)
    cfg = _cfg(a)
    res = run(bars, factory(**params)(bars), cfg, funding)
    m = compute_metrics(res, bars)
    results.log_run("backtest", a.strategy, params, a.market, a.symbol, a.interval, bars.t[0], bars.t[-1], m)
    print(_fmt(m))
    print("skipped:", res["skipped"])


def cmd_walkforward(a):
    bars, funding = _load(a)
    cfg = _cfg(a)
    grid = DEFAULT_GRIDS.get(a.strategy)
    if not grid:
        sys.exit("no default grid for this strategy")
    factory = REGISTRY[a.strategy]
    per_year = int(bars.bars_per_year)
    out = walk_forward(factory, grid, bars, cfg, train_bars=int(a.train_years * per_year),
                       test_bars=int(a.test_years * per_year), funding=funding)
    for w in out["windows"]:
        print(w["params"], _fmt({k: w["metrics"].get(k, 0) for k in ("trades", "return_pct", "sharpe", "max_drawdown_pct")}))
    summary = {k: v for k, v in out.items() if k != "windows"}
    results.log_run("walkforward", a.strategy, grid, a.market, a.symbol, a.interval, bars.t[0], bars.t[-1], summary)
    print("OUT-OF-SAMPLE:", _fmt(summary))


def cmd_lookahead(a):
    bars, _ = _load(a, refresh=False)
    factory, params = _strategy(a)
    bad = check_lookahead(factory(**params), bars)
    print("CLEAN: no look-ahead detected" if not bad else f"LOOK-AHEAD DETECTED at bars {bad}")
    return 1 if bad else 0


def cmd_baseline(a):
    bars, funding = _load(a)
    cfg = _cfg(a)
    bh = 100 * (bars.c[-1] / bars.c[0] - 1)
    print(f"{'BUY&HOLD (benchmark)':20s} return_pct={bh:.2f}  (no stops, no risk sizing, full exposure)")
    for name, factory in REGISTRY.items():
        res = run(bars, factory()(bars), cfg, funding)
        m = compute_metrics(res, bars)
        print(f"{name:20s}", _fmt({k: m.get(k, 0) for k in ("trades", "return_pct", "after_tax_return_pct", "sharpe", "max_drawdown_pct", "profit_factor")}))


def main(argv=None):
    p = argparse.ArgumentParser(prog="autotrader")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in [("fetch", cmd_fetch), ("check", cmd_check), ("backtest", cmd_backtest),
                     ("walkforward", cmd_walkforward), ("lookahead", cmd_lookahead), ("baseline", cmd_baseline)]:
        s = sub.add_parser(name)
        s.add_argument("--symbol", default="BTCUSDT")
        s.add_argument("--interval", default="1h", choices=sorted(INTERVAL_MS))
        s.add_argument("--market", default="spot", choices=["spot", "perp"])
        s.add_argument("--years", type=float, default=5.0)
        s.add_argument("--equity", type=float, default=10_000.0)
        s.add_argument("--risk", type=float, default=0.01)
        s.add_argument("--max-leverage", type=float, default=3.0)
        s.add_argument("--strategy", default="ema_cross", choices=sorted(REGISTRY))
        s.add_argument("--params", default="")
        s.add_argument("--train-years", type=float, default=1.5)
        s.add_argument("--test-years", type=float, default=0.5)
        s.set_defaults(fn=fn)
    a = p.parse_args(argv)
    return a.fn(a) or 0
