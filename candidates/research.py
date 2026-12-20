#!/usr/bin/env python3
"""Offline research simulator for this entry (not run by the bot).

Replicates the kit's fill model in floats: orders decided on bar k fill at
bar k+1 open, fee 10bps, slippage 5bps, constant-product impact 1+a/D_eff
with D_eff from the bar's depth hops; a sell's proceeds never fund a buy in
the same reply (unfunded buys queue to the next bar); positions flatten at
the last close. Evaluates on the dev window (full + overlapping 72h
sub-windows, fresh capital, no warm-up) and on block-bootstrap paths built
from dev hourly return vectors, demeaned per symbol, with imposed drift.
"""
import gzip, json, math, random, statistics, sys

KIT = sys.argv[1] if len(sys.argv) > 1 else "."
man = json.load(open(KIT + "/dataset/manifest.json"))
SYMS, BARS = [], {}
for s in man["symbols"]:
    rows = [json.loads(l) for l in gzip.open(KIT + "/dataset/" + s["file"], "rt")]
    SYMS.append(s["symbol"])
    BARS[s["symbol"]] = [{
        "o": int(r["o"]) / 10 ** s["price_scale"],
        "c": int(r["c"]) / 10 ** s["price_scale"],
        "od": 1 / sum(1 / (int(d) / 1e6) for d in r["o_depth"]),
        "cd": 1 / sum(1 / (int(d) / 1e6) for d in r["c_depth"]),
    } for r in rows]
FEE, SLIP = 0.001, 0.0005


def run(bars, strat, start=0, length=None):
    n = length or (len(next(iter(bars.values()))) - start)
    cash, qty, trades, fees, peak, maxdd, pending = 10000.0, {s: 0.0 for s in SYMS}, 0, 0.0, 10000.0, 0.0, {}
    for t in range(n):
        eq = cash + sum(qty[s] * bars[s][start + t]["c"] for s in SYMS)
        peak = max(peak, eq); maxdd = max(maxdd, 1 - eq / peak)
        if t == n - 1:
            break
        hist = {s: [bars[s][start + i]["c"] for i in range(t + 1)] for s in SYMS}
        w = {s: qty[s] * bars[s][start + t]["c"] / eq for s in SYMS}
        target = strat(t, hist, w, cash / eq)
        orders = [(s, "buy", a) for s, a in pending.items()]; pending = {}
        if target is not None:
            for s in SYMS:
                cur, want = qty[s] * bars[s][start + t]["c"], target.get(s, 0) * eq
                if want - cur < -1 and cur > 0:
                    orders.append((s, "sell", qty[s] * min(1.0, (cur - want) / cur)))
                elif want - cur > 1:
                    orders.append((s, "buy", want - cur))
        budget, proceeds = cash, 0.0
        for s, side, amt in orders:
            bar = bars[s][start + t + 1]
            if side == "sell" and amt > 0:
                amt = min(amt, qty[s]); val = amt * bar["o"]
                gross = amt * bar["o"] * (1 - SLIP) / (1 + val / bar["od"])
                proceeds += gross * (1 - FEE); fees += gross * FEE; qty[s] -= amt; trades += 1
            elif side == "buy":
                notional = min(amt, budget)
                if notional < amt:
                    pending[s] = pending.get(s, 0) + (amt - notional)
                if notional < 1:
                    continue
                spend = notional * (1 - FEE); fees += notional - spend
                qty[s] += spend / (bar["o"] * (1 + SLIP) * (1 + spend / bar["od"]))
                budget -= notional; trades += 1
        cash = budget + proceeds
    for s in SYMS:
        if qty[s] > 0:
            bar = bars[s][start + n - 1]; val = qty[s] * bar["c"]
            gross = qty[s] * bar["c"] * (1 - SLIP) / (1 + val / bar["cd"])
            cash += gross * (1 - FEE); fees += gross * FEE; trades += 1
    return {"pnl": cash - 10000, "trades": trades, "fees": fees, "maxdd": maxdd}


def bh(t, hist, w, cf):
    return {s: 1 / 7 for s in SYMS} if t == 0 else None


def make(Ls=(6, 12), H=6, topk=6, thr=0.025, alpha=0.7, ebase=0.75, eslope=0.35,
         emin=0.25, emax=0.98, invvol=0.3, score_w=0.15, blend_long=0.0,
         init_expo=0.9, late=66, rev=False, fast=0.0, stop=0.0, offset=0):
    def strat(t, hist, w, cf):
        if t == 0:
            return {s: init_expo / 7 for s in SYMS} if init_expo > 0 else None
        if (t - offset) % H != 0 and not fast:
            return None
        if False:
            return {s: init_expo / 7 for s in SYMS}
        scores, vols = {}, {}
        for s in SYMS:
            h = hist[s]
            rets = [math.log(h[i] / h[i - 1]) for i in range(max(1, len(h) - 24), len(h))]
            vol = statistics.pstdev(rets) if len(rets) > 2 else 0.01
            vols[s] = vol
            sc = sum(math.log(h[-1] / h[-1 - min(L, len(h) - 1)]) /
                     (vol * math.sqrt(min(L, len(h) - 1)) + 1e-9) for L in Ls) / len(Ls)
            if blend_long:
                ll = min(24, len(h) - 1)
                sc -= blend_long * math.log(h[-1] / h[-1 - ll]) / (vol * math.sqrt(ll) + 1e-9)
            scores[s] = -sc if rev else sc
        med = statistics.median(scores.values())
        expo = max(emin, min(emax, ebase + eslope * med))
        if (t - offset) % H != 0:
            cur = sum(w.values())
            if cur <= 0 or abs(expo - cur) < fast:
                return None
            scale = (cur + 0.6 * (expo - cur)) / cur
            return {s: min(0.24, w[s] * scale) for s in SYMS if w[s] > 0.001}
        picks = sorted(SYMS, key=lambda s: -scores[s])[:topk]
        if stop:
            for s in picks:
                h = hist[s]; peak = max(h[-24:])
                if h[-1] < peak * (1 - stop) and scores[s] < 0:
                    pass
        raw = {s: (0.008 / vols[s]) ** invvol *
               math.exp(score_w * max(-2, min(2, scores[s] - med))) for s in picks}
        tot = sum(raw.values())
        weights = {s: min(0.24, expo * raw[s] / tot) for s in picks}
        out = {}
        for s in SYMS:
            tgt = w[s] + alpha * (weights.get(s, 0.0) - w[s])
            if t >= late and tgt > w[s]:
                tgt = w[s]
            if abs(tgt - w[s]) < thr:
                tgt = w[s]
            if tgt > 0.001:
                out[s] = tgt
        return out
    return strat


def evaluate(strat, label):
    full, bhfull = run(BARS, strat, 0, 136), run(BARS, bh, 0, 136)
    wins = [run(BARS, strat, s, 72) for s in range(0, 65, 4)]
    exc = [a["pnl"] - run(BARS, bh, s, 72)["pnl"] for a, s in zip(wins, range(0, 65, 4))]
    print(f"{label:34s} devFull {full['pnl']:7.0f} (bh {bhfull['pnl']:.0f}) tr{full['trades']:3d} "
          f"dd{full['maxdd']*100:.1f}% | 72h pnl {statistics.mean(w['pnl'] for w in wins):6.0f} "
          f"exc {statistics.mean(exc):6.0f} med {statistics.median(exc):6.0f} "
          f"win {100*sum(1 for x in exc if x > 0)/len(exc):.0f}% worst {min(exc):.0f} "
          f"tr {statistics.mean(w['trades'] for w in wins):.0f}")
    return full


med_depth = {s: statistics.median(b["od"] for b in BARS[s]) for s in SYMS}
closes = {s: [b["c"] for b in BARS[s]] for s in SYMS}
rets = {s: [math.log(closes[s][i] / closes[s][i - 1]) for i in range(1, 136)] for s in SYMS}
means = {s: statistics.mean(rets[s]) for s in SYMS}


def boot_paths(npath=60, drift=0.0, seed=7, block=6):
    rng, paths = random.Random(seed), []
    for _ in range(npath):
        idx = []
        while len(idx) < 72:
            st = rng.randrange(0, 135 - block); idx += list(range(st, st + block))
        bars = {}
        for s in SYMS:
            price, arr = 100.0, []
            for i in idx[:72]:
                o = price; price *= math.exp(rets[s][i] - means[s] + drift)
                arr.append({"o": o, "c": price, "od": med_depth[s], "cd": med_depth[s]})
            bars[s] = arr
        paths.append(bars)
    return paths


PATHS = {d: boot_paths(60, d) for d in (-0.0008, 0.0, 0.0008)}
BHB = {d: [run(p, bh, 0, 72)["pnl"] for p in ps] for d, ps in PATHS.items()}


def boot_eval(strat, label):
    line, tot = f"{label:34s}", 0.0
    for d, ps in PATHS.items():
        pnls = [run(p, strat, 0, 72)["pnl"] for p in ps]
        exc = [a - b for a, b in zip(pnls, BHB[d])]; tot += statistics.mean(exc)
        line += (f" d{d*100:+.2f}%: pnl{statistics.mean(pnls):6.0f} exc{statistics.mean(exc):6.0f} "
                 f"win{100*sum(1 for x in exc if x > 0)/len(exc):3.0f}%")
    print(line + f" | avgExc {tot/3:.0f}")


if __name__ == "__main__":
    variants = [
        ("buy-and-hold", bh),
        ("base L6,12 H6 top6", make()),
        ("H3", make(H=3)), ("H12", make(H=12)),
        ("top5", make(topk=5)), ("top7", make(topk=7)), ("top4", make(topk=4)),
        ("eslope.2 ebase.85", make(eslope=0.2, ebase=0.85)),
        ("eslope.5 emin.15", make(eslope=0.5, emin=0.15)),
        ("no-regime e.95", make(ebase=0.95, eslope=0.0)),
        ("alpha1 thr.04", make(alpha=1.0, thr=0.04)),
        ("alpha.5 thr.015", make(alpha=0.5, thr=0.015)),
        ("blendLong.5", make(blend_long=0.5)),
        ("scoreW.3", make(score_w=0.3)), ("scoreW0", make(score_w=0.0)),
        ("invvol0", make(invvol=0.0)), ("invvol.6", make(invvol=0.6)),
        ("L3,6", make(Ls=(3, 6))), ("L12,24", make(Ls=(12, 24))),
        ("rev L12,24", make(Ls=(12, 24), rev=True)),
        ("initExpo.6", make(init_expo=0.6)), ("initExpo.98", make(init_expo=0.98)),
    ]
    for label, s in variants:
        evaluate(s, label)
        boot_eval(s, label)
