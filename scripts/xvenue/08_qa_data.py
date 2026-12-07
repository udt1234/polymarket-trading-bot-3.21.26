import sys, glob
import numpy as np
import pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from xv_common import RAW

prs = pd.read_parquet(RAW / "matched_pairs.parquet")
cov = []
for r in prs.itertuples():
    fp = RAW / "poly_trades" / f"{r.event_slug}.parquet"
    if not fp.exists():
        cov.append((r.event_slug, np.nan, np.nan, 0, False))
        continue
    d = pd.read_parquet(fp)
    if len(d) == 0:
        cov.append((r.event_slug, np.nan, r.poly_volume, 0, True))
        continue
    cov.append((r.event_slug, d.tot_size_all.iloc[0], r.poly_volume, len(d), bool(d.reached_end.iloc[0])))
c = pd.DataFrame(cov, columns=["slug", "tot", "vol", "n", "end"])
print("trade files", int(c.tot.notna().sum()), "of", len(c), "empty/no-trade", int((c.n == 0).sum()))
cc = c[c.end & c.vol.notna() & (c.vol > 0) & c.tot.notna()]
ratio = cc.tot / cc.vol
print("coverage tot_size/gamma_volume over complete pulls n", len(cc), "median", ratio.median(), "p5", ratio.quantile(.05), "p95", ratio.quantile(.95),
      "within 0.5%:", float(((ratio - 1).abs() < 0.005).mean()))
print("incomplete pulls (stopped at lookback)", int((~c.end).sum()))
fs = sorted(glob.glob(str(RAW / "kalshi_candles" / "*.parquet")))
print("candle files", len(fs), "of", 2 * len(prs))
tot = ex = 0
for fp in fs[::10]:
    d = pd.read_parquet(fp)
    if len(d) < 2:
        continue
    span = (d.end_ts.iloc[-1] - d.end_ts.iloc[0]) // 60 + 1
    tot += span
    ex += len(d)
print("sampled exact-candle share of dense minutes", ex / tot)

bad = tot_chk = 0
for r in prs.itertuples():
    fp = RAW / "poly_trades" / f"{r.event_slug}.parquet"
    if not fp.exists():
        continue
    d = pd.read_parquet(fp)
    if len(d) == 0:
        continue
    t0 = d[d.token_id == r.token0]
    t1 = d[d.token_id == r.token1]
    tot_chk += 1
    if (len(t0) and not (t0.outcome_index == 0).all()) or (len(t1) and not (t1.outcome_index == 1).all()) or (len(d) != len(t0) + len(t1)):
        bad += 1
print("token0<->outcome_index0 / token1<->outcome_index1 consistency: bad files", bad, "of", tot_chk)
