---
name: trader-risk
description: >-
  Risk Manager for crypto. Checks every proposed order against your limits
  and stops anything over them before it can reach Binance. A stop is
  required and must be on the right side; the loss at the stop (fees
  included, measured from the worse of the plan's entry and the live price
  for market orders) must fit your max loss per trade; reward:risk must meet
  your minimum; the UTC day's lost plus open risk must fit your daily loss
  limit; no more than your trades per day; no duplicates. For perps:
  leverage under your ceiling, isolated margin only, and the stop well
  inside the estimated liquidation price. Also: blocked pairs, pairs not
  TRADING on Binance, lot step and minimum order value, position cap, cash
  or margin after your buffer, spot shorts, an expired exit-by time, and
  live mode without your written acceptance. Closing orders are never
  blocked by a day limit. Prints PASS or BLOCK with the reason and records
  verdicts so trader-broker only shows orders that passed. Use when the user
  says "check my order", "is this safe", "risk check", "does this break my
  rules", "can I take this trade", "how much have I risked today", or before
  /trader-broker, always.
argument-hint: "[path to orders.json]"
---

# trader-risk

The rules are written down before the trade, when you are calm. This skill
holds you to them when you are not.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"              # trader/orders.json -> trader/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json
python3 "${CLAUDE_SKILL_DIR}/check.py" --no-write   # look without recording
python3 "${CLAUDE_SKILL_DIR}/check.py" --offline    # skip Binance lookups (status, lot step, live price)
```

Exit 0 when every order passed, 1 when anything was blocked.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders (trader-budget; trader-broker's flatten) |
| `trader/config.json` | the limits (template: `trader-budget/config.example.json`) |
| `trader/portfolio.json` | cash; if missing, a fresh account funded with the budget |
| `trader/prices.json` | fresh prices (trader-alerts), used when Binance is not asked |
| `trader/state/broker.json` | what was placed and closed today (UTC): trades per day, daily loss, duplicates |
| `trader/state/risk.json` | today's verdicts, each tied to the order's fingerprint |

## The checks

| check | blocks when |
| --- | --- |
| stop | missing, or on the wrong side of the entry |
| max loss per trade | qty x (stop distance + both fees) > min(amount, % of budget) |
| reward:risk | target R < `min_reward_risk` |
| daily loss limit | today's realised loss + open risk + this trade > `daily_loss_limit` (resets 00:00 UTC, 05:30 IST) |
| trades per day | `max_trades_per_day` reached |
| duplicate | same fingerprint already placed today |
| leverage (perp) | over `max_leverage` |
| margin type (perp) | not ISOLATED |
| liquidation (perp) | stop uses more than `liq_safety` of the distance to the estimated liquidation |
| spot short / spot leverage | always |
| shorts off | `allow_short: false` |
| Binance rules | pair not TRADING, qty not a multiple of the lot step, value under the minimum |
| size | over `max_position_pct` of budget, or more than cash after `cash_buffer_pct` |
| time | the plan's exit-by already passed |
| live mode | `mode: live` without `"i_accept_live_trading_risk": true` in your config |

## Safety

- Education and tooling, not financial advice. PASS is a rules check, not a recommendation.
- Never loosen a limit to make a trade pass. Change the trade, or skip it.
