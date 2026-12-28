"""Copybot wallet fill recorder (HP). Read-only: public Polymarket Data API and CLOB books, never places an order.
Every 10 s pull the new trades of each wallet in xv_watch.WALLETS plus random_arm_wallets.json, maker and taker fills both (taker_only=false; the
API default hides maker fills). Each wallet has a moving start time, so every poll is a new URL: an unchanged URL is
served from a CDN copy up to 5 min old. The start also stays OVERLAP_S behind the last good poll, so a fill the API
publishes late, or an outage of ours, is caught up instead of lost. A wallet seen for the first time starts at now.
Each new fill goes to DATA/copybot/fills/{day}.jsonl. A fill under 120 s old also gets the CLOB book of its token every
10 s for the next 60 s, in DATA/copybot/books/{day}.jsonl. A further fill on the same token extends that series instead
of starting a second one, so join books to fills on token_id and recv_ms (a closed market has no book: logged and
skipped). Status: STATE/copybot.json, ts_ms = last cycle with at least one wallet answered, lag_s = median seconds from
trade to capture over the last 200 fills (null until 20; fills caught up after a gap in our own polling are left out),
fail = polls missed in a row per wallet. xv_ops check alerts on all three."""
import collections
import datetime as dt
import json
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from xv_common import DATA, STATE, get_json, log, now_ms, read_json, write_json
from xv_watch import WALLETS, wallet_trades

RANDOM = read_json(Path(__file__).with_name("random_arm_wallets.json"))["wallets"]
WALLETS = {**WALLETS, **{n: a for n, a in RANDOM.items() if a not in WALLETS.values()}}
CLOB = "https://clob.polymarket.com"
OUT = DATA / "copybot"
SEEN = STATE / "copybot_seen.json"
FIELDS = ("transaction_hash", "token_id", "side", "size", "price", "timestamp")
OVERLAP_S = 600
LOCK = threading.Lock()
ST = {"fills": 0, "books": 0, "book_errors": 0, "errors": 0}
LAG = collections.deque(maxlen=200)
UNTIL = {}


def append(kind, row):
    p = OUT / kind / f"{dt.datetime.now(dt.timezone.utc):%Y%m%d}.jsonl"
    with LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


def books(fill):
    try:
        book_series(fill)
    except Exception as e:
        ST["book_errors"] += 1
        with LOCK:
            UNTIL.pop(fill["token_id"], None)
        log(f"copybot book {fill['token_id'][:12]} {type(e).__name__}: {str(e)[:120]}")


def book_series(fill):
    tok, t0, off = fill["token_id"], time.time(), 0
    while True:
        time.sleep(max(0, t0 + off - time.time()))
        b = get_json(f"{CLOB}/book?token_id={tok}", tries=2, timeout=10)
        append("books", {"recv_ms": now_ms(), "offset_s": off, "fill_key": fill["key"], "wallet_name": fill["wallet_name"],
                         "token_id": tok, "book_ts": b.get("timestamp"), "hash": b.get("hash"),
                         "bids": b.get("bids"), "asks": b.get("asks")})
        ST["books"] += 1
        off += 10
        with LOCK:
            if t0 + off > UNTIL[tok] + 1:
                del UNTIL[tok]
                return


def want_books(fill):
    with LOCK:
        running = fill["token_id"] in UNTIL
        UNTIL[fill["token_id"]] = time.time() + 60
    if not running:
        threading.Thread(target=books, args=(fill,), daemon=True).start()


def attempt(name, start):
    try:
        return [{**x, "timestamp": int(x["timestamp"])}
                for x in wallet_trades(WALLETS[name], start, tries=1, timeout=10)]
    except Exception as e:
        return e


def record(name, x, key, live):
    fill = {"recv_ms": now_ms(), "key": key, "wallet_name": name, **x}
    append("fills", fill)
    ST["fills"] += 1
    lag = fill["recv_ms"] / 1000 - x["timestamp"]
    if live:
        LAG.append(lag)
    log(f"copybot fill {name} {x.get('side')} {x.get('size')} @ {x.get('price')} {x.get('slug')} lag={lag:.0f}s")
    if lag < 120:
        want_books(fill)


def main():
    st = read_json(SEEN)
    st = st if isinstance(st, dict) else {}
    seen, fail, polled = st.get("seen") or {}, dict.fromkeys(WALLETS, 0), dict.fromkeys(WALLETS, 0)
    start = {n: (st.get("start") or {}).get(n) or int(time.time()) for n in WALLETS}
    with ThreadPoolExecutor(16) as pool:
        while True:
            t0 = time.time()
            for name, got in zip(WALLETS, pool.map(attempt, WALLETS, [start[n] for n in WALLETS])):
                if isinstance(got, Exception):
                    ST["errors"] += 1
                    fail[name] += 1
                    log(f"copybot {name} {type(got).__name__}: {str(got)[:120]}")
                    continue
                live, fail[name], polled[name], had = t0 - polled[name] < 60, 0, t0, len(seen)
                for x in reversed(got):
                    key = "|".join([name] + [str(x.get(f)) for f in FIELDS])
                    if key not in seen and x["timestamp"] >= start[name]:
                        seen[key] = x["timestamp"]
                        record(name, x, key, live)
                if len(seen) > had:
                    write_json(SEEN, {"start": start, "seen": seen})
                start[name] = max(start[name], int(t0) - OVERLAP_S)
            seen = {k: t for k, t in seen.items() if t >= min(start.values())}
            write_json(SEEN, {"start": start, "seen": seen})
            ok = sum(not n for n in fail.values())
            if ok:
                write_json(STATE / "copybot.json", {"ts_ms": now_ms(), "wallets_ok": ok, "wallets": len(WALLETS),
                                                    "lag_s": round(statistics.median(LAG), 1) if len(LAG) >= 20 else None,
                                                    "fail": {n: c for n, c in fail.items() if c}, **ST})
            time.sleep(max(1, 10 - (time.time() - t0)))


if __name__ == "__main__":
    main()
