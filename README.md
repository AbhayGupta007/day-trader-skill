# The Day Trader skill (crypto edition)

11 Claude skills for crypto trading on Binance: scan every pair, track the news, time every entry and exit, read the derivatives market, and replay every outcome before you risk a dollar.

This is a crypto port of Jake Schincariol's
[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
(MIT). The US-stock version (Yahoo, Nasdaq, SEC EDGAR, Alpaca, NYSE hours)
lives on the `main` branch; this branch rebuilds every skill for Binance spot
and USDⓈ-M perpetual futures: 24/7 markets, UTC days with IST shown next to
them, long and short, leverage with liquidation checks, and funding.

Free, MIT. Market data is Binance's public API: no key needed to scan,
analyse or simulate. Only the order executor needs keys, and it uses the
**Binance Demo Trading** account by default.

With the manual skills, no trade goes through until you say yes. The autonomous desk
(`python -m autotrader.dashboard`) is different: once you switch trading ON there, Claude and
the strategies it deploys trade the demo account by themselves within your limits, until you
switch it off or press the emergency stop.

## Install

As a plugin, in Claude Code, from a local clone of this branch:

```
/plugin marketplace add ./day-trader-skill
/plugin install day-trader-skill@day-trader-skill
```

Or copy the folders (keep `trader-common` next to the skills; every tool
imports it):

```bash
cp -r day-trader-skill/trader-* ~/.claude/skills/
```

The tools need Python 3.8 or newer and nothing else: standard library only.

## The eleven

| command | job | what it does |
| --- | --- | --- |
| `/trader-scanner` | Chart Scanner | Scans Binance pairs for setups, long and short: breakouts and breakdowns, flags, RSI extremes, volume surges, session opening-range breaks. |
| `/trader-news` | News Monitor | Binance listings, delistings and news, plus CoinTelegraph, Decrypt and CoinDesk, matched to your coins and tagged. |
| `/trader-entry` | Entry Timer | Watches a setup bar by bar and calls the first close through the level, long or short. |
| `/trader-exit` | Exit Planner | Stop, target and time stop before you enter, rounded to the tick, with fees shown in R. |
| `/trader-timemachine` | Time Machine | Replays the next hours 10,000 times from the coin's own bars, plus every past day with the same bracket. |
| `/trader-risk` | Risk Manager | PASS or BLOCK against your limits: max loss, daily loss (UTC day), leverage, isolated margin, liquidation distance, Binance rules. |
| `/trader-budget` | Budget Manager | Sizes to your max loss, picks the lowest leverage that fits, estimates liquidation and funding, writes the exact Binance requests. |
| `/trader-broker` | Order Executor | Sends approved orders to Binance (Demo by default), with exchange-side stops, never without your yes. |
| `/trader-alerts` | Price Alerts | Stop, target, levels, % moves, times (UTC or IST), funding warnings; the crypto clock. |
| `/trader-analyst` | Market Structure Analyst | Funding, open interest, long/short ratios, taker flow and basis: who is crowded. |
| `/trader-whales` | Whale Tracker | Large prints on the tape and what the top futures traders are doing. |

## How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
scanner -> news -> analyst -> entry -> exit -> timemachine -> budget -> risk -> broker   (one trade)
alerts: stop, target, exit-by                                                            (while it is open)
news / analyst / whales                                                                  (any time)
```

1. Copy `trader-budget/config.example.json` to `trader/config.json` and set
   your budget, max loss per trade, daily loss limit and max leverage.
2. `/trader-scanner` finds pairs that match a rule.
3. `/trader-news` and `/trader-analyst` check what is moving them and who is crowded.
4. `/trader-entry` waits for a closed bar through the level.
5. `/trader-exit` sets stop, target and exit-by.
6. `/trader-timemachine` gives the honest odds.
7. `/trader-budget` sizes it; `/trader-risk` checks it.
8. `/trader-broker` shows the ticket. You type yes. Claude Code asks you to allow the command. Only then is it sent.
9. `/trader-alerts` watches the levels; Binance holds the stop orders even if your PC is off.

## The tools

```bash
python3 trader-scanner/scan.py universe                    # Binance pairs by 24h volume
python3 trader-scanner/scan.py daily                       # setups on closed daily bars
python3 trader-scanner/scan.py orb --market perp           # session opening-range breaks
python3 trader-news/news.py --coins BTC SOL
python3 trader-analyst/structure.py BTC ETH
python3 trader-whales/whales.py BTC --minutes 10
python3 trader-entry/entry.py check SOL --write
python3 trader-exit/exit.py plan --stop or-far --target 2R --write
python3 trader-timemachine/timemachine.py run --write
python3 trader-budget/size.py --write
python3 trader-risk/check.py
python3 trader-broker/ticket.py show
python3 trader-alerts/alerts.py add --from-plan
python3 trader-alerts/alerts.py clock
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline on synthetic bars and cover every rule: setups, triggers,
stop rounding, fee refusals, sizing, leverage and liquidation, every risk
block, the broker's three gates, side-aware alerts, news tagging and matching,
and the market-structure reads.

## The trading desk

`autotrader/.venv/bin/python -m autotrader.dashboard` starts the whole tool: a local
dashboard where Claude analyses the market with all the skills, reads charts,
reviews its open trades, runs a pre-trade check before every new trade, and
trades on Binance Demo once you grant permission. Every trade's real result is
recorded and a weekly self-review turns them into Claude's playbook. The demo is
practice for live trading. See `autotrader/bot/README.md` (how to run it) and
`AUTONOMOUS_PLAN.md` (status and plan).
It opens at http://127.0.0.1:8766.

## The research engine

`autotrader/` is a separate, numpy-based research engine (see
`AUTONOMOUS_PLAN.md`): five years of Binance data, an honest backtester (next
bar fills, fees, slippage, funding, liquidation), a look-ahead detector,
walk-forward testing, a strategy library with chart-pattern detectors, and a
leaderboard that compares every strategy with random entries. The trading desk
(`autotrader/bot/`, `autotrader/dashboard/`) is built on it.

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It cannot see the future. Most people who day trade lose money,
and leverage makes losses faster. Decide for yourself.

**In the manual skills, no trade goes through until you say yes.** Only `/trader-broker` can send an
order, and only after `/trader-risk` passed that exact order today, you typed
yes for it, and you allowed the command in Claude Code's permission prompt.
Never add the broker's `place` or `flatten` commands to an allow list.

**Demo first.** `"mode": "demo"` is the default. Live needs `"mode": "live"`
and `"i_accept_live_trading_risk": true` in your own config, and live keys in
your own environment. Use live keys with trading only, withdrawals disabled,
and an IP whitelist.

**Leverage.** Isolated margin only, a leverage ceiling you set (3x in the
example), and a stop that must sit well inside the estimated liquidation
price. Leverage never changes the loss at your stop; it changes how close
liquidation is.

**A stop is a plan, not a guarantee.** In a crash a stop can fill well past
its price. Perps can be auto-deleveraged. Exchanges have outages.

**Demo is kinder than live.** Demo fills come from a demo book. A strategy
that works on demo has proven its plumbing, not its profits.

**The data is Binance's.** Other exchanges can differ. The news feeds and the
announcement endpoint are public but unofficial and can change.

**Access.** Check that you may use Binance and Binance Futures where you live.
The tool does not calculate taxes.

## Files

```
trader-common/      tc.py: Binance public data, time (UTC/IST), config, indicators, offline mode
trader-scanner/     SKILL.md, scan.py
trader-news/        SKILL.md, news.py
trader-entry/       SKILL.md, entry.py
trader-exit/        SKILL.md, exit.py
trader-timemachine/ SKILL.md, timemachine.py
trader-risk/        SKILL.md, check.py
trader-budget/      SKILL.md, size.py, config.example.json
trader-broker/      SKILL.md, ticket.py
trader-alerts/      SKILL.md, alerts.py, alerts.example.json
trader-analyst/     SKILL.md, structure.py
trader-whales/      SKILL.md, whales.py
tests/              unittest suite (offline)
autotrader/         research engine (numpy) and the trading desk (bot/, dashboard/)
AUTONOMOUS_PLAN.md  the plan for the self-learning trader
```

MIT. Original stock pack by [Jake Schincariol](https://opusjake.ai); crypto port on this branch.
