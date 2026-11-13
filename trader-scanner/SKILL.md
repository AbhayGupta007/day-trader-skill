---
name: trader-scanner
description: >-
  Chart Scanner for crypto. Scans Binance spot or USDⓈ-M perpetual pairs for
  setups, long and short: 20-day breakouts and breakdowns, bull and bear
  flags, reclaiming or losing the 20-day average, oversold and overbought
  (RSI), bounces and fades, volume surges, and a session opening-range
  breakout on 5-minute bars (anchored to 00:00 UTC by default, or the London
  or New York open). Builds the universe from Binance's live pair list,
  dropping stablecoins and leveraged tokens and keeping pairs above a 24h
  volume floor, then writes trader/watchlist.json for trader-news and
  trader-entry. Free Binance public data, no API key. Use when the user says
  "scan crypto", "find me setups", "what is breaking out", "which coins are
  oversold", "opening range breakouts", "build my watchlist", "what should I
  look at today", or at the start of a session before /trader-news.
argument-hint: "[universe | daily | orb] [--market spot|perp]"
---

# trader-scanner

The Chart Scanner is the first step of a trade. It reads Binance charts and
lists the pairs that match a rule. That is all it does. A match is not a buy
or a sell, and a setup is not a prediction. Most people who day trade lose
money; the scanner does not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                        # -> trader/universe.json (24h volume >= 10M USDT)
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe --market perp --min-volume 50000000
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                           # closed daily bars -> trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols BTC,ETH,SOL
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                             # 15-min range from 00:00 UTC (05:30 IST)
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --anchor london --or-minutes 30 --market perp
```

Flags: `--market spot|perp` (default from `trader/config.json`, else spot),
`--limit 60` (the most traded N pairs; 0 = all), `--min-volume`, `--anchor
utc|asia|london|ny|HH:MM` (UTC), `--or-minutes 15`, `--include-short` (show
short breaks on spot, which spot cannot trade), `--now "2026-11-12 10:15"`
(UTC) to pin the clock, `--no-write`, `--show N`. Exit code 0 when something
matched, 1 when nothing did or the scan could not run.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/config.json` | `market`, `quote` (USDT), `display_tz_offset` (+05:30 shows IST next to UTC) |
| `trader/universe.json` | written by `universe`: pairs sorted by 24h quote volume |
| `trader/watchlist.json` | written by `daily` and `orb`: `mode`, `market`, `as_of`, `hits[]` with `symbol`, `setup`, `side`. trader-news and trader-entry read it |

## Crypto differences that matter

- **No open or close.** Crypto trades 24/7. The daily bar closes at 00:00 UTC
  (05:30 IST); the day still forming is never used. The "opening range" is
  the first minutes after an anchor you choose: 00:00 UTC, the London open
  (07:00 UTC) or the New York open (13:30 UTC).
- **Both directions.** Short setups are listed for perps. Spot can only be
  bought, so on spot only long setups are actionable.
- **The universe changes.** Pairs list and delist. Stablecoin pairs and
  leveraged tokens are dropped. Small pairs move on thin books: the volume
  floor keeps them out.

## Setups

| setup | side | rule (closed daily bars) |
| --- | --- | --- |
| `breakout_20d` / `breakdown_20d` | long / short | last close above every one of the 20 before it / below |
| `bull_flag` / `bear_flag` | long / short | more than 10% move over the 10 days before the last 5, then the last 5 closes within 6% |
| `reclaim_ma20` / `lose_ma20` | long / short | crossed back above / below the 20-day average |
| `oversold` / `overbought` | long / short | RSI 14 (Wilder) under 30 / over 70 |
| `oversold_bounce` / `overbought_fade` | long / short | RSI was beyond the line yesterday and today closed back the other way |
| `volume_surge` | either | quote volume above 2.5x its 20-day average |
| `orb` | either | first closed 5-minute bar outside the anchor's opening range |

## Steps

1. Now and then: `scan.py universe`.
2. `scan.py daily` after 00:00 UTC (05:30 IST). Report the counts and the top
   few per setup, with side.
3. Intraday: `scan.py orb` after the range plus one bar is complete.
4. The user picks one pair. Hand it on: `/trader-news SYMBOL`, then
   `/trader-entry SYMBOL`. Never pick for them.

## Rules

- Say what was scanned (how many pairs, which market, the data time).
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- A hit is stale once price has moved on. Re-run before acting.

## Safety

- Education and tooling, not financial advice.
- Demo account by default (`"mode": "demo"`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only after trader-risk passed that
  exact order, the user typed an explicit yes for it, and the user approved the command in Claude's
  own permission prompt.
