import sys, json, subprocess
import numpy as np
import pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, r"C:\Users\darwi\OneDrive\Desktop\Claude Code\Personal\PolyMarket_Bot\_DataMetricPulls\pacing_backtest")
from xv_common import RAW

GAP = sys.argv[1] if len(sys.argv) > 1 else "ffill"
OUT = Path(__file__).parent / "out"
NB = 10000
LINES = []


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    LINES.append(s)


def kfee(p):
    p = np.asarray(p, dtype=float)
    return np.ceil(np.round(0.07 * 100 * p * (1 - p) * 100, 6)) / 10000.0


df = pd.read_parquet(OUT / f"cfg_rows_{GAP}.parquet")
f = df[df.filled].copy()
for c in ("hedge_worst", "hedge_close"):
    if c not in f:
        f[c] = np.nan
f["hedged"] = f.hedged.astype("boolean").fillna(False).astype(bool)


def net(row_side, X, hp, sp, sk, hedged):
    fe = kfee(np.nan_to_num(hp, nan=0.5))
    a = np.where(hedged, (sp - X) + (hp - fe - sk), sp - X)
    b = np.where(hedged, (X - sp) - (hp + fe) + sk, X - sp)
    return np.where(row_side == "A", a, b) * 100.0


f["net_w"] = net(f.side.values, f.X.values, f.hedge_worst.values, f.s_p.values, f.s_k.values, f.hedged.values)
f["net_c"] = net(f.side.values, f.X.values, f.hedge_close.values, f.s_p.values, f.s_k.values, f.hedged.values)
hold = np.where(f.side == "A", f.s_p - f.X, f.X - f.s_p) * 100.0
f["hold"] = hold
fe_w = kfee(np.nan_to_num(f.hedge_worst.values, nan=0.5))
f["locked_w"] = np.where(f.side == "A", f.hedge_worst - fe_w - f.X, f.X - f.hedge_worst - fe_w) * 100.0
fe_c = kfee(np.nan_to_num(f.hedge_close.values, nan=0.5))
f["locked_c"] = np.where(f.side == "A", f.hedge_close - fe_c - f.X, f.X - f.hedge_close - fe_c) * 100.0
f["leak"] = (f.s_p - f.s_k) * np.where(f.side == "A", 1, -1) * 100.0
f["rebate"] = f.rebate_rate.fillna(0) * f.poly_fee_rate.fillna(0) * f.X * (1 - f.X) * 100.0
bk = pd.cut(f.tts_h, [-1, 1, 6, 24, 72, 1e9], labels=["<1h", "1-6h", "6-24h", "1-3d", ">3d"])
f["bucket"] = bk.astype(str)


def boot(v, dates, seed=20261207):
    v = np.asarray(v, float)
    if len(v) == 0:
        return (np.nan, np.nan, np.nan)
    ud, inv = np.unique(dates, return_inverse=True)
    s = np.bincount(inv, weights=v)
    n = np.bincount(inv).astype(float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(ud), size=(NB, len(ud)))
    m = s[idx].sum(1) / n[idx].sum(1)
    return (v.mean(), np.percentile(m, 2.5), np.percentile(m, 97.5))


def summ(g, col="net_w"):
    if len(g) == 0:
        return {"n": 0, "games": 0, "dates": 0, "mean": np.nan, "lo": np.nan, "hi": np.nan}
    mean, lo, hi = boot(g[col].values, g.gdate.values)
    return {"n": len(g), "games": g.event_slug.nunique(), "dates": g.gdate.nunique(), "mean": mean, "lo": lo, "hi": hi}


def fmt(s):
    return f"n={s['n']:>5} games={s['games']:>4} dates={s['dates']:>3} mean={s['mean']:>7.3f}c CI[{s['lo']:>7.3f},{s['hi']:>7.3f}]"


def sel(split=None, side=None, m=None, mode=None, variant="real"):
    g = f[f.variant == variant]
    if split:
        g = g[g.split == split]
    if side and side != "AB":
        g = g[g.side == side]
    if m:
        g = g[g.m == m]
    if mode:
        g = g[g["mode"] == mode]
    return g


P(f"==== XVENUE LEG-IN BACKTEST REPORT (gap policy={GAP}) ====")
P("cfg rows", len(df), "fills", len(f))
h = sel("heldout", "AB", "m50", "THROUGH")
s = summ(h)
P("\n== HEADLINE (held-out Nov16-Dec6, m=0.5c, both sides pooled, THROUGH fill, worst-in-candle hedge) ==")
P(fmt(s))
v = h.net_w.values
jk_lo, jk_hi = np.inf, -np.inf
tot = v.sum(); nn = len(v)
if nn > 1:
    loo = (tot - v) / (nn - 1)
    P(f"jackknife leave-one-fill-out mean range [{loo.min():.3f},{loo.max():.3f}]c; mean ex top-1 {np.sort(v)[:-1].mean():.3f}c; ex bottom-1 {np.sort(v)[1:].mean():.3f}c; median {np.median(v):.3f}c")
    ds = h.groupby("gdate").net_w.agg(["sum", "count"])
    lod = (tot - ds["sum"]) / (nn - ds["count"])
    P(f"leave-one-DATE-out mean range [{lod.min():.3f},{lod.max():.3f}]c")
ok = (s["lo"] > 0) and (s["n"] >= 100) and (s["dates"] >= 10)
P(f"PASS BAR (CI lo>0 AND n>=100 AND dates>=10): {'PASS' if ok else 'FAIL'}  (lo={s['lo']:.3f}, n={s['n']}, dates={s['dates']})")

for mode in ("THROUGH", "STRICT", "TOUCH"):
    P(f"\n== ALL 6 CONFIGS + pooled, mode={mode} (net per fill, cents; worst-in-candle hedge | close hedge) ==")
    for split in ("dev", "heldout"):
        for m in ("m0", "m50", "m100"):
            for side in ("A", "B", "AB"):
                g = sel(split, side, m, mode)
                a = summ(g, "net_w")
                b = summ(g, "net_c")
                unh = int((~g.hedged).sum())
                lk = g.locked_w.mean() if len(g) else np.nan
                P(f"{split:<8}{m:<5}{side:<3} {fmt(a)} | close mean={b['mean']:.3f} CI[{b['lo']:.3f},{b['hi']:.3f}] | unhedged={unh} locked_w={lk:.3f}c")

P("\n== TIME-TO-START BUCKETS (held-out, m=0.5c, pooled, worst hedge) ==")
for mode in ("THROUGH", "STRICT"):
    for b in ["<1h", "1-6h", "6-24h", "1-3d", ">3d"]:
        g = sel("heldout", "AB", "m50", mode)
        g = g[g.bucket == b]
        P(f"{mode:<8}{b:<6} {fmt(summ(g))}")
P("dev span same table:")
for b in ["<1h", "1-6h", "6-24h", "1-3d", ">3d"]:
    g = sel("dev", "AB", "m50", "THROUGH")
    g = g[g.bucket == b]
    P(f"THROUGH dev {b:<6} {fmt(summ(g))}")

P("\n== BY LEAGUE (held-out, m=0.5c, pooled, THROUGH) ==")
for lg in sorted(f.league.unique()):
    P(lg, fmt(summ(sel("heldout", "AB", "m50", "THROUGH").query("league == @lg"))))

P("\n== LOCKED EDGE vs SETTLEMENT LEAK (held-out, m=0.5c, THROUGH, hedged only) ==")
g = sel("heldout", "AB", "m50", "THROUGH")
gh = g[g.hedged]
P(f"hedged fills {len(gh)} mean locked_w {gh.locked_w.mean():.3f}c locked_c {gh.locked_c.mean():.3f}c settlement-leak (s_p-s_k signed) {gh.leak.mean():.3f}c; fills with leak!=0: {(gh.leak.abs() > 1e-9).sum()}")
P(f"unhedged fills {int((~g.hedged).sum())} of {len(g)}; hedge fallback (lo/hi empty book) {int(g.lo_fallback.fillna(False).sum())}")

P("\n== ADVERSE SELECTION (THROUGH, m=0.5c): Kalshi touch change t-1 -> t+1 (cents; A=bid change, B=ask change) ==")
for split in ("dev", "heldout"):
    for side in ("A", "B"):
        g = df[(df.variant == "real") & (df["mode"] == "THROUGH") & (df.m == "m50") & (df.side == side) & (df.split == split)]
        fd = g[g.filled & g.as_fill_dk.notna()]
        nfs, nfn = g.as_nf_sum.sum(), g.as_nf_n.sum()
        dm = fd.as_fill_dk.mean()
        nm = nfs / nfn if nfn else np.nan
        ds = fd.groupby("gdate").as_fill_dk.agg(["sum", "count"])
        gg = g.groupby("gdate")[["as_nf_sum", "as_nf_n"]].sum()
        dates = np.union1d(ds.index.values, gg.index.values)
        rng = np.random.default_rng(7)
        bs = []
        fs_ = ds.reindex(dates).fillna(0); nf_ = gg.reindex(dates).fillna(0)
        for _ in range(4000):
            ix = rng.integers(0, len(dates), len(dates))
            a = fs_["sum"].values[ix].sum() / max(fs_["count"].values[ix].sum(), 1)
            b = nf_["as_nf_sum"].values[ix].sum() / max(nf_["as_nf_n"].values[ix].sum(), 1)
            bs.append(a - b)
        P(f"{split:<8}{side} fills n={len(fd):>5} mean dK={dm:>7.3f}c | non-fill minutes n={int(nfn):>8} mean dK={nm:>7.3f}c | diff={dm - nm:>7.3f}c CI[{np.percentile(bs, 2.5):.3f},{np.percentile(bs, 97.5):.3f}]")
P("(for A a NEGATIVE diff = Kalshi bid falls after our bid fills = adverse; for B a POSITIVE diff = ask rises after our ask fills = adverse)")

P("\n== FILL RATE per pair-minute quoted (m=0.5c) ==")
for mode in ("THROUGH", "STRICT", "TOUCH"):
    for split in ("dev", "heldout"):
        g = df[(df.variant == "real") & (df["mode"] == mode) & (df.m == "m50") & (df.split == split)]
        P(f"{mode:<8}{split:<8} fills {int(g.filled.sum()):>6} quoted pair-minutes {int(g.quoted_min.sum()):>9} rate {g.filled.sum() / max(g.quoted_min.sum(), 1) * 1e4:.2f} per 10k min | pair-sides evaluated {len(g)} admissible(quoted>=1) {int((g.n_valid_total > 0).sum())} with fill {int(g.filled.sum())}")

P("\n== CONTROLS ==")
P("-- C1 HOLD control: same real fills, NO Kalshi hedge, held to Polymarket settlement (market baseline; must NOT be profitable) --")
for mode in ("THROUGH", "STRICT"):
    for split in ("dev", "heldout"):
        g = sel(split, "AB", "m50", mode)
        P(f"{mode:<8}{split:<8} {fmt(summ(g, 'hold'))}")
P("-- C2 PLACEBO signal (Kalshi reference quote shuffled across time within the same market; real fills + real t+1 hedge; must NOT be profitable) --")
for mode in ("THROUGH", "STRICT"):
    for split in ("dev", "heldout"):
        g = sel(split, "AB", "m50", mode, variant="placebo")
        P(f"{mode:<8}{split:<8} {fmt(summ(g))}")
ctl = sel("heldout", "AB", "m50", "THROUGH", variant="placebo")
cs = summ(ctl)
ctl_h = sel("heldout", "AB", "m50", "THROUGH")
chs = summ(ctl_h, "hold")
P(f"ZERO-EDGE CONTROL VERDICT: placebo held-out mean {cs['mean']:.3f}c CI[{cs['lo']:.3f},{cs['hi']:.3f}]; hold control {chs['mean']:.3f}c CI[{chs['lo']:.3f},{chs['hi']:.3f}] -> "
  f"{'FILL MODEL SUSPECT (a control is profitable)' if (cs['lo'] > 0 or chs['lo'] > 0) else 'no control is significantly profitable'}")

P("\n== REBATE UPSIDE (held-out, m=0.5c, THROUGH; formula rebateRate*takerRate*p(1-p) per contract, pro-rata assumption, EXCLUDED from headline) ==")
P(f"mean rebate upside per fill {h.rebate.mean():.3f}c; headline+rebate {h.net_w.mean() + h.rebate.mean():.3f}c")

P("\n== HEDGE-CLOSE central case (held-out, m=0.5c, pooled, THROUGH) ==")
P(fmt(summ(h, "net_c")))

f.to_parquet(OUT / f"ledger_fills_{GAP}.parquet")
(OUT / f"report_{GAP}.txt").write_text("\n".join(LINES), encoding="utf-8")

try:
    from run_meta import emit_run_meta
    wt = Path(__file__).resolve().parents[2]
    sha = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "--short", "HEAD"], text=True).strip()
    br = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "--abbrev-ref", "HEAD"], text=True).strip()
    st = subprocess.check_output(["git", "-C", str(wt), "status", "--short", "scripts/xvenue"], text=True).strip().replace("\n", "; ")
    emit_run_meta(
        script=__file__,
        headline={"heldout_m50_pooled_through_worst_mean_cents": round(float(s["mean"]), 4), "ci95_clustered": [round(float(s["lo"]), 4), round(float(s["hi"]), 4)],
                  "n_fills": int(s["n"]), "n_games": int(s["games"]), "n_dates": int(s["dates"]), "pass_bar": bool(ok), "n_auctions": int(s["games"])},
        data_paths=[str(RAW / "matched_pairs.parquet"), str(RAW / "kalshi_markets.parquet"), str(RAW / "poly_moneyline_markets.parquet"),
                    str(RAW / "kalshi_candles"), str(RAW / "poly_trades"), str(OUT / f"cfg_rows_{GAP}.parquet"), str(OUT / f"ledger_fills_{GAP}.parquet")],
        window_basis="pre-game quoting window: first minute both venues quoted to 5 min before Polymarket gameStartTime (scheduled); game date = ET date of gameStartTime; not trade-derived",
        fills=("Polymarket maker post-only, zero maker fee; fill = print strictly through resting price in the quote minute (side-agnostic, complement converted 1-p, 5s min rest, on-grid prints only); "
               "TOUCH = p<=X bound; STRICT = sell-side prints only + no-cross proxy + 25% queue haircut vs 20 contracts. Kalshi hedge = TAKER in minute after fill, worst price in candle, "
               "fee ceil(round(0.07*100*P*(1-P)*100,6))/10000 (multiplier 1, series fee_type quadratic_with_maker_fees); rebate excluded"),
        trial_count=6,
        scope="maker-resting + taker-hedge cross-venue leg-in, per-venue settlement scoring (claims-pnl)",
        notes=f"pipeline: scripts/xvenue 01..07; gap policy={GAP}; worktree branch={br} HEAD={sha}; untracked/modified in scripts/xvenue: {st}; seed bootstrap 20261207; N configs=6 (3 margins x 2 sides) x 3 fill modes; dev Oct1-Nov15, held-out Nov16-Dec6",
    )
except Exception as ex:
    P("RUN_META FAILED", ex)
