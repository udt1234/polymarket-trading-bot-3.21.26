import gzip
import json
import os
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

APP = Path(os.environ.get("XV_APP", "/srv/polymarket/xvenue-recorder"))
DATA = Path(os.environ.get("XV_DATA", "/srv/polymarket/PolyMarket_Bot/_DataMetricPulls/l2_history/xvenue"))
STATE = APP / "state"
STAGE = APP / "stage"
WORK = APP / "work"
UNIVERSE = STATE / "universe.json"
GAMMA = "https://gamma-api.polymarket.com"
KREST = "https://api.elections.kalshi.com/trade-api/v2"
VENUES = ("kalshi", "polymarket")
CATS = ("Sports", "Esports", "Crypto", "Weather", "Mentions", "Economy", "Fed", "Finance", "Tech", "Science",
        "Culture", "Elections", "Politics", "Geopolitics", "World", "Business")
REC = "Market data recorder (HP laptop)"
PLAIN = {"KXFEDDECISION": "Fed rate decision", "KXNBAGAME": "NBA games", "KXNHLGAME": "NHL games",
         "KXNFLGAME": "NFL games", "KXEPLGAME": "Premier League soccer", "KXSERIEAGAME": "Serie A soccer",
         "KXNCAAMBGAME": "men's college basketball", "KXLALIGAGAME": "La Liga soccer", "KXNCAAFGAME": "college football",
         "KXBUNDESLIGAGAME": "Bundesliga soccer", "KXLIGUE1GAME": "Ligue 1 soccer", "KXATPMATCH": "men's tennis (ATP)",
         "KXWTAMATCH": "women's tennis (WTA)", "KXUCLGAME": "Champions League soccer",
         "KXUELGAME": "Europa League soccer", "KXUFCFIGHT": "UFC fights", "KXTRUMPMENTION": "what Trump will say",
         "KXCPI": "US inflation (CPI)", "KXU3": "US unemployment rate", "KXRATECUTCOUNT": "number of Fed rate cuts",
         "KXNETFLIXRANKSHOW": "top Netflix show", "bond": "near-certain markets", "copybot": "copied wallets' markets",
         "temperature": "temperature markets", "mention": "mention markets"}

try:
    import orjson

    loads = orjson.loads

    def dumps(o):
        return orjson.dumps(o).decode()
except ImportError:
    loads = json.loads

    def dumps(o):
        return json.dumps(o, separators=(",", ":"))


def now_ms():
    return int(time.time() * 1000)


def et(ms):
    t = datetime.fromtimestamp(ms / 1000, ZoneInfo("America/New_York"))
    return f"{t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M} {'AM' if t.hour < 12 else 'PM'} ET"


def bullets(lines):
    return "\n".join(f"• {x}" for x in lines)


def log(msg):
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {msg}", flush=True)


def get_json(url, tries=6, timeout=60):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "Accept": "application/json",
                                                       "User-Agent": "xvenue-recorder/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return json.loads(b)
        except urllib.error.HTTPError as e:
            if e.code not in (408, 425, 429, 500, 502, 503, 504) or i == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, OSError):
            if i == tries - 1:
                raise
        time.sleep(min(60, 2 ** i + random.random()))


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def poly_cat(e):
    tags = {t.get("label") for t in e.get("tags") or []}
    return next((k for k in CATS if k in tags), "Other")


def post(url, payload, headers):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json; charset=utf-8", **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def slack(text):
    token, user = os.environ.get("SLACK_BOT_TOKEN"), os.environ.get("SLACK_DM_USER")
    if not token or not user:
        return False
    try:
        auth = {"Authorization": f"Bearer {token}"}
        ch = post("https://slack.com/api/conversations.open", {"users": user}, auth)["channel"]["id"]
        return bool(post("https://slack.com/api/chat.postMessage", {"channel": ch, "text": text}, auth).get("ok"))
    except Exception as e:
        log(f"slack error {type(e).__name__}")
        return False


def telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    try:
        return bool(post(f"https://api.telegram.org/bot{token}/sendMessage", {"chat_id": chat, "text": text}, {}).get("ok"))
    except Exception as e:
        log(f"telegram error {type(e).__name__}")
        return False


def alert(text):
    delivered = {"slack": slack(text), "telegram": telegram(text)}
    log(f"alert slack delivered={str(delivered['slack']).lower()} telegram delivered={str(delivered['telegram']).lower()}")
    (DATA / "_ops").mkdir(parents=True, exist_ok=True)
    with open(DATA / "_ops" / "alerts.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text,
                            "delivered": delivered}) + "\n")
    return delivered
