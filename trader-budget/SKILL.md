---
name: trader-budget
description: >-
  Budget Manager for crypto. Sizes every position to your budget and your
  max loss per trade. Reads the plan from trader-exit (side, entry, stop,
  target), finds the largest quantity that fits inside every limit (max loss
  at the stop including fees, position cap, cash or margin after your
  buffer), rounds it to Binance's lot step, checks the minimum order value,
  and says which limit decided it. For perps it picks or checks leverage
  (never above your ceiling), uses isolated margin, estimates the
  liquidation price and refuses if the stop is not well inside it, and shows
  the funding cost. Writes ONE order with its stop-loss and take-profit to
  trader/orders.json, including the exact Binance requests. Nothing is
  placed. Use when the user says "how much should I buy", "size this trade",
  "what leverage", "I have 1000 USDT", "I only want to risk 10 USDT a trade",
  "set my rules", or after /trader-exit writes a plan.
argument-hint: "[--leverage auto|N] [--limit]"
---

# trader-budget

Size comes from the stop, not from a feeling. The quantity is chosen so that
if the stop fills, you lose at most your max loss per trade, fees included.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                    # trader/plan.json + trader/config.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --write            # write trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit --write    # limit entry at the plan's price (default market)
python3 "${CLAUDE_SKILL_DIR}/size.py" --leverage 2       # perps: fixed leverage; default auto
python3 "${CLAUDE_SKILL_DIR}/size.py" --json
```

Start the rules from `config.example.json` in this folder: copy it to
`trader/config.json` and edit it.

## What it reads and writes

| file | what |
| --- | --- |
| `trader/config.json` | budget, max loss (amount and %), position cap, cash buffer, max leverage, liq safety |
| `trader/plan.json` | the trade from trader-exit |
| `trader/prices.json` | optional fresh price (trader-alerts): a worse price than the plan means more risk |
| `trader/portfolio.json` | optional: its cash caps the size (trader-broker keeps it) |
| Binance exchangeInfo / premiumIndex | lot step, tick, minimum notional; perp funding rate |
| `trader/orders.json` | with `--write`: the order, its fingerprint, and the exact Binance requests |

## Leverage, plainly

- **Leverage does not change the loss at your stop.** Quantity x stop distance
  does. 10 SOL with a 1 USDT stop loses about 10 USDT at 1x or at 3x.
- **What leverage changes:** the margin locked up (notional / leverage) and
  how close liquidation is. Higher leverage, closer liquidation.
- `--leverage auto` (default) picks the **lowest** leverage at which the margin
  fits your cash and position cap, never above `max_leverage`.
- Every perp order is **isolated margin**: a bad trade can only take its own
  margin, not the whole account.
- Refused when the stop uses more than `liq_safety` (50%) of the distance to
  the estimated liquidation price. Binance's own liquidation price is the
  truth; the estimate uses a 0.5% maintenance margin.

## The Binance requests it writes

| market | requests, in order |
| --- | --- |
| spot (long) | `POST /api/v3/order` entry, then after the fill `POST /api/v3/orderList/oco`: LIMIT_MAKER take-profit above, STOP_LOSS below |
| perp | `POST /fapi/v1/marginType` ISOLATED, `POST /fapi/v1/leverage`, `POST /fapi/v1/order` entry, then two `POST /fapi/v1/algoOrder` (`algoType=CONDITIONAL`): STOP_MARKET and TAKE_PROFIT_MARKET with `triggerPrice`, `closePosition=true`, mark price |

Since 2025-12-09 Binance USD-M conditional orders must use `/fapi/v1/algoOrder`;
the old `/fapi/v1/order` returns error -4120 for them.

## Safety

- Education and tooling, not financial advice. Nothing here places an order.
- A stop too far for your max loss is a plain refusal, not a smaller order at higher leverage.
