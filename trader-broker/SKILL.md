---
name: trader-broker
description: >-
  Order Executor for crypto. Sends approved orders to Binance, on the Demo
  Trading account by default, never without your yes. Shows each order as a
  plain ticket (side, size, stop-loss, take-profit, loss at the stop, and for
  perps leverage, margin and estimated liquidation) plus the exact Binance
  requests, records your yes word for word, then Claude Code's own
  permission prompt asks again before the command runs. Places spot entries
  with a stop/target OCO, and perp entries in isolated margin with
  STOP_MARKET and TAKE_PROFIT_MARKET conditional orders. Can flatten a
  position, show open orders and positions, check your API keys, and record
  P&L so trader-risk can hold the daily loss limit. Keys only from
  environment variables. Use when the user says "place the order", "buy it",
  "short it", "execute", "send it to Binance", "close my position",
  "flatten", "get me out", "connect Binance", "set up demo trading", or
  after /trader-risk passes.
argument-hint: "[order number]"
---

# trader-broker

The only skill in this pack that can move money, so it is the strictest. An
order reaches Binance only after three separate gates, every time:

1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat, and it
   was recorded with `approve` in the last 15 minutes.
3. **The user allowed the `ticket.py place` command** in Claude Code's own
   permission prompt.

Never add `ticket.py place` or `ticket.py flatten` to an allow list, and never
run `place` in the same breath as `approve`: show the ticket, wait for the
user's words, record them, then place.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                        # tickets, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" place --index 1
python3 "${CLAUDE_SKILL_DIR}/ticket.py" protect --index 1           # spot limit entry filled -> place its OCO
python3 "${CLAUDE_SKILL_DIR}/ticket.py" status --market perp
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol SOL --market perp --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" closed --symbol SOL --pnl -9.12
python3 "${CLAUDE_SKILL_DIR}/ticket.py" sync                        # perps: today's realised P&L from Binance
python3 "${CLAUDE_SKILL_DIR}/ticket.py" account --write             # check keys, cash -> trader/portfolio.json
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

## What it reads and writes

| file | what |
| --- | --- |
| `trader/orders.json` | the proposed orders and their exact Binance requests (trader-budget) |
| `trader/state/risk.json` | trader-risk's verdicts; only today's PASS for the same fingerprint is READY |
| `trader/state/broker.json` | every yes, no, placed, failed, protected, flattened and closed, with max loss and P&L |
| `trader/portfolio.json` | cash from `account --write` |
| `trader/config.json` | `mode` (demo/live), `market`, optional host overrides |

## Setup: Binance Demo Trading (paper)

1. Log in to Binance and switch to **Demo Trading**. Create an API key there
   (demo keys are separate from real ones and only work on the demo hosts).
2. Put the keys in the `.env` file at the pack's root (copy `.env.example`;
   `.env` is git-ignored and readable only by you):
   ```bash
   BINANCE_DEMO_API_KEY=...
   BINANCE_DEMO_API_SECRET=...
   ```
   `ticket.py` loads it by itself (only `BINANCE_*` lines; variables already
   exported in your shell win). Never paste keys into the chat.
3. Check: `ticket.py account` (spot) and `ticket.py account --market perp`.

Hosts: spot `https://demo-api.binance.com`, USDⓈ-M futures
`https://demo-fapi.binance.com`. Override with `demo_spot_host` /
`demo_perp_host` in `trader/config.json` if Binance changes them.

Demo fills come from a demo order book: fills and slippage are kinder than
real ones. Demo proves the plumbing works, not that a strategy makes money.

## Going live (only by your own decision)

1. Create a live API key with **trading only, withdrawals disabled, and an IP
   whitelist** for your machine. `account` warns if the key can withdraw.
2. Fill `BINANCE_API_KEY` and `BINANCE_API_SECRET` in `.env`.
3. In `trader/config.json`: `"mode": "live"` and
   `"i_accept_live_trading_risk": true`. Without both, nothing goes live.

## How orders are sent

| market | sequence |
| --- | --- |
| spot | entry (`/api/v3/order`); once FILLED, an OCO (`/api/v3/orderList/oco`): LIMIT_MAKER target above, STOP_LOSS below, for the quantity actually received after fees. A limit entry that is still resting needs `protect` after it fills |
| perp | ISOLATED margin, leverage, entry (`/fapi/v1/order`), then STOP_MARKET and TAKE_PROFIT_MARKET via `/fapi/v1/algoOrder` (`algoType=CONDITIONAL`, `closePosition=true`, mark price) |

If a stop fails to go on after the entry filled, the tool says so loudly.
Fix it at once with `protect` or `flatten`. A position without a stop is the
one situation this pack must never leave you in.

## Safety

- Education and tooling, not financial advice.
- Keys only in the git-ignored `.env` or your shell: never in chat, logs or commits. Demo by default.
- Getting out (`flatten`) still needs the user's yes, but no day limit can block it.
