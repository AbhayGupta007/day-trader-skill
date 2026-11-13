# 2. Risk and position sizing

Most traders do not fail because their entries are bad. They fail because one
or two trades are too big.

## R: measuring every trade the same way

**R** is the amount you lose if your stop is hit. Everything else is measured
in R:

- Risk 5 USDT, target 10 USDT away -> the target is **2R**.
- A win of +2R, a loss of -1R. Ten trades of +2, -1, -1, +2, -1, -1, -1, +2, -1, -1 = **-1R** total
  even with 30% winners. With 4 winners in 10 it would be +2R.
- **Expectancy** = average R per trade, after costs. Positive expectancy over
  hundreds of trades is what an edge means.

Break-even win rate for a target of T R (before fees): `1 / (1 + T)`.
At 2R you need to win more than 33% of trades; at 1R, more than 50%.

## Size comes from the stop

```
quantity = max loss per trade / (distance to stop + fees per unit)
```

Example (the real demo trade): max loss 5 USDT, BTC at 68,634, stop 1.5% below
(1,029.51 USDT a BTC) plus fees and a slippage buffer -> **0.00416 BTC**. A wider
stop means a smaller position, never a bigger loss.

## The 1% rule, and why

Risking 1% per trade means 10 losses in a row (which happens) costs about 10%.
Risking 10% per trade means the same streak costs about 65%, and you then need
+186% just to get back. Losses compound against you:

| drawdown | gain needed to recover |
| --- | --- |
| 10% | 11% |
| 25% | 33% |
| 50% | 100% |
| 75% | 300% |

## Leverage, plainly

- **Leverage does not change your loss at the stop.** Quantity x stop distance
  does.
- Leverage changes **how much margin is locked** and **how close liquidation
  is**. At 2x, liquidation is roughly 50% away; at 10x, about 10%; at 50x, 2%:
  one normal crypto wick.
- The bot uses **isolated margin** only (a bad trade can lose only its own
  margin), a hard ceiling (3x), and refuses any trade whose stop is not well
  inside the liquidation price.

## Stops are a plan, not a guarantee

In a crash a stop can fill well past its price (slippage, gaps). Our first demo
trade showed a milder version: the price moved 0.09% between the plan and the
fill, enough to push the loss above the limit. That is why sizing now assumes a
slightly worse fill and the broker re-checks the price right before sending.

## The limits that protect the account

| limit | why |
| --- | --- |
| max loss per trade | no single trade matters |
| daily loss limit | stops a bad day (or a bug) from becoming a bad month |
| max trades per day | stops revenge trading and overtrading |
| min reward:risk | refuses trades that need an unrealistic win rate |
| max position / leverage ceiling | caps exposure and liquidation risk |
| correlated exposure cap | five altcoin longs are really one bet on crypto |

In this project these limits sit in a locked layer the AI can never edit.
