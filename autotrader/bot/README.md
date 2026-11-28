# The trading desk (start here)

```bash
cd "/mnt/data/Insta bot/day-trader-skill"
autotrader/.venv/bin/python -m autotrader.dashboard
```

This starts the whole tool and opens the dashboard at http://127.0.0.1:8766 (only reachable from this computer).
Ctrl+C stops it cleanly: open positions keep their stops and targets on Binance, and **resting
limit orders are cancelled**, because nobody would place the stop of a fill while the tool is off. Only one copy
can run at a time. (`python -m autotrader.bot pro run` runs Claude without the dashboard, but checks resting orders
only once a minute and has no stop watchdog: use the dashboard.)

There is one dashboard, all in `autotrader/dashboard` (page, engine and API). Its pages:
Command, Markets, Positions, AI Brain (Claude's decisions), Research, Performance, System. See
`autotrader/dashboard/README.md`. Do not kill the process: a killed dashboard cannot cancel resting limit orders.

**Staying signed in:** Claude sessions run unattended, and a normal Claude sign-in expires. Run `claude setup-token`
once and put the token it prints into `.env` as `CLAUDE_CODE_OAUTH_TOKEN=...` (git-ignored; never paste it into a
chat). The trader and the self-review pass it to the Claude CLI; Claude itself cannot read `.env`.

## Your controls

| Control | What it does |
|---|---|
| **Trading permission** | OFF (default) = Claude analyses and only *suggests*. ON = its decisions are placed on the demo account. Granting it wakes Claude within a minute. |
| **Claude may manage open trades** | Shown only while permission is OFF and something is open. ON = Claude may close trades, move their stop/target and cancel resting orders, but open nothing new. Every revoke resets it to OFF. |
| **Ask Claude now** | Runs a session immediately. |
| **Review now** | Runs the self-review (no trading). |
| **Emergency stop** | Permission OFF, resting orders cancelled, every position closed at market. |
| **Cancel** (per resting order) | Cancels that limit order. |
| Switch to LIVE | Refused until the live trading path is built (then: typed confirmation, live keys, live limits). |

## What runs

- **Engine** (`dashboard/engine.py`): prices and account every minute (with the combined risk and the stop
  watchdog), whales every 5 minutes, news, crowding, patterns and charts every 15, scanner and regime every 30;
  resting limit orders checked every 10 seconds; finished trades recorded every 5 minutes. All of it feeds the
  market overview Claude receives.
- **Claude, the trader** (`pro.py`): woken when the time it chose arrives, a watched price is crossed, its positions
  change, BTC moves 1.5%+, a trade passes the time limit Claude set for it, or you grant permission. Each session:
  1. reviews every open trade and resting order against the plan it was opened with: keep, adjust or close
  2. surveys the market (overview, charts, patterns, its tools) in both directions
  3. writes 4-5 trade ideas (2-5 outside practice) with entry, stop, target, probability and expected R
  4. runs the **pre-trade check** before any new trade and quotes it
  5. answers in a fixed format; our code checks and executes it
- **Demo = practice for live:** no quotas; Claude trades by its own judgment, labels each trade `conviction` (would
  do it live) or `test` (taken to learn), sizes like live (about 0.5% risk for tests, 0.5-1% for conviction) and
  sets a time limit per trade.
- **Active practice:** on demo Claude is pushed to trade a lot and fast: several positions on different coins and in
  both directions, mainly intraday (15m/1h, time limits of 2-12h), checks every 15-30 min (at most 96 sessions a
  day), a scan of the whole market every session. Test trades only need real chart levels, reward:risk about 1.5+
  and about 0.5% risk; the playbook's strict filters apply to conviction trades. The pre-trade odds are a benchmark
  (what a random entry would do), not a gate; for trades of 24h or less they use 15m bars (`--hours 6 --tf 15m`).
  Activity aim: 3-5 trades working at once (positions + resting limit orders); Claude is told the count each
  session. Every skipped idea names a reason from a fixed list (no real level, stop inside noise, reward:risk under
  1.5, already holding the coin, conviction rules only, same bet risk full, other); an idea waiting for a better price becomes a limit
  order instead of a skip. The dashboard shows the reason on each passed idea.
- Hindsight (`bot/hindsight.py`, from 2026-11-19): every skipped idea is followed for 24h on 5m bars (did it reach
  the entry, then the target or the stop first; R after costs; repeats counted once; a bar touching both counts as
  the stop), and every finished trade gets its best and worst point while open (MFE/MAE in R, and how much of the
  way to the target it got). Both are in the scorecard Claude reads each session and in its self-review, and in the
  dashboard's track record. Note: stops trigger on the mark price, so the last price can trade a little past a stop
  before it fires (a worst point slightly beyond -1R is real).
- **Claude's own strategies** (from 2026-11-20): Claude writes strategies as code (`trader/pro/strategies/NAME.py`),
  checks and backtests them with `python -m autotrader.bot.strategies` (next-bar entries, costs, a look-ahead check,
  the same trades at random times as a baseline, an out-of-sample part, per coin) and deploys the ones that pass the
  owner's gate (60+ trades, +0.05R after costs, profit factor 1.15, beats 90% of random timings, positive out of
  sample and on half the coins). Strategy code always runs in a separate restricted process
  (`strategy_sandbox.py`: allowed imports only, no files, network or Python internals, CPU and memory limits, no
  API keys in its environment). Live strategies trade by themselves on each new bar through the same executor
  (`runner.py`), within the owner's limits (`controls.py`: master switch, risk per trade, open positions, live
  strategies, leverage, daily loss stop). A strategy whose file changes stops until it is backtested and deployed
  again. Claude sees them in every session and review, and their positions as its own; the owner can pause or
  retire any of them on the Strategies page.
- **Hidden holdout** (2026-11-20): Claude's backtests never include the most recent 20% of each coin's history. At
  deployment the strategy is tested on it; Claude learns only pass/fail (numbers in `strategies/holdout/`, which it
  cannot read; the owner sees them on the Strategies page). At most 3 checks per strategy; code that failed can
  never be checked again under any name.
- **The locked guard covers everything** (2026-11-20, sealed by the owner): `check_pro` enforces every number in the
  `pro_trader` profile on Claude's trades AND its strategies' trades: leverage, total position size (margin x
  leverage), loss at the stop, open exposure (perp positions, spot holdings and resting entries), today's loss.
  All limits are still null (off) on demo; they become the live limits. One execution lock serializes every order;
  the emergency stop halts new risk until trading is switched on again.
- **Decay monitor** (`decay.py`, 2026-11-20): after every closed strategy trade, each live strategy's live results
  are compared with its backtest (z = live minus backtest average R, in standard errors). From 10 live trades: z <= -2
  halves its size (back to full above z -1), z <= -3 pauses it; a live drawdown of 8R pauses it at any count. A pause
  holds until Claude backtests and deploys it again or the owner resumes it; each change is logged and wakes Claude.
- **Lessons need evidence** (`lessons.py`, 2026-11-20): the self-review links every lesson to the trades that
  support and contradict it (its own trades, its strategies' trades, skipped ideas followed in hindsight; unknown ids
  are dropped). Established = 3+ for and at least twice as many for as against; disproved = 3+ against and more
  against than for (archived). Everything else is a hypothesis, shown to Claude as an idea to test, never by itself
  a reason to skip a trade. A session's new lesson starts as a hypothesis.
- **Code proposals** (`proposals.py`): Claude may propose changes to the tool. It writes the new files under
  `trader/pro/proposals/drafts/<draft>/`, submits them; the tool runs the whole test suite on a copy, and the owner
  approves or rejects on the dashboard (applied only if the files did not change meanwhile; restart to load). The
  safety layer (guard, executor, limit entries, Binance client, sandbox and gate, owner controls, the proposal
  process, the dashboard API) cannot be changed this way.
- **Pace:** normal (looks every 15-60 min) or fast (at least every 15 min, uses the Claude plan faster), on the
  Command page.
- **Self-review** (`review.py`): weekly with 5+ new finished trades, or at 20. Judges every trade and setup type,
  corrects its odds, rewrites the playbook and cleans the lessons. Every session reads the playbook.
- **Usage limit:** when the Claude plan's limit is hit, sessions pause until the reset (shown in the header); data,
  the watchdog and Binance stops keep working.

## Claude's tools

| Command | Gives |
|---|---|
| `python -m autotrader.bot.pretrade ETH short --entry 1815 --stop 1852 --target 1715 --setup-type pullback` | the pre-trade check: plan and sizing, entry state, odds from the coin's own bars, the setup's 5-year history, the knowledge page and research card |
| `python -m autotrader.bot.chart SOL --tf 1h` | a chart image Claude looks at (`--end`, `--levels` for past trades) |
| `python -m autotrader.bot.patterns SOL --tf 4h --history` | chart patterns, swing structure, candles, and how the pattern did on that coin |
| `python -m autotrader.bot.setup_test SOL --tf 4h --trigger breakout:20` | a setup backtested on ~5 years after costs, vs random entries |
| `python -m autotrader.bot.ledger --trades 20` | its finished trades and scorecard |
| `python -m autotrader.bot.strategies list` (also template, check, backtest, deploy, retire, show) | Claude's own strategies |
| `python -m autotrader.bot.proposals list` (also submit) | Claude's code-change proposals |
| `TRADER_DIR=trader/pro python -m autotrader.bot.hindsight` | skipped ideas in hindsight and how far trades went (the dashboard runs it every 15 min) |
| `python -m autotrader.bot.pro_exec positions` | the account from Binance |
| the skills | scanner, news, analyst, whales, quotes; knowledge pages |

## Orders and safety

- Market or post-only **limit** entries (perps), isolated margin, stop and target on Binance (a limit's stop and
  target are placed within ~10 s of the fill). Crypto only: Binance's TradFi contracts (gold, stocks, FX) are refused.
  One position or resting order per coin.
- Before ordering: stop and target on the right side, stop well before liquidation. A fill whose stop cannot be
  placed is closed. Moving a stop never leaves a gap. A watchdog restores missing stops and cancels leftover orders.
- The locked guard (`limits.locked.json`, sealed) is checked before every order; the `pro_trader` profile allows
  demo only.

## Files (`trader/pro/`, git-ignored)

| File | Holds |
|---|---|
| `permission.json`, `state.json` | your switches; Claude's schedule, watch levels, lessons |
| `journal.jsonl`, `reports/`, `last_report.md` | every session in full, and readable reports |
| `events.jsonl` | the timeline |
| `trades.jsonl`, `outcomes.jsonl` | every trade opened (with plan, context, risk) and its real result |
| `position_reviews.jsonl`, `closes.jsonl` | decisions on open trades; who closed each trade |
| `pending.json`, `pending_log.jsonl` | resting limit orders |
| `playbook.md`, `reviews/`, `lessons_archive.jsonl` | the self-review's output |
| `overview.json`, `charts/`, `equity.jsonl`, `archive/` | market picture, charts, equity curve, rotated old logs |

The sections below describe the parts underneath.

# The bot

One daily decision cycle that uses the 11 skills, the strategy that has
done best in testing (hold BTC above its 200-day average, else USDT; while
holding, keep only half once BTC trades above 2.4x that average) and a locked guard.
It is rules only (no AI review), so Claude's trading can be compared with plain rules.

```bash
PY=autotrader/.venv/bin/python
$PY -m autotrader.bot tick                 # one cycle, watch mode (no orders)
$PY -m autotrader.bot tick --mode demo     # real orders on Binance Demo (needs .env demo keys)
$PY -m autotrader.bot status               # ledger + last report
$PY -m autotrader.bot journal -n 20        # recent decisions
$PY -m autotrader.bot stop | resume        # kill switch for new entries
$PY -m autotrader.bot seal                 # after a HUMAN edits limits.locked.json
```

Files (all under `trader/bot/`, git-ignored): `config.json` (optional
overrides), `state.json` (the bot's own ledger), `journal.jsonl` (every input,
decision and result), `reports/YYYY-MM-DD.md`, `last_report.md`, `STOP`.

## Claude as the trader

The old paper experiment (`claude_trader.py`) was replaced by `pro.py`: Claude trades the Binance Demo account
itself, run from the dashboard (`python -m autotrader.dashboard`). This rule bot is kept as the benchmark.

## Config (`trader/bot/config.json`, all optional)

| key | default | meaning |
| --- | --- | --- |
| mode | watch | watch = decide and log only; demo = Binance Demo orders |
| capital | 1000 | USDT the bot manages (its own ledger, separate from manual trades) |
| alloc_fraction | 0.5 | share of its capital in BTC when the regime is on |
| sma_n / band | 200 / 0.02 | the regime rule |
| trim / trim_hi / trim_reset / trim_to | true / 2.4 / 1.6 / 0.5 | hold only half above 2.4x the average, full again below 1.6x |
| cash_yield_mode / cash_yield_apy_pct | off / 0 | `paper` = simulated interest on idle USDT at your rate (Binance Demo has no Simple Earn; real deposits come with live trading) |
| disaster_stop_pct | 15 | exchange-side stop under the position while the bot is off |
| notify | true | desktop notification when something happens |

## Safety design

- **Locked guard** (`guard.py`, `limits.locked.json`): fingerprinted; if either
  changes without `seal`, the bot drops to watch mode. Spot only, no leverage,
  whitelist, max allocation, max order, required disaster stop, orders per day,
  kill switch, drawdown breaker. Exits are never blocked.
- **News veto** blocks new entries on a hack or outage naming the coin or
  Binance, or a stablecoin depeg. Never blocks exits.
- **Reconciliation** (demo mode, every run, before deciding): the bot's ledger is
  checked against the Binance account and its stop order. A stop that filled while
  the bot was off is booked; a stop cancelled outside the bot is re-placed; coins
  missing from the account (sold by hand) halt trading for that run.
- **Orders end in a known state**: if a request fails in transit, the bot asks
  Binance by client order id whether it went through before doing anything else
  (no double orders). If the stop cannot be placed after 3 tries, the position is
  sold back: never left unprotected.
- **One run at a time**: a lock file stops two ticks from overlapping.
- **Failure drills** (`autotrader/tests/test_drills.py`) simulate each of these
  against a fake Binance; deliberately breaking the recovery or the failsafe makes
  them fail.
- **Live trading is not allowed** by the locked limits. Adding it is a human edit
  plus a new seal, after the readiness gates in AUTONOMOUS_PLAN.md.

## Running it every day

The dashboard runs this rule bot once a day as the benchmark; nothing else is needed. (Service files for a server
come with the move to a server.)
