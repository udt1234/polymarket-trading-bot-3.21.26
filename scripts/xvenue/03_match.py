import sys, json, re, collections
import datetime as dt
from zoneinfo import ZoneInfo
import pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from xv_common import *

ET = ZoneInfo("America/New_York")
SERIES = {"nba": "KXNBAGAME", "nhl": "KXNHLGAME", "nfl": "KXNFLGAME", "cfb": "KXNCAAFGAME", "cbb": "KXNCAAMBGAME"}
MON = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}

PRO = {
    "nba": {"hawks": "Atlanta", "celtics": "Boston", "nets": "Brooklyn", "hornets": "Charlotte", "bulls": "Chicago",
            "cavaliers": "Cleveland", "mavericks": "Dallas", "nuggets": "Denver", "pistons": "Detroit",
            "warriors": "Golden State", "rockets": "Houston", "pacers": "Indiana", "clippers": "Los Angeles C",
            "lakers": "Los Angeles L", "grizzlies": "Memphis", "heat": "Miami", "bucks": "Milwaukee",
            "timberwolves": "Minnesota", "pelicans": "New Orleans", "knicks": "New York", "thunder": "Oklahoma City",
            "magic": "Orlando", "76ers": "Philadelphia", "suns": "Phoenix", "trail blazers": "Portland",
            "kings": "Sacramento", "spurs": "San Antonio", "raptors": "Toronto", "jazz": "Utah", "wizards": "Washington",
            "london lions": "London Lions"},
    "nhl": {"ducks": "Anaheim", "bruins": "Boston", "sabres": "Buffalo", "flames": "Calgary", "hurricanes": "Carolina",
            "blackhawks": "Chicago", "avalanche": "Colorado", "blue jackets": "Columbus", "stars": "Dallas",
            "red wings": "Detroit", "oilers": "Edmonton", "panthers": "Florida", "kings": "Los Angeles",
            "wild": "Minnesota", "canadiens": "Montreal", "predators": "Nashville", "devils": "New Jersey",
            "islanders": "New York I", "rangers": "New York R", "senators": "Ottawa", "flyers": "Philadelphia",
            "penguins": "Pittsburgh", "sharks": "San Jose", "kraken": "Seattle", "blues": "St. Louis",
            "lightning": "Tampa Bay", "maple leafs": "Toronto", "mammoth": "Utah", "hockey club": "Utah",
            "utah": "Utah", "canucks": "Vancouver", "golden knights": "Vegas", "capitals": "Washington", "jets": "Winnipeg"},
    "nfl": {"cardinals": "Arizona", "falcons": "Atlanta", "ravens": "Baltimore", "bills": "Buffalo", "panthers": "Carolina",
            "bears": "Chicago", "bengals": "Cincinnati", "browns": "Cleveland", "cowboys": "Dallas", "broncos": "Denver",
            "lions": "Detroit", "packers": "Green Bay", "texans": "Houston", "colts": "Indianapolis",
            "jaguars": "Jacksonville", "chiefs": "Kansas City", "raiders": "Las Vegas", "chargers": "Los Angeles C",
            "rams": "Los Angeles R", "dolphins": "Miami", "vikings": "Minnesota", "patriots": "New England",
            "saints": "New Orleans", "giants": "New York G", "jets": "New York J", "eagles": "Philadelphia",
            "steelers": "Pittsburgh", "49ers": "San Francisco", "seahawks": "Seattle", "buccaneers": "Tampa Bay",
            "titans": "Tennessee", "commanders": "Washington"},
}


def norm(s):
    s = s.lower().replace("&", " and ").replace(".", " ").replace("'", "").replace("-", " ").replace("(", " ").replace(")", " ")
    s = re.sub(r"\bstate\b", "st", s)
    s = re.sub(r"\bsaint\b", "st", s)
    return re.sub(r"\s+", " ", s).strip()


def same_team(league, pname, kname):
    if league in PRO:
        return PRO[league].get(norm(pname)) == kname
    p = norm(pname) + " "
    return next((k for k in KN[league] if p.startswith(k + " ")), None) == norm(kname)


def match_score(league, pname, kname):
    if not same_team(league, pname, kname):
        return 0
    return 2 if norm(pname) == norm(kname) or league in PRO else 1


def parse_dt(s):
    s = str(s).replace(" ", "T")
    if s.endswith("+00"):
        s = s[:-3] + "+00:00"
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


pm = pd.read_parquet(RAW / "poly_moneyline_markets.parquet")
km = pd.read_parquet(RAW / "kalshi_markets.parquet")
KN = {lg: sorted({norm(n) for n in km[km.series == s].yes_sub_title}, key=len, reverse=True) for lg, s in SERIES.items() if lg not in PRO}
rx =re.compile(r"-(\d{2})([A-Z]{3})(\d{2})")
km["kdate"] = km.event_ticker.map(lambda t: dt.date(2000 + int(rx.search(t).group(1)), MON[rx.search(t).group(2)], int(rx.search(t).group(3))))
kev = {}
for et, g in km.groupby("event_ticker"):
    kev[et] = g.to_dict("records")
idx = collections.defaultdict(list)
for et, ms in kev.items():
    idx[(ms[0]["series"], ms[0]["kdate"])].append(et)

pm["gs"] = pm.game_start.map(parse_dt)
pm["gdate_et"] = pm.gs.map(lambda t: t.astimezone(ET).date())
SPAN0, SPAN1, DEVEND = dt.date(2026, 10, 1), dt.date(2026, 12, 6), dt.date(2026, 11, 15)
drops = collections.Counter()
unm = collections.Counter()
out = []
for r in pm.to_dict("records"):
    if not (SPAN0 <= r["gdate_et"] <= SPAN1):
        drops["outside_span"] += 1
        continue
    outs = json.loads(r["outcomes"])
    toks = json.loads(r["token_ids"])
    if len(outs) != 2 or len(toks) != 2:
        drops["not_two_outcome"] += 1
        continue
    if r["outcome_prices"] is None:
        drops["poly_no_outcome_prices"] += 1
        continue
    op = [float(x) for x in json.loads(r["outcome_prices"])]
    if not (sorted(op) in ([0.0, 1.0], [0.5, 0.5])):
        drops["poly_unclean_settlement"] += 1
        continue
    ser = SERIES[r["league"]]
    cands = idx.get((ser, r["gdate_et"]), [])
    if not cands:
        drops["no_kalshi_event_same_date"] += 1
        continue
    hits = []
    for et in cands:
        ms = kev[et]
        if len(ms) != 2:
            continue
        sc = [[match_score(r["league"], o, m["yes_sub_title"]) for m in ms] for o in outs]
        o1 = (sc[0][0] + sc[1][1]) if sc[0][0] > 0 and sc[1][1] > 0 else -1
        o2 = (sc[0][1] + sc[1][0]) if sc[0][1] > 0 and sc[1][0] > 0 else -1
        if max(o1, o2) < 0 or o1 == o2:
            if o1 == o2 and o1 > 0:
                hits.append(None)
            continue
        hits.append((et, ms[0] if o1 > o2 else ms[1], ms[1] if o1 > o2 else ms[0]))
    if len(hits) == 0:
        anym = [any(same_team(r["league"], o, m["yes_sub_title"]) for et in cands for m in kev[et]) for o in outs]
        drops["no_match:" + ("neither_team_listed_on_kalshi_that_date" if not any(anym) else "one_team_only_name_gap" if sum(anym) == 1 else "both_teams_found_but_not_same_event")] += 1
        if r["league"] in PRO:
            for o in outs:
                if norm(o) not in PRO[r["league"]]:
                    unm[(r["league"], o)] += 1
        else:
            unm[(r["league"], "|".join(outs))] += 1
        continue
    if any(h is None for h in hits) or len(hits) > 1:
        drops["ambiguous_multi_kalshi"] += 1
        continue
    et, a, b = hits[0]
    if "scalar" in (a["result"], b["result"]) and a["result"] != b["result"]:
        drops["kalshi_inconsistent_scalar"] += 1
        continue
    if a["result"] not in ("yes", "no", "scalar") or b["result"] not in ("yes", "no", "scalar"):
        drops["kalshi_result_missing"] += 1
        continue
    assert same_team(r["league"], outs[0], a["yes_sub_title"]) and same_team(r["league"], outs[1], b["yes_sub_title"])
    tick_order_agrees = a["ticker"].split("-")[-1] == r["event_slug"].split("-")[1].upper() or None
    out.append({
        "event_slug": r["event_slug"], "league": r["league"], "series": ser, "gdate_et": r["gdate_et"].isoformat(),
        "game_start_utc": r["gs"].astimezone(dt.timezone.utc).isoformat(), "condition_id": r["condition_id"],
        "poly_tick_final": r["tick"], "poly_volume": r["volume"], "poly_closed_time": r["closed_time"],
        "k_event": et, "outcome0": outs[0], "outcome1": outs[1], "token0": toks[0], "token1": toks[1],
        "poly_settle0": op[0], "poly_settle1": op[1],
        "k_ticker0": a["ticker"], "k_ticker1": b["ticker"], "k_sub0": a["yes_sub_title"], "k_sub1": b["yes_sub_title"],
        "k_result0": a["result"], "k_result1": b["result"],
        "k_settle0": float(a["settlement_value_dollars"]), "k_settle1": float(b["settlement_value_dollars"]),
        "k_open0": a["open_time"], "k_open1": b["open_time"], "k_occurrence": a["occurrence_datetime"],
        "k_close0": a["close_time"], "k_close1": b["close_time"],
        "k_listing_order_disagrees": bool(kev[et][0]["ticker"] != a["ticker"]),
        "split": "dev" if r["gdate_et"] <= DEVEND else "heldout",
    })
df = pd.DataFrame(out)
df.to_parquet(RAW / "matched_pairs.parquet")
print("poly moneyline events", len(pm), "matched", len(df))
print("drops", dict(drops))
print("matched by league", df.league.value_counts().to_dict(), "split", df.split.value_counts().to_dict())
print("top unmapped", unm.most_common(40))
occ = pd.to_datetime(df.k_occurrence, utc=True)
gs = pd.to_datetime(df.game_start_utc, utc=True)
dh = (occ - gs).dt.total_seconds() / 3600
print("kalshi occurrence - poly gamestart hours by league")
print(dh.groupby(df.league).describe())
print("naive Kalshi-listing-order mapping would disagree with name mapping in", int(df.k_listing_order_disagrees.sum()), "of", len(df))
print("settle disagree (poly winner != kalshi winner) :", int(((df.poly_settle0 - df.k_settle0).abs() > 1e-9).sum()))
