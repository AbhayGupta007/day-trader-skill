---
name: trader-analyst
description: >-
  Market Structure Analyst for crypto (the crypto counterpart of reading
  earnings). Reads Binance USDⓈ-M futures data for a coin and sums up who is
  positioned where: the funding rate now, per year and against its 7-day
  average; open interest and how it moved together with price (new longs,
  new shorts, short covering, long liquidation); the long/short ratio of all
  accounts and of top traders, and whether they disagree; the taker buy/sell
  volume ratio; and the perp's premium over spot. Says when one side is
  crowded and prone to a squeeze. Free public data, no key. Use when the user
  says "analyze BTC", "is SOL crowded", "what's the funding", "open
  interest", "long short ratio", "who is trapped", "are longs getting
  liquidated", "market structure", "derivatives data", or before trading a
  coin, especially on perps.
argument-hint: "[coins] [--period 1h|4h|1d]"
---

# trader-analyst

Stocks have earnings. Crypto has positioning. When everyone is on one side
and paying to stay there, the move that hurts them most is the likely one.
This skill shows the positioning; it never says buy or sell.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/structure.py" BTC
python3 "${CLAUDE_SKILL_DIR}/structure.py" BTC ETH SOL --period 4h --lookback 42   # last 7 days
python3 "${CLAUDE_SKILL_DIR}/structure.py" --watchlist --write                     # -> trader/structure.json
python3 "${CLAUDE_SKILL_DIR}/structure.py" SOL --json
```

## What it reads and writes

| source | what |
| --- | --- |
| `/fapi/v1/premiumIndex`, `/fapi/v1/fundingRate` | mark and index price, funding now and the last 21 (7 days) |
| `/futures/data/openInterestHist` | open interest in USD over the lookback |
| `/futures/data/globalLongShortAccountRatio` | share of all accounts net long |
| `/futures/data/topLongShortPositionRatio` | long/short of the largest traders' positions |
| `/futures/data/takerlongshortRatio` | market-order buy volume / sell volume |
| spot price | perp premium (basis) |
| `trader/structure.json` | with `--write` |

The futures data endpoints keep only about the last 30 days.

## How to read it

| signal | reading |
| --- | --- |
| funding >= 0.05% per 8h | longs crowded and paying ~55%/year to stay; long squeezes get violent |
| funding negative | shorts crowded; short squeezes |
| price up, OI up | new longs: fresh money behind the move |
| price down, OI up | new shorts opening |
| price up, OI down | short covering: often runs out of fuel |
| price down, OI down | longs flushed out; flushes often end in a bounce |
| accounts >= 2:1 long | retail heavily long; historically a contrarian warning |
| top traders vs accounts disagree | the larger players are on the other side of the crowd |
| taker buy/sell > 1.05 or < 0.95 | aggressive market orders are one-sided |

None of these is a timing signal on its own. They tell you which side would be
hurt by a move, and how much fuel a squeeze has.

## Safety

- Education and tooling, not financial advice. Data is Binance-only; other exchanges can differ.
