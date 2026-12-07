import sys
import numpy as np
import pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.argv = [sys.argv[0], "ffill"]
import importlib
sim = importlib.import_module("06_sim")
from xv_common import RAW

assert abs(float(sim.kfee(0.5)) - 0.0175) < 1e-12
assert abs(float(sim.kfee(0.73)) - np.ceil(np.round(0.07 * 100 * 0.73 * 0.27 * 100, 6)) / 10000) < 1e-12
print("fee(0.5)", sim.kfee(0.5), "fee(0.73)", sim.kfee(0.73), "fee(0.99)", sim.kfee(0.99), "fee(0.01)", sim.kfee(0.01))
assert int(sim.floor_tick_mills(0.7149)) == 710 and int(sim.floor_tick_mills(0.7100)) == 710 and int(sim.floor_tick_mills(0.0349)) == 34
assert int(sim.ceil_tick_mills(0.7101)) == 720 and int(sim.ceil_tick_mills(0.7100)) == 710 and int(sim.ceil_tick_mills(0.9651)) == 966
assert int(sim.floor_tick_mills(0.9712)) == 971
og, ri = sim.ongrid(np.array([180.0, 179.138, 998.999999, 725.0, 35.0]))
print("ongrid", og.tolist(), ri.tolist())
assert og.tolist() == [True, False, True, False, True]

cfg = pd.read_parquet(sim.OUT / "cfg_rows_ffill.parquet")
x = cfg[(cfg.filled) & (cfg["mode"] == "THROUGH") & (cfg.m == "m50") & (cfg.variant == "real")]
r = x.iloc[int(sys.argv[1]) if len(sys.argv) > 2 else 0]
print(r.to_dict())
prs = pd.read_parquet(RAW / "matched_pairs.parquet").set_index("event_slug")
p = prs.loc[r.event_slug]
import datetime as dt
gs = int(dt.datetime.fromisoformat(p.game_start_utc).timestamp())
tk = p.k_ticker0 if r.outcome == 0 else p.k_ticker1
tok_i = p.token0 if r.outcome == 0 else p.token1
tok_j = p.token1 if r.outcome == 0 else p.token0
c = sim.load_candles(tk, gs)
tr = sim.load_trades(r.event_slug, tok_i, tok_j)
k = int(r.k)
e = c["g0"] + 60 * k
print("fill minute end", dt.datetime.fromtimestamp(e, dt.timezone.utc), "game start", dt.datetime.fromtimestamp(gs, dt.timezone.utc))
for kk in (k - 1, k, k + 1):
    print("candle", kk, {a: c[a][kk] for a in ("bid_c", "bid_lo", "bid_hi", "ask_c", "ask_lo", "ask_hi", "exact")})
m = (tr["ts"] >= e - 60 - 5) & (tr["ts"] < e + 60)
print("prints around fill minute (ts-e, i-price mills, size, lift, ongrid):")
for t, pp, s, l, o in zip(tr["ts"][m], tr["p"][m], tr["size"][m], tr["lift"][m], tr["ongrid"][m]):
    print(t - e, pp, round(s, 2), l, o)
