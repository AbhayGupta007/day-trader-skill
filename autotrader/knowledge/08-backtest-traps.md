# 8. How backtests lie

A backtest replays a strategy on past data. It is the best tool we have and
the easiest one to fool yourself with. Every trap below has caught real
traders, and each one has a defence built into this project.

## 1. Overfitting (curve fitting)

Try enough parameter combinations and one will look brilliant on the past by
luck. It will fail on new data.

*Seen in this project:* `ema_cross` on BTC 1h made +101% over five years with
its default settings. In walk-forward testing (settings chosen on one period,
traded blind on the next) the same idea made +1.5%.

**Defence:** walk-forward testing, a final 12 months never used for tuning, and
judging only out-of-sample results.

## 2. Look-ahead bias

Using information that was not available at the time: today's close to decide
a trade at today's open, a swing high before the bars that confirm it, an
indicator that peeks forward.

*Seen in this project:* a test strategy that peeks at the next bar "wins" on
paper; the look-ahead detector catches it.

**Defence:** fills always at the next bar's open, causal indicators, and an
automatic detector that recomputes every signal on truncated data and fails if
anything changes.

## 3. Ignoring costs

Fees, the bid-ask spread, slippage, funding and tax. Small per trade, decisive
over hundreds of trades.

*Seen in this project:* random entries with ordinary stops lose about 0.2-0.3R
a trade on 1h bars from costs alone. Most short-timeframe strategies landed
right next to that number.

**Defence:** every fill pays fees and slippage (more on wide-range bars), perps
pay real historical funding, results are shown after India's tax.

## 4. Pessimism about what you cannot see

Inside a bar you do not know whether the high or the low came first. If both
the stop and the target are inside one bar, a careless backtest counts the
win.

**Defence:** the stop always wins that tie. Gaps through a stop fill at the
open, not at the stop.

## 5. Survivorship bias

Testing only on coins that still exist today. The ones that went to zero and
were delisted are missing, so the past looks kinder than it was.

**Defence:** we stick to long-lived, liquid pairs and say so; the universe is
snapshotted by date.

## 6. Multiple testing

Test 72 strategy variants at the usual 95% confidence and about 4 will "pass"
by pure luck.

**Defence:** the pass bar tightens with the number of tests (Bonferroni):
with 72 tests each needs about 99.93% confidence. Every run is logged, so the
count cannot be hidden.

## 7. Too few trades

Ten great trades prove nothing. Trend strategies are especially noisy: a few
big winners carry them.

**Defence:** at least 100 out-of-sample trades and a confidence interval that
stays above zero, and Monte Carlo resampling to show the range of luck.

## 8. Paper vs real fills

Demo accounts fill kindly; real markets do not.

*Seen in this project:* the first demo trade filled 0.09% worse than planned,
enough to break the loss limit. The fix (slippage buffer, last look before
sending) came from that one trade.

**Defence:** demo first, then a tiny live stage, comparing real fills with the
backtest's assumptions before any real size.

## The checklist before trusting any result

1. Out-of-sample, walk-forward?
2. Costs, slippage, funding and tax included?
3. Beat random entries with the same exits?
4. Enough trades, with a confidence bound above zero after correcting for how many things were tried?
5. Works on more than one coin and more than one period?
6. Survives doubled costs?

If any answer is no, it is not an edge yet.
