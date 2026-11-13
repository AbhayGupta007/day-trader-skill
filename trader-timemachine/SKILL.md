---
name: trader-timemachine
description: >-
  Time Machine for crypto. Replays every possible outcome of a trade plan
  before you risk anything: 10,000 simulated runs plus every past day the
  same bracket was on. Takes the plan from trader-exit (side, entry, stop,
  target, hold time), rebuilds the next hours 10,000 times from the pair's
  own Binance 5-minute bars at the same time of day over the last 60 days,
  and puts the same bracket on at the same time on each of the last 59 days.
  Prints the odds of target first, stop first or neither, the average R
  after fees, the history and one honest verdict, then hands off to
  /trader-budget. Works long and short. Use when the user says "run the time
  machine", "replay this trade", "what are the odds", "simulate this trade",
  "monte carlo", "backtest this setup", "is this a coin flip", or after
  /trader-exit writes a plan.
argument-hint: "[--hours N]"
---

# trader-timemachine

One question between the plan and the money: if the next hours look like the
last 60 days at this time of day, how often does this plan hit the target
first, the stop first, or neither? It is a simulation built from the pair's
own recent bars, not a prediction.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run                 # trader/plan.json, 10,000 replays, seed 19
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --hours 8       # replay window (default: the plan's max_hold_hours)
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --write --json  # save trader/timemachine.json
```

Flags: `--replays N`, `--seed N` (default 19, so anyone can repeat a run),
`--days 60`, `--window 2` (bars either side of each time slot in the draw
pool), `--plan FILE`, `--now "2026-11-12 10:15"` (UTC).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/plan.json` | side, entry, stop, target, R, fees in R, entry time, max hold (trader-exit) |
| Binance klines | 60 days of 5-minute bars (about 18 requests) |
| `trader/timemachine.json` | with `--write`: the plan, Monte Carlo odds, history and verdict |

## How to read it

- **Time of day matters in crypto.** Volume and volatility peak around the
  US open (13:30 UTC, 19:00 IST) and sag in the Asian late session. The
  replay draws each bar from the same slot of the day, so it keeps that
  rhythm.
- **Stop wins ties.** If a simulated bar's range covers both the stop and the
  target, the stop counts. Real fills can be worse (slippage), never this
  kind.
- **Fees are in every number.** A target is worth its R minus the round
  trip; a stop costs 1R plus the round trip.
- **The verdict** is "leans the plan's way", "leans against", or "close to a
  coin flip". Most plans are a coin flip; that is the point of looking.

## Safety

- Education and tooling, not financial advice. A good replay does not make a trade safe.
- Perp funding (every 8 hours) is not in the replay; trader-budget shows its cost.
