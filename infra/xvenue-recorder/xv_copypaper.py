import datetime as dt
import hashlib
import json
import math
import re
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from xv_common import DATA, STATE, get_json, log, read_json, slack, write_json
from xv_watch import WALLETS

CLOB = "https://clob.polymarket.com"
GAMMA = "https://gamma-api.polymarket.com"
DATA_API = "https://data-api.polymarket.com/v2"
HERE = Path(__file__).resolve().parent
UTC = dt.timezone.utc

INDEX20 = ("ethanaz", "0xC905", "Parkan312", "digitalnomad85", "ScientificOctopus", "Jumperhq", "WxWxW", "Luck7.7.7",
           "0x7875", "asakku", "reflected9890", "bilbo-b", "Sylas", "Peepothers", "PhilHawesLover", "jgcrm9up97bz",
           "JFJ096", "YourAnimeGirl", "Dannyzz", "meteophilia")
STRICT3 = ("ethanaz", "Parkan312", "YourAnimeGirl")

MAX_AGE_S, MIN_TO_END_S, BAND = 15, 600, (0.05, 0.95)
CHASE, USD, CAPS = 0.015, 25, (("wallet", 500), ("cid", 75), ("event", 150))
TTL_S, MIN_REST_S, FINAL_S, GIVE_UP_S = 300, 5, 90, 3600
QUEUE_SHARE = 0.25
POLL_S, SETTLE_S = 10, 600
HORIZONS = {"m1m": (60, 30), "m5m": (300, 30), "m1h": (3600, 300)}
BENCH_N, TARGET_N = 30, 375
CONTROL = "coinflip"
EPS = 1e-9
MIN_FILL_USD, CANCEL_S, INV_KEEP_S, ADD_SH = 1.0, 2, 30 * 86400, 1
ANCHORS = (("marks", "fill_t"), ("pmarks", "post_t"))
STATS = ("signals", "orders", "fills", "dust", "settled", "unfilled_settled", "m1h_n", "m1h_sh", "m1h_wsum",
         "p1h_n", "p1h_sh", "p1h_wsum")


def rosters():
    rnd = read_json(HERE / "random_arm_wallets.json")["wallets"]
    index20 = {WALLETS[n].lower() for n in INDEX20}
    return {"index20": index20, "strict3": {WALLETS[n].lower() for n in STRICT3},
            "random20": {a.lower() for a in rnd.values()}, CONTROL: index20}


def parse_ts(s):
    if not s:
        return None
    s = re.sub(r"\.\d+", "", str(s).replace("Z", "+00:00"))
    s = re.sub(r"([+-]\d\d)$", r"\1:00", s)
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).timestamp()


def round_down(x, tick):
    return round(math.floor(x / tick + 1e-6) * tick, 6)


def round_up(x, tick):
    return round(math.ceil(x / tick - 1e-6) * tick, 6)


def levels(book, side):
    rows = [(float(x["price"]), float(x["size"])) for x in (book or {}).get(side) or []]
    return sorted(rows, reverse=side == "bids")


def best(book, side):
    rows = levels(book, side)
    return rows[0][0] if rows else None


def bid_price(leader, best_ask, tick):
    b = leader + CHASE if best_ask is None else min(leader + CHASE, best_ask - tick)
    b = round_down(b, tick)
    return None if b < tick - EPS or b > 1 - tick + EPS or (best_ask is not None and b >= best_ask - EPS) else b


def ask_price(leader, best_bid, tick):
    a = leader - CHASE if best_bid is None else max(leader - CHASE, best_bid + tick)
    a = round_up(max(a, tick), tick)
    return None if a > 1 - tick + EPS or (best_bid is not None and a <= best_bid + EPS) else a


def through(side, px, ours):
    return px < ours - EPS if side == "bid" else px > ours + EPS


def print_price(side, token, x):
    hits = "SELL" if side == "bid" else "BUY"
    if str(x["token_id"]) == token:
        return round(float(x["price"]), 4) if x["side"] == hits else None
    return round(1 - float(x["price"]), 4) if x["side"] != hits else None


def credit(q, t):
    total = round(min(q["size"], QUEUE_SHARE * max(q["print_sh"], q["book_sh"])), 4)
    gain = round(total - q["filled"], 4)
    if gain <= 0:
        return 0
    q["filled"] = total
    q["fills"].append([t, gain])
    return gain


def add_prints(q, prints):
    gain = 0
    for x in sorted(prints, key=lambda r: int(r["timestamp"])):
        t = int(x["timestamp"])
        if q["filled"] >= q["size"] or not q["post_t"] + MIN_REST_S <= t <= q["exp_t"]:
            continue
        px = print_price(q["side"], q["token"], x)
        if px is None or not through(q["side"], px, q["price"]):
            continue
        key = "|".join(str(x.get(f)) for f in ("transaction_hash", "token_id", "side", "size", "price", "proxy_wallet", "timestamp"))
        if key in q["keys"]:
            continue
        q["keys"].append(key)
        q["print_sh"] += float(x["size"])
        q["evidence"].append({"src": "print", "t": t, "px": px, "sh": float(x["size"]), "key": key})
        gain += credit(q, t)
    return gain


def add_book(q, book, t):
    if q["filled"] >= q["size"] or not q["post_t"] + MIN_REST_S <= t <= q["exp_t"]:
        return 0
    crossed = [(p, s) for p, s in levels(book, "asks" if q["side"] == "bid" else "bids") if through(q["side"], p, q["price"])]
    shares = sum(s for _, s in crossed)
    if shares <= q["book_sh"]:
        return 0
    q["book_sh"] = shares
    q["evidence"].append({"src": "book", "t": t, "px": crossed[0][0], "sh": shares, "hash": book.get("hash")})
    return credit(q, t)


def maker_fee(m):
    if m.get("feesEnabled") is False:
        return 0.0, "gamma feesEnabled=false"
    fs = m.get("feeSchedule") or {}
    if m.get("feesEnabled") and fs.get("takerOnly") is True:
        return 0.0, f"gamma feeSchedule takerOnly=true rate={fs.get('rate')} rebateRate={fs.get('rebateRate')} not credited"
    return None, "unknown"


def payouts(m):
    if not m or not m.get("closed") or m.get("umaResolutionStatus") in ("proposed", "disputed"):
        return None
    try:
        toks, px = json.loads(m["clobTokenIds"]), [float(p) for p in json.loads(m["outcomePrices"])]
    except (KeyError, TypeError, ValueError):
        return None
    if len(toks) != len(px) or any(p not in (0.0, 0.5, 1.0) for p in px) or abs(sum(px) - 1) > EPS:
        return None
    return dict(zip(map(str, toks), px))


class Engine:
    def __init__(self, data=DATA / "copybot", state=STATE, fetch=get_json, clock=time.time, send=slack, arms=None,
                 pool=None, hot=None):
        self.data, self.paper, self.state = Path(data), Path(data) / "paper", Path(state)
        self.fetch, self.clock, self.send = fetch, clock, send
        self.arms = arms or rosters()
        self.pool = pool or ThreadPoolExecutor(8)
        self.hot = hot or ThreadPoolExecutor(8)
        self.jobs, self.back, self.due = {}, {}, {}
        st = read_json(self.state / "copypaper_state.json", {})
        self.offsets = st.get("offsets")
        self.seen, self.q, self.inv = st.get("seen", {}), st.get("quotes", {}), st.get("inv", {})
        self.stats, self.wstat, self.bench = st.get("stats", {}), st.get("wstat", {}), st.get("bench", {})
        self.summary_day, self.slack_log = st.get("summary_day"), st.get("slack", {})
        self.seed_t = st.get("seed_t", 0)
        if not self.seed_t:
            self.offsets = None
        self.errors, self.dirty = st.get("errors", 0), True

    def error(self, where, e):
        self.errors += 1
        log(f"copypaper {where} {type(e).__name__}: {str(e)[:160]}")

    def stat(self, arm, shadow):
        return self.stats.setdefault(arm + ("_shadow" if shadow else ""), dict.fromkeys(STATS, 0))

    def append(self, name, row):
        self.paper.mkdir(parents=True, exist_ok=True)
        with open(self.paper / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def ledger(self, q):
        self.append(f"ledger_{q['arm']}{'_shadow' if q['shadow'] else ''}.jsonl",
                    {k: v for k, v in q.items() if k not in ("keys", "bbo")})

    def skip(self, arm, x, reason, shadow=False):
        self.append("skips.jsonl", {"t": self.clock(), "arm": arm, "shadow": shadow, "reason": reason,
                                    **{k: x.get(k) for k in ("key", "wallet_name", "proxy_wallet", "side", "price",
                                                             "timestamp", "recv_ms", "slug", "token_id")}})

    def get(self, url):
        return self.fetch(url, tries=2, timeout=5)

    def book(self, token):
        try:
            b = self.get(f"{CLOB}/book?token_id={token}")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            b = None
        return b, self.clock()

    def market(self, cid, closed=False):
        rows = self.get(f"{GAMMA}/markets?condition_ids={cid}" + ("&closed=true" if closed else ""))
        return next((m for m in rows if m.get("conditionId") == cid), None)

    def prints(self, cid, since):
        base = f"{DATA_API}/trades?condition={cid}&taker_only=true&limit=1000&_={int(self.clock() * 1000)}"
        out, cur = [], ""
        for _ in range(10):
            d = self.get(base + (f"&cursor={cur}" if cur else ""))
            out += d["data"]
            cur = d["pagination"].get("next_cursor")
            if not cur or not d["data"] or min(int(r["timestamp"]) for r in d["data"]) < since:
                return out, False
        return out, True

    def tail(self):
        files = sorted((self.data / "fills").glob("*.jsonl"))[-2:]
        if self.offsets is None:
            self.seed_inventory()
            self.offsets = {p.stem: p.stat().st_size for p in files}
            return []
        rows = []
        for p in files:
            off = self.offsets.get(p.stem, 0)
            with open(p, "rb") as f:
                f.seek(off)
                chunk = f.read(1 << 20)
            chunk = chunk[:chunk.rfind(b"\n") + 1]
            self.offsets[p.stem] = off + len(chunk)
            for line in chunk.splitlines():
                try:
                    x = json.loads(line)
                    if x["key"] in self.seen:
                        continue
                    self.seen[x["key"]] = self.clock()
                    x.update(price=float(x["price"]), size=float(x["size"]), timestamp=int(x["timestamp"]),
                             token_id=str(x["token_id"]), proxy_wallet=x["proxy_wallet"].lower())
                    if x["timestamp"] >= self.seed_t:
                        rows.append(x)
                except (ValueError, KeyError, TypeError, AttributeError) as e:
                    self.error("tail", e)
        self.offsets = {p.stem: self.offsets[p.stem] for p in files}
        return rows

    def positions(self, wallet):
        out, cur = [], ""
        for _ in range(50):
            d = self.fetch(f"{DATA_API}/positions?user={wallet}&limit=1000" + (f"&cursor={cur}" if cur else ""),
                           tries=3, timeout=20)
            out += d["data"]
            cur = d["pagination"].get("next_cursor")
            if not cur:
                return out
        raise RuntimeError(f"over 50 pages of positions for {wallet}")

    def seed_inventory(self):
        t, wallets = self.clock(), sorted(set().union(*self.arms.values()))
        got = [f.result() for f in [self.pool.submit(self.positions, w) for w in wallets]]
        self.inv = {f"{w}|{x['token_id']}": [float(x["current_size"]), t] for w, rows in zip(wallets, got)
                    for x in rows if x.get("status") == "OPEN" and float(x["current_size"]) > 0}
        self.seed_t = t
        self.append("run_meta.jsonl", {"t": t, "seed_t": t, "wallets": len(wallets), "positions": len(self.inv)})
        log(f"copypaper seeded leader inventory from open positions of {len(wallets)} wallets: {len(self.inv)} positions")

    def open_shares(self, q):
        return (q["size"] if q["status"] == "resting" else q["filled"]) - q["exited"]

    def entries(self, **match):
        return [q for q in self.q.values() if q["kind"] == "entry" and all(q[k] == v for k, v in match.items())]

    def holds(self, **match):
        return [q for q in self.entries(**match) if q["status"] in ("resting", "held")]

    def resting(self, kind, arm, shadow, token):
        now = self.clock()
        return any(q["kind"] == kind and q["status"] == "resting" and q["exp_t"] > now and q["arm"] == arm
                   and q["shadow"] == shadow and q["token"] == token for q in self.q.values())

    def exposure(self, arm, shadow, field, value):
        return sum(self.open_shares(q) * q["price"] for q in self.entries(arm=arm, shadow=shadow, **{field: value}))

    def leader_inventory(self, rows):
        out, sells = [], {}
        for x in rows:
            k = f"{x['proxy_wallet']}|{x['token_id']}"
            inv = self.inv.get(k, [None])[0]
            have = inv or 0.0
            x["leader_inv"] = inv
            if x["side"] == "BUY":
                self.inv[k] = [have + x["size"], x["timestamp"]]
                sells.pop(k, None)
                out.append(x)
                continue
            self.inv[k] = [max(0.0, have - x["size"]), x["timestamp"]]
            frac = 1.0 if have <= x["size"] + EPS else x["size"] / have
            first = sells.get(k)
            if first:
                first["frac"] = 1 - (1 - first["frac"]) * (1 - frac)
                first["merged"] += 1
                continue
            x.update(frac=frac, merged=1)
            sells[k] = out.append(x) or x
        return out

    def signals(self, rows):
        todo = []
        for x in self.leader_inventory(rows):
            try:
                for arm, roster in self.arms.items():
                    if x["proxy_wallet"] not in roster:
                        continue
                    if x["side"] == "BUY":
                        shadow = f"{arm}|{x['proxy_wallet']}" in self.bench
                        self.stat(arm, shadow)["signals"] += 1
                        if self.clock() - x["timestamp"] > MAX_AGE_S:
                            self.skip(arm, x, "stale", shadow)
                        elif not BAND[0] <= x["price"] <= BAND[1]:
                            self.skip(arm, x, "price_band", shadow)
                        elif (x["leader_inv"] or 0) > ADD_SH:
                            self.skip(arm, x, "leader_add", shadow)
                        else:
                            todo.append((arm, x))
                    elif x["side"] == "SELL" and (
                            self.holds(arm=arm, wallet=x["proxy_wallet"], **self.holding(arm, x))
                            or any(a == arm and y["proxy_wallet"] == x["proxy_wallet"]
                                   and (y["condition_id"] == x["condition_id"] if arm == CONTROL
                                        else y["token_id"] == x["token_id"]) for a, y in todo)):
                        todo.append((arm, x))
            except Exception as e:
                self.error("signal", e)
        if not todo:
            return
        cids = {x["condition_id"] for _, x in todo}
        toks = {x["token_id"] for _, x in todo}
        metas = {c: self.hot.submit(self.market, c) for c in cids}
        books = {t: self.hot.submit(self.book, t) for t in toks}
        for arm, x in todo:
            try:
                m = metas[x["condition_id"]].result()
                for y, got in self.variants(arm, x, m, books[x["token_id"]].result()):
                    (self.buy if y["side"] == "BUY" else self.sell)(arm, y, m, *got)
            except Exception as e:
                self.error(f"signal {x.get('slug')}", e)
                self.skip(arm, x, f"error_{type(e).__name__}")

    def holding(self, arm, x):
        return {"cid": x["condition_id"]} if arm == CONTROL else {"token": x["token_id"]}

    def variants(self, arm, x, m, quoted):
        if arm != CONTROL or not m:
            return [(x, quoted)]
        other = next(str(t) for t in json.loads(m["clobTokenIds"]) if str(t) != x["token_id"])
        flip = {**x, "key": x["key"] + "|flip", "token_id": other, "price": round(1 - x["price"], 6), "outcome": None}
        if x["side"] == "BUY":
            picks = [flip if hashlib.sha256(x["key"].encode()).digest()[0] & 1 else x]
        else:
            picks = [y for y in (x, flip)
                     if self.holds(arm=arm, wallet=x["proxy_wallet"], token=y["token_id"])]
        return [(y, quoted if y is x else self.book(y["token_id"])) for y in picks]

    def expiry(self, m, now):
        start, end = parse_ts(m.get("gameStartTime")), parse_ts(m.get("endDate"))
        if not m.get("acceptingOrders") or m.get("closed"):
            return None, "market_closed"
        if start is None and end is not None and 0 <= end - now < MIN_TO_END_S:
            return None, "resolves_within_10m"
        exp = now + TTL_S
        if start is not None and now < start:
            exp = min(exp, start)
        return (exp, None) if exp - now > MIN_REST_S else (None, "game_starting")

    def quote(self, kind, arm, shadow, x, m, book, now, exp, price, size):
        fee, note = maker_fee(m)
        return {"id": f"{kind}|{arm}|{x['key']}", "kind": kind, "side": "bid" if kind == "entry" else "ask", "arm": arm,
                "shadow": shadow, "status": "resting", "wallet": x["proxy_wallet"], "wallet_name": x.get("wallet_name"),
                "token": x["token_id"], "cid": x["condition_id"], "event": x.get("event_slug") or x["condition_id"],
                "slug": x.get("slug"), "outcome": x.get("outcome"),
                "leader": {k: x.get(k) for k in ("key", "side", "price", "size", "timestamp", "recv_ms", "leader_inv",
                                                 "frac", "merged")},
                "age_s": round(now - x["timestamp"], 2), "post_t": now, "exp_t": exp, "price": price, "size": size,
                "tick": float(book["tick_size"]), "past_end_date": (parse_ts(m.get("endDate")) or now) < now,
                "game_start": m.get("gameStartTime"), "fee_rate_maker": fee, "fee_note": note,
                "params": {"queue_share": QUEUE_SHARE, "min_rest_s": MIN_REST_S, "ttl_s": TTL_S, "chase": CHASE},
                "book_at_post": {"ts": book.get("timestamp"), "hash": book.get("hash"), "bids": levels(book, "bids")[:5],
                                 "asks": levels(book, "asks")[:5]},
                "queue_ahead": sum(s for p, s in levels(book, "bids" if kind == "entry" else "asks")
                                   if (p >= price - EPS if kind == "entry" else p <= price + EPS)),
                "filled": 0, "fills": [], "print_sh": 0, "book_sh": 0, "evidence": [], "keys": [],
                "cancel": None, "swept": False, "truncated": False}

    def buy(self, arm, x, m, book, t):
        shadow = f"{arm}|{x['proxy_wallet']}" in self.bench
        now = self.clock()
        if now - x["timestamp"] > MAX_AGE_S:
            return self.skip(arm, x, "stale", shadow)
        if not m:
            return self.skip(arm, x, "market_closed", shadow)
        exp, why = self.expiry(m, now)
        if why:
            return self.skip(arm, x, why, shadow)
        if not book:
            return self.skip(arm, x, "no_book", shadow)
        tick = float(book["tick_size"])
        b = bid_price(x["price"], best(book, "asks"), tick)
        if b is None:
            return self.skip(arm, x, "would_cross", shadow)
        if not BAND[0] - EPS <= b <= BAND[1] + EPS:
            return self.skip(arm, x, "bid_price_band", shadow)
        size = math.floor(USD / b * 100) / 100
        if size < float(book.get("min_order_size") or 0):
            return self.skip(arm, x, "below_min_size", shadow)
        if self.resting("entry", arm, shadow, x["token_id"]):
            return self.skip(arm, x, "duplicate_resting", shadow)
        if any(q["token"] != x["token_id"] and self.open_shares(q) > EPS
               for q in self.holds(arm=arm, shadow=shadow, cid=x["condition_id"])):
            return self.skip(arm, x, "netting", shadow)
        ids = {"wallet": x["proxy_wallet"], "cid": x["condition_id"], "event": x.get("event_slug") or x["condition_id"]}
        for field, cap in CAPS:
            if self.exposure(arm, shadow, field, ids[field]) + size * b > cap + EPS:
                return self.skip(arm, x, f"cap_{field}", shadow)
        q = self.quote("entry", arm, shadow, x, m, book, now, exp, b, size)
        q.update(exited=0, exit_usd=0, fill_t=None, counted=False, marks={}, pmarks={}, bbo=[], payout=None)
        self.q[q["id"]] = q
        self.stat(arm, shadow)["orders"] += 1

    def sell(self, arm, x, m, book, t):
        mine = self.holds(arm=arm, wallet=x["proxy_wallet"], token=x["token_id"])
        live = [q for q in mine if q["status"] == "resting"]
        if live:
            try:
                got, cut = self.prints(x["condition_id"], min(q["post_t"] for q in live))
                for q in live:
                    self.apply_fill(q, add_prints, got)
            except Exception as e:
                self.error(f"cancel prints {x.get('slug')}", e)
            for q in live:
                q["exp_t"], q["cancel"] = min(q["exp_t"], self.clock() + CANCEL_S), "leader_sold"
        for shadow in (False, True):
            held = [q for q in mine if q["shadow"] == shadow and q["filled"] - q["exited"] > EPS]
            if not held:
                continue
            now = self.clock()
            exp, why = self.expiry(m, now) if m else (None, "market_closed")
            if why == "resolves_within_10m":
                exp, why = now + TTL_S, None
            if why or not book:
                self.skip(arm, x, "exit_" + (why or "no_book"), shadow)
                continue
            a = ask_price(x["price"], best(book, "bids"), float(book["tick_size"]))
            if a is None:
                self.skip(arm, x, "exit_would_cross", shadow)
                continue
            ids, low = {p["id"] for p in held}, float(book.get("min_order_size") or 0)
            free = sum(p["filled"] - p["exited"] for p in held) - sum(
                e["size"] - e["filled"] for e in self.q.values()
                if e["kind"] == "exit" and e["status"] == "resting" and ids & set(e["parents"]))
            size = round(min(free, max(x["frac"] * free, low)), 4)
            if free <= EPS:
                self.skip(arm, x, "exit_resting", shadow)
                continue
            if size < low - EPS:
                self.skip(arm, x, "exit_below_min_size", shadow)
                continue
            q = self.quote("exit", arm, shadow, x, m, book, now, exp, a, size)
            q["parents"] = [p["id"] for p in sorted(held, key=lambda p: p["post_t"])]
            self.q[q["id"]] = q

    def apply_fill(self, q, how, *args):
        first = not q["fills"]
        gain = how(q, *args)
        if not gain:
            return
        self.dirty = True
        if q["kind"] == "entry":
            if first:
                q["fill_t"] = q["fills"][0][0]
            if not q["counted"] and q["filled"] * q["price"] >= MIN_FILL_USD - EPS:
                q["counted"] = True
                self.stat(q["arm"], q["shadow"])["fills"] += 1
            return
        for pid in q["parents"]:
            p = self.q.get(pid)
            take = min(gain, p["filled"] - p["exited"]) if p else 0
            if take > 0:
                p["exited"] = round(p["exited"] + take, 4)
                p["exit_usd"] += take * q["price"]
                gain -= take

    def submit(self, key, every, fn, apply):
        now = self.clock()
        if key in self.jobs or now < max(self.due.get(key, 0), self.back.get(key, (0, 0))[1]):
            return
        self.due[key] = now + every
        self.jobs[key] = (self.pool.submit(fn), apply)

    def reap(self):
        for key, (fut, apply) in list(self.jobs.items()):
            if not fut.done():
                continue
            del self.jobs[key]
            try:
                apply(fut.result())
                self.back.pop(key, None)
            except Exception as e:
                fails = self.back.get(key, (0, 0))[0] + 1
                self.back[key] = (fails, self.clock() + min(300, 5 * 2 ** min(fails - 1, 6)))
                self.error(f"{key[0]} {key[1][:14]}", e)

    def want_book(self, token):
        self.submit(("book", token), POLL_S, lambda: self.book(token), lambda got: self.on_book(token, *got))

    def on_book(self, token, book, t):
        for q in list(self.q.values()):
            if q["token"] != token:
                continue
            if book and q["status"] == "resting":
                self.apply_fill(q, add_book, book, t)
            if q["kind"] != "entry":
                continue
            if book:
                q["bbo"] = (q["bbo"] + [[t, best(book, "bids") or 0.0]])[-60:]
                continue
            for key, anchor in ANCHORS:
                for h, (dur, tol) in HORIZONS.items():
                    if q[anchor] is not None and h not in q[key] and q[anchor] + dur <= t <= q[anchor] + dur + tol:
                        q[key][h] = {"src": "book_closed", "t": t, "bid": None}

    def want_prints(self, cid, quotes):
        t0 = self.clock()
        since = min(q["post_t"] for q in quotes)

        def apply(got):
            rows, cut = got
            for q in quotes:
                if q["id"] not in self.q:
                    continue
                self.apply_fill(q, add_prints, rows)
                q["truncated"] = q["truncated"] or cut
                q["swept"] = q["swept"] or t0 >= q["exp_t"] + FINAL_S

        self.submit(("prints", cid), POLL_S, lambda: self.prints(cid, since), apply)

    def watch(self):
        now, by_cid = self.clock(), {}
        for q in self.q.values():
            if q["status"] == "resting":
                by_cid.setdefault(q["cid"], []).append(q)
                if now <= q["exp_t"]:
                    self.want_book(q["token"])
        for cid, quotes in by_cid.items():
            self.want_prints(cid, quotes)

    def finalize(self):
        now = self.clock()
        for q in sorted(self.q.values(), key=lambda q: q["kind"] != "exit"):
            if q["status"] != "resting":
                continue
            gave_up = now > q["exp_t"] + GIVE_UP_S
            if not (q["filled"] >= q["size"] - EPS or q["swept"] or gave_up):
                continue
            q["sweep_failed"] = gave_up and not q["swept"]
            self.dirty = True
            if q["kind"] == "entry":
                q["status"] = "held" if q["filled"] > 0 else "unfilled"
                if q["filled"] > 0 and not q["counted"]:
                    self.stat(q["arm"], q["shadow"])["dust"] += 1
                continue
            q["status"] = "done" if q["filled"] > 0 else "no_fill"
            self.ledger(q)
            del self.q[q["id"]]

    def set_mark(self, q, key, h, mark):
        q[key][h] = mark
        self.dirty = True
        if mark.get("bid") is None:
            return
        mark["markout"] = round(mark["bid"] - q["price"], 6)
        if h != "m1h":
            return
        s, p = self.stat(q["arm"], q["shadow"]), "p" if key == "pmarks" else "m"
        if key == "marks" and not q["counted"]:
            return
        sh = q["size"] if key == "pmarks" else q["filled"]
        s[p + "1h_n"] += 1
        s[p + "1h_sh"] += sh
        s[p + "1h_wsum"] += mark["markout"] * sh

    def marks(self):
        now = self.clock()
        for q in self.entries():
            for key, anchor in ANCHORS:
                if q[anchor] is None:
                    continue
                for h, (dur, tol) in HORIZONS.items():
                    due, m = q[anchor] + dur, q[key].get(h)
                    if m or now < due:
                        continue
                    hit = next(((t, b) for t, b in q["bbo"] if due <= t <= due + tol), None)
                    if hit:
                        self.set_mark(q, key, h, {"src": "book", "t": hit[0], "bid": hit[1]})
                    elif now <= due + tol:
                        self.want_book(q["token"])
                    elif ("book", q["token"]) not in self.jobs:
                        self.set_mark(q, key, h, {"src": "missed", "t": now, "bid": None})

    def close_marks(self, q, key, t0, p, closed_t, now):
        for h, (dur, tol) in HORIZONS.items():
            due, old = t0 + dur, q[key].get(h)
            if old and old["src"] != "book_closed":
                continue
            hit = next(((t, b) for t, b in q["bbo"] if due <= t <= due + tol), None)
            if old or due >= closed_t:
                self.set_mark(q, key, h, {"src": "settlement", "t": closed_t, "bid": p})
            elif hit:
                self.set_mark(q, key, h, {"src": "book", "t": hit[0], "bid": hit[1]})
            else:
                self.set_mark(q, key, h, {"src": "missed", "t": now, "bid": None})

    def settle(self):
        for cid in {q["cid"] for q in self.entries() if q["status"] in ("held", "unfilled")}:
            self.submit(("settle", cid), SETTLE_S, lambda c=cid: self.market(c, closed=True),
                        lambda m, c=cid: self.on_market(c, m))

    def on_market(self, cid, m):
        pay = payouts(m)
        if not pay:
            return
        now = self.clock()
        closed_t = parse_ts(m.get("closedTime")) or now
        for q in [q for q in self.entries(cid=cid) if q["status"] in ("held", "unfilled")]:
            if any(e["kind"] == "exit" and q["id"] in e["parents"] for e in self.q.values()):
                self.due[("settle", cid)] = now + 60
                continue
            p = pay[q["token"]]
            for key, anchor in ANCHORS:
                if q[anchor] is not None:
                    self.close_marks(q, key, q[anchor], p, closed_t, now)
            gross = q["exit_usd"] + (q["filled"] - q["exited"]) * p - q["filled"] * q["price"]
            fee = q["fee_rate_maker"]
            q.update(status="settled" if q["status"] == "held" else "settled_unfilled", payout=p, settled_t=now,
                     closed_t=closed_t, outcome_prices=m.get("outcomePrices"), mark_settlement=round(p - q["price"], 6),
                     pnl_gross=round(gross, 6), pnl_net=None if fee is None else round(gross, 6))
            s = self.stat(q["arm"], q["shadow"])
            if q["status"] == "settled_unfilled":
                s["unfilled_settled"] += 1
            elif q["counted"]:
                s["settled"] += 1
                self.bench_check(q)
            self.ledger(q)
            del self.q[q["id"]]
            self.dirty = True

    def bench_check(self, q):
        mark = q["marks"]["m1h"].get("markout")
        if q["arm"] == CONTROL or q["shadow"] or mark is None:
            return
        key = f"{q['arm']}|{q['wallet']}"
        n, total, sh = self.wstat.get(key, (0, 0.0, 0.0))
        n, total, sh = n + 1, total + mark * q["filled"], sh + q["filled"]
        self.wstat[key] = [n, total, sh]
        if key not in self.bench and n >= BENCH_N and total < 0:
            self.bench[key] = {"t": self.clock(), "n": n, "mean_m1h": total / sh}
            log(f"copypaper bench {key} n={n} mean_m1h={total / sh:.4f}")

    def summary_text(self):
        counts, concentration = {}, []
        try:
            import xv_copyreport
            counts, concentration = xv_copyreport.summary_parts(self.paper, self.arms, self.clock())
        except Exception as e:
            self.error("summary concentration", e)
        short = any(counts.get(a, 0) < TARGET_N for a in self.arms)
        lines = [f"Copy paper test daily summary{' (PRELIMINARY)' if short else ''}. Simulation only, no orders placed."]
        for arm in self.arms:
            s = self.stat(arm, False)
            tag = "PRELIMINARY " if counts.get(arm, 0) < TARGET_N else ""
            rate = f"{100 * s['fills'] / s['orders']:.0f}%" if s["orders"] else "n/a"
            mark = f"{100 * s['m1h_wsum'] / s['m1h_sh']:+.2f}c/share" if s["m1h_sh"] else "n/a"
            post = f"{100 * s['p1h_wsum'] / s['p1h_sh']:+.2f}c/share" if s["p1h_sh"] else "n/a"
            lines.append(f"• {tag}{arm}: signals {s['signals']}, orders {s['orders']}, fills {s['fills']} (dust {s['dust']}), "
                         f"fill rate {rate}, settled {counts.get(arm, 'n/a')} of {TARGET_N} needed, 1h touch markout on fills {mark} "
                         f"(n={s['m1h_n']}), 1h from post on all orders {post} (n={s['p1h_n']}), "
                         f"benched wallets {sum(k.startswith(arm + '|') for k in self.bench)}")
        if "random20" in self.arms and "index20" in self.arms:
            n = len(self.arms["random20"] & self.arms["index20"])
            lines.append(f"random20 is one random draw that shares {n} wallets with index20: a labeled comparison, "
                         "not a significance test.")
        return "\n".join(lines + concentration)

    def summary(self):
        now = dt.datetime.fromtimestamp(self.clock(), UTC)
        day = now.date().isoformat()
        if now.hour < 13 or self.summary_day == day or self.clock() < self.due.get("slack", 0):
            return
        ok = self.send(self.summary_text())
        self.due["slack"] = self.clock() + 600
        self.slack_log["ok" if ok else "fail"] = self.clock()
        self.slack_log["fail_streak"] = 0 if ok else self.slack_log.get("fail_streak", 0) + 1
        if ok:
            self.summary_day = day
        self.dirty = True
        log(f"copypaper summary delivered={str(ok).lower()}")

    def save(self):
        now = self.clock()
        if not self.dirty and now < self.due.get("save", 0):
            return
        self.due["save"], self.dirty = now + POLL_S, False
        self.seen = {k: t for k, t in self.seen.items() if t > now - 3 * 86400}
        self.inv = {k: v for k, v in self.inv.items() if v[1] > now - INV_KEEP_S}
        write_json(self.state / "copypaper_state.json",
                   {"offsets": self.offsets, "seen": self.seen, "quotes": self.q, "inv": self.inv, "stats": self.stats,
                    "wstat": self.wstat,
                    "bench": self.bench, "summary_day": self.summary_day, "slack": self.slack_log, "errors": self.errors,
                    "seed_t": self.seed_t})
        total = {k: sum(self.stat(a, False)[k] for a in self.arms) for k in ("signals", "orders", "fills")}
        write_json(self.state / "copypaper.json",
                   {"ts_ms": int(now * 1000), **total, "settled": {a: self.stat(a, False)["settled"] for a in self.arms},
                    "open": len(self.q), "errors": self.errors, "slack": self.slack_log})

    def step(self):
        rows = self.tail()
        if rows:
            self.signals(rows)
            self.dirty = True
        self.reap()
        self.marks()
        self.watch()
        self.reap()
        self.finalize()
        self.settle()
        self.summary()
        self.save()


def run_meta(engine):
    engine.append("run_meta.jsonl", {
        "t": engine.clock(), "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "arms": {a: sorted(w) for a, w in engine.arms.items()}, "seed_t": engine.seed_t,
        "resumed": engine.offsets is not None,
        "params": {"max_age_s": MAX_AGE_S, "min_to_end_s": MIN_TO_END_S, "band": BAND, "chase": CHASE, "usd": USD,
                   "caps": dict(CAPS), "ttl_s": TTL_S, "min_rest_s": MIN_REST_S, "final_s": FINAL_S,
                   "give_up_s": GIVE_UP_S, "queue_share": QUEUE_SHARE, "bench_n": BENCH_N, "target_n": TARGET_N,
                   "min_fill_usd": MIN_FILL_USD, "add_sh": ADD_SH}})


def main():
    engine = Engine()
    run_meta(engine)
    log("copypaper start " + " ".join(f"{a}={len(w)}" for a, w in engine.arms.items()))
    while True:
        try:
            engine.step()
        except Exception as e:
            engine.error("step", e)
            time.sleep(5)
        time.sleep(0.5)


if __name__ == "__main__":
    main()
