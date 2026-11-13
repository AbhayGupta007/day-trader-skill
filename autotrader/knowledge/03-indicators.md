# 3. Indicators

An indicator is a formula over past prices and volume. None of them predicts
anything on its own: each one summarises something you could see on the chart.
All of ours are causal (they use only past bars) and live in
`autotrader/indicators/core.py`.

## Trend

| indicator | formula, in words | how traders read it |
| --- | --- | --- |
| **SMA(n)** simple moving average | average of the last n closes | price above a rising SMA = uptrend; the 200-period SMA is the classic trend line |
| **EMA(n)** exponential moving average | like the SMA but recent bars weigh more | reacts faster; fast EMA crossing a slow EMA = trend change (our `ema_cross`) |
| **MACD** | EMA(12) - EMA(26), plus a 9-period EMA of that (signal line) | MACD crossing its signal = momentum turning (our `macd_cross`) |
| **ADX(14)** | strength of directional movement, 0-100, no direction | above 25 = trending, below 20 = ranging; +DI/-DI give the direction (our `adx_pullback`) |
| **Donchian(n)** | highest high and lowest low of the last n bars | a close beyond the channel = breakout (the Turtle rule, our `donchian_breakout`) |

## Momentum and overbought / oversold

| indicator | formula, in words | how traders read it |
| --- | --- | --- |
| **RSI(14)** | average gains vs average losses, scaled 0-100 | under 30 oversold, over 70 overbought; RSI(2) for very short-term extremes (our `rsi2_reversion`) |
| **Stochastic** | where the close sits in the last n bars' range, 0-100 | %K crossing %D from below 20 = oversold turn (our `stoch_reversion`) |
| **ROC(n)** | % change over n bars | sign of the last week's or month's return = time-series momentum (our `tsmom`) |

In a strong trend RSI can stay "overbought" for weeks. Oversold is not a buy
signal on its own; our tests show plain mean reversion lost money on 1h crypto.

## Volatility

| indicator | formula, in words | how traders read it |
| --- | --- | --- |
| **ATR(14)** average true range | average bar range, including gaps | sets stop distance (e.g. 2 x ATR) and position size; the bot uses it everywhere |
| **Bollinger Bands(20, 2)** | SMA ± 2 standard deviations | closes outside the band = stretched; bands squeezing = calm before a move |
| **Keltner Channels** | EMA ± k x ATR | Bollinger inside Keltner = a "squeeze" (our `squeeze_breakout`) |

## Volume

| indicator | formula, in words | how traders read it |
| --- | --- | --- |
| **Volume spike** | volume vs its recent average | a breakout on 2-3x volume is more believable (our `volume_breakout`) |
| **VWAP** | average price weighted by volume | the "fair" price of the session; far from VWAP tends to revert (our `vwap_reversion`) |
| **OBV** | running total of volume, + on up bars, - on down | volume leading price |

## Rules of thumb

1. Indicators built from the same closes say similar things. Three momentum
   indicators agreeing is one opinion, not three.
2. Every indicator has parameters, and tuning them on past data is the fastest
   way to fool yourself (page 8).
3. Use indicators to define rules you can test, not to "confirm" a trade you
   already want.
