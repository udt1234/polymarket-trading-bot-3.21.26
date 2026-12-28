import os, json, gzip, time, urllib.request, urllib.error, threading
from pathlib import Path
RAW = Path(os.environ.get("XV_SPORTS_RAW") or Path(__file__).resolve().parents[2] / "_DataMetricPulls" / "canonical" / "_raw_imports" / "xvenue_sports")
RAW.mkdir(parents=True, exist_ok=True)
KALSHI ="https://api.elections.kalshi.com/trade-api/v2"
GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
_lock = threading.Lock()
_last = {}


def get_json(url, rate=8.0, tries=12):
    host = url.split("/")[2]
    for i in range(tries):
        with _lock:
            now = time.time()
            w = _last.get(host, 0) + 1.0 / rate - now
            if w > 0:
                time.sleep(w)
            _last[host] = time.time()
        r = urllib.request.Request(url, headers={"Accept-Encoding": "gzip", "User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=40) as f:
                b = f.read()
                if f.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return json.loads(b)
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                b = gzip.decompress(b)
            except Exception:
                pass
            if e.code == 429 or e.code >= 500:
                time.sleep(min(8, 0.5 + i))
                continue
            return {"_http": e.code, "_body": b[:300].decode("utf-8", "ignore")}
        except Exception:
            time.sleep(min(8, 0.5 + i))
    return {"_http": -1, "_body": "retries exhausted"}
