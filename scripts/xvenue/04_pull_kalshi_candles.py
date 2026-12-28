import sys, json
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from xv_common import *

OUT = RAW / "kalshi_candles"
OUT.mkdir(exist_ok=True)
LOOKBACK = 7 * 86400
CHUNK = 4900 * 60


def ts(s):
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def f(d, k):
    v = (d or {}).get(k)
    return None if v in (None, "") else float(v)


def work(job):
    tk, ser, a, b = job
    fp = OUT / f"{tk}.parquet"
    if fp.exists():
        return 1
    rows = []
    s = a
    while s < b:
        e = min(b, s + CHUNK)
        r = get_json(f"{KALSHI}/series/{ser}/markets/{tk}/candlesticks?start_ts={s}&end_ts={e}&period_interval=1", rate=3.2)
        if "_http" in r:
            print("ERR", tk, r, flush=True)
            return 0
        for c in r.get("candlesticks", []):
            rows.append((c["end_period_ts"], f(c.get("yes_bid"), "close_dollars"), f(c.get("yes_bid"), "low_dollars"),
                         f(c.get("yes_bid"), "high_dollars"), f(c.get("yes_ask"), "close_dollars"),
                         f(c.get("yes_ask"), "low_dollars"), f(c.get("yes_ask"), "high_dollars"),
                         f(c.get("price"), "close_dollars"), f({"v": c.get("volume_fp")}, "v")))
        s = e
    df = pd.DataFrame(rows, columns=["end_ts", "bid_c", "bid_lo", "bid_hi", "ask_c", "ask_lo", "ask_hi", "px_c", "vol"])
    df = df.drop_duplicates("end_ts").sort_values("end_ts")
    df.to_parquet(fp)
    return 1


prs = pd.read_parquet(RAW / "matched_pairs.parquet")
jobs = []
for r in prs.itertuples():
    gs = ts(r.game_start_utc.replace("+00:00", "Z"))
    for tk, op in ((r.k_ticker0, r.k_open0), (r.k_ticker1, r.k_open1)):
        jobs.append((tk, r.series, max(ts(op), gs - LOOKBACK), gs))
print("markets to pull", len(jobs), flush=True)
n = 0
with ThreadPoolExecutor(6) as ex:
    for ok in ex.map(work, jobs):
        n += ok
        if n % 200 == 0:
            print("done", n, "of", len(jobs), flush=True)
print("finished", n, "of", len(jobs), flush=True)
