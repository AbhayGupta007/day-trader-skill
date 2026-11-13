# 7. Crypto specifics

## A market that never closes

- No opening bell, no weekends, no holidays. The **daily candle closes at
  00:00 UTC (05:30 IST)**; that is also when the bot's daily loss limit resets.
- Activity follows the world's working hours: the Asian session is quieter, the
  **London open (07:00 UTC, 12:30 IST)** and especially the **New York open
  (13:30 UTC, 19:00 IST)** bring volume and volatility. Weekends are thinner:
  wider spreads, bigger wicks.
- A bot on a PC that sleeps is a risk. Every position therefore has its stop
  sitting on Binance, not only in the bot's memory.

## Perpetual futures ("perps")

A perp is a futures contract with no expiry date. It tracks the coin's price
through **funding**.

### Funding

- Every 8 hours (00:00, 08:00, 16:00 UTC = 05:30, 13:30, 21:30 IST) one side
  pays the other.
- **Positive funding**: perp trades above spot, longs pay shorts. **Negative**:
  shorts pay longs.
- Binance's baseline is +0.01% per 8h (about 11% a year). Above 0.05% per 8h
  means longs pay about 55% a year to stay in: the market is **crowded long**,
  and crowded markets are the ones that squeeze.
- Funding is charged on the full position value, not your margin: at 3x it
  costs three times as much relative to your money.

### Open interest (OI)

The total value of open perp contracts. Read it together with price:

| price | OI | usually means |
| --- | --- | --- |
| up | up | new longs opening: real buying |
| down | up | new shorts opening |
| up | down | shorts covering (buying back): can run out of fuel |
| down | down | longs closing or being liquidated: flushes often end in a bounce |

### Liquidation

With isolated margin, if your losses eat the margin you put up, Binance closes
the position: **liquidation**. It happens at a price you can calculate
(roughly entry x (1 - 1/leverage) for a long). Liquidations often come in
cascades: forced selling pushes price to the next cluster of liquidation
levels. Those cascades make the long wicks crypto is known for.

### Mark price

Stops and liquidations on Binance use the **mark price** (an average across
exchanges), not the last trade, so a single spike on Binance does not trigger
them. The bot's stops use mark price too.

## Positioning data the bot reads

| data | what it tells you |
| --- | --- |
| funding rate | which side is crowded and paying |
| open interest | whether new money is entering |
| long/short account ratio | what the crowd (mostly retail) holds; extremes are contrarian warnings |
| top-trader position ratio | what the largest accounts hold |
| taker buy/sell volume | who is in a hurry |
| large prints (whales) | single big market orders on the tape |

## Risks unique to crypto

- **Exchange risk**: outages during crashes, hacks, withdrawal freezes. Keep only
  trading money on the exchange.
- **Delistings**: a pair can be removed on short notice; liquidity dries up first.
- **Correlation**: most coins follow BTC. Five altcoin longs are one bet.
- **Hacks and depegs**: a protocol hack or a stablecoin losing its peg can move
  prices 20-80% in hours.

## India

- Gains on crypto (virtual digital assets) are generally taxed at a **flat 30%**,
  **losses cannot be set off** against gains or carried forward, and there is a
  **1% TDS** on transfers above thresholds. Derivatives treatment is less clear.
- Consequence for trading: every winning trade is taxed, every losing trade is
  not credited. A strategy needs a much bigger edge than elsewhere, and fewer,
  larger trades beat many small ones. The bot's tests report after-tax results
  for exactly this reason.
- Confirm all of this with a chartered accountant; rules change.
