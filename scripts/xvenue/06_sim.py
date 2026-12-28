import sys, json, math, zlib, datetime as dt
import numpy as np
import pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from xv_common import RAW

OUT = Path(__file__).parent / "out"
OUT.mkdir(exist_ok=True)
REST = 5
QTY = 20
HAIR = 0.25
QUOTE_END_BEFORE_START = 300
MARGINS = {"m0": 0.0, "m50": 0.005, "m100": 0.01}
MODES = ["THROUGH", "TOUCH", "STRICT"]
GAP = sys.argv[1] if len(sys.argv) > 1 else "ffill"
BIG = 10 ** 6


def kfee(p):
    p = np.asarray(p, dtype=float)
    return np.ceil(np.round(1.0 * 0.07 * 100 * p * (1 - p) * 100, 6)) / 10000.0


def floor_tick_mills(v_dollars):
    v = np.asarray(v_dollars) * 1000.0
    base = np.floor(v + 1e-6).astype(np.int64)
    cent = (base // 10) * 10
    return np.where((base >= 40) & (base <= 960), cent, base)


def ceil_tick_mills(v_dollars):
    v = np.asarray(v_dollars) * 1000.0
    base = np.ceil(v - 1e-6).astype(np.int64)
    cent = -((-base) // 10) * 10
    return np.where((base >= 40) & (base <= 960), cent, base)


def ongrid(mills_raw):
    r = np.round(mills_raw)
    ok = np.abs(mills_raw - r) < 0.01
    ri = r.astype(np.int64)
    cent_zone = (ri >= 40) & (ri <= 960)
    return ok & (~cent_zone | (ri % 10 == 0)), ri


def load_candles(tk, gs):
    d = pd.read_parquet(RAW / "kalshi_candles" / f"{tk}.parquet")
    d = d[d.end_ts <= gs]
    if len(d) == 0:
        return None
    g0 = int(d.end_ts.iloc[0])
    n = (gs - g0) // 60 + 1
    k = ((d.end_ts.values - g0) // 60).astype(int)
    out = {"g0": g0, "n": n}
    exact = np.zeros(n, bool)
    exact[k] = True
    for col in ("bid_c", "bid_lo", "bid_hi", "ask_c", "ask_lo", "ask_hi"):
        a = np.full(n, np.nan)
        a[k] = d[col].values
        out[col] = a
    for col in ("bid_c", "ask_c"):
        s = pd.Series(out[col]).ffill().values
        out[col] = s
    for pre, c in (("bid", "bid_c"), ("ask", "ask_c")):
        for ext in ("lo", "hi"):
            a = out[f"{pre}_{ext}"]
            out[f"{pre}_{ext}"] = np.where(np.isnan(a), out[c], a)
    out["exact"] = exact
    return out


def load_trades(slug, tok_i, tok_j):
    d = pd.read_parquet(RAW / "poly_trades" / f"{slug}.parquet")
    if len(d) == 0:
        return None
    raw = d.price.values * 1000.0
    og, ri = ongrid(raw)
    is_i = (d.token_id.values == tok_i)
    pi = np.where(is_i, ri, 1000 - ri)
    buy = (d.side.values == "BUY")
    lift = np.where(is_i, buy, ~buy)
    return {"ts": d.ts.values.astype(np.int64), "p": pi.astype(np.int64), "size": d["size"].values, "lift": lift,
            "ongrid": og, "first_ts": int(d.ts.min())}


def build_minute(tr, g0, n):
    ts, p, sz, lift, og = tr["ts"], tr["p"], tr["size"], tr["lift"], tr["ongrid"]
    E = (ts // 60) * 60 + 60
    k = ((E - g0) // 60).astype(int)
    inr = (k >= 0) & (k < n) & og
    elig = inr & ((ts % 60) >= REST)
    mn = np.full(n, BIG, np.int64); mx = np.full(n, -BIG, np.int64)
    mn_s = np.full(n, BIG, np.int64); mx_b = np.full(n, -BIG, np.int64)
    mn_lift = np.full(n, BIG, np.int64); mx_sell = np.full(n, -BIG, np.int64)
    m = elig
    np.minimum.at(mn, k[m], p[m]); np.maximum.at(mx, k[m], p[m])
    ms = elig & (~lift)
    np.minimum.at(mn_s, k[ms], p[ms])
    mb = elig & lift
    np.maximum.at(mx_b, k[mb], p[mb])
    ma = inr & lift
    np.minimum.at(mn_lift, k[ma], p[ma])
    mz = inr & (~lift)
    np.maximum.at(mx_sell, k[mz], p[mz])
    ix = np.where(elig)[0]
    by = {}
    for j in ix:
        by.setdefault(int(k[j]), []).append(j)
    return {"mn": mn, "mx": mx, "mn_s": mn_s, "mx_b": mx_b, "mn_lift": mn_lift, "mx_sell": mx_sell, "by": by,
            "k": k, "p": p, "sz": sz, "lift": lift}


def roll2(a, fn):
    o = np.full_like(a, a[0])
    if len(a) > 2:
        o[2:] = fn(a[:-2], a[1:-1])
    if len(a) > 1:
        o[1] = a[0]
    return o


def run_cfg(side, mmargin, mode, ctx, perm=None):
    c, mm, n, g0, gs = ctx["c"], ctx["mm"], ctx["n"], ctx["g0"], ctx["gs"]
    ks = np.arange(n)
    e = g0 + 60 * ks
    ebid = np.concatenate([[np.nan], c["bid_c"][:-1]])
    eask = np.concatenate([[np.nan], c["ask_c"][:-1]])
    ex_prev = np.concatenate([[False], c["exact"][:-1]])
    base_ok = (ks >= 1) & (e <= gs - QUOTE_END_BEFORE_START) & (ebid >= 0.0099) & (eask <= 0.9901) & (eask > ebid)
    base_ok &= (e - 60 >= ctx["first_ts"])
    if GAP == "strict":
        base_ok &= ex_prev
    rb, ra = ebid, eask
    if perm is not None:
        idx = np.where(base_ok)[0]
        if len(idx) < 2:
            return None
        sh = perm.permutation(idx)
        rb = ebid.copy(); ra = eask.copy()
        rb[idx] = ebid[sh]; ra[idx] = eask[sh]
    if side == "A":
        raw = rb - kfee(np.nan_to_num(rb)) - mmargin
        X = floor_tick_mills(np.nan_to_num(raw, nan=-1))
        valid = base_ok & (X >= 1) & (X <= 999)
        if mode == "TOUCH":
            cond = mm["mn"] <= X
        elif mode == "THROUGH":
            cond = mm["mn"] < X
        else:
            cond = mm["mn_s"] < X
            nocross = roll2(mm["mn_lift"], np.minimum) > X
            valid = valid & nocross
    else:
        raw = ra + kfee(np.nan_to_num(ra)) + mmargin
        X = ceil_tick_mills(np.nan_to_num(raw, nan=2))
        valid = base_ok & (X >= 1) & (X <= 999)
        if mode == "TOUCH":
            cond = mm["mx"] >= X
        elif mode == "THROUGH":
            cond = mm["mx"] > X
        else:
            cond = mm["mx_b"] > X
            nocross = roll2(mm["mx_sell"], np.maximum) < X
            valid = valid & nocross
    hit = valid & cond
    if mode == "STRICT":
        for kk in np.where(hit)[0]:
            js = np.array(mm["by"].get(int(kk), []), int)
            if len(js) == 0:
                hit[kk] = False
                continue
            if side == "A":
                sel = js[(~mm["lift"][js]) & (mm["p"][js] < X[kk])]
            else:
                sel = js[(mm["lift"][js]) & (mm["p"][js] > X[kk])]
            if HAIR * mm["sz"][sel].sum() < QTY:
                hit[kk] = False
    fk = int(np.argmax(hit)) if hit.any() else -1
    nq = int(valid[: fk + 1].sum()) if fk >= 0 else int(valid.sum())
    res = {"quoted_min": nq, "filled": fk >= 0, "n_valid_total": int(valid.sum())}
    if fk < 0:
        return res
    res["k"] = fk
    res["X"] = X[fk] / 1000.0
    res["ref_bid"] = rb[fk]; res["ref_ask"] = ra[fk]
    res["tts_h"] = (gs - (g0 + 60 * (fk - 1))) / 3600.0
    h = fk + 1
    if h >= n:
        res["hedged"] = False
        return res
    if side == "A":
        w, cc = c["bid_lo"][h], c["bid_c"][h]
        fb = False
        if not (w > 0):
            fb = True
            w = cc if cc > 0 else np.nan
        res["hedge_worst"] = w
        res["hedge_close"] = cc if cc > 0 else np.nan
        res["lo_fallback"] = fb
    else:
        w, cc = c["ask_hi"][h], c["ask_c"][h]
        fb = False
        if not (w < 1):
            fb = True
            w = cc if cc < 1 else np.nan
        res["hedge_worst"] = w
        res["hedge_close"] = cc if cc < 1 else np.nan
        res["lo_fallback"] = fb
    res["hedged"] = bool(not np.isnan(res["hedge_worst"]))
    if GAP == "strict" and not c["exact"][h]:
        res["hedged"] = False
    return res


def adverse_diag(side, mmargin, ctx):
    c, mm, n, g0, gs = ctx["c"], ctx["mm"], ctx["n"], ctx["g0"], ctx["gs"]
    r = run_cfg(side, mmargin, "THROUGH", ctx)
    return r


def main():
    prs = pd.read_parquet(RAW / "matched_pairs.parquet")
    fee = pd.read_parquet(RAW / "poly_moneyline_markets.parquet").set_index("event_slug").fee_schedule.to_dict()
    rows = []
    skipped = {"no_candles": 0, "no_trades": 0, "missing_file": 0}
    for pi_, r in enumerate(prs.itertuples()):
        gs = int(dt.datetime.fromisoformat(r.game_start_utc).timestamp())
        fs = json.loads(fee.get(r.event_slug) or "null") or {}
        if isinstance(fs, str):
            fs = json.loads(fs.replace("'", '"').replace("True", "true").replace("False", "false"))
        for i in (0, 1):
            tk = r.k_ticker0 if i == 0 else r.k_ticker1
            tok_i = r.token0 if i == 0 else r.token1
            tok_j = r.token1 if i == 0 else r.token0
            try:
                c = load_candles(tk, gs)
                tr = load_trades(r.event_slug, tok_i, tok_j)
            except FileNotFoundError:
                skipped["missing_file"] += 1
                continue
            if c is None:
                skipped["no_candles"] += 1
                continue
            if tr is None:
                skipped["no_trades"] += 1
                continue
            mm = build_minute(tr, c["g0"], c["n"])
            ctx = {"c": c, "mm": mm, "n": c["n"], "g0": c["g0"], "gs": gs, "first_ts": tr["first_ts"]}
            sp = r.poly_settle0 if i == 0 else r.poly_settle1
            sk = r.k_settle0 if i == 0 else r.k_settle1
            base = {"event_slug": r.event_slug, "league": r.league, "outcome": i, "gdate": r.gdate_et, "split": r.split,
                    "s_p": sp, "s_k": sk, "rebate_rate": fs.get("rebateRate", np.nan), "poly_fee_rate": fs.get("rate", np.nan)}
            for side in ("A", "B"):
                for mk, mv in MARGINS.items():
                    for mode in MODES:
                        res = run_cfg(side, mv, mode, ctx)
                        if res is None:
                            continue
                        row = dict(base, side=side, m=mk, mode=mode, variant="real")
                        row.update(res)
                        if mode == "THROUGH" and mk == "m50":
                            row.update(adverse(side, mv, ctx, res))
                        rows.append(row)
                seed = zlib.crc32(f"{r.event_slug}|{i}|{side}".encode())
                for mode in ("THROUGH", "STRICT"):
                    rng = np.random.default_rng(seed)
                    res = run_cfg(side, 0.005, mode, ctx, perm=rng)
                    if res is None:
                        continue
                    row = dict(base, side=side, m="m50", mode=mode, variant="placebo")
                    row.update(res)
                    rows.append(row)
        if pi_ % 200 == 0:
            print("pairs", pi_, "rows", len(rows), flush=True)
    df = pd.DataFrame(rows)
    df.to_parquet(OUT / f"cfg_rows_{GAP}.parquet")
    print("saved", len(df), "skipped", skipped)


def adverse(side, mv, ctx, res):
    c, n = ctx["c"], ctx["n"]
    ks = np.arange(n)
    e = ctx["g0"] + 60 * ks
    ebid = np.concatenate([[np.nan], c["bid_c"][:-1]])
    eask = np.concatenate([[np.nan], c["ask_c"][:-1]])
    ex_prev = np.concatenate([[False], c["exact"][:-1]])
    ok = (ks >= 1) & (e <= ctx["gs"] - QUOTE_END_BEFORE_START) & (ebid >= 0.0099) & (eask <= 0.9901) & (eask > ebid)
    ok &= (e - 60 >= ctx["first_ts"])
    if GAP == "strict":
        ok &= ex_prev
    ref = c["bid_c"] if side == "A" else c["ask_c"]
    d = np.full(n, np.nan)
    d[1:-1] = (ref[2:] - ref[:-2]) * 100.0
    last = res["k"] if res["filled"] else n
    sel = ok & (ks < last) & ~np.isnan(d)
    out = {"as_nf_sum": float(np.nansum(d[sel])), "as_nf_n": int(sel.sum())}
    if res["filled"] and not np.isnan(d[res["k"]]):
        out["as_fill_dk"] = float(d[res["k"]])
    return out


if __name__ == "__main__":
    main()
