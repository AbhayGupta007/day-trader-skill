---
name: trader-news
description: >-
  News Monitor for crypto. Tracks what is new on every coin you watch and
  flags what moves it: Binance's own announcements (new listings,
  delistings, Binance news) and CoinTelegraph, Decrypt and CoinDesk
  headlines, matched to your coins by ticker and name, plus each coin's 24h
  move. Shows only what is new since the last check, newest first, in UTC
  and IST, tags each item (hack, listing, delisting, regulation, India, ETF,
  macro, unlock, upgrade, outage, stablecoin, liquidations, whales, airdrop)
  and adds the market-wide items that move everything. Never repeats an
  item. Use when the user says "any news on SOL", "why is BTC moving", "what's
  the news on my watchlist", "morning briefing", "did anything break", "any
  delistings", "new Binance listings", or after /trader-scanner finds setups.
argument-hint: "[coins]"
---

# trader-news

Most big crypto moves have a headline behind them, and the ones that hurt
most (a hack, a delisting, a depeg) are in the news first. Check before
entering, and again before holding through the night.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                          # watchlist + plan + portfolio coins
python3 "${CLAUDE_SKILL_DIR}/news.py" --coins SOL ETH --hours 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --all                    # everything new, not only your coins
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-rss                 # Binance announcements only
python3 "${CLAUDE_SKILL_DIR}/news.py" --json
```

Flags: `--market-items 6` (market-wide items shown; 0 = none), `--repeat`
(show items seen before), `--no-binance`.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--coins`, else `trader/watchlist.json`, `trader/plan.json`, `trader/portfolio.json` | the coins to match |
| Binance announcements | catalog 48 new listings, 161 delistings, 49 Binance news (public JSON, unofficial) |
| CoinTelegraph, Decrypt, CoinDesk | public RSS feeds |
| Binance 24h ticker | each coin's 24h move |
| `trader/state/news.json` | what has been shown (kept 30 days) |

## What to do with the tags

| tag | why it matters |
| --- | --- |
| `delisting` | a delisted pair stops trading on a fixed date; liquidity dries up before it. Do not open new trades in it |
| `hack` | exploits move a token 20-80% in hours, often against you |
| `listing` | new listings are extremely volatile in the first hours; spreads are wide |
| `regulation`, `india` | rule changes (SEC, CFTC, RBI, SEBI, TDS) can move the whole market or your access to it |
| `macro`, `etf` | rate decisions, CPI and ETF flows now move BTC like a risk asset |
| `stablecoin` | a depeg is a market-wide emergency |
| `unlock` | scheduled token unlocks add supply |

Matching is by ticker as a whole word (3+ letters) or by the coin's name, so
short or common tickers (OP, ONE) can miss or over-match. Say so when it
matters.

## Safety

- Education and tooling, not financial advice. A headline is not a trade signal.
