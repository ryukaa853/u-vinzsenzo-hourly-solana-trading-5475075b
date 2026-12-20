// Hourly Solana bars-replay bot: regime-scaled exposure with a momentum /
// inverse-volatility tilt, long only, deterministic (no clock, no randomness,
// no network). Designed for the 72-bar final window.
//
// Idea, in one paragraph: buy-and-hold is the bar to beat, and over three
// days the dominant term is how much market exposure you carry while the
// tape trends. So this bot (1) starts only 30% invested, equal weight,
// instead of committing everything on bar 0 before any signal exists;
// (2) every 12 bars from bar 6, scores each symbol by volatility-normalised
// momentum over 12h and 24h (lookbacks truncated to the history available);
// (3) sets total exposure from the median score across the universe —
// 75% at a neutral tape, sliding toward 25% when the median symbol is
// trending down and toward 98% when it trends up; (4) tilts the invested
// part toward stronger scores and lower realised volatility without ever
// excluding a symbol outright (hard top-k rotation churned away more in
// fees and pool impact than it earned in local trials); and (5) moves only
// halfway to each new target, ignoring changes under 1.5% of equity, so
// turnover stays low. From bar 66 it stops adding exposure (the final
// window is 72 bars; a late buy pays the round-trip cost for a few hours
// of exposure), while still allowing sales.
//
// A sell's proceeds never fund a buy in the same reply, so a buy the cash
// on hand cannot cover is queued and sent on the next bar. Slippage is
// left wide open: the modelled fee/slippage/impact is already charged by
// the harness, and a tight cap would only convert fills into rejections
// after gap moves. Per-symbol targets stay under the 25% weight cap.

import { runBars, type OrderInput } from './vendor/makefun-bars.ts';

const INIT_EXPO = 0.3; // fraction of equity invested on the first tradable bar
const FIRST_REBALANCE = 6;
const REBALANCE_EVERY = 12;
const LOOKBACKS = [12, 24];
const EXPO_BASE = 0.75;
const EXPO_SLOPE = 0.35; // exposure change per unit of median momentum z-score
const EXPO_MIN = 0.25;
const EXPO_MAX = 0.98;
const INV_VOL = 0.5; // weight tilt exponent on 1/volatility
const SCORE_W = 0.3; // weight tilt per unit of score above the median
const ALPHA = 0.5; // fraction of the way to target moved per rebalance
const CHURN = 0.015; // ignore target changes smaller than this share of equity
const MAX_WEIGHT = 0.24; // stay inside the 2500 bps cap with room for drift
const NO_BUY_FROM = 66; // final window is 72 bars: stop adding near the end
const MAX_SLIPPAGE_BPS = 10_000;

const closes = new Map<string, number[]>();
const pendingBuys = new Map<string, bigint>();

function median(xs: number[]): number {
  const sorted = [...xs].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

await runBars({
  onBatch(state, batch) {
    for (const bar of batch.bars) {
      const scale = state.symbols.get(bar.symbol)?.price_scale ?? 0;
      const list = closes.get(bar.symbol) ?? [];
      list.push(Number(BigInt(bar.c)) / 10 ** scale);
      closes.set(bar.symbol, list);
    }
    if (state.warmingUp) return [];

    const t = state.seq - state.warmupBars;
    const symbols = [...state.symbols.keys()].sort();
    const equity = Number(state.equity);
    if (equity <= 0) return [];
    const minNotional = BigInt(state.hello.fees.min_notional_quote_units);

    const weightOf = (symbol: string): number => {
      const qty = state.positions.get(symbol)?.qty ?? 0n;
      return Number(state.value(symbol, qty)) / equity;
    };

    // Decide target weights (fractions of equity), or null to hold.
    let targets: Map<string, number> | null = null;
    if (t === 0) {
      targets = new Map(symbols.map((s) => [s, INIT_EXPO / symbols.length]));
    } else if (t >= FIRST_REBALANCE && (t - FIRST_REBALANCE) % REBALANCE_EVERY === 0) {
      const scores = new Map<string, number>();
      const vols = new Map<string, number>();
      for (const symbol of symbols) {
        const h = closes.get(symbol) ?? [];
        const rets: number[] = [];
        for (let i = Math.max(1, h.length - 24); i < h.length; i++) {
          rets.push(Math.log(h[i] / h[i - 1]));
        }
        let vol = 0.01;
        if (rets.length > 2) {
          const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
          vol = Math.sqrt(rets.reduce((a, b) => a + (b - mean) ** 2, 0) / rets.length);
          if (!(vol > 0)) vol = 0.01;
        }
        vols.set(symbol, vol);
        let score = 0;
        for (const lookback of LOOKBACKS) {
          const l = Math.min(lookback, h.length - 1);
          if (l >= 1) score += Math.log(h[h.length - 1] / h[h.length - 1 - l]) / (vol * Math.sqrt(l));
        }
        scores.set(symbol, score / LOOKBACKS.length);
      }
      const med = median(symbols.map((s) => scores.get(s) ?? 0));
      const expo = Math.max(EXPO_MIN, Math.min(EXPO_MAX, EXPO_BASE + EXPO_SLOPE * med));
      const raw = new Map<string, number>();
      let rawTotal = 0;
      for (const symbol of symbols) {
        const tilt = Math.exp(SCORE_W * Math.max(-2, Math.min(2, (scores.get(symbol) ?? 0) - med)));
        const r = (0.008 / (vols.get(symbol) ?? 0.01)) ** INV_VOL * tilt;
        raw.set(symbol, r);
        rawTotal += r;
      }
      targets = new Map();
      for (const symbol of symbols) {
        const want = Math.min(MAX_WEIGHT, (expo * (raw.get(symbol) ?? 0)) / rawTotal);
        const cur = weightOf(symbol);
        let tgt = cur + ALPHA * (want - cur);
        if (t >= NO_BUY_FROM && tgt > cur) tgt = cur;
        if (Math.abs(tgt - cur) < CHURN) tgt = cur;
        targets.set(symbol, tgt);
      }
    }

    const orders: OrderInput[] = [];
    let cashLeft = state.cash;

    // Queued buys from the previous bar go first; they were decided against
    // cash that a same-reply sell had not yet delivered.
    for (const symbol of symbols) {
      const queued = pendingBuys.get(symbol) ?? 0n;
      if (queued <= 0n) continue;
      pendingBuys.delete(symbol);
      const room = state.weightRoom(symbol);
      const notional = [queued, cashLeft, room].reduce((a, b) => (a < b ? a : b));
      if (notional >= minNotional) {
        orders.push({ side: 'buy', symbol, notional_quote_units: notional, max_slippage_bps: MAX_SLIPPAGE_BPS });
        cashLeft -= notional;
      }
      if (queued > notional && t < NO_BUY_FROM) pendingBuys.set(symbol, queued - notional);
    }

    if (targets !== null) {
      // Sells first, then buys funded only by cash already on hand.
      for (const symbol of symbols) {
        const qty = state.positions.get(symbol)?.qty ?? 0n;
        if (qty <= 0n) continue;
        const curValue = Number(state.value(symbol, qty));
        const wantValue = (targets.get(symbol) ?? 0) * equity;
        if (wantValue < curValue - 1) {
          const sellQty = (qty * BigInt(Math.floor(curValue - wantValue))) / BigInt(Math.max(1, Math.floor(curValue)));
          if (sellQty > 0n) {
            orders.push({ side: 'sell', symbol, qty: sellQty, max_slippage_bps: MAX_SLIPPAGE_BPS });
          }
        }
      }
      for (const symbol of symbols) {
        const qty = state.positions.get(symbol)?.qty ?? 0n;
        const curValue = Number(state.value(symbol, qty));
        const alreadyQueued = Number(pendingBuys.get(symbol) ?? 0n);
        const wantValue = (targets.get(symbol) ?? 0) * equity;
        const delta = Math.floor(wantValue - curValue - alreadyQueued);
        if (delta <= 0) continue;
        const room = state.weightRoom(symbol);
        const notional = [BigInt(delta), cashLeft, room].reduce((a, b) => (a < b ? a : b));
        if (notional >= minNotional) {
          orders.push({ side: 'buy', symbol, notional_quote_units: notional, max_slippage_bps: MAX_SLIPPAGE_BPS });
          cashLeft -= notional;
        }
        const shortfall = BigInt(delta) - notional;
        if (shortfall >= minNotional && t < NO_BUY_FROM) {
          pendingBuys.set(symbol, (pendingBuys.get(symbol) ?? 0n) + shortfall);
        }
      }
    }

    return orders.slice(0, state.hello.caps.max_orders_per_bar);
  },
});
