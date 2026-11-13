# autotrader (Phase 1: data + honest backtester)

See `../AUTONOMOUS_PLAN.md` for the full plan. This is Phase 1 only: no trading,
no API keys, no AI yet.

```bash
cd day-trader-skill
python3 -m venv autotrader/.venv && autotrader/.venv/bin/pip install -r autotrader/requirements.txt
PY=autotrader/.venv/bin/python
$PY -m pytest autotrader/tests -q
$PY -m autotrader fetch --symbol BTCUSDT --interval 1h --years 5            # spot, cached
$PY -m autotrader fetch --symbol BTCUSDT --interval 1h --years 5 --market perp   # + funding
$PY -m autotrader baseline --symbol BTCUSDT --interval 1h
$PY -m autotrader backtest --strategy ema_cross --params '{"fast":20,"slow":100}'
$PY -m autotrader walkforward --strategy ema_cross --market perp
$PY -m autotrader lookahead --strategy ema_cross
$PY -m autotrader.research.leaderboard                       # every strategy, 5 coins, spot+perp, 1h+4h
$PY -m autotrader.research.leaderboard --tag trend --strategies ema_cross,tsmom --markets spot --tfs 4h,1d
$PY -m autotrader.research.gallery                           # real pattern examples -> knowledge/img/
$PY -m autotrader.knowledge.build                            # regenerate the measured knowledge pages
```

The knowledge base for humans is in [knowledge/](knowledge/README.md).

| piece | where |
|---|---|
| Binance public data + cache + quality checks | `data/` |
| Causal indicators | `indicators/` |
| Engine (next-bar fills, fees, slippage, stop-first ties, gaps, funding, liquidation guard) | `backtest/engine.py` |
| Metrics incl. India 30% no-loss-offset after-tax | `backtest/metrics.py` |
| Look-ahead detector, walk-forward | `backtest/validate.py` |
| Baseline strategies (reference points only) | `strategies/` |
| Run log (for the multiple-testing penalty) | `results.py` -> `results.db` |

Known simplifications (to be lifted in later phases): one position at a time,
one symbol per run, funding charged at exit only (not marked intra-trade),
slippage is a simple model, 1h bars max resolution tested so far.
