# Trading knowledge base

Plain-language notes on what the bot knows, written so you can learn it too.
Every strategy and pattern here is also code in `autotrader/`, and every claim
about whether something works comes from our own backtests on Binance data,
not from a book.

| page | what you learn |
| --- | --- |
| [1. Types of trading](01-trading-types.md) | scalping, day, swing, position; spot vs perps; why timeframe matters so much |
| [2. Risk and position sizing](02-risk-and-sizing.md) | R, the 1% rule, stops, leverage, liquidation, why most traders blow up |
| [3. Indicators](03-indicators.md) | moving averages, RSI, MACD, ATR, Bollinger, ADX, VWAP, volume: what each measures |
| [4. Candlestick patterns](04-candlesticks.md) | engulfing, hammer, stars, doji, inside bars, with real charts |
| [5. Chart patterns](05-chart-patterns.md) | double tops, head and shoulders, triangles, flags, with real charts |
| [6. Strategies and their measured results](06-strategies.md) | all 19 strategies, their idea, and what the backtests said (generated) |
| [7. Crypto specifics](07-crypto.md) | funding, open interest, liquidations, 24/7 markets, Indian tax |
| [8. How backtests lie](08-backtest-traps.md) | overfitting, look-ahead, costs, survivorship, multiple testing |

Charts in `img/` are made by `python -m autotrader.research.gallery`. The
strategy page is rebuilt by `python -m autotrader.knowledge.build` after each
leaderboard run.

## The one-paragraph version

A trade is a bet with a known maximum loss (the stop) and a hoped-for gain
(the target). An **edge** is a rule whose average result, after fees, slippage
and tax, is positive over hundreds of trades. Most rules people trade have no
edge: they only look like they do on a few hand-picked charts. Your job, and
the bot's, is to find the rare rules that survive honest testing, size every
trade so no single loss matters, and stop trading a rule the moment the
evidence turns against it.
