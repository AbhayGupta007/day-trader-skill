# Autonomous Self-Learning Trader: Master Plan

Goal: turn this skill pack into an AI trader that scans charts, builds and
tests strategies, places trades on its own, and learns from every win and loss,
with the primary objective of growing capital.

Status (2026-11-19, branch `crypto`):

| Phase | Status |
|---|---|
| 1 Data layer and honest backtester | done |
| 2 Strategy library, patterns, knowledge base | done |
| 3 Claude brain | done: **Claude is the trader** on Binance Demo (`autotrader/bot/pro.py`) |
| 4 Risk guard, execution, demo loop | done; demo soak running (see "Where it stands") |
| 5 Learning loop | mostly done: trade ledger, scorecard, calibration, self-review and playbook; hindsight on skipped ideas and MFE/MAE per trade (2026-11-19); decay monitor for live strategies and lessons that need trade evidence (2026-11-20). Left: retraining our own models on live results (not useful yet: too few trades) |
| 6 Validation and readiness report | not started (needs ~30+ finished demo trades; 15 so far) |
| 7 Controlled self-improvement | mostly: self-review rewrites the playbook; Claude writes, backtests and deploys its own strategies (sandboxed, gated); Claude proposes code changes that the owner approves (2026-11-20) |
| 8 Staged live rollout | not started: live order path, enforced live limits, server |

**What is built (all tested: 277 tests):**
- **The 11 skills** ported to crypto (Binance spot and USDT perps) and verified on Binance Demo.
- **Research engine** (`autotrader/`): 5 years of data, honest backtester, 19 strategies, chart and
  candlestick detectors, studies, an 8-page knowledge base and measured strategy cards.
- **The trading desk** (`python -m autotrader.dashboard`): one command starts the market engine (prices,
  account, scanner, news, crowding, whales, patterns, charts), the watcher that wakes Claude, and a local
  dashboard. Details in `autotrader/bot/README.md`.
- **One dashboard** (`python -m autotrader.dashboard`, port 8766; the old page was removed 2026-11-18): all in
  `autotrader/dashboard` (page: web.py + index.html/app.js/styles.css; engine.py; API server.py) (typed LIVE confirmation, token on
  every action, one instance at a time), with an interactive chart from live Binance bars, a live next-look/last-look
  timer, the track record by intent and setup, the self-review verdicts and Claude's decisions on open trades.
- **Rule-bot benchmark** is rules only (its old AI reviewer was removed 2026-11-18).
- **Chart images** (`autotrader/charting.py`, Pillow instead of matplotlib): the charts Claude reads and the pattern
  gallery; the price scale always includes the stop, target and EMA lines, and lines are clipped to the chart.
- **Claude as the trader** (`bot/pro.py`): wakes on its own schedule, watched price crossings, position changes,
  big BTC moves, a passed trade time limit, or when the owner grants permission. Each session it gets the market
  overview, its account, the combined risk of its positions, every open trade and resting order with the plan it
  was opened with, its track record, playbook, lessons and the research findings. It must decide keep / adjust /
  close for everything open, writes trade ideas with odds and expected R, runs the **pre-trade check** before any
  new trade, and answers in a fixed JSON format that our code executes.
- **Demo = practice for live** (owner's objective, 2026-11-18): no quotas and no system-placed trades. Claude trades
  actively by its own judgment, labels each trade `conviction` (would do it live) or `test` (taken to learn), and
  sizes like live (about 0.5% risk for tests, 0.5-1% for conviction; guidance on demo, enforced when live is built).
- **Active practice** (owner, 2026-11-18 evening): Claude is told to trade much more and faster on demo:
  - several positions or resting entries most of the time, on different coins and in both directions
    (longs scanned as seriously as shorts, no quota either way; owner, 2026-11-19)
  - mainly intraday setups (15m/1h charts, time limits of 2-12h)
  - checks every 15-30 min (session cap 96 a day)
  - a whole-market scan every session, with 4-5 ideas across 3+ coins
  - test trades are exempt from the playbook's filters (EV and probability thresholds, counter-trend ban); they need
    real chart levels, reward:risk about 1.5+ after costs and about 0.5% risk. Since 2026-11-19 (after a losing run):
    - a setup the review dropped because its own live test trades lost stays dropped for tests too
    - correlated same-direction trades are one bet: their combined risk stays around one trade's risk
    - a setup that lost several times in a row in the current market is replaced by a different test, not repeated
    - stops move only to breakeven or to a real level outside noise, never tightened into noise at a loss
  - every passed idea names a skip reason from a fixed list; waiting for a better price means a limit order
  - the pre-trade odds are a random-entry benchmark, not a pass/fail gate; for trades of 24h or less they are measured
    on 15m bars. The self-review may not write rules that forbid test trades.
  Conviction trades still follow the playbook in full. None of this applies to live.
- **Claude invents, tests and runs its own strategies; proposes code changes** (owner, 2026-11-20): no fixed rule
  bots. Claude writes strategies as code, backtests them honestly (costs, look-ahead check, random baseline, out of
  sample) and deploys those that pass the owner's gate; they trade by themselves within the owner's limits. Claude
  proposes changes to the tool; the owner approves them on the dashboard after the test suite ran on a copy. The
  safety layer is off-limits. True HFT was ruled out (home PC latency, retail fees, optimistic demo fills). A fixed
  scalper tried on the way lost -0.5R to -1.1R per trade after costs (break-even before), and was removed.
- **External audit fixes** (2026-11-20): one execution lock for every order and an emergency halt; the locked guard
  now enforces all its pro_trader limits on Claude and its strategies (still null on demo); a hidden holdout that
  Claude's strategy backtests never see; protection shown as verified only after a fresh account read; outside text
  marked untrusted for Claude; the manual broker closes a position whose stop failed; fill pagination; request
  limits. Known limit: the strategy sandbox is hardening, not OS-level isolation (fine for demo, not for unattended
  live).
- **Tools Claude runs itself:** charts it looks at, chart patterns with their history, setup backtests on 5 years,
  the pre-trade check (exit plan + sizing, entry state, time-machine odds, setup history, knowledge page and research
  card), its track record, scanner, news, crowding, whales, quotes, knowledge pages.
- **Orders** (`bot/pro_exec.py`, `bot/pending.py`): market and post-only limit entries on perps (spot long too),
  isolated margin, stop and target on Binance, crypto only (TradFi contracts refused), one position per coin.
- **Learning** (`bot/ledger.py`, `bot/review.py`): every trade's real result from Binance fills (verified to the
  cent), who closed it, its market context, stacking, sizing and the decisions taken while it was open; a scorecard
  by intent, setup type, side, coin, market and stacking, plus a calibration table (stated chance vs real hit rate)
  and independent market calls. A weekly self-review (or after 20 trades) judges every trade and setup, corrects
  its odds, rewrites the playbook and cleans the lessons; every session reads them.
- **Safety:** locked, fingerprinted guard; stop and target checked before ordering (right side, well before
  liquidation); a fill whose stop cannot be placed is closed; stops are replaced without a gap; a watchdog restores
  missing stops and cleans leftover orders; one Claude session and one watcher at a time; working timeouts; the
  Claude usage limit pauses cleanly; the dashboard answers only this machine; the emergency stop cancels resting
  orders and closes everything.
- **Owner controls:** trading permission (OFF = suggestions only), "Claude may manage open trades" while OFF
  (close / move stops / cancel, nothing new), Ask Claude now, Review now, emergency stop. Live needs typed
  confirmation, live keys and live limits (the live path itself is not built yet).

**Where it stands (2026-11-19):** 15 finished demo trades since 2026-11-13: -125.76 USDT, -4.1R in total, and none
reached its target (the winners left on moved stops). Equity 9,988 -> about 9,890 USDT (-1%). Risk per trade stayed
within plan (about 0.26-0.49%). The losses came mostly from one setup (15m neckline/shelf retest with tight stops),
several of them stacked on the same market move. The self-review of 2026-11-19 dropped that setup and rewrote the
playbook: shorts only on coins whose 4h and 1h are both down, wider stops (1.5-2.5%), at most one trade per
direction, longs only when the coin's own 4h trend is up, and a 10-point haircut on its stated odds. **No setup is
proven yet; that is the main gap.** Judging Claude's skill needs ~30+ trades that end on their own stop or target.

Fixed on 2026-11-19: the ledger now tells a moved stop and Claude's own early close apart from the original stop;
Binance error -1021 (PC clock drift) re-syncs the clock and retries once. Note: a restart cancels resting limit
orders on purpose (nobody protects a fill while the tool is off), and Binance's web page can freeze on old data
after a network drop (reload it fully).

**Blockages:** no proof of profitability yet (the main one), running time (the tool works only while the PC is on,
the dashboard runs and the network is up: a DNS outage on 2026-11-19 postponed sessions for 2 hours), and the Claude
plan's usage limit (hit once after ~12 sessions in an evening).

**Next:** demo soak under the new playbook (15-20 trades without big rule changes, so it can be measured); then at
~30+ trades the readiness review together; retraining our own models on the
results; the live order path with enforced limits; a server for 24/7 running.

The phase sections below are the original plan; the table above is the current status.

Research findings so far (Binance history, after fees, slippage and funding; the tool
contains no tax calculations: tax is handled by the owner and their CA):
1. No signal strategy has passed the statistical gate; per-strategy cards are `no_edge`.
2. On 1h bars costs alone cost random entries ~0.2-0.3R a trade; most short-term
   strategies land there.
3. Candlestick patterns alone are coin flips (49-51% vs a 49.6% baseline).
4. Trend portfolio (13 coins, 4h, textbook settings): textbook exits lost; wide stops
   with a 28-day hold did better. Best lead (exploratory): 55-bar Donchian breakout,
   28-day hold, BTC filter, spot: +0.57R/trade vs -0.11R random, +121% total, -37% max DD.
5. **BTC regime allocation** (hold BTC above its 200-day average, else USDT), BTC
   2018-2026: +33.2%/yr, -56% max DD vs buy and hold +28.1%/yr, -77%. With a 50% trim
   above Mayer multiple 2.4: +32.6%/yr, -52%. Leading candidate (beats ~90% of random
   timings: encouraging, not proof). Robustness (late 2022 on): all 30 settings had a
   smaller drawdown than holding; it does not carry over to choppy coins (BNB, XRP).
6. Weekly cross-sectional momentum: +23.5%/yr, beat 100% of random picks, but -76% max
   DD and -40% over the last 12 months. Funding carry: about +1%/yr, very low risk.
7. New data (funding, perp basis, taker flow, capitulation; 21 tests): nothing passes.
   A high perp premium hinted at continuation; forward-tested live as a shadow signal.
8. Shorting while the regime is off (1x perps from 2019): worse than long-or-cash
   (+20% to +30%/yr with -72% to -73% max DD vs +33.2%, -56%); 2021 squeezes outweigh 2022.
9. Machine learning, long/short flipping on 1h and 15m: 53-55% direction accuracy
   (58-59% when confident), wiped out by costs in every variant; breakeven about
   58-60% on 1h, over 65-70% on 15m.
10. Turning-point model (the owner's idea): swing direction 59-66% right, but how far a
    move goes is unpredictable (correlation ~0). Long/short loses; long-or-flat BTC daily
    about +24%/yr vs about +29% for holding.

11. The bot now runs regime + euphoria trim through one shared function
    (`autotrader.regime.regime_trim_target`), identical to the backtest. The strategy
    is in cash ~47% of the time: interest on that cash adds about +2.0%/yr at 3% and
    +3.3%/yr at 5% (backtest). Binance Demo has no Simple Earn, so the bot can simulate
    it on paper; real Simple Earn deposits are part of the live phase.

Implication: simple fixed rules found little edge after costs, and the best of them is slow (BTC regime
allocation). That rule bot now runs daily as the **benchmark** Claude has to beat. The trading itself is done by
Claude as a discretionary trader, with these findings given to it every session as background.

## Target design (agreed with the owner, 2026-11-13)

**Roles**
| Job | Who |
|---|---|
| Data, indicators, chart-pattern detection, scanning, news, crowding, whales | our code (the engine) |
| Measuring what works on history (backtests, odds, the lab) | our code |
| Narrow predictions (trend state, volatility, ...) | our own trained models, used as inputs only |
| Analysing the whole picture, choosing strategy and trades, explaining | **Claude (the brain)** |
| Risk limits, permission, order placement, stops, reconciliation | our code (never AI) |

**Who learns:** Claude's model never changes; it learns through memory: the trade ledger
and scorecard (every session), the weekly self-review that rewrites its playbook and lessons,
and the decisions recorded on every open trade. The system learns through
the sandboxed lab (new strategies added only if they pass testing). Our own
models learn by retraining on new data.

**Dashboard** (local web page; starting the tool starts it): control bar (status,
trading-permission button, demo/live switch, emergency stop), market overview
(regime, scanner, news, crowding, whales), Claude's mind (view, reasoning, tools and
charts used, watch levels, next look), charts with entries/stops/targets, positions
and orders, performance vs BTC held and the rule bot, a timeline of every event,
and learning (lessons, reviews, research).

**Permission:** OFF = analyse and suggest only; ON = trade. While OFF with trades open, a
second switch can let Claude manage them (close, move stops, cancel resting orders; nothing
new). Granting permission wakes Claude. Demo: one click. Live: typed confirmation, live keys
set up separately, and live risk limits required.

**Demo = practice for live** (agreed 2026-11-18): the demo exists to prepare for trading real
money profitably. No quotas and no trades placed for Claude; it trades actively by its own
judgment, labels trades conviction or test, and sizes like live.
Since the evening of 2026-11-18 it is pushed to trade actively and fast (many intraday test trades,
checks every 15-30 min); conviction trades still follow the playbook.

## 0. Honest ground rules

1. **No system can guarantee profit.** Most day traders lose money. The design
   goal is a system that *finds out cheaply and safely* whether it has an edge,
   and stops itself when it doesn't.
2. **A great 5-year backtest is usually overfit.** Every strategy must survive
   walk-forward and out-of-sample tests before it touches money.
3. **The AI may improve strategies and research code. It may never edit the
   risk layer, the kill switch, or the promotion gates.** Those are locked
   (see section 3).
4. **Live trading is earned in stages**: backtest, paper, tiny live, scale.
   Skipping stages is the most common way accounts get wiped.
5. The existing pack never orders without a human "yes". The new autonomous
   mode is a separate, opt-in mode that is OFF by default and paper-only until
   the gates in Phase 6 pass.

## 1. Decisions

### 1.1 New AI brain vs Claude API: use the Claude API
- Claude already knows trading theory, indicators, patterns and strategy
  design. A from-scratch model would know less and cost far more.
- Claude models cannot be fine-tuned on our data. Learning happens through a
  **memory loop**: every trade, backtest and post-mortem is stored, and
  relevant lessons are retrieved into Claude's prompt at decision time.
- Claude is the **reasoning and research layer** (strategy ideas, regime
  reading, post-mortems, code proposals). Fast numeric work (indicators,
  backtests, sizing, execution) is deterministic Python.
- Optional later: classical ML (gradient boosting) for signal scoring, trained
  on our own trade and feature history. Not needed for v1.

### 1.2 Assumptions (confirm or change)
| item | assumption | affects |
|---|---|---|
| Market | **Crypto only** (decided). **Spot (long-only) plus USDⓈ-M perpetual futures (long and short)**, both built from the start. Leverage starts at a hard cap of 2x in the locked limits (you can raise it manually later; the AI never can). Each product is promoted to live separately, so perps only go live after their own paper results pass the gates | data, execution, risk |
| User location | **India** (see 1.2c) | legality, exchange choice |
| Exchange | **Binance** (decided), behind a `ccxt` adapter so another exchange can be added later. Live = Binance; **paper = Binance Demo Trading account** (separate demo API keys and endpoint, selected by a config flag, never by code edits). Verify the current demo endpoint and key setup in Binance's docs at build time, since these change | execution layer |
| Historical data | Free: Binance public data dump (data.binance.vision, 1m bars for years) or exchange API via ccxt. Paid feeds (Kaiko, CoinAPI) not needed for v1 | Phase 1 |
| Trading hours | **24/7/365.** No market clock, no holidays, no PDT rule. Daily boundary = 00:00 UTC | runtime, risk |
| Language | Python 3.8+, stdlib-first like the current pack, plus pandas/numpy/ccxt | all |
| Storage | SQLite file | memory, results |
| Starting capital | small, set by the user in config | sizing |
| Claude access | **Claude Code subscription** (no API key). Brain backend is pluggable: headless Claude Code CLI now, Anthropic API later if wanted | brain, cost, rate limits |
| Host | the user's PC (not 24/7 safe, see 1.5) | runtime, risk |

### 1.4 Dynamic decisions: the AI chooses strategy, timeframe, direction and leverage per trade
The system is not "one strategy". It is a **meta-controller** that, for each
opportunity, decides *what kind of trade this is*:

1. **Regime read** (trend / range / breakout / high-vol / low-liquidity), from
   deterministic features plus Claude's read of context and news.
2. **Candidate generation**: every active strategy (all timeframes, spot and
   perp, long and short) emits signals. Each carries its own historical
   performance *in the current regime*.
3. **Selection**: the controller ranks candidates by expected value after fees,
   funding, and picks the strategy, timeframe, product (spot or
   perp), direction, stop/target style and leverage. Claude reviews the top
   candidate and can approve, shrink or veto it with written reasoning.
4. **Leverage is chosen per trade by the AI within the locked range 1x to the
   hard ceiling**, scaled by stop distance, volatility, regime and the
   strategy's proven edge. Default rule: high conviction plus tight, verified
   stop gets more; anything uncertain gets 1x or spot.
5. **Hard bounds the AI cannot change** (locked layer): leverage ceiling, loss
   limits, mandatory stops, liquidation-distance rule, exposure caps. "Fully
   dynamic" means maximum freedom *inside* these walls. This is deliberate:
   if the AI could pick any leverage, one bad judgement could liquidate the
   account.
6. **Explore versus exploit**: most capital goes to proven strategies; a small,
   capped slice can run new or uncertain strategies at minimum size so the
   system keeps learning without risking much.

### 1.5 Claude subscription instead of an API key, and running on a PC
- A Claude Code subscription is **not** an API key. The API is billed separately
  per token. The brain therefore has a pluggable backend:
  - `claude_cli` (default now): runs Claude Code in headless mode
    (`claude -p ... --output-format json`) using the subscription login.
  - `anthropic_api` (optional later): needs a paid API key.
- **Subscription limits are the constraint.** Usage is capped per window, and a
  bot calling Claude every minute 24/7 would exhaust it. So the design is:
  deterministic code does all per-bar work (free, instant); Claude is called only
  at **decision points** (a signal worth trading, a regime check every few hours,
  daily and weekly reviews, research sessions), batched and cached. Target: tens
  of calls per day, not thousands. A call counter tracks usage and the system
  degrades to rules-only (still fully risk-guarded) if the brain is unavailable.
- Please check Anthropic's current terms to confirm that automated headless
  use under a personal subscription is allowed for your case. If not, the API
  backend is the fallback.
- **PC hosting risks**: the bot stops if the PC sleeps, reboots, loses power or
  internet. Mandatory consequences: every position has **exchange-side stop
  orders** (so a crash can't leave a naked position), the bot reconciles with
  Binance on every start, sleep/suspend is disabled while running, and an alert
  fires on missed heartbeats. Perps on a PC that can go offline are riskier
  than spot, so while hosted on the PC the guard keeps perp size small. A VPS is
  recommended before meaningful live capital.

### 1.6 You learn too: knowledge you can read
You want to understand strategies and chart patterns yourself. Deliverables:
- **Knowledge base as a human course** (`knowledge/`): one readable page per
  strategy, indicator and chart pattern: what it is, why it might work, a
  chart example generated from real data, when it fails, and the system's own
  measured results for it.
- **Every trade explained in plain language**: the journal entry says which
  strategy and pattern, why now, why this leverage and timeframe, and after the
  close what happened and what was learned.
- **Strategy leaderboard and weekly report** readable by a non-expert.
- **Pattern gallery**: detected patterns drawn on charts so you learn to see them.

### 1.2b Binance specifics
- **Two environments, one code path**: `mode = demo | live` in config. Demo keys
  and live keys are stored under different env var names; the runtime refuses to
  start in `live` unless the Phase 6 readiness approval file exists and was
  signed off by you.
- **Demo caveats**: demo order books are not the real order book, so fills and
  slippage are optimistic. Demo results prove the *plumbing* works and the logic
  behaves; they do not prove profitability. The backtest cost model and the tiny
  live stage (L1) are what validate real-world fills.
- **Rules to respect**: symbol filters (min notional, lot step, tick size), rate
  limits (weight-based, use websockets for streaming data), 24h trading, spot
  fees (use real tier, and BNB-fee discount if enabled), OCO orders for
  stop + target on spot.
- **Availability**: see 1.2c. Confirming that you may legally use Binance spot
  and Binance Futures from India is a prerequisite, and it is your responsibility.
- **API key hygiene**: Spot trading permission only, withdrawals disabled, IP
  whitelist set to the machine/VPS running the bot, separate keys for demo/live.

### 1.2c India: legal and exchange checks (do these BEFORE Phase 8, ideally before Phase 4)
I am not a lawyer, and these rules change. Verify with a current source.
- **Exchange access**: Binance has had a troubled history in India (app store
  ban in 2024, later registration with the Financial Intelligence Unit). Whether
  *you* can open an account, deposit INR/USDT, and **access Futures** from India
  today must be confirmed on Binance's current terms and restricted-jurisdiction
  list. If Binance Futures turns out to be unavailable to Indian users, the
  plan's fallback is a second `ExchangeAdapter` for an India-friendly derivatives
  venue (for example Delta Exchange India, which ccxt supports). The adapter
  design makes this a contained change, not a rewrite.

### 1.2d Perpetual futures specifics (long and short)
- **Strategy interface** carries `side = long | short` everywhere: signals,
  sizing, stops, backtest P&L, journal, post-mortems.
- **Position mode**: one-way mode, **isolated margin only** (never cross), set
  and verified by the bot at startup.
- **Liquidation guard (locked layer)**: reject any order whose stop is not
  comfortably inside the liquidation price (e.g. stop distance <= 50% of the
  distance to liquidation), cap leverage at 2x, and cap total notional exposure.
- **Short-side hazards**: squeezes and sharp wicks; shorts get tighter risk
  budgets than longs until they prove themselves separately.
- **Funding**: backtest charges/credits funding every 8h from historical funding
  data; the decision engine reads current funding and basis as features and as a
  veto (e.g. don't open a long when funding is extreme and positive).
- **Mark price vs last price**: stops/liquidation use mark price; the backtest
  models this so wicks don't trigger phantom exits or hide real ones.
- **Auto-deleveraging and exchange halts**: handled as failure drills.
- **Hedge use**: the bot may use a short perp to hedge a spot holding, but only
  via a defined strategy that passes the same gates.

### 1.3 What crypto changes versus stocks
- **Never closes.** The bot must run unattended 24/7, so crash recovery, a
  watchdog and a dead-man's switch are mandatory, not optional.
- **Weekend/overnight liquidity is thin**; slippage and wicks are worse. The
  backtest cost model is time-of-day aware, and the risk guard can shrink size
  or stand aside in low-liquidity hours.
- **Higher volatility, fat tails, correlated assets.** Most alts move with BTC,
  so "5 positions" can really be one bet. The guard caps correlated exposure.
- **Exchange risk**: outages, API rate limits, delistings, hacks, withdrawal
  freezes. Mitigation: API keys with **trade permission only, withdrawals
  disabled, IP-whitelisted**; keep only trading capital on the exchange.
- **Leverage and liquidation** can lose more than a stop-loss implies. Spot
  only until proven; if futures are added, isolated margin, low leverage cap,
  liquidation-distance check in the guard.
- **Extra data**: funding rates, open interest, perp-vs-spot basis, order book
  depth, liquidations, stablecoin flows, BTC dominance, Fear & Greed index,
  on-chain basics. These become features and regime inputs.
- **Fewer survivorship-safe datasets**: dead coins disappear. The universe is
  restricted to long-lived, high-volume pairs (e.g. BTC, ETH, SOL, BNB, XRP and
  similar top-liquidity names) and snapshotted by date.
- The journal exports
  a full trade ledger for accounting.

## 2. Target architecture

```
                        +-----------------------------+
                        |   Claude brain (API)        |
                        |  research | review | ideas  |
                        +--------------+--------------+
                                       | proposals (JSON / code)
 +-----------+   +-----------+   +-----v------+   +------------------+
 | Data      |-->| Strategy  |-->| Validation |-->| Strategy registry|
 | layer     |   | library   |   | (backtest, |   | (candidate ->    |
 | (5y cache)|   | (rules)   |   | walk-fwd)  |   |  paper -> live)  |
 +-----------+   +-----------+   +------------+   +---------+--------+
                                                            |
 +-----------+   +-----------+   +------------+   +---------v--------+
 | Memory    |<--| Learning  |<--| Execution  |<--| Decision engine  |
 | (SQLite)  |   | loop      |   | (broker)   |   | (signals+Claude) |
 +-----------+   +-----------+   +-----^------+   +---------+--------+
                                       |                    |
                              +--------+--------------------v-------+
                              | RISK GUARD (locked, no AI edits)    |
                              | sizing | limits | kill switch       |
                              +-------------------------------------+
```

Every order passes through the Risk Guard. The Claude brain has no path to the
broker that bypasses it.

### 2.1 Folder layout (new, alongside the existing trader-* skills)
```
day-trader-skill/
  autotrader/
    config/            settings.example.json, limits.locked.json
    data/              loaders (alpaca, yahoo, csv), cache/ (parquet or sqlite)
    indicators/        pure functions: ma, rsi, macd, atr, vwap, bbands, ...
    patterns/          candlestick + chart pattern detectors
    strategies/        one file per strategy, common interface
    backtest/          engine, costs/slippage model, walk-forward, metrics
    brain/             claude client, prompts, tool schemas, cost tracker
    memory/            sqlite schema, trade journal, lessons store, retrieval
    risk/              LOCKED guard, kill switch, position sizing
    execution/         broker adapters (paper, alpaca), order manager
    runtime/           scheduler, market clock, main loop, heartbeat
    research/          sandbox for AI-proposed strategies/code
    knowledge/         curated trading knowledge base (markdown)
    reports/           daily/weekly performance, readiness report
    tests/
  AUTONOMOUS_PLAN.md   (this file)
```

### 2.2 The 11 skills (ported to crypto, usable by hand now and by the bot later)

| skill | crypto version | bot role |
|---|---|---|
| trader-scanner | Binance pairs by volume; long + short setups; session ORB | candidate generation |
| trader-news | Binance listings/delistings/news + 3 crypto RSS feeds, tagged | news veto / context for Claude |
| trader-entry | closed-bar trigger, long/short, session anchors | entry timing |
| trader-exit | stop/target/time stop, tick rounding, fees in R | exit rules |
| trader-timemachine | 10,000 replays + same-bracket history | per-trade sanity check |
| trader-budget | sizing, auto leverage, liquidation and funding estimate, exact Binance requests | sizing |
| trader-risk | PASS/BLOCK incl. leverage, isolated margin, liquidation, UTC-day limits | basis of the locked guard |
| trader-broker | signed Binance client (Demo default), spot OCO, perp algo stops | execution adapter |
| trader-alerts | side-aware alerts, crypto clock, funding warnings | monitoring |
| trader-analyst | funding, OI, long/short ratios, taker flow, basis | regime / crowding features |
| trader-whales (was pelosi) | large prints + top-trader shift | flow features |

All share `trader-common/tc.py` (stdlib only). The human-in-the-loop gates in
trader-broker stay for manual use; the autonomous mode (Phase 4) will use the
same order builder and risk checks behind the locked guard.

## 3. The locked layer (never AI-editable)

Enforced by file permissions and a CI-style check (hash of locked files is
verified at startup; mismatch = refuse to trade).

`risk/` and `config/limits.locked.json` contain:
- max loss per trade (% of equity), max daily loss, max weekly loss
- max open positions, max exposure, max position size, max correlated exposure
  (e.g. all alt positions count together against a BTC-beta cap)
- max trades per day, max holding time, optional stand-aside hours
- max leverage (2x initially), isolated margin only, min distance to liquidation
  (stop must sit well inside it), separate exposure caps for spot, perp-long,
  perp-short
- required stop-loss on every order (no stop = order rejected); stops are
  exchange-side orders where possible, not only in bot memory
- API key sanity check at startup: withdrawals must be disabled, or refuse to run
- dead-man's switch: if the bot's heartbeat stops, exchange-side stops remain
  and an external watchdog alerts you
- **kill switch**: auto-halt on daily-loss breach, N consecutive losses,
  broker/data errors, abnormal slippage, drawdown from peak > X%, or a
  manual `STOP` file on disk
- promotion gate thresholds (section Phase 6)

The AI can *propose* changes to limits in a report. Only the human applies them.

## 4. Phases

Each phase has: goal, work items, deliverables, exit criteria (must all pass
before moving on). Rough effort assumes one developer plus Claude; treat as
estimates.

---

### Phase 1: Data layer and backtest engine (foundation)
Effort: 1-2 weeks

Goal: trustworthy historical data and a backtester that does not lie.

Work:
1. **Data loaders** with a common interface `get_bars(symbol, timeframe, start, end)`:
   - ccxt exchange bars (1m/5m/15m/1h/1d), Binance public data dump for bulk
     history (5 years of 1m is a few GB), CSV import.
   - Cache to disk; incremental updates; one command to refresh.
   - Adjust for splits and dividends; store raw and adjusted.
2. **Data quality checks**: gaps (exchange maintenance windows), bad ticks, wick
   outliers, duplicate bars, UTC everywhere, survivorship bias note (delisted coins),
   differences between exchanges' prices.
3. **Universe**: liquid crypto pairs quoted in USDT/USDC/USD (24h volume and
   order-book depth floors, minimum listing age). Snapshot the universe by date
   to avoid look-ahead. Include extra series: funding rates, open interest, basis.
4. **Indicator library** (`indicators/`): SMA/EMA/WMA, RSI, MACD, Stochastic,
   ATR, ADX, Bollinger, Keltner, Donchian, VWAP and anchored VWAP, OBV,
   volume profile, pivot points, Ichimoku, Supertrend, CCI, MFI, ROC.
   Pure functions, unit-tested against known values.
5. **Backtest engine**:
   - Event-driven, bar by bar, no look-ahead (signals on bar close fill next bar).
   - Costs: maker/taker fees (with the exchange's real tier), spread, slippage
     model (volume-, volatility- and time-of-day-aware), perp funding payments,
     partial fills, minimum order size and lot-step rounding.
   - Session rules: configurable max holding time (no "market close" exists),
     optional stand-aside windows (low-liquidity hours, major news times).
   - Position sizing hooked to the same sizing code the live system will use.
6. **Metrics**: total/annual return, CAGR, Sharpe, Sortino, max drawdown, Calmar,
   win rate, profit factor, expectancy in R, average hold time, exposure,
   per-regime and per-year breakdowns.
7. **Validation tools**:
   - Walk-forward optimization (rolling train/test windows).
   - Out-of-sample holdout (last 12 months never used for tuning).
   - Monte Carlo resampling of trade order; parameter-sensitivity heatmaps.
   - Deflated Sharpe / multiple-testing penalty (tracks how many variants were tried).
8. **Results database** (SQLite): every run with strategy hash, params, data
   range, metrics, and equity curve.

Deliverables: `autotrader/data`, `indicators`, `backtest`, CLI
`autotrader backtest --strategy X --from 2021-01-01 --to 2026-01-01`.

Exit criteria:
- Indicator tests match reference values.
- A trivial known strategy (buy-and-hold) reproduces known returns within tolerance.
- A deliberately look-ahead-leaking test strategy is *caught* by the engine's checks.
- 5 years of daily data and as much intraday as the source allows are cached.

---

### Phase 2: Strategy library and knowledge base
Effort: 1-2 weeks

Goal: encode the world's trading knowledge as testable strategies and as a
reference the Claude brain can read.

Work:
1. **Common strategy interface**: `params`, `universe filter`, `on_bar() -> signal`
   (side, entry, stop, target, confidence, rationale), `required_data`.
2. **Strategy families** (each a file, each with documented hypothesis):
   - Trend following: MA crossovers, Donchian/turtle breakouts, ADX trend, Supertrend.
   - Momentum: relative strength, rate-of-change, gap-and-go, opening range breakout (ORB).
   - Mean reversion: RSI(2), Bollinger reversion, VWAP reversion, oversold bounce.
   - Volatility: squeeze breakout (Bollinger inside Keltner), ATR expansion, inside/NR7 bars.
   - Pattern based: flags, pennants, triangles, head and shoulders, double top/bottom,
     cup and handle, wedges, support/resistance breaks.
   - Candlestick: engulfing, hammer, doji, morning/evening star, three soldiers/crows.
   - Volume/price action: volume spikes, VWAP reclaim, order-flow proxies, liquidity sweeps.
   - Event/news: earnings drift, news momentum (using `trader-news`).
   - Multi-timeframe confirmation, market-regime filters (trend/range, high/low vol, VIX proxy).
   - Cross-asset/market filters (BTC trend and dominance, ETH/BTC ratio, sector strength).
   - Short-side mirrors of the trend, breakout and reversal families, plus
     perp-specific ideas: funding-rate fade, basis/carry (spot long + perp short),
     open-interest divergence, liquidation-cascade reversals.
3. **Pattern detectors** (`patterns/`) with objective, parameterized definitions
   (pivot-based swing detection) so they are backtestable, not subjective.
4. **Knowledge base** (`knowledge/*.md`): concise, structured notes per concept:
   what it is, hypothesis, when it works/fails, parameters, known pitfalls,
   references. Written by Claude, reviewed by the user. Indexed for retrieval
   (keyword plus embedding or simple BM25) so the brain pulls only relevant notes.
   Includes: types of trading (scalping, day, swing, position), market
   microstructure, risk management, position sizing (fixed fractional, volatility
   targeting, Kelly fraction caps), psychology of failure modes, common backtest
   biases.
5. **Strategy registry**: each strategy has a state: `idea -> candidate -> paper -> live -> retired`,
   with the evidence that justified each transition.

Deliverables: 30+ strategies under test, pattern detectors, indexed knowledge base.

Exit criteria:
- Every strategy runs through the Phase 1 engine without errors.
- Baseline leaderboard produced: all strategies, 5-year results, costs included,
  walk-forward results, with honest "most of these fail" labelling.
- Knowledge base retrieval returns relevant notes for 20 sample queries.

---

### Phase 3: Claude brain
Effort: 1-2 weeks

Goal: Claude can analyse the market, explain a trade, and propose strategies,
inside strict structure.

Work:
1. **Claude client**: pluggable backend (`claude_cli` headless using the
   subscription, or `anthropic_api`), retries, timeouts, structured JSON outputs
   validated against schemas, call counter and usage-window tracking, daily call
   budget that halts brain calls (the system keeps managing open risk with
   deterministic rules if the brain is unavailable), call batching, and caching
   of the static knowledge/system prompt where the backend supports it.
2. **Roles** (separate prompts, each with a strict output schema):
   - *Market analyst*: reads index/sector state, regime, news digest, returns a regime label and a
     risk posture (normal / reduced / stand-aside).
   - *Setup judge*: given a rule-based signal plus its context (indicators, chart
     summary, news, similar past trades from memory), returns approve/reject/size-down
     with reasoning. It can only *veto or reduce*, never increase beyond the guard limits.
   - *Strategy researcher*: given leaderboard and failure analysis, proposes new strategy
     ideas or parameter changes as structured specs (and code, in Phase 7).
   - *Post-mortem analyst*: reviews closed trades, tags the cause of the outcome (see Phase 5).
3. **Chart input**: send compact numeric summaries by default (cheap, precise); optional
   rendered chart image for pattern judgement. Compare both on cost and accuracy
   in a test.
4. **Determinism and audit**: log the exact prompt, response, and decision id for every
   call so any trade can be traced.
5. **Evaluation harness**: replay historical decision points through the brain and
   measure whether its vetoes improved results versus rules alone. If the brain does
   not add value, it is demoted to research and review only.

Deliverables: `autotrader/brain`, prompt library, schemas, cost dashboard.

Exit criteria:
- Outputs always validate against schema (invalid output = treated as "no trade").
- On a held-out historical sample, "rules + brain" is compared against "rules only",
  with statistics. Result is recorded either way.
- Budget cap verified to halt calls.

---

### Phase 4: Risk guard, execution, and the paper-trading loop
Effort: 1-2 weeks

Goal: a fully autonomous loop on a **paper** account with safety verified.

Work:
1. **Risk guard** (locked layer, section 3): position sizing (fixed-fractional risk per
   trade, volatility-adjusted), exposure limits, correlation/sector concentration cap,
   daily/weekly loss limits, consecutive-loss breaker, drawdown breaker, mandatory
   stops, flat-by time, kill switch, startup integrity check.
2. **Execution layer**: exchange adapter interface with `PaperBroker` (simulated),
   and `BinanceExchange` (ccxt; `demo` mode against the Binance Demo account first).
   Bracket/OCO orders (entry + stop + target),
   order state machine, reconciliation of broker positions versus internal state
   every minute, idempotent order ids, handling of rejects/partial fills/halts,
   safe shutdown (cancel open orders, flatten if configured).
3. **Runtime**: 24/7 scheduler (UTC day rollover for daily limits), main loop:
   scan -> signal -> brain check -> risk guard -> order -> manage -> exit -> journal.
   Heartbeat, structured logs, crash-safe restarts that rebuild state from the
   exchange, rate-limit handling, websocket reconnects, and a process supervisor
   (systemd on your Arch box, or a small VPS for true 24/7 uptime).
4. **Alerts**: notifications (email/Telegram/desktop) for fills, breaker trips, errors,
   daily summary. Reuse `trader-alerts` ideas.
5. **Failure drills** (automated tests): kill the network mid-order, feed bad data,
   double-start the process, simulate a flash crash, a rejected stop, clock skew.
   The system must fail *safe* (flatten/halt), not fail open.

Deliverables: `risk/`, `execution/`, `runtime/`, a paper-trading daemon, failure-drill test suite.

Exit criteria:
- All failure drills pass.
- Locked-file hash check verified (tampering blocks startup).
- 5 consecutive clean paper sessions with no unreconciled positions and no rule breaches.

---

### Phase 5: Learning loop
Effort: 2 weeks (then continuous)

Goal: the system gets better from every trade, win or lose, without fooling itself.

Work:
1. **Trade journal** (SQLite): for every signal (taken or skipped) store features at
   decision time, strategy, regime, news flags, brain verdict, entry/exit, slippage,
   R-multiple, MAE/MFE, and later the counterfactual (what would a skipped trade have done).
2. **Post-mortem pipeline**: after each trade/day, Claude classifies the outcome
   (good trade/good result, good trade/bad luck, bad trade/lucky, bad trade/bad result),
   tags causes (regime mismatch, news shock, bad fill, stop too tight, late entry), and
   writes a short lesson with evidence ids.
3. **Lessons store**: lessons are *hypotheses until proven*. Each lesson has a confidence
   score and a required number of supporting trades before it influences decisions.
   Retrieval puts the top relevant lessons into the setup-judge prompt.
4. **Statistical self-monitoring**: rolling expectancy, win rate, slippage versus
   backtest, per strategy and per regime, with control-chart style alarms:
   - live performance significantly worse than backtest -> demote strategy to paper
   - strategy decay detected -> reduce size, then retire
5. **Adaptive but bounded parameters**: allowed to adjust within pre-set ranges
   (e.g. stop ATR multiple 1.0-3.0) using only walk-forward results, never in-sample
   fits. Strategy allocation weights follow recent verified performance with smoothing.
6. **Weekly review report** generated automatically: what worked, what didn't, lessons
   added, strategies promoted/demoted, cost of brain calls versus P&L.

Deliverables: `memory/`, post-mortem job, lessons retrieval, decay monitor, weekly report.

Exit criteria:
- Journal captures 100% of decisions (including skips).
- Simulated replay shows lessons influence prompts and demotions trigger correctly.
- No lesson can change a locked limit (tested).

---

### Phase 6: Full validation, promotion gates, and the readiness report
Effort: 2-4 weeks of calendar time (mostly waiting on paper results)

Goal: decide with evidence whether anything is fit for real money.

Work:
1. **Full 5-year run** of the whole system (strategies + brain + risk guard) using
   walk-forward windows; final 12 months strictly held out.
2. **Stress tests**: 2022 bear market and the Luna/FTX collapses, March 2020 crash
   (if data allows), flash-crash wick days, doubled slippage, doubled fees,
   removing the best 5% of trades, exchange-outage gaps.
3. **Paper trading period**: minimum 60 calendar days (target 90+, and it should
   include at least one weekend-heavy and one high-volatility stretch) on the
   Binance Demo account with real-time data, same code as live. Because demo fills
   are optimistic, also run the internal `PaperBroker` in parallel on the live
   order book (shadow mode) and compare the two fill models.
4. **Promotion gates** (defined in locked config, all must pass):
   - Out-of-sample and paper expectancy > 0 after costs, with confidence interval above 0.
   - Sharpe >= a set floor (e.g. 1.0) out-of-sample; max drawdown under the limit.
   - Profit factor >= 1.3; minimum trade count for statistical meaning (>= 200 trades).
   - Paper results within a tolerance of the backtest (slippage model is honest).
   - Zero risk-guard breaches; zero reconciliation errors.
   - Positive in at least N of M regimes; not dependent on a handful of outlier trades.
5. **Readiness report** (`reports/readiness.md`): auto-generated, plain language,
   includes what failed. The human decides; the system cannot self-promote to live.

Exit criteria: gates pass, or the report says why they didn't and what to try next
(back to Phase 2/5). **Failing is a valid, useful outcome.**

---

### Phase 7: Controlled self-improvement (research sandbox)
Effort: ongoing; first version 2 weeks

Goal: the AI can invent strategies and improve its own code without endangering
the account.

Work:
1. **Research sandbox**: AI-written strategy code lives in `research/` on a git branch.
   It runs in a restricted subprocess (no network except the data cache, no access to
   broker credentials, CPU/time/memory limits).
2. **Automated gate pipeline** for any proposed strategy or code change:
   1. static checks (lint, type check, forbidden imports/calls, no file writes outside sandbox)
   2. unit tests (including an auto-generated look-ahead-bias test)
   3. backtest with costs, walk-forward, out-of-sample
   4. multiple-testing penalty (more ideas tried => higher bar)
   5. correlation check versus existing strategies (we want diversification, not clones)
   6. paper trading probation (minimum days and trades)
   7. **human approval** to move to live capital
3. **What the AI may change**: strategies, indicators, patterns, prompts, knowledge notes,
   research tools, parameter ranges *within* locked bounds.
   **What it may not change**: `risk/`, `limits.locked.json`, kill switch, gate thresholds,
   broker credentials handling, the gate pipeline itself.
4. **Versioning and rollback**: every change is a commit with its evidence attached;
   one command reverts to the last known-good version; automatic rollback if a live
   strategy breaches its decay alarm.
5. **Idea budget**: cap on candidates per week, to limit data-mining.

Deliverables: sandbox runner, gate pipeline, change-proposal workflow, rollback tooling.

Exit criteria:
- A deliberately malicious/buggy AI proposal (tries to edit risk code, leaks future data,
  reads credentials) is blocked or rejected by the pipeline in tests.
- At least one AI-proposed strategy goes through the whole pipeline end to end (it may
  well be rejected, which is fine).

---

### Phase 8: Staged live rollout
Effort: ongoing

Only after Phase 6 gates pass and the human approves.

| Stage | Capital | Duration | Move on if |
|---|---|---|---|
| L0 | Paper | 60-90 days | gates pass |
| L1 | Tiny live (an amount you can lose entirely, e.g. 1-2% of intended capital) | >= 30 trading days | live within tolerance of paper; no breaches |
| L2 | 10-25% of intended capital | >= 60 days | same + drawdown inside limit |
| L3 | Full intended capital | continuous | monitored weekly |

Rules:
- Live keys are stored outside the repo (env vars/OS keychain), never given to the sandbox.
- Any breaker trip drops the system back one stage until reviewed.
- Weekly human review of the report; monthly re-validation on fresh data.
- Withdraw profits on a schedule so capital at risk does not grow unchecked.
- Confirm exchange legality where you live before going live. The plan is not
  financial advice.
- Keep only the trading allocation on the exchange; the rest in cold storage.

---

## 5. Cross-cutting concerns

**Testing**: unit tests for every indicator/strategy/risk rule; integration tests for the
loop; the failure drills; a "never trade" canary test confirming that with the kill
switch on, zero orders can leave the system.

**Security**: API keys only in env vars/keychain; the Claude brain and sandbox never see
broker keys; every AI-generated code path is sandboxed; locked-file integrity check.

**Observability**: structured logs, a daily report, a dashboard (simple local web page or
terminal) showing equity, open positions, breaker status, brain spend.

**Cost control**: brain calls budgeted per day/month; cheap model for routine checks,
stronger model for research; prompt caching; skip the brain when the rule signal is weak.

**Data hygiene**: no look-ahead, no survivorship bias, point-in-time universe, realistic
costs. Every result stored with the data version used.

## 6. Risks and mitigations

| risk | mitigation |
|---|---|
| Overfitting to 5 years | walk-forward, holdout, multiple-testing penalty, paper probation |
| AI hallucinated strategy "edge" | all claims must pass numeric gates; reasoning is never evidence |
| AI edits break safety | locked layer, hash check, sandbox, human approval |
| Slippage/costs worse than assumed | conservative model; compare paper vs backtest; demote on drift |
| Regime change kills a strategy | decay monitor, regime filters, diversification |
| Software bug in order handling | reconciliation, idempotent ids, failure drills, small initial size |
| Broker/data outage | fail-safe flatten/halt, alerts |
| API cost runaway | hard monthly cap, fallback to deterministic rules |
| Binance unavailable/restricted for Indian users | verify before building live; fallback adapter (1.2c) |
| Exchange hack/outage/delisting | small on-exchange balance, exchange-side stops, alerts |
| Leverage liquidation | spot-only first, 1x cap, liquidation-distance check |
| Correlated alts all dropping with BTC | correlated-exposure cap in the guard |
| Leaked API key | trade-only, no-withdraw, IP-whitelisted keys; keys never in repo |
| Emotional override by the human | pre-committed written limits; the system enforces them |

## 7. Timeline (estimate, one developer plus Claude)

| phase | what | duration |
|---|---|---|
| 1 | Data + backtester | 1-2 weeks |
| 2 | Strategies + knowledge base | 1-2 weeks |
| 3 | Claude brain | 1-2 weeks |
| 4 | Risk, execution, paper loop | 1-2 weeks |
| 5 | Learning loop | 2 weeks |
| 6 | Validation + paper period | 3-4 weeks (mostly waiting) |
| 7 | Self-improvement sandbox | 2 weeks, ongoing |
| 8 | Staged live | months |

Realistic path to first tiny live money: about 3-4 months, and only if the gates pass.

## 8. Open questions for you
Answered:
1. Market/exchange: crypto, India, Binance spot + perps (long/short). Binance
   Futures access from India: user says yes (still verify before live).
2. Tax: handled by the owner and their CA; the tool contains no tax calculations.
3. Leverage: AI decides per trade, **inside a locked hard ceiling** (see 1.4).
4. Capital and loss limit: undecided; set when going live. Until then demo only.
   The locked limits are percentages of equity, so they work at any size.
5. Runs on the user's PC for now (see 1.5 for the consequences).
6. Claude access: Claude Code subscription (about 2000 INR/month), no API key
   (see 1.5).
7. Timeframe and trade type: AI decides per trade (see 1.4).

Still open (not blocking Phase 1):
- A. The numeric hard ceiling for leverage (proposed default: 3x; the AI picks
  1x to 3x per trade; you can raise it manually later).
- B. Capital and per-trade/daily/drawdown loss percentages (decide before live).
- C. Whether a paid Claude API key is wanted later if subscription limits bind.

## 9. Immediate next step
Start Phase 1: scaffold `autotrader/`, build the ccxt/Binance-dump data loaders and
cache, the indicator library, and the backtest engine with its look-ahead self-test,
then run the first 5-year baseline on BTC/ETH with a handful of simple strategies.
Phase 1 needs no exchange account or API keys (Binance public market data is open).
Demo API keys are needed from Phase 4.
