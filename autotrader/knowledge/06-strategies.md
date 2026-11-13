# 6. Strategies and their measured results

Every strategy in the library, its idea in one line, and the best result it got in walk-forward
testing (out-of-sample only: parameters chosen on 1.5 years, then traded blind on the next 6 months,
repeated across 5 years, 5 coins, spot and perps, 1h and 4h). Costs and funding included; after-tax
uses India's 30% on each gain with no loss offset.

Tests run: 72. To pass, a strategy's average R must stay above zero even at a
99.93% confidence lower bound (strict, because trying many strategies
makes some look good by luck), beat random entries, and be positive after tax on most coins.

| strategy | family | best market/tf | trades | avg R | lower bound | random-entry avg R | after tax | passed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ema_cross | trend | spot 4h | 179 | +0.72 | -1.00 | -0.11 | +5.0% | no |
| macd_cross | trend | spot 4h | 263 | +0.30 | -0.73 | -0.11 | -3.8% | no |
| adx_pullback | trend | perp 4h | 673 | -0.09 | -0.26 | -0.14 | -30.0% | no |
| tsmom | momentum | spot 4h | 208 | +0.53 | -0.42 | -0.11 | +3.4% | no |
| donchian_breakout | breakout | spot 4h | 216 | +0.30 | -0.92 | -0.11 | -7.8% | no |
| daily_orb | breakout | perp 4h | 2,497 | -0.13 | -0.21 | -0.14 | -79.7% | no |
| squeeze_breakout | volatility | perp 1h | 1,446 | -0.09 | -0.22 | -0.20 | -56.4% | no |
| volume_breakout | breakout | spot 4h | 277 | -0.05 | -0.33 | -0.11 | -12.3% | no |
| nr7_breakout | volatility | perp 4h | 3,238 | -0.21 | -0.29 | -0.14 | -92.4% | no |
| rsi2_reversion | mean_reversion | perp 4h | 1,151 | -0.12 | -0.20 | -0.14 | -39.0% | no |
| bb_reversion | mean_reversion | spot 4h | 341 | -0.22 | -0.46 | -0.11 | -23.5% | no |
| vwap_reversion | mean_reversion | perp 4h | 375 | -0.28 | -0.49 | -0.14 | -27.6% | no |
| stoch_reversion | mean_reversion | perp 1h | 1,409 | -0.16 | -0.26 | -0.20 | -55.4% | no |
| candle_at_level | price_action | spot 4h | 620 | -0.24 | -0.43 | -0.11 | -39.3% | no |
| double_top_bottom | chart_pattern | spot 4h | 123 | +0.04 | -0.19 | -0.11 | -1.7% | no |
| head_and_shoulders | chart_pattern | perp 4h | 216 | -0.06 | -0.29 | -0.14 | -8.1% | no |
| triangle_breakout | chart_pattern | spot 4h | 256 | -0.07 | -0.31 | -0.11 | -10.9% | no |
| flag_breakout | chart_pattern | perp 4h | 73 | +0.29 | -0.31 | -0.14 | +0.2% | no |
| random_entry | null | spot 4h | 66 | -0.11 | -0.57 | -0.11 | -3.4% | no |

## What the results say

- **Nothing passed yet.** That is a normal, useful result: it stops the bot from trading noise.
- **Costs decide most short-timeframe strategies.** On 1h bars the random-entry baseline loses about
  0.2-0.3R a trade purely from fees and slippage, and most strategies land near it.
- **Trend following on 4h spot came closest** (ema_cross, tsmom): positive average R and positive
  after tax on several coins, but with too few trades to be sure. That is where research continues.

## The strategies

### ema_cross

- **Family:** trend
- **Idea:** Trends persist; a fast average crossing a slow one marks a new trend.

### macd_cross

- **Family:** trend
- **Idea:** Momentum turning in the direction of the long trend continues.

### adx_pullback

- **Family:** trend
- **Idea:** In a strong trend, buying a pullback to the mean gets a better price than chasing.

### tsmom

- **Family:** momentum
- **Idea:** Assets that went up over the past week/month keep going up (time-series momentum).

### donchian_breakout

- **Family:** breakout
- **Idea:** A new N-bar high/low starts a move (the Turtle rule).

### daily_orb

- **Family:** breakout
- **Idea:** The first hour of the UTC day sets a range; the break of it shows the day's direction.

### squeeze_breakout

- **Family:** volatility
- **Idea:** Low volatility is followed by high volatility; trade the release.

### volume_breakout

- **Family:** breakout
- **Idea:** Breakouts with heavy volume are more likely to be real.

### nr7_breakout

- **Family:** volatility
- **Idea:** A very quiet bar (NR7/inside bar) precedes an expansion.

### rsi2_reversion

- **Family:** mean_reversion
- **Idea:** Short-term extremes inside a long trend snap back.

### bb_reversion

- **Family:** mean_reversion
- **Idea:** Closes outside the Bollinger band with stretched RSI revert to the mean.

### vwap_reversion

- **Family:** mean_reversion
- **Idea:** Price far from volume-weighted average price gets pulled back.

### stoch_reversion

- **Family:** mean_reversion
- **Idea:** Stochastic turning from oversold in an uptrend marks the dip's end.

### candle_at_level

- **Family:** price_action
- **Idea:** Reversal candles mean more at a known support/resistance level.

### double_top_bottom

- **Family:** chart_pattern
- **Idea:** Two failed tests of a level, then a neckline break, flips direction.

### head_and_shoulders

- **Family:** chart_pattern
- **Idea:** A failed higher high (head) and a lower high (right shoulder) end a trend.

### triangle_breakout

- **Family:** chart_pattern
- **Idea:** Converging swings store energy; the breakout direction is followed.

### flag_breakout

- **Family:** chart_pattern
- **Idea:** A sharp move, a tight pause, then continuation (flag/pennant).

### random_entry

- **Family:** null
- **Idea:** No edge. Exists to measure what costs alone do to a random trader.
