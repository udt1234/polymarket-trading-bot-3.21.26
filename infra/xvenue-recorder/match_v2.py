import sys, json, re, unicodedata, datetime as dt, collections, random, time
from functools import lru_cache
from zoneinfo import ZoneInfo
import numpy as np
import scipy.sparse as sp
from sklearn.feature_extraction.text import TfidfVectorizer

d = sys.argv[1]
P = json.load(open(d + "/poly_open_events.json", encoding="utf-8"))
KE = json.load(open(d + "/kalshi_open_events.json", encoding="utf-8"))
KA = json.load(open(d + "/kalshi_open_markets_agg.json", encoding="utf-8"))
S = {s["ticker"]: s for s in json.load(open(d + "/kalshi_all_series.json", encoding="utf-8"))}
out = open(d + "/match_v2.out", "w", encoding="utf-8")
T0 = time.time()


def pr(*a):
    print(*a, file=out, flush=True)


ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
NOW = dt.datetime.now(UTC)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
MON3 = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}
MONRX = "|".join(MONTHS)
SYN = [(r"\bbitcoin\b", "btc"), (r"\bethereum\b", "eth"), (r"\bether\b", "eth"), (r"\bsolana\b", "sol"),
       (r"\bdogecoin\b", "doge"), (r"\bripple\b", "xrp"), (r"\bhyperliquid\b", "hype"), (r"\bzcash\b", "zec"),
       (r"\bbinance coin\b", "bnb"), (r"\bnew york city\b", "nyc"), (r"\bunited kingdom\b", "uk"), (r"\bu\.k\.", "uk "),
       (r"\bwashington,? d\.?c\.?", "washington dc"), (r"\bu\.s\.", "us "), (r"\bunited states\b", "us"),
       (r"\bfederal reserve\b", "fed"), (r"s&p 500", "sp500"), (r"\bs&p\b", "sp500"), (r"nasdaq[- ]?100", "nasdaq100"),
       (r"\bchampions league\b", "ucl"), (r"\b(english )?premier league\b", "epl"), (r"\bpro football\b", "nfl"),
       (r"\bpro basketball\b", "nba"), (r"\bpro hockey\b", "nhl"), (r"\bpro baseball\b", "mlb"),
       (r"\bcollege (football|basketball)\b", r"ncaa \1"), (r"\bformula (1|one)\b", "f1"),
       (r"\bspanish\b", "spain"), (r"\bfrench\b", "france"), (r"\bgerman\b", "germany"), (r"\bitalian\b", "italy"),
       (r"\bbritish\b", "uk"), (r"\bcanadian\b", "canada"), (r"\bbrazilian\b", "brazil"), (r"\bmexican\b", "mexico"),
       (r"\bjapanese\b", "japan"), (r"\bchinese\b", "china"), (r"\bindian\b", "india"), (r"\brussian\b", "russia"),
       (r"\bisraeli\b", "israel"), (r"\bukrainian\b", "ukraine"), (r"\bportuguese\b", "portugal"),
       (r"\bpolish\b", "poland"), (r"\bdutch\b", "netherlands"), (r"\bkorean\b", "korea"),
       (r"&", " and "), (r"\bgold\b", "gold xau"), (r"\bsilver\b", "silver xag"), (r"\bcrude oil\b", "wti oil"),
       (r"\b(\d+) min\b", r"w\1m"), (r"\b(" + MONRX + r")\b", lambda m: m.group(1)[:3])]
STOP = {"will", "the", "a", "an", "of", "in", "on", "by", "be", "to", "what", "which", "who", "how", "vs", "v", "at",
        "for", "is", "and", "or", "this", "than", "et", "est", "edt"}


def asc(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def stem(t):
    return t[:-1] if len(t) >= 4 and t.endswith("s") and not t.endswith("ss") else t


def norm(s):
    s = asc(s).lower()
    for a, b in SYN:
        s = re.sub(a, b, s)
    return " ".join(stem(t) for t in re.sub(r"[^a-z0-9]+", " ", s).split() if t not in STOP)


LEAGUES = ["nba", "wnba", "nhl", "nfl", "mlb", "mls", "ncaa", "ufc", "pga", "lpga", "f1", "nascar", "atp", "wta", "epl",
           "ucl", "nwsl", "cfl", "khl", "kbo", "npb", "ipl"]
ROLES = {"nominee": 1, "nomination": 1, "nominated": 1, "finalist": 1, "winner": 2, "champion": 2, "win": 2,
         "relegated": 4, "relegation": 4, "qualify": 32, "qualified": 32, "advance": 32, "seed": 128,
         "scorer": 8, "mvp": 16, "player": 16, "turnout": 64, "margin": 256, "age": 2048, "touchdown": 4096,
         "yard": 4096, "assist": 4096, "interception": 4096, "rushing": 4096, "receiving": 4096, "sack": 4096,
         "rebound": 4096, "strikeout": 4096, "passing": 4096, "reach": 32, "draw": 1 << 13, "delayed": 1 << 14,
         "delay": 1 << 14, "cast": 1 << 15, "gross": 1 << 16, "grossing": 1 << 16, "rotten": 1 << 17,
         "tomatometer": 1 << 17, "supporting": 1 << 18, "actor": 1 << 19, "actress": 1 << 20, "director": 1 << 21,
         "drama": 1 << 22, "comedy": 1 << 23, "musical": 1 << 23, "movie": 1 << 24, "film": 1 << 24,
         "people": 1 << 25, "person": 1 << 25, "athlete": 1 << 26, "song": 1 << 27, "album": 1 << 28,
         "show": 1 << 29, "serie": 1 << 29, "television": 1 << 30, "tv": 1 << 30, "motion": 1 << 31,
         "picture": 1 << 31, "jail": 1 << 32, "jailed": 1 << 32, "prison": 1 << 32, "imprisoned": 1 << 32,
         "sue": 1 << 33, "sued": 1 << 33, "lawsuit": 1 << 33, "arrest": 1 << 34, "arrested": 1 << 34,
         "indict": 1 << 35, "indicted": 1 << 35, "indictment": 1 << 35, "impeach": 1 << 36, "impeached": 1 << 36,
         "pardon": 1 << 37, "pardoned": 1 << 37, "convict": 1 << 38, "convicted": 1 << 38, "resign": 1 << 39,
         "fired": 1 << 39, "out": 1 << 39, "leave": 1 << 39, "removed": 1 << 39, "ousted": 1 << 39,
         "senate": 1 << 41, "house": 1 << 42, "clean": 4096, "goal": 4096, "differential": 4096, "dst": 4096,
         "overall": 4096}
STAGE = 1 | 2 | 4 | 32 | 128
MEAS = 8 | 16 | 64 | 256 | 2048 | 4096 | sum(1 << b for b in range(13, 24) if b != 14)
SUBJ = MEAS | (1 << 14)
KIND = sum(1 << b for b in range(24, 32))
ACT = sum(1 << b for b in range(32, 41))
CHAMB = (1 << 41) | (1 << 42)
WEEKRX = re.compile(r"\bweek (\d+)\b", re.I)
DOLRX = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?([kmb])?\b", re.I)


def week(s):
    m = WEEKRX.search(s)
    return int(m.group(1)) if m else 0


def dollars(s):
    m = DOLRX.search(s)
    if not m:
        return 0.0
    return float(m.group(1).replace(",", "")) * {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group(2) or "").lower(), 1)
RANKRX = re.compile(r"#\s?(\d+)|\btop[ -](\d+)\b|\b(\d+)(?:st|nd|rd|th) place\b", re.I)
SEASRX = re.compile(r"\b20\d\d\s*[-/]\s*\d\d\b|\bseason\b", re.I)


def rank(s):
    m = RANKRX.search(s)
    return int(next(g for g in m.groups() if g)) if m else 0


WINRX = re.compile(r"\b(champion|winner)\b", re.I)
PLUSRX = re.compile(r"\b(\d[\d,]*)\+")


def rank1(s):
    return rank(s) or (1 if WINRX.search(s) else 0)


def plus(s):
    m = PLUSRX.search(s)
    return int(m.group(1).replace(",", "")) if m else 0


def league_mask(n):
    ts = set(n.split())
    return sum(1 << k for k, l in enumerate(LEAGUES) if l in ts)


def role_mask(n):
    v = 0
    for t in n.split():
        v |= ROLES.get(t, 0)
    return v


def parse_ts(x):
    if not x:
        return None
    x = x.strip()
    if re.match(r"\d{4}-\d\d-\d\d \d", x):
        x = x.replace(" ", "T", 1)
    x = x.replace("Z", "+00:00")
    if re.search(r"[+-]\d\d$", x):
        x += ":00"
    try:
        t = dt.datetime.fromisoformat(x)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def et_str(t):
    return t.astimezone(ET).strftime("%m/%d/%Y %H:%M:%S") if t else ""


def tdays(t):
    return t.timestamp() / 86400 if t else np.nan


TKRX = re.compile(r"-(\d\d)(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d\d)?")


def ktick(tk):
    m = TKRX.search(tk)
    if not m:
        return None
    if m[3]:
        try:
            return dt.date(2000 + int(m[1]), MON3[m[2].lower()], int(m[3])).toordinal()
        except ValueError:
            return None
    return None


def infer_day(mo, dd, ref):
    best = None
    r = ref.date().toordinal()
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            c = dt.date(y, mo, dd).toordinal()
        except ValueError:
            continue
        if best is None or abs(c - r) < abs(best - r):
            best = c
    return best


PDRX = re.compile(r"(20\d\d)-(0[1-9]|1[0-2])-([0-2]\d|3[01])(?!\d)")
PMDRX = re.compile(r"\b(" + MONRX + r")[ -](\d{1,2})(?:st|nd|rd|th)?(?:(?:,? |-)(20\d\d))?(?!\d)", re.I)


def poly_day(e):
    m = PDRX.search(e["slug"])
    if m:
        try:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).toordinal()
        except ValueError:
            pass
    ref = parse_ts(e.get("endDate")) or NOW
    for s in (e["title"], e["slug"]):
        m = PMDRX.search(s)
        if m:
            mo, dd = MONTHS.index(m[1].lower()) + 1, int(m[2])
            if m[3]:
                try:
                    return dt.date(int(m[3]), mo, dd).toordinal()
                except ValueError:
                    return None
            return infer_day(mo, dd, ref)
    return None


YRX = re.compile(r"\b(20[2-4]\d)(?:\s*[-–/]\s*(\d\d))?\b")


def years(s):
    v = 0
    for m in YRX.finditer(s):
        y = int(m[1])
        v |= 1 << (y - 2020)
        if m[2] and int(m[2]) == (y % 100) + 1:
            v |= 1 << (y - 2019)
    return v


MRX = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
                 r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b")


def months(s):
    v = 0
    for m in MRX.finditer(s):
        v |= 1 << (MON3[m[1][:3].lower()] - 1)
    return v


def madj(v):
    return v | ((v << 1) & 0xFFF) | (v >> 1) | ((v & 1) << 11) | ((v >> 11) & 1)


DRX = re.compile(r"\b([A-Z]{2})-(\d{1,2})\b")


def district(s):
    m = DRX.search(s)
    return f"{m[1].lower()}-{int(m[2])}" if m else ""


ASSETS = [("btc", r"\bbtc\b"), ("eth", r"\beth\b"), ("sol", r"\bsol\b"), ("xrp", r"\bxrp\b"), ("doge", r"\bdoge\b"),
          ("bnb", r"\bbnb\b"), ("hype", r"\bhype\b"), ("zec", r"\bzec\b"), ("gold", r"\bgold\b"),
          ("silver", r"\bsilver\b"), ("oil", r"\b(wti|brent|oil|crude)\b"), ("natgas", r"\b(natgas|natural gas)\b"),
          ("copper", r"\bcopper\b"), ("sp500", r"\bsp500\b"), ("nasdaq", r"\bnasdaq(100)?\b"), ("dow", r"\bdow\b")]
ANAME = [a for a, _ in ASSETS]


def assets(n):
    v = 0
    for k, (_, rx) in enumerate(ASSETS):
        if re.search(rx, n):
            v |= 1 << k
    return v


def dom(u):
    m = re.match(r"^\s*(?:[a-z][a-z0-9+.-]*://)?([^/\s:?#]+)", (u or "").lower())
    if not m or "." not in m[1] or " " in (u or "").strip():
        return ""
    h = m[1][4:] if m[1].startswith("www.") else m[1]
    p = [x for x in h.split(".") if x]
    if len(p) < 2:
        return ""
    if len(p) >= 3 and p[-2] in ("co", "com", "org", "gov", "ac", "net", "edu") and len(p[-1]) == 2:
        return ".".join(p[-3:])
    return ".".join(p[-2:])


URLRX = re.compile(r"https?://[^\s)\]\"'<>]+")


def poly_src(e):
    for c in [e.get("resolutionSource")] + [m.get("resolutionSource") for m in e["markets"]]:
        if c and dom(c):
            return dom(c)
    for t in [e.get("description")] + [m.get("description") for m in e["markets"][:3]]:
        m = URLRX.search(t or "")
        if m and dom(m[0]):
            return dom(m[0])
    return ""


def kal_srcs(e):
    srcs = (S.get(e["series_ticker"], {}).get("settlement_sources") or []) + (e.get("settlement_sources") or [])
    ds = []
    for s in srcs:
        x = dom((s or {}).get("url"))
        if x and x != "kalshi.com" and x not in ds:
            ds.append(x)
    return ", ".join(ds)


def clean(s, n=500):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 3].rstrip() + "..."


def poly_fee(e):
    ms = [m for m in e["markets"] if m.get("feesEnabled") and m.get("feeType") and m.get("feeType") != "zero_fees"]
    if not ms:
        return "none", 0.0, 0.0
    fs = [m.get("feeSchedule") or {} for m in ms]
    return (", ".join(sorted({m["feeType"] for m in ms})), max(float(f.get("rate") or 0) for f in fs),
            max(float(f.get("rebateRate") or 0) for f in fs))


def cat(e):
    tags = [t.get("label") for t in e.get("tags") or []]
    for k in ("Sports", "Esports", "Crypto", "Weather", "Mentions", "Economy", "Fed", "Finance", "Tech", "Science",
              "Culture", "Elections", "Politics", "Geopolitics", "World", "Business"):
        if k in tags:
            return k
    return "Other"


def klabel(j):
    e = KE[j]
    t, s = (e.get("title") or "").strip(), (e.get("sub_title") or "").strip()
    return t + (" | " + s if s and s.lower() not in t.lower() else "")


def kfields(j):
    e = KE[j]
    a = KA.get(e["event_ticker"], {})
    s = S.get(e["series_ticker"], {})
    ft = s.get("fee_type") or ""
    return {"kt": e["event_ticker"], "kurl": f"https://kalshi.com/markets/{e['series_ticker'].lower()}/{e['event_ticker'].lower()}",
            "klabel": klabel(j), "kcat": e.get("category") or "", "kn": a.get("n") or 0,
            "kclose": et_str(parse_ts(a.get("close_max"))), "kexp": et_str(parse_ts(a.get("exp"))),
            "ksrc": kal_srcs(e), "krule": clean(a.get("rules")), "kftype": ft,
            "kmaker": "Yes" if "maker" in ft else "No", "kmult": s.get("fee_multiplier")}


NOK = {"kt": "", "kurl": "", "klabel": "No Kalshi match", "kcat": "", "kn": "", "kclose": "", "kexp": "", "ksrc": "",
       "krule": "", "kftype": "", "kmaker": "", "kmult": ""}

WRX = re.compile(r"^(highest|lowest)\s+temperature\s+in\s+(.+?)\s+on\s+([A-Za-z]+)\.?\s+(\d{1,2})", re.I)
CITY = {"nyc": "new york city", "new york": "new york city", "washington d c": "washington dc", "dc": "washington dc",
        "washington": "washington dc", "la": "los angeles", "sf": "san francisco"}


def city_key(c):
    c = re.sub(r"\([^)]*\)", " ", asc(c).lower())
    c = " ".join(re.sub(r"[^a-z0-9]+", " ", c).split())
    return CITY.get(c, c)


KSRX = re.compile(r"^(.+?)\s+(?:vs\.?|at|@)\s+(.+?)\s*\(([A-Za-z]{3})[a-z]*\.? (\d{1,2})\)\s*$")
VSRX = re.compile(r"\s+(?:vs\.?|v\.?|at|@)\s+", re.I)
PSRX = re.compile(r"^(.*)-([a-z0-9]+)-([a-z0-9]+)-(20\d\d)-(\d\d)-(\d\d)(?:-(.*))?$")
UDRX = re.compile(r"^([a-z]+)-updown-(\d+[mhd])-(\d+)$")
GEN = {"fc", "cf", "sc", "afc", "club", "de", "the", "city", "united", "st", "state", "saint", "university", "univ",
       "of", "real", "athletic", "atletico", "sporting", "cd", "ac", "as", "sv", "fk", "bk", "if", "ss", "us", "team",
       "esports", "gaming", "w"}


def tnorm(s):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", asc(re.sub(r"\([^)]*\)", " ", s)).lower()).split())


def abn(s):
    return re.sub(r"\d+$", "", s.strip().lower())


@lru_cache(maxsize=None)
def dtok(a):
    return frozenset(t for t in a.split() if len(t) >= 3 and t not in GEN)


@lru_cache(maxsize=None)
def tri(a):
    a = " " + a + " "
    return frozenset(a[k:k + 3] for k in range(len(a) - 2))


def team_sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if dtok(a) & dtok(b):
        return 0.9
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)):
        return 0.8
    ga, gb = tri(a), tri(b)
    return len(ga & gb) / max(1, len(ga | gb))


def pair_sim(p, k):
    x = (team_sim(p[0], k[0]), team_sim(p[1], k[1]))
    y = (team_sim(p[0], k[1]), team_sim(p[1], k[0]))
    x, y = (sum(x) / 2, min(x)), (sum(y) / 2, min(y))
    return max(x, y)


def women_flag(text, extra):
    return bool(re.search(r"\(W\)|\bwomen", text, re.I) or re.search(r"NCAAW|WNBA|WCBB|WSOC|WOMEN|CWBB", extra, re.I))


POLY2K = {"halftime result": ["1st half winner", "first half winner", "1st half result", "first half result", "halftime"],
          "first team to score": ["first team to score"],
          "exact score": ["correct score", "exact score"],
          "second half result": ["2nd half winner", "second half winner", "2nd half result", "second half result"],
          "total corners": ["corners"]}
SUBEVT = {"more markets", "player props"}

# ---------------- Kalshi index ----------------
NK = len(KE)
kday = np.full(NK, np.nan)
kt = np.full(NK, np.nan)
kgame, k15, kweath = np.zeros(NK, bool), np.zeros(NK, bool), np.zeros(NK, bool)
weather_idx, games, games_by_day = {}, {}, collections.defaultdict(list)
idx15, cd_idx = collections.defaultdict(list), collections.defaultdict(list)
for j, e in enumerate(KE):
    tk, se = e["event_ticker"], e["series_ticker"]
    ti, sub = (e.get("title") or "").strip(), (e.get("sub_title") or "").strip()
    a = KA.get(tk, {})
    dday = ktick(tk)
    close, exp = parse_ts(a.get("close_max")), parse_ts(a.get("exp"))
    if dday:
        kday[j] = dday
    kt[j] = tdays(close)
    kc = e.get("category") or ""
    if se.endswith("15M"):
        k15[j] = True
        idx15[se].append((j, close))
        continue
    m = WRX.match(ti)
    if m and kc == "Climate and Weather":
        day = dday or (infer_day(MON3.get(m[3][:3].lower(), 0) or 1, int(m[4]), close or NOW) if m[3][:3].lower() in MON3 else None)
        kweath[j] = True
        weather_idx.setdefault((m[1].lower(), city_key(m[2]), day), j)
        continue
    if kc in ("Sports", "Esports"):
        mapm = re.match(r"^Map (\d+):\s*", sub)
        s2 = sub[mapm.end():] if mapm else sub
        m = KSRX.match(s2)
        if m and m[3][:3].lower() in MON3:
            day = dday or infer_day(MON3[m[3][:3].lower()], int(m[4]), exp or close or NOW)
            names, suffix = None, ""
            parts = ti.split(": ")
            for pi_, p in enumerate(parts):
                xs = VSRX.split(re.sub(r"\([^)]*\)", " ", p).strip())
                if len(xs) == 2:
                    names, suffix = (tnorm(xs[0]), tnorm(xs[1])), ": ".join(parts[pi_ + 1:]).strip().lower()
                    break
            if not names:
                names = (tnorm(m[1]), tnorm(m[2]))
            if mapm and not suffix:
                suffix = f"map {mapm[1]}"
            ab = frozenset({abn(m[1]), abn(m[2])})
            wf = women_flag(ti + " " + sub, se)
            key = (ab, int(day), wf)
            if key not in games:
                games[key] = {"names": names, "ev": []}
                games_by_day[int(day)].append(key)
            games[key]["ev"].append((j, suffix, se))
            kgame[j] = True
            continue
    if kc in ("Crypto", "Commodities", "Financials") and dday:
        am = assets(norm(ti + " " + sub))
        if am and am & (am - 1) == 0:
            tl = ti.lower()
            kind = "range" if "range" in tl else "hit" if re.search(r"how (low|high)|\bhit\b|\breach", tl) else (
                "above" if se.endswith(("D", "U")) or re.search(r"\babove\b|\bbelow\b", tl) else "other")
            cd_idx[(am, dday)].append((j, kind, close))
pr("kalshi index", "games", len(games), "weather", len(weather_idx), "15m series", len(idx15), "cd keys", len(cd_idx),
   round(time.time() - T0, 1))

# ---------------- Poly structured ----------------
NP = len(P)
res = [None] * NP
base = []
for i, e in enumerate(P):
    c = cat(e)
    sport = c in ("Sports", "Esports")
    ftype, taker, reb = poly_fee(e)
    base.append({"cat": c, "purl": f"https://polymarket.com/event/{e['slug']}", "ptitle": e["title"].strip(),
                 "pn": sum(1 for m in e["markets"] if not m.get("closed")),
                 "pend": et_str(None), "psrc": poly_src(e),
                 "prule": clean(e.get("description") or (e["markets"][0].get("description") if e["markets"] else "")),
                 "pftype": ftype, "ptaker": taker, "preb": reb})
    pe = None
    if sport:
        g = [parse_ts(m.get("gameStartTime")) for m in e["markets"]]
        g = [x for x in g if x]
        pe = min(g) if g else None
    pe = pe or parse_ts(e.get("endDate"))
    base[-1]["pend"] = et_str(pe)
    base[-1]["_pe"] = pe


def done(i, j, conf, score, method, note, runner=""):
    r = dict(base[i])
    r.update(kfields(j) if j is not None else NOK)
    r.update({"score": score, "conf": conf, "method": method, "note": note, "runner": runner})
    res[i] = r


def sport_match(i, e, m, teams, tsuf, wf):
    pday_ = dt.date(int(m[4]), int(m[5]), int(m[6])).toordinal()
    pab = frozenset({abn(m[2]), abn(m[3])})
    pnames = (tnorm(teams[0]), tnorm(teams[1]))
    ltoks = [t for t in m[1].split("-") if len(t) >= 2]
    best = None
    for dd in (pday_, pday_ - 1, pday_ + 1):
        for key in games_by_day.get(dd, []):
            if key[2] != wf:
                continue
            g = games[key]
            abm = key[0] == pab
            avg, mn = pair_sim(pnames, g["names"])
            if not (abm or (avg >= 0.55 and mn >= 0.35)):
                continue
            r = (abs(dd - pday_), -(abm + avg))
            if best is None or r < best[0]:
                best = (r, key, abm, avg)
    if not best:
        return done(i, None, "No Kalshi match", "", "sports", "No Kalshi game for these teams on this date")
    (gap, _), key, abm, avg = best
    ev = games[key]["ev"]
    lg = lambda se: any(t in se.lower() for t in ltoks)
    mains = sorted([x for x in ev if x[1] == ""], key=lambda x: (not x[2].endswith(("GAME", "MATCH")), not lg(x[2])))
    main = mains[0] if mains else None
    conf, note = "High", "Same game, main winner market"
    pick = main
    if tsuf in POLY2K:
        typed = [x for x in ev if any(k in x[1] for k in POLY2K[tsuf])]
        if typed:
            pick, note = typed[0], f"Same game, same market type ({typed[0][1]})"
        elif main:
            conf, note = "Medium", f"Same game; Kalshi has no {tsuf} market, linked main game"
    elif tsuf in SUBEVT:
        conf, note = "Medium", f"Same game; Polymarket event bundles {tsuf}, linked Kalshi main game"
    elif tsuf:
        note = f"Same game, main winner market (Polymarket stage label: {tsuf})"
    if pick is None:
        pick = ev[0]
        conf, note = "Medium", f"Same game; Kalshi main game not listed, linked {ev[0][1] or 'related'} market"
    if abm and avg < 0.3 and not lg(pick[2]):
        conf, note = "Medium", note + "; matched on team abbreviations only"
    if gap == 1:
        note += "; dates differ by 1 day (time zone)"
    done(i, pick[0], conf, 1.0 if conf == "High" else 0.8, "sports", note)


for i, e in enumerate(P):
    slug, title = e["slug"], e["title"].strip()
    c = base[i]["cat"]
    m = UDRX.match(slug)
    if m or "up-or-down" in slug:
        if m and m[2] == "15m":
            se = f"KX{m[1].upper()}15M"
            pe = parse_ts(e.get("endDate"))
            hit = [j for j, cl in idx15.get(se, []) if cl and pe and abs((cl - pe).total_seconds()) <= 90]
            if hit:
                done(i, hit[0], "High", 1.0, "updown", "Same asset, same 15 minute window")
            else:
                done(i, None, "No Kalshi match", "", "updown", "Kalshi lists only the current 15 minute window")
        else:
            done(i, None, "No Kalshi match", "", "updown", "Kalshi has no matching up or down contract")
        continue
    m = WRX.match(title)
    if m:
        mo = MON3.get(m[3][:3].lower())
        pd_ = poly_day(e)
        key = (m[1].lower(), city_key(m[2]), pd_)
        if key in weather_idx:
            done(i, weather_idx[key], "High", 1.0, "weather", "Same city, same date, same high or low")
            continue
        if mo:
            done(i, None, "No Kalshi match", "", "weather", "Kalshi has no market for this city and date")
            continue
    if c in ("Sports", "Esports"):
        m = PSRX.match(slug)
        if m:
            b, _, tsuf = title.partition(" - ")
            b = re.sub(r"\([^)]*\)", " ", b).split(": ")[-1].strip()
            teams = VSRX.split(b)
            if len(teams) == 2:
                tl = " ".join(t.get("label") or "" for t in e.get("tags") or [])
                wf = women_flag(title, m[1] + " " + tl)
                ts_ = tsuf.strip().lower() or (m[7] or "").replace("-", " ").strip()
                try:
                    sport_match(i, e, m, teams, ts_, wf)
                    continue
                except ValueError:
                    pass
    if c not in ("Sports", "Esports", "Weather"):
        am = assets(norm(title))
        pd_ = poly_day(e)
        tl = title.lower()
        kind = ("hit" if re.search(r"\bhit\b|\breach\b", tl) else "above" if re.search(r"\babove\b|\bbelow\b", tl)
                else "range" if re.search(r"\bprice (on|at)\b|\bprice range\b|\bbetween\b", tl) else None)
        if am and am & (am - 1) == 0 and pd_ and kind and "volatility" not in tl:
            cands = cd_idx.get((am, pd_), [])
            an = ANAME[am.bit_length() - 1]
            if not cands:
                done(i, None, "No Kalshi match", "", "crypto_daily", f"Kalshi has no {an} contract for this date")
                continue
            pe = parse_ts(e.get("endDate"))
            dist = lambda x: abs((x[2] - pe).total_seconds()) if x[2] and pe else 9e9
            same = sorted([x for x in cands if x[1] == kind], key=dist)
            if same:
                done(i, same[0][0], "High", 1.0, "crypto_daily", f"Same asset and date, same contract type ({kind})")
            else:
                x = sorted(cands, key=dist)[0]
                lo = "hit" in (kind, x[1]) or "other" in (kind, x[1])
                done(i, x[0], "Low" if lo else "Medium", 0.4 if lo else 0.8, "crypto_daily",
                     f"Same asset and date; Polymarket {kind} contract vs Kalshi {x[1]} contract")
            continue
pr("structured done", sum(r is not None for r in res), round(time.time() - T0, 1))

# ---------------- General matcher ----------------
gi = [i for i in range(NP) if res[i] is None]
kel = np.where(~(kgame | k15 | kweath))[0]
pk = np.array(["sport" if base[i]["cat"] in ("Sports", "Esports") else "weather" if base[i]["cat"] == "Weather"
               else "other" for i in gi])


def pdoc(e):
    s = re.sub(r"20\d\d-\d\d-\d\d|\d{10}", " ", e["slug"])
    return norm(e["title"] + " " + s.replace("-", " "))


def kdoc(e):
    return norm((e.get("title") or "") + " " + (e.get("sub_title") or ""))


pdocs = [pdoc(P[i]) for i in gi]
kdocs = [kdoc(KE[j]) for j in kel]
wv = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, token_pattern=r"\S+").fit(pdocs + kdocs)
cv = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2).fit(pdocs + kdocs)
PW, KW, PC, KC = wv.transform(pdocs), wv.transform(kdocs), cv.transform(pdocs), cv.transform(kdocs)

CAPRX = re.compile(r"(?<=[\s(\"'])([A-Z][\w'&.-]*)")
ESTOP = set(m[:3] for m in MONTHS) | {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                                       "will", "who", "what", "which", "new", "next", "first", "last", "top", "yes",
                                       "no", "over", "under", "above", "below", "before", "after", "end", "day", "week",
                                       "month", "year", "price", "prices", "rate", "rates", "winner", "win", "wins",
                                       "champion", "championship", "election", "elections", "presidential",
                                       "president", "game", "games", "match", "season", "award", "awards", "best",
                                       "most", "total", "temperature", "high", "low", "highest", "lowest", "market",
                                       "markets", "index", "us", "et", "pm", "am", "up", "down", "out", "more", "less"}
V = set()
for e in P:
    for m in e["markets"]:
        for w in CAPRX.findall(" " + (m.get("question") or "")):
            V.update(norm(w).split())
for e in KE:
    for w in CAPRX.findall((e.get("title") or "") + " " + (e.get("sub_title") or "")):
        V.update(norm(w).split())
V = {t for t in V if len(t) >= 2 and not t.isdigit() and t not in ESTOP}
pent = [set(norm(P[i]["title"]).split()) & V for i in gi]
kent = [set(kdoc(KE[j]).split()) & V for j in kel]
df = collections.Counter(t for s in pent + kent for t in s)
RV = {t: n for n, t in enumerate(sorted(t for t, c in df.items() if c <= 300))}
pent = [{t for t in s if t in RV} for s in pent]
kent = [{t for t in s if t in RV} for s in kent]


def emat(sets, voc):
    rows = [r for r, s in enumerate(sets) for t in s if t in voc]
    cols = [voc[t] for s in sets for t in s if t in voc]
    return sp.csr_matrix((np.ones(len(rows), np.float32), (rows, cols)), shape=(len(sets), len(voc)))


EP, EK = emat(pent, RV), emat(kent, RV)
hasP = np.array([bool(s) for s in pent])
hasK = np.array([bool(s) for s in kent])

WRDRX = re.compile(r"[A-Za-z][A-Za-z0-9'&.-]*")
SENTRX = re.compile(r"(?<=[.!?:])\s+|\n+")
capn, totn, _wc = collections.Counter(), collections.Counter(), {}


def capstat(text):
    for sent in SENTRX.split(text or ""):
        for k, m in enumerate(WRDRX.finditer(sent)):
            if k == 0:
                continue
            w = m[0]
            if w not in _wc:
                _wc[w] = norm(w).split()
            for t in _wc[w]:
                totn[t] += 1
                capn[t] += w[0].isupper()


for e in P:
    for m in e["markets"]:
        capstat(m.get("question"))
for e in KE:
    capstat(e.get("title"))
    capstat(e.get("sub_title"))
for a in KA.values():
    capstat(a.get("rules"))
RR = {t: n for n, t in enumerate(sorted(t for t in RV if totn[t] and capn[t] >= 0.85 * totn[t]))}
ptxt = [set(pdocs[n].split()) | set(norm(" ".join(m.get("question") or "" for m in P[i]["markets"][:3]) + " " +
                                         (P[i].get("description") or "")[:800]).split())
        for n, i in enumerate(gi)]
ktx2 = [set(kdocs[n].split()) | set(norm(KA.get(KE[j]["event_ticker"], {}).get("rules")).split())
        for n, j in enumerate(kel)]
PR, PT, KR, KT = emat(pent, RR), emat(ptxt, RR), emat(kent, RR), emat(ktx2, RR)
PRn, KRn = np.asarray(PR.sum(1)).ravel(), np.asarray(KR.sum(1)).ravel()
prl = np.array([role_mask(s) for s in pdocs], dtype=np.int64)
krl = np.array([role_mask(s) for s in kdocs], dtype=np.int64)
plg = np.array([league_mask(s) for s in pdocs], dtype=np.int64)
klg = np.array([league_mask(s) for s in kdocs], dtype=np.int64)
BYRX = re.compile(r"\b(by|before|until|end of)\b", re.I)
pby = np.array([bool(BYRX.search(P[i]["title"])) for i in gi])
kby = np.array([bool(BYRX.search((KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or ""))) for j in kel])
pyadj = pby | np.array([bool(SEASRX.search(P[i]["title"])) for i in gi])
kyadj = kby | np.array([bool(SEASRX.search((KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or "")))
                        for j in kel])
prk = np.array([rank(P[i]["title"]) for i in gi])
krk = np.array([rank((KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or "")) for j in kel])
pwk = np.array([week(P[i]["title"]) for i in gi])
kwk = np.array([week((KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or "")) for j in kel])
pdl = np.array([dollars(P[i]["title"]) for i in gi])
kdl = np.array([dollars(KE[j].get("title") or "") for j in kel])
pr1 = np.array([rank1(P[i]["title"]) for i in gi])
kr1 = np.array([rank1((KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or "")) for j in kel])
ppl = np.array([plus(P[i]["title"]) for i in gi])
kpl = np.array([plus(KE[j].get("title") or "") for j in kel])
pr("RR", len(RR), "name-like", sum(1 for t in totn if capn[t] >= 0.85 * totn[t]), round(time.time() - T0, 1))

pday = np.array([poly_day(P[i]) or np.nan for i in gi], dtype=float)
ptm = np.array([tdays(parse_ts(P[i].get("endDate"))) for i in gi])
py = np.array([years(P[i]["title"]) for i in gi], dtype=np.int64)
pm = np.array([months(P[i]["title"]) for i in gi], dtype=np.int64)
pma = np.array([madj(int(v)) for v in pm], dtype=np.int64)
DID = {}
pdist = np.array([DID.setdefault(district(P[i]["title"]), len(DID)) if district(P[i]["title"]) else -1 for i in gi])
pa = np.array([assets(norm(P[i]["title"])) for i in gi], dtype=np.int64)
ktxt = [(KE[j].get("title") or "") + " " + (KE[j].get("sub_title") or "") for j in kel]
kd = kday[kel]
ktm = kt[kel]
ky = np.array([years(s) for s in ktxt], dtype=np.int64)
km = np.array([months(s) for s in ktxt], dtype=np.int64)
kdist = np.array([DID.setdefault(district(s), len(DID)) if district(s) else -1 for s in ktxt])
ka = np.array([assets(kdocs[n]) for n in range(len(kel))], dtype=np.int64)
kcat_ = np.array([KE[j].get("category") or "" for j in kel])
ksport, kwx = kcat_ == "Sports", kcat_ == "Climate and Weather"

G = []
B = 300
for s0 in range(0, len(gi), B):
    s1 = min(s0 + B, len(gi))
    sim = 0.5 * (PW[s0:s1] @ KW.T).toarray() + 0.5 * (PC[s0:s1] @ KC.T).toarray()
    kb = pk[s0:s1][:, None]
    ok = np.where(kb == "sport", ksport[None, :], np.where(kb == "weather", kwx[None, :], ~ksport[None, :]))
    dg = np.abs(pday[s0:s1, None] - kd[None, :])
    ok &= ~(dg > 1)
    pen = np.where(dg == 1, 0.1, 0.0) + np.where(~np.isnan(pday[s0:s1, None]) & np.isnan(kd)[None, :], 0.03, 0.0)
    pyb, kyb = py[s0:s1, None], ky[None, :]
    both = (pyb != 0) & (kyb != 0)
    yal = np.where(pyadj[s0:s1, None] | kyadj[None, :], pyb | (pyb << 1) | (pyb >> 1), pyb)
    ok &= ~(both & ((yal & kyb) == 0))
    rpb, rkb = prk[s0:s1, None], krk[None, :]
    ok &= ~((rpb != 0) & (rkb != 0) & (rpb != rkb))
    ok &= pwk[s0:s1, None] == kwk[None, :]
    r1p, r1k = pr1[s0:s1, None], kr1[None, :]
    ok &= ~((r1p != 0) & (r1k != 0) & (r1p != r1k))
    plp, plk = ppl[s0:s1, None], kpl[None, :]
    ok &= ~((plp != 0) & (plk != 0) & (plp != plk))
    dpb, dkb = pdl[s0:s1, None], kdl[None, :]
    ok &= ~((dpb > 0) & (dkb > 0) & (np.abs(dpb - dkb) > 1e-9 * np.maximum(dpb, dkb)))
    pen += np.where((rpb == 0) != (rkb == 0), 0.1, 0.0)
    pen += np.where(both & ((pyb & kyb) == 0), 0.05, 0.0)
    pmb, kmb = pm[s0:s1, None], km[None, :]
    both = (pmb != 0) & (kmb != 0)
    allow = np.where(pby[s0:s1, None] | kby[None, :], pma[s0:s1, None], pmb)
    ok &= ~(both & ((allow & kmb) == 0))
    pen += np.where(both & ((pmb & kmb) == 0), 0.03, 0.0)
    pdb = pdist[s0:s1, None]
    ok &= ~((pdb >= 0) & (kdist[None, :] >= 0) & (pdb != kdist[None, :]))
    pab = pa[s0:s1, None]
    ok &= ~((pab != 0) & (ka[None, :] != 0) & ((pab & ka[None, :]) == 0))
    ov = (EP[s0:s1] @ EK.T).toarray() > 0
    ok &= ~(hasP[s0:s1, None] & hasK[None, :] & ~ov)
    tg = np.abs(ptm[s0:s1, None] - ktm[None, :])
    ok &= ~(tg > 450)
    pen += np.where(np.isnan(tg), 0.04, 0.08 * np.minimum(np.nan_to_num(tg), 90) / 90)
    rb, rk = prl[s0:s1, None], krl[None, :]
    for grp in (STAGE, SUBJ, KIND, ACT, CHAMB):
        ok &= ~(((rb & grp) != 0) & ((rk & grp) != 0) & ((rb & rk & grp) == 0))
    ok &= ~((rb & MEAS) != (rk & MEAS))
    sb, sk = rb & STAGE & ~2, rk & STAGE & ~2
    pen += np.where((sb == 0) != (sk == 0), 0.08, 0.0)
    lb = plg[s0:s1, None]
    ok &= ~((lb != 0) & (klg[None, :] != 0) & ((lb & klg[None, :]) == 0))
    up = PRn[s0:s1, None] - (PR[s0:s1] @ KT.T).toarray()
    uk = KRn[None, :] - (PT[s0:s1] @ KR.T).toarray()
    unc = (up > 0.5).astype(np.int8) + (uk > 0.5).astype(np.int8)
    pen += 0.15 * unc
    sc = np.where(ok, sim - pen, -1.0)
    top = np.argsort(-sc, axis=1)[:, :2]
    for r in range(s1 - s0):
        a0, a1 = top[r]
        G.append((int(a0), float(sc[r, a0]), float(sim[r, a0]), bool(ov[r, a0]), int(a1), float(sc[r, a1]),
                  None if np.isnan(dg[r, a0]) else int(dg[r, a0]), int(unc[r, a0])))
    pr("block", s1, round(time.time() - T0, 1))

for n, i in enumerate(gi):
    a0, s, sm, o, a1, s2, dgp, u = G[n]
    neither = not hasP[n] and not hasK[a0]
    j = int(kel[a0])
    runner = f"{klabel(int(kel[a1]))} ({s2:.2f})" if s2 >= 0.3 else ""
    if s >= 0.60 and (o or neither) and u == 0:
        done(i, j, "High", round(s, 3), "general", "Strong text match with matching names and dates", runner)
    elif s >= 0.47:
        done(i, j, "Medium", round(s, 3), "general", "Likely match, check wording and dates", runner)
    elif s >= 0.36:
        done(i, j, "Low", round(s, 3), "general", "Possible match, verify", runner)
    else:
        done(i, None, "No Kalshi match", round(max(s, 0), 3), "general",
             "No Kalshi market with compatible names and dates", runner)
    res[i]["_dbg"] = {"sim": round(sm, 3), "ov": o, "u": u, "dg": dgp,
                      "pent": sorted(pent[n])[:6], "kent": sorted(kent[a0])[:6]}

rows = []
for r in res:
    r = dict(r)
    r.pop("_pe", None)
    rows.append(r)
json.dump(rows, open(d + "/all_rows.json", "w", encoding="utf-8"))

pr("TOTAL", len(rows), round(time.time() - T0, 1))
pr("conf", collections.Counter(r["conf"] for r in rows).most_common())
pr("method x conf", sorted(collections.Counter((r["method"], r["conf"]) for r in rows).items()))
pr("cat x conf", sorted(collections.Counter((r["cat"], r["conf"]) for r in rows).items()))
pr("notes", collections.Counter((r["method"], r["note"][:70]) for r in rows).most_common(40))
random.seed(11)
for meth, k in (("general", 30), ("sports", 6), ("crypto_daily", 6), ("weather", 3), ("updown", 2)):
    for cf in ("High", "Medium", "Low", "No Kalshi match"):
        xs = [r for r in rows if r["method"] == meth and r["conf"] == cf]
        for r in random.sample(xs, min(k, len(xs))):
            dbg = r.get("_dbg", {})
            pr(f"S {meth[:6]} {cf[:4]} {r['score']} | {r['cat'][:6]} | {r['ptitle'][:70]} || {r['klabel'][:70]} | {r['note'][:50]} | {dbg}")
