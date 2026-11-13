---
name: trader-whales
description: >-
  Whale Tracker for crypto (replaces the stock pack's Pelosi tracker: in
  crypto, "follow the big money" means the tape). Watches Binance for large
  trades on a coin: every aggregate trade above your size (250k USD by
  default) in the last minutes, buy or sell, with the total taker buy and
  sell flow, and on perps how the top traders' long/short position ratio
  shifted over the last day. `--new` shows only prints not seen before, for a
  loop or cron. Free public data, no key. Use when the user says "any whales
  on BTC", "big buyers", "large orders", "is someone dumping", "track the
  whales", "smart money", "what are the big traders doing", "follow the big
  money".
argument-hint: "[coins] [--min-usd 250000] [--minutes 15]"
---

# trader-whales

Large players leave footprints on the tape: single market orders of hundreds
of thousands of dollars, and a shift in how the biggest futures accounts are
positioned. This skill shows those footprints. It cannot tell you why a whale
traded, whether the print was a hedge, or what comes next.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/whales.py" BTC                                  # perps, 15 min, >= 250k USD
python3 "${CLAUDE_SKILL_DIR}/whales.py" ETH SOL --minutes 30 --min-usd 100000
python3 "${CLAUDE_SKILL_DIR}/whales.py" BTC --market spot --min-usd 1000000
python3 "${CLAUDE_SKILL_DIR}/whales.py" BTC --new                            # only new prints (exit 0 if any)
python3 "${CLAUDE_SKILL_DIR}/whales.py" --watchlist --json
```

## What it reads and writes

| source | what |
| --- | --- |
| `/api/v3/aggTrades` (spot), `/fapi/v1/aggTrades` (perp) | every aggregate trade in the window, paged (at most 40,000 per coin; PARTIAL is said when that is not all) |
| `/futures/data/topLongShortPositionRatio` | the largest accounts' long/short position ratio, last 24h |
| `trader/watchlist.json` | coins for `--watchlist` |
| `trader/state/whales.json` | the last print shown per coin, for `--new` |

## Sizing the threshold

A 250k print is routine on BTC perps and huge on a small alt. Scale
`--min-usd` with the coin: BTC/ETH 500k-1M, large alts 100-250k, small alts
25-50k. Busy coins trade many times a second: keep `--minutes` short on BTC
and ETH, or the read becomes PARTIAL.

## How to read it

- **One-sided big prints** (all buys or all sells) in a short window are the
  clearest footprint. Mixed prints are usually market makers and hedges.
- **Taker flow** is the whole tape, not just whales: who was in a hurry.
- **Top traders shifting long while price falls** (or the reverse) is worth
  noting next to trader-analyst's crowding read.

## Not included

On-chain wallet tracking (exchange inflows, known whale wallets) needs paid
APIs (Whale Alert, Arkham, Glassnode). Bring a key and it can be added.

## Safety

- Education and tooling, not financial advice. Whales lose money too, and a big print is not a signal.
