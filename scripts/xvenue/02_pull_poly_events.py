import sys, json, re
import datetime as dt
import pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from xv_common import *

TAGS = ["nba", "nhl", "nfl", "ncaa", "cfb", "college-football"]
PAT = re.compile(r"^(nba|nhl|nfl|cbb|cfb)-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2}$")
d0 = dt.date(2026, 9, 28)
d1 = dt.date(2026, 12, 8)
ev = {}
day = d0
while day <= d1:
    a = day.isoformat() + "T00:00:00Z"
    b = day.isoformat() + "T23:59:59Z"
    for tag in TAGS:
        off = 0
        while True:
            r = get_json(f"{GAMMA}/events?tag_slug={tag}&closed=true&end_date_min={a}&end_date_max={b}&limit=100&offset={off}")
            if not isinstance(r, list) or not r:
                if not isinstance(r, list):
                    print("ERR", day, tag, r)
                break
            for x in r:
                if PAT.match(x["slug"]):
                    ev[x["slug"]] = x
            off += 100
            if len(r) < 100 or off >= 2000:
                if off >= 2000:
                    print("OFFSET CAP HIT", day, tag)
                break
    print(day, len(ev), flush=True)
    day += dt.timedelta(days=1)

rows = []
nm = 0
for slug, x in ev.items():
    mls = [m for m in x["markets"] if m.get("sportsMarketType") == "moneyline"]
    if len(mls) != 1:
        nm += 1
        continue
    m = mls[0]
    rows.append({
        "event_slug": slug, "league": slug.split("-")[0], "title": x.get("title"),
        "event_date": x.get("eventDate"), "event_start": x.get("startTime"), "event_end": x.get("endDate"),
        "game_start": m.get("gameStartTime"), "market_slug": m.get("slug"), "condition_id": m["conditionId"],
        "outcomes": m["outcomes"], "token_ids": m["clobTokenIds"], "outcome_prices": m.get("outcomePrices"),
        "tick": m.get("orderPriceMinTickSize"), "volume": m.get("volumeNum"), "closed_time": m.get("closedTime"),
        "uma": m.get("umaResolutionStatus"), "fee_schedule": json.dumps(m.get("feeSchedule")),
        "event_closed_time": x.get("closedTime"), "ended": x.get("ended"), "finished_ts": x.get("finishedTimestamp"),
    })
df = pd.DataFrame(rows)
df.to_parquet(RAW / "poly_moneyline_markets.parquet")
print("events", len(ev), "no single moneyline", nm, "saved", len(df))
print(df.league.value_counts().to_dict())
print(df.groupby("league").game_start.agg(["min", "max"]))
