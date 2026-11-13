---
name: trader-exit
description: >-
  Exit Planner for crypto. Sets your stop, your target and a time stop before
  you enter, long or short. Reads the trigger from trader-entry (or a price
  you give), puts the stop at the opening-range midpoint by default (or the
  far edge of the range, your price, a percent, or a multiple of the ATR),
  rounds it to Binance's tick size away from the entry, and sets the target
  at 2R (or any R, or your price). Shows what fees do to the trade in R and
  refuses a stop on the wrong side, a target on the wrong side, or a stop so
  tight that round-trip fees eat more than a quarter of the risk. Crypto
  never closes, so it also sets an "exit by" time from max_hold_hours.
  Writes trader/plan.json for the Time Machine, the Budget Manager and Price
  Alerts. Use when the user says "where's my stop", "set my stop and target",
  "plan the exit", "when do I get out", "stop loss", "what's my R", "risk
  reward", or right after /trader-entry triggers, before /trader-timemachine.
argument-hint: "[--stop or-mid|or-far|price:X|pct:X|atr:K] [--target 2R|price:X]"
---

# trader-exit

Decide where you are wrong before you are in. The stop is the price at which
the idea is wrong; the target is where you take the money; the time stop is
when you stop waiting. All three are fixed before the order exists.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan                          # trader/entry.json: midpoint stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop or-far --target 1.5R --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop atr:2 --interval 15m
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol ETH --side short --market perp --entry 2008.8 --stop price:2030
python3 "${CLAUDE_SKILL_DIR}/exit.py" show                          # the current trader/plan.json
```

`--max-hold-hours` overrides the config's time stop. `--tick` skips the
exchange lookup (offline).

## What it reads and writes

| file | what |
| --- | --- |
| `trader/entry.json` | the trigger: symbol, market, side, price, time, opening range |
| `trader/config.json` | `max_hold_hours` (24), `min_reward_risk` (a note here; trader-risk enforces it), optional `fee_rate` |
| Binance exchangeInfo | the pair's tick size; klines only for an `atr:K` stop |
| `trader/plan.json` | with `--write`: side, entry, stop and rule, target and R, risk per unit, fees in R, exit-by time |

## Stop rules

| rule | long | short |
| --- | --- | --- |
| `or-mid` (default) | midpoint of the range | midpoint of the range |
| `or-far` | range low | range high |
| `price:X` | X (below entry) | X (above entry) |
| `pct:X` | X% below entry | X% above entry |
| `atr:K` | K x ATR(14) below | K x ATR(14) above |

Stops round away from the entry (down for a long, up for a short), so the
rounded stop never risks less than the plan says.

## Fees are part of the plan

Binance charges on both fills: about 0.10% a side on spot and 0.05% (taker)
on perps, before any BNB discount. The plan shows that cost in R. A stop
0.3% away on spot spends two thirds of its risk on fees before the price
moves. Over the 25% line, the plan is refused.

## Safety

- Education and tooling, not financial advice. Nothing here places an order.
- Perps can be liquidated. trader-budget and trader-risk check that the stop sits well inside the
  liquidation price for the chosen leverage.
