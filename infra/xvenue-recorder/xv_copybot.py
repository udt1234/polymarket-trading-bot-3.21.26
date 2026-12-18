"""Copybot wallet fill recorder (HP). Read-only: public Polymarket Data API and CLOB books, never places an order.
Every 10 s pull the latest 50 trades of each wallet in xv_watch.WALLETS. Each new fill goes to
DATA/copybot/fills/{day}.jsonl. A fill under 120 s old also gets the CLOB book for its token at 0, 10, ..., 60 s after
we saw it, in DATA/copybot/books/{day}.jsonl (a closed market has no book: logged and skipped). First run seeds the
seen set per wallet without recording, so a restart never replays history. Status: STATE/copybot.json, ts_ms = last cycle with
at least one wallet answered (xv_ops check alerts when it goes 5+ min stale)."""
import datetime as dt
import json
import threading
import time

from xv_common import DATA, STATE, get_json, log, now_ms, read_json, write_json
from xv_watch import DATA_API, WALLETS

CLOB = "https://clob.polymarket.com"
OUT = DATA / "copybot"
SEEN = STATE / "copybot_seen.json"
FIELDS = ("transaction_hash", "token_id", "side", "size", "price", "timestamp")
LOCK = threading.Lock()
ST = {"fills": 0, "books": 0, "book_errors": 0, "errors": 0}


def append(kind, row):
    p = OUT / kind / f"{dt.datetime.now(dt.timezone.utc):%Y%m%d}.jsonl"
    with LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")


def books(fill):
    t0 = time.time()
    for off in range(0, 61, 10):
        time.sleep(max(0, t0 + off - time.time()))
        try:
            b = get_json(f"{CLOB}/book?token_id={fill['token_id']}", tries=2)
        except Exception as e:
            ST["book_errors"] += 1
            return log(f"copybot book {fill['token_id'][:12]} {type(e).__name__}: {str(e)[:120]}")
        append("books", {"recv_ms": now_ms(), "offset_s": off, "fill_key": fill["key"], "wallet_name": fill["wallet_name"],
                         "token_id": fill["token_id"], "book_ts": b.get("timestamp"), "hash": b.get("hash"),
                         "bids": b.get("bids"), "asks": b.get("asks")})
        ST["books"] += 1


def main():
    seen = read_json(SEEN)
    fresh, seen, seeded = seen is None, list(seen or []), set()
    ss = set(seen)
    while True:
        t0, ok, new = time.time(), 0, False
        for name, w in WALLETS.items():
            try:
                d = get_json(f"{DATA_API}/trades?user={w}&limit=50", tries=2)
            except Exception as e:
                ST["errors"] += 1
                log(f"copybot {name} {type(e).__name__}: {str(e)[:120]}")
                continue
            ok += 1
            seed = fresh and name not in seeded
            seeded.add(name)
            for x in reversed((d.get("data") if isinstance(d, dict) else d) or []):
                key = "|".join(str(x.get(f)) for f in FIELDS)
                if key in ss:
                    continue
                ss.add(key)
                seen.append(key)
                new = True
                if seed:
                    continue
                fill = {"recv_ms": now_ms(), "key": key, "wallet_name": name, **x}
                append("fills", fill)
                ST["fills"] += 1
                log(f"copybot fill {name} {x.get('side')} {x.get('size')} @ {x.get('price')} {x.get('slug')}")
                if now_ms() - float(x.get("timestamp") or 0) * 1000 < 120_000:
                    threading.Thread(target=books, args=(fill,), daemon=True).start()
        if new:
            seen = seen[-5000:]
            ss = set(seen)
            write_json(SEEN, seen)
        if ok:
            write_json(STATE / "copybot.json", {"ts_ms": now_ms(), "wallets_ok": ok, "wallets": len(WALLETS), **ST})
        time.sleep(max(1, 10 - (time.time() - t0)))


if __name__ == "__main__":
    main()
