# 6. Strategies and their measured results

Every strategy in the library, its idea in one line, and the best result it got in walk-forward
testing (out-of-sample only: parameters chosen on 1.5 years, then traded blind on the next 6 months,
repeated across 5 years, 5 coins, spot and perps, 1h and 4h). Fees, slippage and funding included.
uses India's 30% on each gain with no loss offset.

Tests run: 72. To pass, a strategy's average R must stay above zero even at a
99.93% confidence lower bound (strict, because trying many strategies
makes some look good by luck), beat random entries, and be positive on most coins.

| strategy | family | best market/tf | trades | avg R | lower bound | random-entry avg R | avg return | passed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ema_cross | trend | spot 4h | 164 | +0.47 | -1.10 | +0.08 | +15.9% | no |
| macd_cross | trend | spot 4h | 264 | +0.32 | -0.74 | +0.08 | +17.9% | no |
| adx_pullback | trend | spot 4h | 312 | -0.08 | -0.35 | +0.08 | -5.2% | no |
| tsmom | momentum | spot 4h | 203 | +0.51 | -0.44 | +0.08 | +19.6% | no |
| donchian_breakout | breakout | spot 4h | 216 | +0.33 | -0.92 | +0.08 | +8.8% | no |
| daily_orb | breakout | perp 4h | 2,504 | -0.13 | -0.21 | -0.16 | -49.7% | no |
| squeeze_breakout | volatility | perp 1h | 1,450 | -0.08 | -0.21 | -0.18 | -22.4% | no |
| volume_breakout | breakout | spot 4h | 284 | -0.03 | -0.31 | +0.08 | -1.9% | no |
| nr7_breakout | volatility | perp 4h | 3,237 | -0.20 | -0.28 | -0.16 | -73.8% | no |
| rsi2_reversion | mean_reversion | perp 4h | 1,151 | -0.12 | -0.20 | -0.16 | -25.1% | no |
| bb_reversion | mean_reversion | spot 4h | 341 | -0.22 | -0.46 | +0.08 | -14.1% | no |
| vwap_reversion | mean_reversion | perp 4h | 376 | -0.28 | -0.49 | -0.16 | -19.5% | no |
| stoch_reversion | mean_reversion | perp 1h | 1,409 | -0.17 | -0.26 | -0.18 | -35.9% | no |
| candle_at_level | price_action | perp 4h | 561 | -0.28 | -0.46 | -0.16 | -26.8% | no |
| double_top_bottom | chart_pattern | spot 4h | 123 | +0.05 | -0.19 | +0.08 | +1.2% | no |
| head_and_shoulders | chart_pattern | perp 4h | 227 | -0.05 | -0.29 | -0.16 | -2.3% | no |
| triangle_breakout | chart_pattern | spot 4h | 259 | -0.07 | -0.32 | +0.08 | -3.7% | no |
| flag_breakout | chart_pattern | perp 4h | 73 | +0.28 | -0.31 | -0.16 | +4.1% | no |
| random_entry | null | spot 4h | 63 | +0.08 | -0.37 | +0.08 | +1.0% | no |

## Portfolio study: trend following on 13 coins

All 13 coins traded together as one account (max 6 positions, max 4 in one direction),
4h bars, textbook parameters fixed in advance (nothing tuned), each variant compared with random
entries that use the same exits. Fees, slippage and funding included.

| strategy | exit | BTC filter | market | trades | avg R | random avg R | CAGR | max drawdown | random total return | last 12 months |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| donchian_breakout | hold28d | btc | spot | 252 | +0.57 | -0.11 | +17.2% | -37% | -1% | +7.6% |
| ema_cross | hold28d | btc | spot | 221 | +0.37 | -0.11 | +9.3% | -35% | -1% | -8.2% |
| ema_cross | hold28d | none | spot | 354 | +0.34 | +0.33 | +11.9% | -44% | +23% | -4.2% |
| tsmom | hold28d | btc | spot | 227 | +0.26 | -0.11 | +5.8% | -35% | -1% | -6.8% |
| donchian_breakout | hold28d | btc | perp | 477 | +0.23 | +0.52 | +7.5% | -46% | +18% | +27.0% |
| tsmom | hold28d | none | perp | 569 | +0.22 | +0.06 | +14.4% | -31% | -4% | -4.2% |
| ema_cross | hold28d | none | perp | 557 | +0.17 | +0.06 | +8.0% | -35% | -4% | -13.7% |
| donchian_breakout | hold28d | none | perp | 677 | +0.17 | +0.06 | +2.8% | -38% | -4% | -11.0% |
| donchian_breakout | hold28d | none | spot | 406 | +0.08 | +0.33 | -3.3% | -53% | +23% | -23.1% |
| ema_cross | fixed | btc | spot | 314 | +0.06 | -0.30 | +1.9% | -28% | -4% | +5.3% |
| ema_cross | fixed | btc | perp | 555 | +0.03 | -0.11 | +1.7% | -44% | -8% | -11.5% |
| ema_cross | hold28d | btc | perp | 407 | +0.02 | +0.52 | -3.8% | -46% | +18% | -6.8% |

(Top 12 of 36 by average R. BTC buy and hold over the same period: +7.6%.)

**What it shows:** the textbook exits (fixed 2R target, or a trailing stop) lost on every rule. The
best variants all use the long hold (`hold28d`: wide stop, no target, out after 28 days). Without a
BTC filter, random entries with that hold did about as well, so the exit, not the signal, made the
money. With the BTC filter the clearest case is **donchian_breakout (hold28d, btc, spot)**: +0.57R a trade vs -0.11R for random entries, +121% total, -37% max drawdown, last 12 months +7.6%. It still fails the multiple-testing bar, and `hold28d` was chosen after
an earlier look at the data, so treat it as a lead to forward-test, not a proven edge.


## Low-turnover study: regime allocation, momentum, funding carry

Daily bars, 13 coins, about 5 years, after fees and slippage. 'Beats random' = share of 300
random versions (same number of switches or picks, random timing) that the strategy beat.

BTC buy and hold over the whole period: +3.0% a year, max drawdown -75%.

| strategy | trades | a year | max drawdown | last 12 months | beats random |
| --- | --- | --- | --- | --- | --- |
| regime BTC SMA100 | 24 | +26.7% | -28% | -0.6% | 90% |
| regime BTC SMA200 | 16 | +25.4% | -31% | +0.8% | 88% |
| regime BTC+ETH SMA100 | 60 | +25.5% | -35% | -11.7% | 91% |
| regime BTC+ETH SMA200 | 46 | +22.0% | -42% | -5.6% | 90% |
| momentum top2 30d weekly | 409 | +23.5% | -76% | -40.4% | 100% |
| momentum top3 30d weekly | 508 | +10.2% | -72% | -28.3% | 99% |
| momentum top2 90d weekly | 276 | -2.9% | -70% | -34.6% | 83% |
| momentum top3 90d weekly | 327 | +3.3% | -67% | -33.4% | 91% |
| slow mom top2/keep5 30d (exploratory) | 167 | +5.7% | -70% | -32.2% | 56% |
| slow mom top2/keep5 30d +BTCfilter (exploratory) | 131 | -4.0% | -78% | -15.1% | 6% |
| slow mom top3/keep6 30d (exploratory) | 216 | +2.0% | -75% | -38.2% | 44% |
| slow mom top3/keep6 30d +BTCfilter (exploratory) | 169 | +0.7% | -69% | -13.3% | 8% |
| slow mom top2/keep5 90d (exploratory) | 123 | +16.5% | -69% | -37.2% | 85% |
| slow mom top2/keep5 90d +BTCfilter (exploratory) | 103 | +15.2% | -53% | -5.9% | 68% |
| slow mom top3/keep6 90d (exploratory) | 144 | +23.4% | -59% | -38.0% | 93% |
| slow mom top3/keep6 90d +BTCfilter (exploratory) | 127 | +20.0% | -44% | -6.5% | 77% |
| funding carry enter 0.02% | 76 | +0.84% | | -6.5% | -0.09% | |
| funding carry enter 0.03% | 50 | +0.88% | | -3.4% | -0.04% | |
| funding carry enter 0.05% | 21 | +0.81% | | -0.6% | +0.00% | |
| funding carry always on | 5 | +1.33% | | -7.5% | +0.90% | |

**What it shows:**

- **BTC regime allocation** is the best risk-adjusted result: regime BTC SMA100 made +26.7% a year
  with a -28% worst drawdown (BTC buy and hold over the same span +14.6%), from 24 trades. It beat 90% of random
  timings: encouraging, not proof.
- **Weekly momentum has a real signal**: momentum top2 30d weekly made +23.5% a year and beat 100% of random picks,
  but with a -76% drawdown and -40.4% in the last 12 months.
- **Funding carry** is very safe and very small: about +1.3% a year on total capital.


## Is the regime rule robust? (same start date for every variant)

BTC buy and hold over the same 1522 days: +33.9% a year, max drawdown -53%.

| 200-day average... | result |
| --- | --- |
| 30 settings (average 50-300 days, band 0-5%) | 4 beat buy and hold on return; 30 had a smaller drawdown (range -40% to -26%) |
| same rule on BTCUSDT | +31.2% a year vs buy and hold +33.9%; drawdown -31% vs -53% |
| same rule on ETHUSDT | +9.8% a year vs buy and hold +3.6%; drawdown -46% vs -68% |
| same rule on SOLUSDT | +21.6% a year vs buy and hold +23.1%; drawdown -63% vs -76% |
| same rule on BNBUSDT | -0.6% a year vs buy and hold +22.1%; drawdown -53% vs -58% |
| same rule on XRPUSDT | -7.2% a year vs buy and hold +29.8%; drawdown -70% vs -72% |
| volatility-scaled version on BTC | +29.9% a year, drawdown -28%, Sharpe 0.94 |

**What it shows:** the rule is a robust **risk reducer** for BTC: every setting cut the worst
drawdown, at about the same return as holding (a few settings beat it, most were a little below).
It does not carry over to choppier coins (BNB, XRP).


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
on 'up', short on 'down' (or only when confident), paying 0.05% fee + 0.02% slippage per side and funding.

| coin | candles | accuracy | trades a day | a year before costs | a year after costs | buy and hold |
| --- | --- | --- | --- | --- | --- | --- |
| BTCUSDT | 1h | 54.8% | 9 | +209% | -98% | +30% |
| ETHUSDT | 1h | 54.2% | 9 | +89% | -98% | +38% |
| BTCUSDT | 15m | 53.1% | 32 | +286% | -100% | +23% |
| ETHUSDT | 15m | 53.4% | 31 | +49% | -100% | -2% |

**What it shows:** the model predicts direction better than a coin flip (53-55%, up to 58-59% when
it is most confident), and that is worth a lot before costs. But every flip pays fees and slippage on
both sides: at 9-31 trades a day the costs exceed the edge many times over and the account is wiped out.
Accuracy a synthetic predictor needs to break even after costs: BTCUSDT 1h: 60%; ETHUSDT 1h: 58%; BTCUSDT 15m: over 70%; ETHUSDT 15m: 70%.


## What the results say

- **Nothing passed yet.** That is a normal, useful result: it stops the bot from trading noise.
- **Costs decide most short-timeframe strategies.** On 1h bars the random-entry baseline loses about
  0.2-0.3R a trade purely from fees and slippage, and most strategies land near it.
- **The exit mattered more than the entry**: wide stops and month-long holds made even random entries
  positive; textbook targets and trailing stops lost.
- **Slow beats fast**: the best results (BTC regime, the BTC-filtered long-hold trend portfolio, slow
  momentum) trade a few times a month or less. Everything fast was eaten by costs.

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
