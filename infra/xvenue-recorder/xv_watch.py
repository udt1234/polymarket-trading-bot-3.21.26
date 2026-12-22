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
# Copy-index paper list v2 (2026-12-21): the first 20 are the index, the last 8 are the reserve.
WALLETS = {
    "ethanaz": "0xf28e42d20e4826f2b10a24bc952001697947cab2",
    "0xC905": "0xc905611985a8a4a63c98e1c66a8eeb88de84850b",
    "Parkan312": "0xe8ca3f758c93f44f3ec210542ab78afb7c0bcccb",
    "digitalnomad85": "0x300b4292912c123066a380a344b505b0f353f636",
    "ScientificOctopus": "0xc6f8ddaba6a90c54f99f1b1461bae85a4dd17fa1",
    "Jumperhq": "0xd4cfe5fe9def193dbfb19fe5b755800bb42e0e95",
    "WxWxW": "0x75e28b207a7a286082e939838d6473921f3c2ed0",
    "Luck7.7.7": "0x25467225154a9f11d7a6aaa7416de4fbddb45155",
    "0x7875": "0x7875b62d93522284742de2bd49c2729ac477e0ef",
    "asakku": "0xa750f5b7dafe7ffc9107ecf345b792a1c6c30d0f",
    "reflected9890": "0x31f32370d87d914b6906ccdd5ed14154f66f0eac",
    "bilbo-b": "0xace9509ff0e2ff142e730551c7e7009e5799f74a",
    "Sylas": "0xbafa197f7eecfc2fd2fe348cb995bba6812402e0",
    "Peepothers": "0xe2b624c48038d9e475145e9b952a2e144e63e854",
    "PhilHawesLover": "0x6b3a549080f043f5ac2433a30e5ce154c7782841",
    "jgcrm9up97bz": "0xc46e1b1753ef0adf35483e042cecc0b743679ed8",
    "JFJ096": "0x4c334f90b67e6f71e0eb65122997ca1cf8ab38c9",
    "YourAnimeGirl": "0xad703ba9fa7af1447bfcfe22522d052df64f4ccf",
    "Dannyzz": "0x37e9c1ce48bc3a444fec7904a3b7eba9d5d3ab9f",
    "meteophilia": "0x358bf4c992767dc606a1d7dff6a3d95dd5a43722",
    "lthasd": "0x7d9f8a0a8d2568b92cbcb94d896bc1717eaf0c25",
    "Bramius2": "0x6ffbcab9d52b216dffcf57678de935cd1af0f7f0",
    "Gall1048596": "0x950666253d090e2a3f09df8613cf4b340d476182",
    "BluntSpoon": "0xee9c87035c7a5c4e1b93c17d48233b803f6bc449",
    "tycheStream": "0x193b76967952d0713c5912cb4a9be23c7806f6ec",
    "letshope": "0xad9d1e784432b140e2b2d4093e54e3469d589dcf",
    "EVsinceborn": "0xaba8aad8bc1409da4bcd6ef46de75cb164eeaead",
    "phferrao": "0xb8c964699d8f31be44091886d79d9fa74ed0b92f",
}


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


def wallet_trades(wallet, start, **kw):
    url, out, cur = f"{DATA_API}/trades?user={wallet}&taker_only=false&start={start}&limit=1000", [], ""
    for _ in range(50):
        d = get_json(url + (f"&cursor={cur}" if cur else ""), **kw)
        out += d["data"]
        cur = d["pagination"].get("next_cursor")
        if not cur:
            return out
    raise RuntimeError(f"over 50 pages of trades for {wallet}")


def copybot_cids():
    cut, out = int(time.time()) - 7 * 86400, set()
    for w in WALLETS.values():
        out |= {x.get("condition_id") for x in wallet_trades(w, cut)}
        out |= {x.get("condition_id") or x.get("conditionId") for x in rows(f"{DATA_API}/positions?user={w}&limit=1000")}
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
