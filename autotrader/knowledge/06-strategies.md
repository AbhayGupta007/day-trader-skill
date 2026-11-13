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

## Portfolio study: trend following on 13 coins

All 13 coins traded together as one account (max 6 positions, max 4 in one direction),
4h bars, textbook parameters fixed in advance (nothing tuned), each variant compared with random
entries that use the same exits. After-tax uses 30% on every winning trade with no loss offset.

| strategy | exit | BTC filter | market | trades | avg R | random avg R | CAGR | max drawdown | after tax | last 12 months |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| donchian_breakout | hold28d | btc | spot | 252 | +0.57 | +0.55 | +17.2% | -37% | -14% | +7.6% |
| ema_cross | hold28d | btc | spot | 221 | +0.37 | +0.55 | +9.3% | -35% | -37% | -8.2% |
| ema_cross | hold28d | none | spot | 354 | +0.34 | +0.42 | +11.9% | -44% | -55% | -4.2% |
| tsmom | hold28d | btc | spot | 227 | +0.26 | +0.55 | +5.8% | -35% | -49% | -6.8% |
| donchian_breakout | hold28d | btc | perp | 478 | +0.23 | +0.49 | +7.4% | -46% | -85% | +26.4% |
| tsmom | hold28d | none | perp | 571 | +0.21 | +0.21 | +13.5% | -31% | -110% | -5.0% |
| ema_cross | hold28d | none | perp | 557 | +0.17 | +0.21 | +7.8% | -35% | -121% | -14.5% |
| donchian_breakout | hold28d | none | perp | 678 | +0.17 | +0.21 | +2.6% | -38% | -139% | -11.9% |
| donchian_breakout | hold28d | none | spot | 406 | +0.08 | +0.42 | -3.3% | -53% | -103% | -23.1% |
| ema_cross | fixed | btc | spot | 314 | +0.06 | -0.07 | +1.9% | -28% | -60% | +5.3% |
| ema_cross | fixed | btc | perp | 555 | +0.03 | -0.07 | +1.7% | -44% | -132% | -11.5% |
| ema_cross | hold28d | btc | perp | 407 | +0.02 | +0.49 | -3.8% | -46% | -100% | -6.8% |

(Top 12 of 36 by average R. BTC buy and hold over the same period: +11.2%.)

**What it shows:** the best-looking variants all use the long hold (`hold28d`), and random entries
with the same hold did just as well. The positive R came from the exit (a wide stop and a month-long
hold that rides crypto's big moves), not from the trend signal. And with India's tax applied trade
by trade, high-turnover strategies can owe more tax than they made.


## Low-turnover study: regime allocation, momentum, funding carry

Daily bars, 13 coins, about 5 years. India's 30% tax charged on every sale with a gain, no loss
offset; everything sold on the last day so all tax is counted. 'Beats random' = share of 300
random versions (same number of switches or picks, random timing) that the strategy beat.

BTC buy and hold over the whole period: +2.1% a year after tax, max drawdown -75%.

| strategy | trades | a year after tax | before tax | max drawdown | last 12 months | beats random |
| --- | --- | --- | --- | --- | --- | --- |
| regime BTC SMA100 | 24 | +16.1% | +26.7% | -35% | -2.7% | 89% |
| regime BTC SMA200 | 16 | +17.4% | +25.4% | -41% | +0.5% | 89% |
| regime BTC+ETH SMA100 | 58 | +14.1% | +25.5% | -42% | -12.7% | 91% |
| regime BTC+ETH SMA200 | 42 | +12.9% | +22.0% | -53% | -5.7% | 90% |
| momentum top2 30d weekly | 412 | -11.8% | +23.5% | -83% | -48.9% | 100% |
| momentum top3 30d weekly | 518 | -17.6% | +10.2% | -81% | -37.1% | 100% |
| momentum top2 90d weekly | 292 | -20.2% | -2.9% | -74% | -40.9% | 100% |
| momentum top3 90d weekly | 335 | -13.8% | +3.3% | -75% | -38.0% | 100% |
| slow mom top2/keep5 30d (exploratory) | 177 | -10.3% | +5.7% | -78% | -35.8% | 63% |
| slow mom top2/keep5 30d +BTCfilter (exploratory) | 136 | -13.7% | -4.0% | -83% | -16.4% | 10% |
| slow mom top3/keep6 30d (exploratory) | 219 | -13.1% | +2.0% | -81% | -41.4% | 51% |
| slow mom top3/keep6 30d +BTCfilter (exploratory) | 174 | -9.5% | +0.7% | -75% | -14.6% | 17% |
| slow mom top2/keep5 90d (exploratory) | 123 | +2.6% | +16.5% | -74% | -39.2% | 98% |
| slow mom top2/keep5 90d +BTCfilter (exploratory) | 108 | +4.7% | +15.2% | -60% | -6.7% | 90% |
| slow mom top3/keep6 90d (exploratory) | 146 | +8.0% | +23.4% | -66% | -41.1% | 99% |
| slow mom top3/keep6 90d +BTCfilter (exploratory) | 132 | +8.1% | +20.0% | -47% | -6.8% | 95% |
| funding carry enter 0.02% | 76 | +0.48% | | -6.7% | -0.09% | |
| funding carry enter 0.03% | 50 | +0.56% | | -3.5% | -0.04% | |
| funding carry enter 0.05% | 21 | +0.55% | | -1.3% | +0.00% | |
| funding carry always on | 5 | +0.86% | | -7.7% | +0.90% | |

**What it shows:**

- **BTC regime allocation** (hold BTC above its 100- or 200-day average, else USDT) is the best result
  so far: about +16-17% a year after tax with roughly half of buy-and-hold's drawdown, from only
  16-24 trades in five years. It beat about 89% of random timings: encouraging, not proof.
- **Weekly momentum has a real signal** (it beat every random pick before tax) **but India's tax
  destroys it**: hundreds of trades, each winning one taxed, no credit for losers.
- **Funding carry** is very safe and very small: under 1% a year after tax.


## Is the regime rule robust? (same start date for every variant)

BTC buy and hold over the same 1522 days: +26.5% a year after tax, max drawdown -53%.

| 200-day average... | result |
| --- | --- |
| 30 settings (average 50-300 days, band 0-5%) | 1 beat buy and hold on return; 30 had a smaller drawdown (range -48% to -33%) |
| same rule on BTCUSDT | +21.1% a year vs buy and hold +26.5%; drawdown -41% vs -53% |
| same rule on ETHUSDT | +4.0% a year vs buy and hold +2.6%; drawdown -52% vs -68% |
| same rule on SOLUSDT | +12.7% a year vs buy and hold +17.6%; drawdown -72% vs -76% |
| same rule on BNBUSDT | -6.2% a year vs buy and hold +16.8%; drawdown -59% vs -58% |
| same rule on XRPUSDT | -12.8% a year vs buy and hold +23.1%; drawdown -71% vs -76% |
| volatility-scaled version on BTC | +20.5% a year, drawdown -38%, Sharpe 0.71 |

**What it shows:** the rule is a robust **risk reducer** for BTC (every setting cut the worst
drawdown) but not a return booster (it usually gave up some return in strong rallies), and it does
not carry over to choppier coins. Nothing tested so far beats simply holding BTC on return after
India's tax.


## New data: funding, basis, taker flow, capitulation (event studies)

Every time a signal hit an extreme (bottom/top 5% of its own past year), what did the next 7/14/30
days return beyond normal? Compared with 5,000 random-day draws; a pass needs p below 0.0024 (21 tests).

| signal | side | days | events | excess return | p-value | 1st half | 2nd half |
| --- | --- | --- | --- | --- | --- | --- | --- |
| taker | low | 7 | 341 | -0.18% | 0.789 | -0.08% | -0.25% |
| taker | low | 14 | 339 | -0.23% | 0.801 | +0.64% | -0.85% |
| taker | low | 30 | 334 | -0.04% | 0.976 | +2.02% | -1.54% |
| taker | high | 7 | 295 | +1.03% | 0.134 | +2.33% | +0.20% |
| taker | high | 14 | 291 | +1.41% | 0.148 | +1.72% | +1.21% |
| taker | high | 30 | 289 | +1.68% | 0.283 | +4.08% | +0.09% |
| capitulation | event | 7 | 204 | +0.56% | 0.518 | -0.27% | +1.30% |
| capitulation | event | 14 | 203 | +1.70% | 0.171 | +0.69% | +2.62% |
| capitulation | event | 30 | 203 | -0.02% | 0.992 | +0.34% | -0.35% |
| funding | low | 7 | 93 | +1.26% | 0.280 | +2.16% | +0.66% |
| funding | low | 14 | 92 | +2.63% | 0.113 | +4.16% | +1.60% |
| funding | low | 30 | 92 | +0.92% | 0.748 | +3.87% | -1.07% |
| funding | high | 7 | 64 | +0.89% | 0.502 | +2.60% | -2.37% |
| funding | high | 14 | 63 | +0.99% | 0.608 | +2.13% | -1.30% |
| funding | high | 30 | 60 | +3.91% | 0.223 | +5.87% | -0.66% |
| basis | low | 7 | 169 | -0.85% | 0.320 | -1.11% | -0.72% |
| basis | low | 14 | 165 | -1.17% | 0.343 | -1.37% | -1.06% |
| basis | low | 30 | 165 | -0.00% | 0.999 | +2.52% | -1.37% |
| basis | high | 7 | 118 | +2.46% | 0.015 | +3.04% | +1.48% |
| basis | high | 14 | 114 | +3.51% | 0.017 | +3.32% | +3.85% |
| basis | high | 30 | 113 | +6.01% | 0.014 | +5.09% | +7.76% |

**What it shows:** nothing passes. The one hint is a **high perp premium (basis)**, followed by
above-normal returns in both halves of the data (p about 0.015): strength tends to continue. It is
now tracked live by the bot as a shadow signal (logged, never traded) for an honest forward test.


## Machine learning: predict the next candle, flip long and short

A model trained on 40+ features (indicators, patterns, regime, funding, premium) predicted whether the
next candle closes up, retrained monthly and tested only on months it never saw. The strategy went long
on 'up', short on 'down' (or only when confident), paying 0.05% fee + 0.02% slippage per side, funding,
and 30% tax on each winning trade.

| coin | candles | accuracy | trades a day | a year before costs | a year after costs and tax | buy and hold after tax |
| --- | --- | --- | --- | --- | --- | --- |
| BTCUSDT | 1h | 54.8% | 9 | +209% | -100% | +25% |
| ETHUSDT | 1h | 54.2% | 9 | +89% | -100% | +32% |
| BTCUSDT | 15m | 53.0% | 32 | +203% | -100% | +17% |
| ETHUSDT | 15m | 53.3% | 30 | +63% | -100% | -2% |

**What it shows:** the model predicts direction better than a coin flip (53-55%, up to 58-59% when
it is most confident), and that is worth a lot before costs. But every flip pays fees and slippage on
both sides: at 9-31 trades a day the costs exceed the edge many times over and the account is wiped out.
A synthetic predictor needs about 64-65% accuracy on 1h candles to break even after costs and tax; on
15m candles even 70% loses everything. Small, frequent trades cannot work at retail costs.


## What the results say

- **Nothing passed yet.** That is a normal, useful result: it stops the bot from trading noise.
- **Costs decide most short-timeframe strategies.** On 1h bars the random-entry baseline loses about
  0.2-0.3R a trade purely from fees and slippage, and most strategies land near it.
- **Trend following looked closest on single coins**, but on a 13-coin portfolio with fixed textbook
  settings it did not beat random entries that used the same exits (see the portfolio study above).
- **The exit mattered more than the entry**: wide stops and month-long holds turned random entries
  positive before tax; India's per-trade tax then erased it.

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
