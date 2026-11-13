# 1. Types of trading

## By how long you hold

| style | holding time | bars you look at | trades a month | what decides success |
| --- | --- | --- | --- | --- |
| Scalping | seconds to minutes | 1m, tick | hundreds | fees, speed, order-book skill |
| Day trading | minutes to hours, flat by day's end | 1m-15m | 20-100 | timing, discipline, fees |
| Swing trading | days to a few weeks | 1h-1d | 2-15 | trend and pattern reading, patience |
| Position trading | weeks to months | 1d-1w | 0-3 | big-picture trend, conviction |

**The single most important fact for a small account:** every trade pays fees
on the way in and out. On Binance spot that is about 0.10% each way, on perps
about 0.05% (taker). If your stop is 0.5% away, the round trip costs about 40%
of what you risk, before the price even moves. Our backtests show it plainly:
on 1-hour bars most strategies lost about 0.2-0.3R a trade to costs alone,
while the same ideas on 4-hour bars did far better. **Shorter timeframes need
a much larger edge just to break even.** In India, the 30% tax on each gain
with no loss offset raises the bar further.

## By what you trade

| | Spot | Perpetual futures (perps) |
| --- | --- | --- |
| You own the coin | yes | no, a contract that tracks its price |
| Profit when price falls | no (you can only sell what you own) | yes: open a **short** |
| Leverage | no | yes (we cap it, see page 2) |
| Can be liquidated | no | yes, if losses eat your margin |
| Extra cost | none | **funding** every 8 hours (page 7) |
| Fees (Binance, before discounts) | 0.10% a side | 0.02% maker / 0.05% taker |

**Long** = you profit if price rises. **Short** = you profit if price falls.

## By how you decide

- **Discretionary**: a person reads the chart and decides. Flexible, but
  inconsistent and emotional.
- **Systematic / rules-based**: written rules decide (this project). Can be
  tested on years of data before risking money, and never panics.
- **Quantitative**: statistical models over many assets and features. The
  bot's later phases move in this direction.

## Main families of strategies

| family | belief | wins when | loses when |
| --- | --- | --- | --- |
| Trend following | moves continue | strong trends | choppy sideways markets (many small losses) |
| Momentum | recent winners keep winning | persistent trends | sharp reversals |
| Breakout | a range break starts a move | volatility expands | false breakouts |
| Mean reversion | stretched prices snap back | ranges | strong trends (catches falling knives) |
| Carry / funding | collect funding or basis | crowded markets pay you | sudden squeezes |
| Pattern / price action | shapes repeat because crowds do | clear, liquid markets | when everyone sees the same pattern |

No family works in all markets. That is why the bot reads the **regime**
(trending or ranging, calm or volatile) before choosing a strategy.
