"""Read-only WebSocket recorder. `xv_recorder.py kalshi` records Kalshi orderbook_delta (snapshot +
deltas) for every universe ticker plus the trade feed; `xv_recorder.py polyN` records Polymarket
market-channel events for shard part N. No orders, no order heartbeat, read key only.
Polymarket price_change rows are kept for the YES token only: the NO rows are exact mirrors (price 1-p,
same size, opposite side; verified 1,963,052/1,963,052 on 2026-12-07). Their per-row book hash is not
stored (random, incompressible; size is the absolute level size so replays are idempotent).
Rows are staged as small zstd parquet chunks per category/day/hour; xv_ops.py merge finalizes them."""
import asyncio
import base64
import collections
import datetime as dt
import itertools
import os
import random
import signal
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import pyarrow as pa
import pyarrow.parquet as pq
import websockets

from xv_common import STAGE, STATE, UNIVERSE, dumps, loads, log, now_ms, read_json, write_json

INST = sys.argv[1]
VENUE = "kalshi" if INST == "kalshi" else "polymarket"
PARTS = int(os.environ.get("XV_POLY_PARTS", "4"))
SHARDS = int(os.environ.get("XV_POLY_SHARDS", "48"))
FLUSH_S = int(os.environ.get("XV_FLUSH_S", "30"))
STALL_S = int(os.environ.get("XV_STALL_S", "600"))
KWS = "wss://api.elections.kalshi.com/trade-api/ws/v2"
PWS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
I64, F64, STR, I32 = pa.int64(), pa.float64(), pa.string(), pa.int32()
SCHEMA = pa.schema([("recv_ms", I64), ("rx_seq", I64), ("ts_ms", I64), ("event_type", STR), ("ticker", STR), ("side", STR), ("price", F64),
                    ("size", F64), ("seq", I64), ("clock", I64), ("trade_id", STR), ("data", STR), ("conn", I32)]
                   if VENUE == "kalshi" else
                   [("recv_ms", I64), ("rx_seq", I64), ("ts_ms", I64), ("event_type", STR), ("asset_id", STR), ("market", STR), ("side", STR),
                    ("price", F64), ("size", F64), ("best_bid", F64), ("best_ask", F64), ("hash", STR), ("data", STR),
                    ("conn", I32)])
POP = {"event_type", "asset_id", "market", "timestamp", "hash"}
S = {"inst": INST, "start_ms": now_ms(), "ts_ms": None, "last_rows_ms": None, "rows_total": 0, "rows_by_cat": {},
     "reconnects": 0, "gaps": 0, "ctl_errors": 0, "nonjson": 0, "dropped": 0, "mirror": 0, "flush_errors": 0, "subscribed": 0,
     "conns": {}, "watch": {}}
buf = collections.defaultdict(list)
RX = itertools.count()


class U:
    mtime = 0
    k, p, pm, ps = {}, {}, {}, {}
    wk, wp = {}, {}


def load_universe():
    try:
        m = UNIVERSE.stat().st_mtime
    except FileNotFoundError:
        return False
    u = read_json(UNIVERSE) if m != U.mtime else None
    if not u:
        return False
    U.k, U.p, U.pm, U.mtime = u["kalshi"], u["poly"], u["pmkt"], m
    w = u.get("watch") or {}
    U.wk = {t: f"{g}|kalshi" for t, g in (w.get("wk") or {}).items()}
    U.wp = {c: f"{g}|polymarket" for c, g in (w.get("wp") or {}).items()}
    ps = collections.defaultdict(list)
    for t in U.p:
        ps[zlib.crc32(t.encode()) % SHARDS].append(t)
    U.ps = ps
    return True


def fnum(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def inum(v):
    try:
        return None if v is None or v == "" else int(v)
    except (TypeError, ValueError):
        return None


def put(cat, recv, row):
    buf[(cat, recv // 3_600_000)].append((row[0], next(RX)) + row[1:])


def write_batch(batch, per):
    for key in list(batch):
        cat, hr = key
        rows = batch[key]
        t = dt.datetime.fromtimestamp(hr * 3600, dt.timezone.utc)
        d = STAGE / VENUE / cat / t.strftime("%Y%m%d") / t.strftime("%H")
        d.mkdir(parents=True, exist_ok=True)
        cols = list(zip(*rows))
        tbl = pa.table([pa.array(cols[j], type=SCHEMA.field(j).type) for j in range(len(SCHEMA))], schema=SCHEMA)
        p = d / f"{INST}_{now_ms()}_{os.getpid()}.parquet"
        tmp = p.with_name(p.name + ".tmp")
        pq.write_table(tbl, tmp, compression="zstd", compression_level=3)
        os.replace(tmp, p)
        del batch[key]
        per[cat] += len(rows)


async def flush(loop, ex):
    global buf
    batch, buf = buf, collections.defaultdict(list)
    if batch:
        per = collections.Counter()
        try:
            await loop.run_in_executor(ex, write_batch, batch, per)
        except Exception as e:
            S["flush_errors"] += 1
            log(f"flush error {type(e).__name__}: {str(e)[:200]}; requeued {sum(map(len, batch.values()))} rows")
            for k, rows in batch.items():
                buf[k][:0] = rows
        if per:
            S["rows_total"] += sum(per.values())
            for k, v in per.items():
                S["rows_by_cat"][k] = S["rows_by_cat"].get(k, 0) + v
            S["last_rows_ms"] = now_ms()
    S["ts_ms"] = now_ms()
    S["subscribed"] = sum(c.get("subs", 0) for c in S["conns"].values())
    write_json(STATE / f"status_{INST}.json", S)


async def flusher(loop, ex):
    while True:
        await asyncio.sleep(FLUSH_S)
        await flush(loop, ex)


async def reloader():
    while True:
        await asyncio.sleep(60)
        if load_universe():
            log(f"universe reloaded kalshi {len(U.k)} poly {len(U.p)}")


async def duty(ws, st, c, add, ping):
    n = 0
    while True:
        await asyncio.sleep(10)
        n += 1
        if ping:
            await ws.send("PING")
        now = time.time()
        if now - st["data"] > STALL_S or now - st["rx"] > 90:
            c["last_err"] = f"stall rx {now - st['rx']:.0f}s data {now - st['data']:.0f}s"
            await ws.close()
            return
        if n % 6 == 0:
            await add()


async def run_conn(name, session, cid, delay0):
    await asyncio.sleep(delay0)
    c = S["conns"].setdefault(name, {"state": "init", "reconnects": 0, "subs": 0})
    delay = 1
    while True:
        t0 = time.time()
        try:
            await session(c, cid)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            c["last_err"] = f"{type(e).__name__}: {str(e)[:160]}"
        up = time.time() - t0
        c.update(state="down", since=now_ms(), subs=0)
        c["reconnects"] += 1
        S["reconnects"] += 1
        if up > 120:
            delay = 1
        log(f"{name} down after {up:.0f}s ({c.get('last_err')}); retry in {delay}s")
        await asyncio.sleep(delay + random.random())
        delay = min(60, delay * 2)


def kalshi_headers():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding
    with open(os.environ["KALSHI_PRIVATE_KEY_PATH"], "rb") as fh:
        key = serialization.load_pem_private_key(fh.read(), None)
    ts = str(now_ms())
    msg = (ts + "GET" + "/trade-api/ws/v2").encode()
    sig = key.sign(msg) if isinstance(key, ed25519.Ed25519PrivateKey) else key.sign(
        msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    return {"KALSHI-ACCESS-KEY": os.environ["KALSHI_API_KEY_ID"], "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
            "KALSHI-ACCESS-TIMESTAMP": ts}


async def kalshi_session(c, cid):
    async with websockets.connect(KWS, additional_headers=kalshi_headers(), max_size=None, ping_interval=30, ping_timeout=180,
                                  open_timeout=30, max_queue=4096) as ws:
        subs, sid_ch, last = set(), {}, {}
        ids = itertools.count(1)
        st = {"rx": time.time(), "data": time.time()}

        async def add():
            tk = [t for t in U.k if t not in subs]
            for j in range(0, len(tk), 1000):
                await ws.send(dumps({"id": next(ids), "cmd": "subscribe",
                                     "params": {"channels": ["orderbook_delta"], "market_tickers": tk[j:j + 1000]}}))
                subs.update(tk[j:j + 1000])
            c["subs"] = len(subs)

        await ws.send(dumps({"id": next(ids), "cmd": "subscribe", "params": {"channels": ["trade"]}}))
        await add()
        c.update(state="up", since=now_ms())
        log(f"kalshi up, {len(subs)} tickers")
        task = asyncio.create_task(duty(ws, st, c, add, False))
        try:
            async for raw in ws:
                recv = now_ms()
                st["rx"] = time.time()
                d = loads(raw)
                ty, m = d.get("type"), d.get("msg") or {}
                sid, seq = d.get("sid"), d.get("seq")
                if sid is not None and seq is not None:
                    p = last.get(sid)
                    last[sid] = seq
                    if p is not None and seq != p + 1:
                        S["gaps"] += 1
                        if sid_ch.get(sid) != "trade":
                            raise RuntimeError(f"seq gap sid {sid} {p}->{seq} after {ty}")
                if ty in ("subscribed", "ok", "unsubscribed"):
                    if ty == "subscribed":
                        sid_ch[m.get("sid")] = m.get("channel")
                    continue
                if ty == "error":
                    S["ctl_errors"] += 1
                    log(f"kalshi error {str(m)[:200]}")
                    continue
                tk = m.get("market_ticker")
                cat = U.k.get(tk)
                if cat is None:
                    if ty != "trade":
                        S["dropped"] += 1
                    continue
                st["data"] = time.time()
                w = U.wk.get(tk)
                if w:
                    S["watch"][w] = recv
                if ty == "orderbook_delta":
                    put(cat, recv, (recv, inum(m.get("ts_ms")), ty, tk, m.get("side"), fnum(m.get("price_dollars")),
                                    fnum(m.get("delta_fp")), seq, inum(m.get("clock")), None, None, cid))
                elif ty == "orderbook_snapshot":
                    put(cat, recv, (recv, None, ty, tk, None, None, None, seq, inum(m.get("clock")), None,
                                    dumps({k: v for k, v in m.items() if k != "market_ticker"}), cid))
                elif ty == "trade":
                    put(cat, recv, (recv, inum(m.get("ts_ms")) or (inum(m.get("ts")) or 0) * 1000 or None, ty, tk,
                                    m.get("taker_side"), fnum(m.get("yes_price_dollars")), fnum(m.get("count_fp")), seq,
                                    None, m.get("trade_id"),
                                    dumps({k: v for k, v in m.items() if k not in ("market_ticker", "trade_id")}), cid))
                else:
                    put(cat, recv, (recv, inum(m.get("ts_ms")), ty, tk, None, None, None, seq, inum(m.get("clock")), None,
                                    dumps(m), cid))
        finally:
            task.cancel()


async def poly_session(c, shard):
    while not U.ps.get(shard):
        await asyncio.sleep(30)
    async with websockets.connect(PWS, max_size=None, ping_interval=None, open_timeout=30, max_queue=4096) as ws:
        subs = set()
        st = {"rx": time.time(), "data": time.time()}

        async def add():
            tk = [t for t in U.ps.get(shard, ()) if t not in subs]
            for j in range(0, len(tk), 500):
                if subs:
                    await asyncio.sleep(0.2)
                    await ws.send(dumps({"assets_ids": tk[j:j + 500], "operation": "subscribe"}))
                else:
                    await ws.send(dumps({"assets_ids": tk[j:j + 500], "type": "market"}))
                subs.update(tk[j:j + 500])
            c["subs"] = len(subs)

        task = asyncio.create_task(add())
        c.update(state="up", since=now_ms())
        task2 = asyncio.create_task(duty(ws, st, c, add, True))
        try:
            async for raw in ws:
                recv = now_ms()
                st["rx"] = time.time()
                if raw == "PONG":
                    continue
                try:
                    d = loads(raw)
                except ValueError:
                    S["nonjson"] += 1
                    if S["nonjson"] <= 5:
                        log(f"poly s{shard} non-json frame {str(raw)[:80]!r}")
                    continue
                for x in d if isinstance(d, list) else (d,):
                    if not isinstance(x, dict):
                        continue
                    et, mk, ts = x.get("event_type"), x.get("market"), inum(x.get("timestamp"))
                    if et == "price_change":
                        for p in x.get("price_changes") or ():
                            a = p.get("asset_id")
                            cat = U.p.get(a)
                            if cat is None:
                                S["mirror" if mk in U.pm else "dropped"] += 1
                                continue
                            put(cat, recv, (recv, ts, et, a, mk, p.get("side"), fnum(p.get("price")), fnum(p.get("size")),
                                            fnum(p.get("best_bid")), fnum(p.get("best_ask")), None, None, shard))
                        st["data"] = time.time()
                        w = U.wp.get(mk)
                        if w:
                            S["watch"][w] = recv
                        continue
                    a = x.get("asset_id")
                    cat = U.p.get(a) or U.pm.get(mk)
                    if cat is None:
                        S["dropped"] += 1
                        continue
                    rest = {k: v for k, v in x.items() if k not in POP}
                    if et == "last_trade_price":
                        for k in ("price", "size", "side"):
                            rest.pop(k, None)
                    put(cat, recv, (recv, ts, et, a, mk, x.get("side"), fnum(x.get("price")), fnum(x.get("size")),
                                    fnum(x.get("best_bid")), fnum(x.get("best_ask")),
                                    x.get("hash") or x.get("transaction_hash"), dumps(rest) if rest else None, shard))
                    st["data"] = time.time()
                    w = U.wp.get(mk)
                    if w:
                        S["watch"][w] = recv
        finally:
            task.cancel()
            task2.cancel()


async def main():
    load_universe()
    loop = asyncio.get_running_loop()
    ex = ThreadPoolExecutor(1)
    stop = asyncio.Event()
    for sg in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sg, stop.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    if VENUE == "kalshi":
        conns = [run_conn("kalshi", kalshi_session, 0, 0)]
    else:
        part = int(INST[4:])
        mine = [k for k in range(SHARDS) if k % PARTS == part]
        conns = [run_conn(f"poly_s{k}", poly_session, k, i * 0.5) for i, k in enumerate(mine)]
    log(f"{INST} start: kalshi {len(U.k)} poly {len(U.p)} conns {len(conns)}")
    tasks = [asyncio.create_task(x) for x in conns] + [asyncio.create_task(flusher(loop, ex)),
                                                        asyncio.create_task(reloader())]
    run_s = float(os.environ.get("XV_RUN_S", "0"))
    try:
        await asyncio.wait_for(stop.wait(), run_s or None)
    except (asyncio.TimeoutError, TimeoutError):
        pass
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await flush(loop, ex)
    log(f"{INST} stopped, rows {S['rows_total']}")


if __name__ == "__main__":
    asyncio.run(main())
