# 4. Candlestick patterns

A candle shows one bar: open, high, low, close. Green closed above its open, red below. The body is
open-to-close; the wicks are the extremes. Patterns are one to three candles that books say predict
the next move. Below, each pattern's definition as our code checks it, a real example, and what
actually happened over the next 10 bars across 5 coins of 4h Binance history.

**Baseline (no pattern at all):** price was higher 10 bars later 49.6% of the time,
and moved 3.20% on average either way. A pattern is only useful if it beats that.

| pattern | lean | times seen | moved the expected way | avg move in that direction |
| --- | --- | --- | --- | --- |
| bullish engulfing | bullish | 2,349 | 49.2% | +0.26% |
| bearish engulfing | bearish | 2,588 | 47.7% | -0.18% |
| hammer | bullish | 867 | 44.8% | -0.58% |
| shooting star | bearish | 556 | 54.3% | +0.06% |
| doji | neutral | 6,281 | n/a | 3.06% (size, either way) |
| morning star | bullish | 905 | 48.3% | +0.07% |
| evening star | bearish | 966 | 48.9% | -0.15% |
| inside bar | neutral | 10,535 | n/a | 3.13% (size, either way) |
| nr7 | neutral | 8,707 | n/a | 3.05% (size, either way) |
| three white soldiers | bullish | 996 | 51.0% | +0.49% |
| three black crows | bearish | 901 | 48.9% | +0.18% |

A negative average move means price went *against* what the pattern is supposed to signal.

**How to read this:** a bullish pattern that moved up about as often as the baseline has no
edge on its own. Candles matter most in context (at a level, after a move, on volume), which is how
the `candle_at_level` strategy uses them, and even that did not pass our tests on 1h bars.

## Bullish Engulfing

- **What it looks like:** A down candle, then a bigger up candle whose body swallows it.
- **The story behind it:** Sellers were in control, then buyers overwhelmed them within one bar.
- **How to use it:** Most meaningful at support after a decline, on above-average size.

![bullish_engulfing](img/candle_bullish_engulfing.png)

## Bearish Engulfing

- **What it looks like:** An up candle, then a bigger down candle whose body swallows it.
- **The story behind it:** Buyers lost control to sellers within one bar.
- **How to use it:** Most meaningful at resistance after a rally.

![bearish_engulfing](img/candle_bearish_engulfing.png)

## Hammer

- **What it looks like:** Small body near the top, lower wick at least twice the body.
- **The story behind it:** Sellers pushed price far down, buyers pushed it all the way back.
- **How to use it:** Needs a prior decline and a level; in the middle of nowhere it means little.

![hammer](img/candle_hammer.png)

## Shooting Star

- **What it looks like:** Small body near the bottom, upper wick at least twice the body.
- **The story behind it:** Buyers pushed up, sellers rejected the high hard.
- **How to use it:** Needs a prior rally and resistance.

![shooting_star](img/candle_shooting_star.png)

## Doji

- **What it looks like:** Open and close almost equal.
- **The story behind it:** Indecision: neither side won the bar.
- **How to use it:** Not a direction signal by itself; a pause that can precede either move.

![doji](img/candle_doji.png)

## Morning Star

- **What it looks like:** Big down candle, small candle, big up candle closing past the first one's middle.
- **The story behind it:** Selling exhausted (small middle bar), then buyers take over.
- **How to use it:** A three-bar version of the bullish reversal; still needs context.

![morning_star](img/candle_morning_star.png)

## Evening Star

- **What it looks like:** Big up candle, small candle, big down candle closing past the first one's middle.
- **The story behind it:** Buying exhausted, sellers take over.
- **How to use it:** The bearish mirror of the morning star.

![evening_star](img/candle_evening_star.png)

## Inside Bar

- **What it looks like:** A bar whose high and low sit inside the previous bar's range.
- **The story behind it:** Volatility contraction: the market is coiling.
- **How to use it:** Traded as a breakout of the mother bar's high or low (our nr7_breakout).

![inside_bar](img/candle_inside_bar.png)

## Nr7

- **What it looks like:** The narrowest bar of the last seven.
- **The story behind it:** Quiet before a bigger move.
- **How to use it:** A volatility signal, not a direction signal.

![nr7](img/candle_nr7.png)

## Three White Soldiers

- **What it looks like:** Three solid up candles, each closing higher.
- **The story behind it:** Steady, persistent buying.
- **How to use it:** Often appears late, after the easy part of the move.

![three_white_soldiers](img/candle_three_white_soldiers.png)

## Three Black Crows

- **What it looks like:** Three solid down candles, each closing lower.
- **The story behind it:** Steady, persistent selling.
- **How to use it:** Often appears late, near a short-term low.

![three_black_crows](img/candle_three_black_crows.png)
