# Regime-Scaled Momentum Tilt — Hourly Solana Trading Bot

[![make.fun](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/ryukaa853/u-vinzsenzo-hourly-solana-trading-5475075b/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/ryukaa853/u-vinzsenzo-hourly-solana-trading-5475075b/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)

Entry for the [Hourly Solana Trading Bot Sprint](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
on make.fun (bars-replay/v1, seven Solana assets, hourly bars, $10,000 paper
capital, long only, 25% max weight per symbol, 10 bps fee + 5 bps slippage
plus constant-product pool impact).

## Strategy

Over a 72-bar final window the dominant term versus buy-and-hold is how much
market exposure is carried while the tape trends, so the bot manages
exposure first and selection second:

- Starts only 30% invested, equal weight, rather than committing everything
  on bar 0 before any signal exists.
- Every 12 bars from bar 6, scores each symbol by volatility-normalised
  momentum over 12h and 24h (lookbacks truncated to available history).
- Sets total exposure from the median score across the universe: 75% on a
  neutral tape, sliding toward 25% when the median symbol trends down and
  toward 98% when it trends up.
- Tilts the invested part toward stronger scores and lower realised
  volatility, without excluding any symbol outright — hard top-k rotation
  churned away more in fees and pool impact than it earned in local trials.
- Moves only halfway to each new target and ignores changes under 1.5% of
  equity, keeping turnover (and therefore fees/impact) low.
- Stops adding exposure from bar 66, since a late buy pays the round-trip
  cost for only a few hours of exposure; sales remain allowed.
- Buys that same-reply sell proceeds cannot fund are queued to the next bar.

Deterministic: no clock, no randomness, no network at runtime. The bot is
`main.ts` plus the kit's vendored `vendor/makefun-bars.ts` shim, unchanged.

## Local measurement

Dev window (136 bars) via the kit's `grade-local`: net PnL **-443.29 USDC**
versus buy-and-hold **-869.34 USDC**, 28 trades, max drawdown 5.71%, fees
13.86 USDC, 0 rejected orders, guardrails met, two executions reproduced
byte for byte. Full trial log, parameter variants, sub-period and bootstrap
checks: [`candidates/measurements.md`](candidates/measurements.md), with the
offline simulator in [`candidates/research.py`](candidates/research.py)
(not run by the bot).
