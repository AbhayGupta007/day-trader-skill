---
name: trader-entry
description: >-
  Entry Timer for crypto. Watches a Binance pair bar by bar and tells you the
  moment a setup triggers, long or short. Builds a session opening range
  (the first 15 minutes after 00:00 UTC by default, or after the London or
  New York open) and calls the entry on the first closed bar that CLOSES
  outside it, or through a level you give it, with an optional volume check.
  Says TRIGGERED with side, time (UTC and IST) and price, WAITING and how
  far, EXPIRED, or NOT READY, and writes trader/entry.json for /trader-exit.
  Shorts only on perps. It never places an order. Use when the user says
  "tell me when to get in", "watch SOL", "has it broken out", "did it break
  the range", "entry signal", "time my entry", "check my watchlist", or after
  /trader-scanner and /trader-news, before /trader-exit.
argument-hint: "[SYMBOL] [--setup orb|level] [--side auto|long|short]"
---

# trader-entry

The Entry Timer waits for a closed bar. A wick through the level is not a
trigger; only a bar that has finished and closed beyond it is. That is the
whole rule, and it stops most false starts.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check SOL                       # 15-min range from 00:00 UTC, 5m bars
python3 "${CLAUDE_SKILL_DIR}/entry.py" check SOL --market perp --write # long or short; save trader/entry.json
python3 "${CLAUDE_SKILL_DIR}/entry.py" check BTC --anchor ny --or-minutes 30
python3 "${CLAUDE_SKILL_DIR}/entry.py" check ETH --setup level --level 2100 --side long
python3 "${CLAUDE_SKILL_DIR}/entry.py" check SOL --min-volume-x 1.5    # trigger bar needs 1.5x average volume
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch SOL --minutes 120         # one line per closed bar, stops on trigger
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist                       # every pair in trader/watchlist.json
```

Symbols can be short (`SOL` means `SOLUSDT`). `--interval 1m|5m|15m`,
`--window-hours 8` (an opening-range setup expires this long after its
anchor; a level setup looks back this far), `--now "2026-11-12 10:15"` (UTC)
to pin the clock. Exit 0 on a trigger, 1 otherwise.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/watchlist.json` | the scanner's hits, for `watchlist` |
| `trader/config.json` | `market` (spot or perp), `display_tz_offset` |
| Binance klines | closed bars only; the bar still forming is never used |
| `trader/entry.json` | on a trigger with `--write` (and always in `watch`): symbol, market, side, setup, price, trigger time, range or level |

## Anchors

Crypto never opens or closes, so "the open" is a choice:

| `--anchor` | UTC | IST | why traders use it |
| --- | --- | --- | --- |
| `utc` (default) | 00:00 | 05:30 | the daily candle opens here |
| `london` | 07:00 | 12:30 | European volume arrives |
| `ny` | 13:30 | 19:00 | US stock market open; often the most volatile hour |
| `HH:MM` | any | | your own |

## Rules

- Spot is long only. `--side short` on spot is refused; use `--market perp`.
- Say TRIGGERED with the side, the bar's close and its time, never "buy now".
- If the trigger was a while ago, say how far price has moved since.
- Hand off: `/trader-exit` sets the stop and target before anything else.

## Safety

- Education and tooling, not financial advice.
- Demo account by default. Nothing here places an order.
