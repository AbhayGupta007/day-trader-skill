# The trading desk (start here)

```bash
cd "/mnt/data/Insta bot/day-trader-skill"
autotrader/.venv/bin/python -m autotrader.dashboard
```

This starts the whole tool and opens the dashboard at http://127.0.0.1:8765
(only reachable from this computer). Ctrl+C stops it; open positions keep their
stops/targets on Binance.

- **Engine:** refreshes the market with the skills (prices and account every
  minute, whales every 5 minutes, news and crowding every 15, scanner and regime
  every 30) and keeps charts of open positions with their entry, stop, target
  and liquidation drawn on them.
- **Claude, the trader:** the watcher wakes it when the time it chose arrives, a
  level it is watching is crossed, its positions change, or BTC moves sharply.
  "Ask Claude now" runs a session immediately. Every tool it uses and every
  chart it looks at is shown.
- **Trading permission:** OFF by default. OFF = Claude analyses and *suggests*;
  nothing is placed. ON = Claude's decisions are executed on the selected
  account. Demo is one click. Live needs typed confirmation plus live keys,
  a guard profile that allows live, and live risk limits; the page lists what is
  missing.
- **Emergency stop:** trading OFF, close every position at market.

The sections below describe the parts underneath.

# The bot

One daily decision cycle that uses the 11 skills, the strategy that has
done best in testing (hold BTC above its 200-day average, else USDT; while
holding, keep only half once BTC trades above 2.4x that average), the
Claude brain (follow / reduce / veto entries only) and a locked guard.

```bash
PY=autotrader/.venv/bin/python
$PY -m autotrader.bot tick                 # one cycle, watch mode (no orders), brain on
$PY -m autotrader.bot tick --no-brain
$PY -m autotrader.bot tick --mode demo     # real orders on Binance Demo (needs .env demo keys)
$PY -m autotrader.bot status               # ledger + last report
$PY -m autotrader.bot journal -n 20        # recent decisions
$PY -m autotrader.bot stop | resume        # kill switch for new entries
$PY -m autotrader.bot seal                 # after a HUMAN edits limits.locked.json
```

Files (all under `trader/bot/`, git-ignored): `config.json` (optional
overrides), `state.json` (the bot's own ledger), `journal.jsonl` (every input,
decision and result), `reports/YYYY-MM-DD.md`, `last_report.md`, `STOP`.

## Claude as trader (paper experiment)

Each tick also runs `claude_trader.py`: Claude sees everything the skills
produce for 8 coins (prices, trends, regime, scanner setups, analyst crowding,
funding, whales, news), the knowledge findings, its paper portfolio, its track
record and its own past lessons, and decides the whole target portfolio:
coins, long or short, spot or perp, size, leverage up to 3x, stops, or no
change. It is paper-traded at live prices with fees, slippage, funding, India's
and stops checked against real highs and lows,
and scored against the rule bot and holding BTC from the same day. It never
places orders. State: `trader/bot/claude_trader.json`.

Why forward-only: Claude was trained on market history, so backtesting its
judgement would be contaminated. If it beats both benchmarks over months it can
earn real authority, still inside the locked guard.

```bash
$PY -m autotrader.bot trader      # run only the Claude trader
```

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
| use_brain / brain_daily_calls | true / 3 | the Claude review and its daily budget |
| notify | true | desktop notification when something happens |
| claude_trader | true | run the Claude paper trader in the same tick |

## Safety design

- **Locked guard** (`guard.py`, `limits.locked.json`): fingerprinted; if either
  changes without `seal`, the bot drops to watch mode. Spot only, no leverage,
  whitelist, max allocation, max order, required disaster stop, orders per day,
  kill switch, drawdown breaker. Exits are never blocked.
- **Brain** can only follow, reduce or veto an entry. Code enforces it.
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

## Run it every day (optional, your decision)

```bash
mkdir -p ~/.config/systemd/user
cp autotrader/bot/deploy/autotrader-bot.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now autotrader-bot.timer
systemctl --user list-timers autotrader-bot.timer      # next run
journalctl --user -u autotrader-bot.service            # logs
```

`Persistent=true` runs a missed tick at the next boot if the PC was off.
