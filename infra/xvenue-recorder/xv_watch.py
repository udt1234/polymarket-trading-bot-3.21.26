"""Watchlist layer for the cross-venue recorder (discovery side). Pure functions over the pulled Gamma events,
Kalshi pairs and markets, plus the copybot wallet pull. Public endpoints only, read-only.
  groups   Kalshi series in WATCH (tier, label, arb pings) with their Polymarket side, plus Polymarket-only groups
           temperature / mention / copybot / bond. Crypto and EXCLUDE series are not recorded at all.
  arb      strict Tier 1 outcome map (Kalshi ticker, Polymarket YES-equivalent and NO-equivalent token), or the
           event is skipped. Sports teams map by evidence, never by listing order: Kalshi yes_sub_title vs the Gamma
           team name, and Kalshi ticker suffix vs the Gamma team abbreviation; either may decide, a conflict skips.
           Soccer team markets come from the "Draw (A vs. B)" title, Fed by the bps bucket title."""
import collections
import json
import re
import time

from xv_common import get_json

RULES = "watch-v1"
DATA_API = "https://data-api.polymarket.com/v2"
EXCLUDE = re.compile(r"^(KXHIGH.*|KXRAIN.*|KXRT|KXSUEZWEEKLY|KXGDP|KXPAYROLLS|KXTRUMPADMINLEAVE|KXTRUMPPARDON|KXTRUTHSOCIAL"
                     r"|KXAAAGASD|KXHOUSERACE)$")
WATCH = {s: (1, "Exact", True, c) for s, c in (("KXFEDDECISION", "Fed"), ("KXNBAGAME", "Sports"), ("KXNHLGAME", "Sports"),
                                               ("KXNFLGAME", "Sports"), ("KXEPLGAME", "Sports"), ("KXSERIEAGAME", "Sports"),
                                               ("KXNCAAMBGAME", "Sports"))}
WATCH.update({s: (2, "Exact", False, "Sports") for s in ("KXLALIGAGAME", "KXNCAAFGAME", "KXBUNDESLIGAGAME", "KXLIGUE1GAME",
                                                         "KXATPMATCH", "KXWTAMATCH", "KXUCLGAME", "KXUELGAME")})
WATCH.update({"KXUFCFIGHT": (2, "Partial", False, "Sports"), "KXTRUMPMENTION": (2, "Partial", False, "Mentions"),
              "KXCPI": (2, "Exact", False, "Economy"), "KXU3": (2, "Exact", False, "Economy"),
              "KXRATECUTCOUNT": (2, "Exact", False, "Economy"), "KXNETFLIXRANKSHOW": (2, "Exact", False, "Culture")})
SLUG_RX = [(s, re.compile(p)) for s, p in (
    ("KXTRUMPMENTION", r"^what-will-trump-say-during"), ("KXFEDDECISION", r"^fed-decision-in-"),
    ("KXCPI", r"^[a-z]+-inflation-us-monthly"), ("KXU3", r"^[a-z]+-unemployment-rate"),
    ("KXRATECUTCOUNT", r"^how-many-fed-rate-cuts-in-2026"),
    ("KXNETFLIXRANKSHOW", r"^what-will-be-the-top-us-netflix-show-this-week"),
    ("KXNBAGAME", r"^nba-"), ("KXNHLGAME", r"^nhl-"), ("KXNFLGAME", r"^nfl-"), ("KXEPLGAME", r"^epl-"),
    ("KXSERIEAGAME", r"^sea-"), ("KXNCAAMBGAME", r"^cbb-"), ("KXUFCFIGHT", r"^ufc-"), ("KXATPMATCH", r"^atp-"),
    ("KXWTAMATCH", r"^wta-"), ("KXUCLGAME", r"^ucl-"), ("KXUELGAME", r"^uel-"))]
TEMP = re.compile(r"^(highest|lowest)-temperature-in-")
MENTION = re.compile(r"^what-will-.+-say")
BOND, NO_BOND = (0.95, 0.98), ("Sports", "Esports", "Crypto")
BASE = re.compile(r"^(nba|nhl|nfl|epl|sea|cbb)-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2}$")
SOCCER = ("KXEPLGAME", "KXSERIEAGAME")
DRAW = re.compile(r"^Draw \((.+) vs\.? (.+)\)$")
FED = {"C26": "50+ bps decrease", "C25": "25 bps decrease", "H0": "No change", "H25": "25 bps increase",
       "H26": "50+ bps increase"}
WALLETS = {"cashy": "0x8f42ae0a01c0383c7ca8bd060b86a645ee74b88f", "Toncar16": "0x41583f2efc720b8e2682750fffb67f2806fece9f",
           "apmt": "0x328dc4b82869856f3e1a1eae904e67957641f7a9", "groth": "0x71abe97b83eaba3f06cb04fd4d9a03ee37d2f015",
           "cat-dog": "0x7056f248c5098cce2fb0a062cdd2ab0f8318c95c", "Hugewinner": "0xc8ec6d4cef5c5fe8409ef69303c37f05b678e8f1",
           "xiaoxiongxiong": "0x478e6032636bb01439dc8390381a49a7955e0c83", "raw": "0xc8b9a30184244d427169cf62485dde6041b2b836"}


def pslug(r):
    return r["purl"].split("/event/", 1)[-1].split("/")[0].split("?")[0]


def series_of(r, ev_ser):
    return ev_ser.get(r["kt"]) or r["kt"].split("-")[0]


def keep_pair(r, ev_ser, ser):
    s = series_of(r, ev_ser)
    return not EXCLUDE.match(s) and "Crypto" not in (r.get("cat"), r.get("kcat"), (ser.get(s) or {}).get("category"))


def jlist(v):
    try:
        return json.loads(v) if isinstance(v, str) else list(v or [])
    except ValueError:
        return []


def event_groups(pe, pairs, ev_ser):
    slug_g = {}
    for r in pairs:
        s = series_of(r, ev_ser)
        if s in WATCH:
            slug_g.setdefault(pslug(r), s)
    ser_g = {}
    for e in pe:
        if e["slug"] in slug_g and e.get("seriesSlug"):
            ser_g.setdefault(e["seriesSlug"], slug_g[e["slug"]])
    out = {}
    for e in pe:
        sl = e["slug"]
        g = (slug_g.get(sl) or next((s for s, rx in SLUG_RX if rx.match(sl)), None) or ser_g.get(e.get("seriesSlug"))
             or ("temperature" if TEMP.match(sl) else "mention" if MENTION.match(sl) else None))
        if g:
            out[e["id"]] = g
    return out


def in_band(m):
    return any(BOND[0] <= float(p) <= BOND[1] for p in jlist(m.get("outcomePrices")) if p not in (None, ""))


def rows(url):
    r = get_json(url, tries=3)
    return (r.get("data") or []) if isinstance(r, dict) else (r or [])


def copybot_cids():
    cut, out = time.time() - 7 * 86400, set()
    for w in WALLETS.values():
        out |= {x.get("condition_id") or x.get("conditionId") for x in rows(f"{DATA_API}/trades?user={w}&limit=100")
                if float(x.get("timestamp") or 0) >= cut}
        out |= {x.get("condition_id") or x.get("conditionId") for x in rows(f"{DATA_API}/positions?user={w}")}
    out.discard(None)
    return out


def toks(m):
    return jlist(m.get("clobTokenIds"))


def live(m):
    return m.get("enableOrderBook") and not m.get("closed") and m.get("acceptingOrders") and len(toks(m)) == 2


def words(s):
    return [w for w in re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split() if len(w) > 1]


def near(k, p):
    wp = words(p)
    return sum(any(y == x or len(x) > 2 and y.startswith(x) for y in wp) for x in words(k))


def pick(ks, tk, suf, po, e):
    tm = {t.get(f): t for t in e.get("teams") or [] for f in ("name", "alias") if t.get(f)}
    pn = [f"{(tm.get(o) or {}).get('name') or ''} {o}" for o in po]
    pa = [((tm.get(o) or {}).get("abbreviation") or "").lower() for o in po]
    kn = [tk[suf[k]] for k in ks]

    def dec(f):
        a, b = f(0, 0) + f(1, 1), f(0, 1) + f(1, 0)
        return None if a == b else a > b
    n, c = dec(lambda i, j: near(kn[i], pn[j])), dec(lambda i, j: ks[i].lower() == pa[j])
    p = c if n is None else n
    return None if p is None or None not in (n, c) and n != c else (ks if p else ks[::-1])


def two_way(kt, tk, e):
    suf = {t.rsplit("-", 1)[1]: t for t in tk}
    ml = [m for m in e["markets"] if m.get("sportsMarketType") == "moneyline" and live(m)]
    if len(suf) != 2 or len(ml) != 1:
        return None
    o = jlist(ml[0].get("outcomes"))
    ab = len(o) == 2 and o != ["Yes", "No"] and pick(list(suf), tk, suf, o, e)
    if not ab:
        return None
    t0, t1 = toks(ml[0])
    return [(suf[ab[0]], t0, t1, o[0], o[1], ml[0]), (suf[ab[1]], t1, t0, o[1], o[0], ml[0])]


def yes_no(k, m, title):
    if jlist(m.get("outcomes")) != ["Yes", "No"]:
        return None
    t0, t1 = toks(m)
    return k, t0, t1, f"{title} Yes", f"{title} No", m


def three_way(kt, tk, e):
    suf = {t.rsplit("-", 1)[1]: t for t in tk}
    teams = [x for x in suf if x != "TIE"]
    ml = [m for m in e["markets"] if m.get("sportsMarketType") == "moneyline" and live(m)]
    draw = [m for m in ml if DRAW.match(m.get("groupItemTitle") or "")]
    if len(suf) != 3 or len(teams) != 2 or len(ml) != 3 or len(draw) != 1:
        return None
    names = DRAW.match(draw[0]["groupItemTitle"]).groups()
    by = {m.get("groupItemTitle"): m for m in ml}
    ab = all(n in by for n in names) and pick(teams, tk, suf, list(names), e)
    if not ab:
        return None
    legs = [yes_no(suf[k], m, m["groupItemTitle"]) for k, m in ((ab[0], by[names[0]]), (ab[1], by[names[1]]), ("TIE", draw[0]))]
    return None if None in legs else legs


def fed_legs(kt, tk, e):
    by = {m.get("groupItemTitle"): m for m in e["markets"] if live(m)}
    legs = [yes_no(t, by[FED[t.rsplit("-", 1)[1]]], FED[t.rsplit("-", 1)[1]]) for t in tk
            if FED.get(t.rsplit("-", 1)[1]) in by]
    return [x for x in legs if x]


def arb_entries(pairs, ev_ser, byslug, kev_mk, fee_mult):
    out, seen = [], set()
    for r in pairs:
        s, sl = series_of(r, ev_ser), pslug(r)
        e, tk = byslug.get(sl), kev_mk.get(r["kt"])
        if not WATCH.get(s, (0, 0, False))[2] or not e or not tk:
            continue
        if s == "KXFEDDECISION":
            legs = fed_legs(r["kt"], tk, e) if sl.startswith("fed-decision-in-") else None
        else:
            legs = BASE.match(sl) and (three_way if s in SOCCER else two_way)(r["kt"], tk, e)
        for k, py, pn, oy, on, m in legs or ():
            if k in seen:
                continue
            seen.add(k)
            fs = m.get("feeSchedule") or {}
            out.append({"g": s, "kt": r["kt"], "slug": sl, "k": k, "py": py, "pn": pn, "oy": oy, "on": on,
                        "pf": {"rate": float(fs.get("rate") or 0), "exp": float(fs.get("exponent") or 1)},
                        "km": fee_mult.get(s) or 1.0})
    return out


def manifest(wk, wp, arb):
    groups = {}
    for v, m in (("nk", wk), ("np", wp)):
        for g, n in collections.Counter(m.values()).items():
            t, label, a = WATCH[g][:3] if g in WATCH else (2, "Poly-only", False)
            groups.setdefault(g, {"tier": t, "label": label, "arb": a, "nk": 0, "np": 0})[v] = n
    return {"groups": groups, "wk": wk, "wp": wp, "arb": arb}
