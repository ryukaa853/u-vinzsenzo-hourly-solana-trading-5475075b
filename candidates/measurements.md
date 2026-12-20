# Measurements — u-vinzsenzo-hourly-solana-trading-5475075b

All numbers measured locally in this build session. Nothing here is a
promise about the unseen 72-bar final window.

## Setup read from the kit

- bars-replay/v1, 7 symbols (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF),
  hourly bars, $10,000 paper capital, long only, no leverage/shorts.
- Caps: max weight 2500 bps/symbol, 10 open positions, 16 orders/bar.
- Costs: 10 bps fee + 5 bps slippage per side, plus constant-product pool
  impact `1 + a/D` against each bar's recorded depth (median effective
  depth roughly $1.6M–$10M, so a $2,400 buy in the shallowest pool pays
  ~15 bps of impact alone).
- Guardrails: at least 8 trades, max drawdown at most 25%. Prize places
  require beating the buy-and-hold baseline on the final window.
- Dev window: 136 bars, every symbol down (-2.9% WETH to -14.7% RAY).
  Final window: 72 bars (3 UTC days) recorded after entries close.
- Entry fee: none (free bounty); no prerequisites beyond the repo,
  LICENSE, README badges and `.makefun/owner.json`.

## Method

`candidates/research.py` replicates the kit fill model in floats (next-open
fills, fee/slippage/impact, sell proceeds never fund same-reply buys,
flatten at last close). It was validated against the official grader: the
simulator's dev-window PnL for the chosen parameters (-443) matches
`grade-local` exactly (-443.29 USDC).

Each variant was evaluated three ways, to avoid fitting the one dev path:

1. Full dev window (136 bars).
2. Overlapping 72-bar sub-windows of dev (starts every 4 bars, fresh
   capital, no warm-up — the final window's shape), excess vs buy-and-hold.
3. Block-bootstrap paths: hourly return vectors resampled in blocks
   (cross-asset correlation preserved), demeaned per symbol, with imposed
   drift of -0.08%/h, 0, +0.08%/h over 72 bars (60 paths each), excess vs
   buy-and-hold. Robustness re-checked with other seeds/block lengths
   (`trials6-robustness.txt`); the ranking of variants did not change.

Raw trial output: `trials1.txt` … `trials5.txt`, `trials6-robustness.txt`.

## What the trials showed

- Hard top-k momentum rotation (top 4–5, rebalance every 6–12 bars) lost
  to buy-and-hold in almost every setting: 40–110 trades, fee+impact drag
  swamped the signal. Longer lookbacks (12/24h) beat short ones (2–6h);
  pure mean-reversion looked great on dev (+71 excess in 72h windows) but
  collapsed under positive bootstrap drift (-260 excess) — rejected as
  dev-regime overfitting.
- Tilting all 7 symbols (no exclusion) beat every top-k variant.
- Regime-scaled total exposure (median momentum z-score → 25–98%) was the
  main source of excess: large gains under negative drift, a give-back
  under strong positive drift. That trade is inherent; parameters were
  chosen mid-range rather than at the dev-optimal (near-cash) extreme.
- Partial adjustment (move halfway to target, 1.5% churn threshold) and
  12-bar rebalancing beat faster/full adjustment. A fast intra-period
  exposure scaler churned (80–150 trades) and was rejected.
- Starting exposure: 0% scored best on dev/bootstrap-average but gave back
  the most under positive drift (-165 excess); 65% was the reverse.
  30% was chosen as the balanced point (bootstrap excess +311 / +50 /
  -136 across the three drifts; dev 72h-window excess +107, win 65%).

## Chosen parameters

Initial exposure 30% equal-weight; rebalance at bars 6, 18, 30, …;
score = mean of vol-normalised 12h and 24h momentum; exposure =
clamp(0.75 + 0.35 × median score, 0.25, 0.98); weights tilted by
score^0.3 (capped) and inverse-volatility^0.5, per-symbol cap 24%;
move halfway to target, ignore <1.5%-of-equity changes; no new buys
from bar 66; unfunded buys queue one bar.

## Official grade-local (dev window, process driver)

| bot | net PnL (USDC) | trades | max DD | fees | guardrails |
|---|---|---|---|---|---|
| this entry | -443.29 | 28 | 5.71% | 13.86 | met |
| buy-and-hold | -869.34 | 7 | 10.92% | 19.14 | trades < 8 |
| momentum (house) | -268.23 | 19 | 5.66% | 54.59 | met |
| ema-cross (house) | -173.04 | 28 | 2.51% | 48.18 | met |
| hold-cash | 0.00 | 0 | 0% | 0 | trades < 8 |

0 rejected orders; the two grader executions reproduced byte for byte.
Note the dev window is 136 bars in a downtrend and this bot is tuned for
the 72-bar final (including stopping new buys at bar 66), so dev rank is
not the objective; beating buy-and-hold with margin (+426 USDC here) while
keeping upside participation is.

## Honest caveats

- The strategy is structurally short beta versus buy-and-hold: in a strong
  3-day rally it will likely finish below buy-and-hold and take no prize.
  In flat/down tapes it has a wide margin. That asymmetry is deliberate
  and measured above, not hidden.
- Bootstrap paths inherit dev-window volatilities/correlations; a final
  window with a different character (e.g. a single-symbol melt-up) is
  outside what was tested. The 24% per-symbol cap bounds that damage.
