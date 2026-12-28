import sys, json
import pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from xv_common import *

SERIES = ["KXNBAGAME", "KXNHLGAME", "KXNFLGAME", "KXNCAAFGAME", "KXNCAAMBGAME", "KXNCAABGAME"]
CUT = "2026-09-25T00:00:00Z"
rows = []
for ser in SERIES:
    cur, pages, n = "", 0, 0
    while True:
        url = f"{KALSHI}/markets?series_ticker={ser}&status=settled&limit=1000" + (f"&cursor={cur}" if cur else "")
        r = get_json(url)
        if "_http" in r:
            print("ERR", ser, r)
            break
        ms = r.get("markets", [])
        for m in ms:
            if m["close_time"] < CUT:
                continue
            pr = m.get("price_ranges") or []
            rows.append({
                "series": ser, "ticker": m["ticker"], "event_ticker": m["event_ticker"],
                "yes_sub_title": m.get("yes_sub_title"), "no_sub_title": m.get("no_sub_title"),
                "open_time": m.get("open_time"), "close_time": m.get("close_time"),
                "expected_expiration_time": m.get("expected_expiration_time"),
                "occurrence_datetime": m.get("occurrence_datetime"),
                "result": m.get("result"), "settlement_value_dollars": m.get("settlement_value_dollars"),
                "status": m.get("status"), "market_type": m.get("market_type"),
                "price_level_structure": m.get("price_level_structure"),
                "price_ranges": json.dumps(pr), "volume_fp": m.get("volume_fp"),
                "rules_primary": m.get("rules_primary"), "title": m.get("title"),
            })
        n += len(ms)
        pages += 1
        cur = r.get("cursor")
        if not cur or not ms:
            break
    print(ser, "pages", pages, "raw", n, "kept so far", len(rows), flush=True)
df = pd.DataFrame(rows).drop_duplicates("ticker")
df.to_parquet(RAW / "kalshi_markets.parquet")
print("saved", len(df), df.groupby("series").size().to_dict())
print(df.groupby("series").close_time.agg(["min", "max"]))
print(df.result.value_counts(dropna=False).to_dict(), df.price_level_structure.value_counts().to_dict())
