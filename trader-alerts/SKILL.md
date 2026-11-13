---
name: trader-alerts
description: >-
  Price Alerts for crypto. Rings when a price, a stop, a target or a time
  hits. Turns the trade plan into three alerts in one go (stop, target and
  the exit-by time stop, the right way round for longs and shorts), plus
  above / below levels, 24h percent moves, any time of day in UTC or IST,
  and a warning before each perp funding. Each alert rings once. Shows the
  crypto clock: UTC and IST now, the next daily close (00:00 UTC, when the
  UTC-day loss limit resets), the next funding time, the London and New York
  opens. Fetches live Binance prices and writes trader/prices.json for
  sizing and the risk check. Can send desktop notifications. Use when the
  user says "alert me when", "tell me if SOL hits", "watch my stop", "watch
  my trade", "remind me to close by", "when is funding", "what time is the
  daily close", "get me a price", or right after /trader-exit writes a plan.
argument-hint: "[symbol] [price]"
---

# trader-alerts

Crypto does not sleep, and you have to. Alerts watch the levels you chose so
you do not stare at a chart at 3 AM.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" clock                     # UTC/IST, daily close, funding, sessions
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --from-plan           # stop, target, exit-by from trader/plan.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol SOL --below 75
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol ETH --stop 2100 --side short --market perp
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol BTC --pct 5
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --at 21:30 --ist --label "review the day"
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol BTC --funding 15
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check --notify            # exit 0 = something rang
python3 "${CLAUDE_SKILL_DIR}/alerts.py" watch --every 30 --minutes 240 --notify
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote SOL ETH --write     # -> trader/prices.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list
python3 "${CLAUDE_SKILL_DIR}/alerts.py" reset ethusdt-plan-stop
python3 "${CLAUDE_SKILL_DIR}/alerts.py" remove btcusdt-pct-5
```

## What it reads and writes

| file | what |
| --- | --- |
| `trader/plan.json` | side, stop, target, exit-by, for `add --from-plan` |
| `trader/alerts.json` | the rules (`alerts.example.json` in this folder) |
| `trader/state/alerts.json` | what rang and when, so each rings once (funding rings once per funding time) |
| `trader/prices.json` | latest prices, for trader-budget and trader-risk |
| `trader/portfolio.json` | holdings, for `quote --holdings` |

## Stops and targets know the side

A long's stop rings when price falls to it; a short's stop rings when price
rises to it. Targets the other way. `--from-plan` reads the side from the
plan; for a manual rule pass `--side short`.

## Keep it running

`check` looks once. For a session, `watch` loops; or schedule `check
--notify` with cron or a systemd timer. Alerts only ring while something is
running them, which is why every position in this pack also has exchange-side
stop orders: Binance holds the stop even when your PC is off.

## Safety

- Education and tooling, not financial advice. Prices are Binance's last trade and can move fast.
