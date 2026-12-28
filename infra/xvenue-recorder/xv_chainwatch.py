"""Chain fill listener (HP). Read-only: a public Polygon node over websocket, never signs or sends a transaction.
Subscribes to CTF Exchange V2 logs whose topic 2 (the order maker) is a followed wallet: OrderFilled (every fill of
the wallet's own order, maker or taker) and OrdersMatched (the wallet was the taker). Layout checked 2026-12-28 against
recorded Data API fills: data = side (0 BUY, 1 SELL), token id, maker amount, taker amount, fee, 6 decimals; a BUY pays
the maker amount in pUSD for the taker amount in shares. A taker fill emits both events with the same amounts, so count
fills on event=filled only; matched marks the taker role. Each event goes to DATA/copybot/chain/{day}.jsonl with recv_ms
and block_ts, so chain detection delay is measured, not assumed. After a reconnect eth_getLogs fills the missed blocks
(rows marked live=false, left out of the delay numbers; dedupe downstream on tx and log_index). Every 60 s the poll
recorder's fills are joined on tx hash: lead_s = median seconds the chain saw a fill before the poll did.
Status: STATE/chainwatch.json."""
import asyncio
import collections
import datetime as dt
import json
import statistics
import time

import websockets

from xv_common import DATA, STATE, log, now_ms, post, read_json, write_json
from xv_watch import WALLETS

WSS = ("wss://polygon-bor-rpc.publicnode.com", "wss://polygon.drpc.org")
HTTP = "https://polygon-bor-rpc.publicnode.com"
EXCHANGE = "0xe3333700cA9d93003F00f0F71f8515005F6c00Aa"
FILLED = "0xd543adfd945773f1a62f74f0ee55a5e3b9b1a28262980ba90b1a89f2ea84d8ee"
MATCHED = "0x174b3811690657c217184f89418266767c87e4805d09680c39fc9c031c0cab7c"
OUT = DATA / "copybot"
CURSOR = STATE / "chainwatch_cursor.json"
BACKFILL_MAX, CHUNK = 5000, 500
ST = {"events": 0, "backfilled": 0, "reconnects": 0, "errors": 0}
LAG, LEAD = collections.deque(maxlen=200), collections.deque(maxlen=200)
HEADS, CHAIN, OFFS, SEEN = {}, {}, {}, collections.OrderedDict()


def rpc(method, params):
    r = post(HTTP, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, {})
    if "error" in r:
        raise RuntimeError(str(r["error"])[:200])
    return r["result"]


def append(row):
    p = OUT / "chain" / f"{dt.datetime.now(dt.timezone.utc):%Y%m%d}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def record(lg, names, live):
    key = f"{lg['transactionHash']}|{int(lg['logIndex'], 16)}"
    if key in SEEN or lg.get("removed"):
        return
    SEEN[key] = 1
    while len(SEEN) > 20000:
        SEEN.popitem(last=False)
    d = [int(lg["data"][2 + 64 * i:66 + 64 * i], 16) for i in range(4)]
    shares, usdc = (d[3], d[2]) if d[0] == 0 else (d[2], d[3])
    filled = lg["topics"][0] == FILLED
    n, recv = int(lg["blockNumber"], 16), now_ms()
    bts = int(lg["blockTimestamp"], 16) if lg.get("blockTimestamp") else HEADS.get(n)
    append({"recv_ms": recv, "block": n, "block_ts": bts, "tx": lg["transactionHash"], "log_index": int(lg["logIndex"], 16),
            "event": "filled" if filled else "matched", "wallet_name": names[lg["topics"][2].lower()],
            "side": "BUY" if d[0] == 0 else "SELL", "token_id": str(d[1]), "shares": shares / 1e6, "usdc": usdc / 1e6,
            "price": round(usdc / shares, 6) if shares else None,
            "fee": int(lg["data"][258:322], 16) / 1e6 if filled else None, "live": live})
    ST["events"] += 1
    if not live:
        ST["backfilled"] += 1
        return
    if bts:
        LAG.append(recv / 1000 - bts)
    CHAIN.setdefault(lg["transactionHash"].lower(), recv)


def fetch_missed(start, names):
    head = int(rpc("eth_blockNumber", []), 16)
    start = max(start, head - BACKFILL_MAX)
    logs, times = [], {}
    for a in range(start, head + 1, CHUNK):
        logs += rpc("eth_getLogs", [{"address": EXCHANGE, "fromBlock": hex(a), "toBlock": hex(min(head, a + CHUNK - 1)),
                                     "topics": [[FILLED, MATCHED], None, list(names)]}])
    for lg in logs:
        if not lg.get("blockTimestamp"):
            n = lg["blockNumber"]
            times.setdefault(n, rpc("eth_getBlockByNumber", [n, False])["timestamp"])
            lg["blockTimestamp"] = times[n]
    return logs


def join_poll():
    now = dt.datetime.now(dt.timezone.utc)
    days = [f"{d:%Y%m%d}.jsonl" for d in (now - dt.timedelta(days=1), now)]
    for name in days:
        p = OUT / "fills" / name
        if not p.exists():
            continue
        with open(p, "rb") as f:
            f.seek(OFFS.get(name, 0))
            data = f.read()
        end = data.rfind(b"\n") + 1
        OFFS[name] = OFFS.get(name, 0) + end
        for line in data[:end].splitlines():
            r = json.loads(line)
            t = CHAIN.get(r["key"].split("|")[1].lower())
            if t:
                LEAD.append((r["recv_ms"] - t) / 1000)
    for name in [k for k in OFFS if k not in days]:
        del OFFS[name]
    cut = now_ms() - 3 * 3600 * 1000
    for tx in [k for k, t in CHAIN.items() if t < cut]:
        del CHAIN[tx]


def status(st):
    join_poll()
    med = lambda q: round(statistics.median(q), 2) if len(q) >= 20 else None
    write_json(STATE / "chainwatch.json", {"ts_ms": now_ms(), **st, "lag_s": med(LAG), "lead_s": med(LEAD),
                                           "lead_n": len(LEAD), **ST})
    write_json(CURSOR, {"last_block": st.get("last_block")})


async def listen(url, names, st):
    async with websockets.connect(url, max_size=2 ** 22, open_timeout=15, ping_interval=20) as ws:
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))
        await ws.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "eth_subscribe",
                                  "params": ["logs", {"address": EXCHANGE, "topics": [[FILLED, MATCHED], None, list(names)]}]}))
        st["url"], subs, last = url, {}, 0
        if st.get("last_block"):
            for lg in await asyncio.to_thread(fetch_missed, st["last_block"] - 3, names):
                record(lg, names, False)
        while True:
            m = json.loads(await asyncio.wait_for(ws.recv(), 30))
            if "id" in m:
                if m.get("error"):
                    raise RuntimeError(str(m["error"])[:200])
                subs[m["result"]] = m["id"]
            elif subs.get(m["params"]["subscription"]) == 1:
                n = int(m["params"]["result"]["number"], 16)
                HEADS[n], st["last_block"] = int(m["params"]["result"]["timestamp"], 16), n
                for k in [k for k in HEADS if k < n - 300]:
                    del HEADS[k]
            else:
                record(m["params"]["result"], names, True)
            if time.time() - last >= 60:
                last = time.time()
                status(st)


def main():
    names = {"0x" + "0" * 24 + a.lower()[2:]: n for n, a in WALLETS.items()}
    st = {"wallets": len(names), "last_block": (read_json(CURSOR) or {}).get("last_block")}
    fails, i = 0, 0
    while True:
        t0 = time.time()
        try:
            asyncio.run(listen(WSS[i % len(WSS)], names, st))
        except Exception as e:
            ST["errors"] += 1
            log(f"chainwatch {WSS[i % len(WSS)]} {type(e).__name__}: {str(e)[:160]}")
        ST["reconnects"] += 1
        fails = 1 if time.time() - t0 > 300 else fails + 1
        i += 1
        time.sleep(min(60, 2 ** fails))


if __name__ == "__main__":
    main()
