import sys, json
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from xv_common import *

OUT = RAW / "poly_trades"
OUT.mkdir(exist_ok=True)
LOOKBACK = 7 * 86400 + 7200


def work(r):
    gs = int(dt.datetime.fromisoformat(r["game_start_utc"]).timestamp())
    fp = OUT / f"{r['event_slug']}.parquet"
    if fp.exists():
        return 1
    rows, cur, tot_size, reached_end = [], None, 0.0, False
    while True:
        q = get_json(f"{DATA}/v2/trades?conditionId={r['condition_id']}&limit=500" + (f"&cursor={cur}" if cur else ""), rate=9.0)
        if "data" not in q:
            print("ERR", r["event_slug"], q, flush=True)
            return 0
        d = q["data"]
        for x in d:
            tot_size += x["size"]
            rows.append((x["timestamp"], x["token_id"], x["outcome_index"], x["side"], x["price"], x["size"], x["transaction_hash"]))
        p = q.get("pagination") or {}
        if not p.get("has_more") or not d:
            reached_end = True
            break
        cur = p["next_cursor"]
        if d[-1]["timestamp"] < gs - LOOKBACK:
            break
    df = pd.DataFrame(rows, columns=["ts", "token_id", "outcome_index", "side", "price", "size", "tx"])
    df = df.drop_duplicates(["tx", "token_id", "price", "size", "ts", "side"])
    df["tot_size_all"] = tot_size
    df["reached_end"] = reached_end
    df[df.ts <= gs + 3600].to_parquet(fp)
    return 1


prs = pd.read_parquet(RAW / "matched_pairs.parquet")
recs = prs.to_dict("records")
n = 0
with ThreadPoolExecutor(8) as ex:
    for ok in ex.map(work, recs):
        n += ok
        if n % 100 == 0:
            print("done", n, "of", len(recs), flush=True)
print("finished", n, "of", len(recs), flush=True)
