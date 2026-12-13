"""Tier 1 cross-venue price-gap scanner (HP). Read-only: public prices only, never places an order.
Every 60 s: reload the arb pairs from the universe (built by xv_discover), price both venues, and look at both legs:
  K_YES + P_NO   (buy Kalshi YES, buy the Polymarket token that wins when that outcome loses)
  P_YES + K_NO
Screen: 1 - cost - unrounded fees >= 1c. Confirm on the Kalshi orderbook: depth c >= 10 contracts on both venues and
net >= 1c per contract with Kalshi's rounded-up fee on c contracts. Confirmed gaps go to DATA/_ops/gaps.jsonl and ping
Slack + Telegram (30 min dedupe per market and leg, max 10 pings per hour). Pairs whose mids differ by more than 25c
are skipped as a likely mapping or stale-quote problem. Polymarket fee = rate * (p(1-p))^exponent from the market's
feeSchedule (formula UNVERIFIED). NFL: a tie pays Kalshi No on both sides but Polymarket 50/50, so the hedge is imperfect.
Status: STATE/gaps.json, ts_ms = last successful cycle (xv_ops check alerts when it goes 5+ min stale)."""
import json
import math
import time

from xv_common import DATA, KREST, STATE, UNIVERSE, alert, get_json, log, now_ms, post, read_json, write_json

CLOB = "https://clob.polymarket.com"
MIN_NET, MIN_C, BAND = 0.01, 10, 0.25
DEDUPE_MS, CAP_H, LOOP_S = 1_800_000, 10, 60
OUT = DATA / "_ops" / "gaps.jsonl"
SENT = STATE / "gaps_sent.json"


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def kfee(p, c, m):
    return math.ceil(round(0.07 * m * c * p * (1 - p) * 100, 6)) / 100


def pfee(p, f):
    return f["rate"] * (p * (1 - p)) ** f["exp"]


def kalshi_quotes(series):
    q = {}
    for s in series:
        for m in get_json(f"{KREST}/markets?series_ticker={s}&status=open&limit=1000", tries=3).get("markets") or []:
            q[m["ticker"]] = {k: num(m.get(f"{k}_dollars")) for k in ("yes_bid", "yes_ask", "no_bid", "no_ask")}
    return q


def poly_books(tokens):
    b = {}
    tokens = sorted(tokens)
    for i in range(0, len(tokens), 50):
        for x in post(f"{CLOB}/books", [{"token_id": t} for t in tokens[i:i + 50]], {"User-Agent": "xvenue-gaps/1.0"}):
            bids = [(num(o["price"]), num(o["size"])) for o in x.get("bids") or []]
            asks = [(num(o["price"]), num(o["size"])) for o in x.get("asks") or []]
            b[x["asset_id"]] = {"bid": max(bids, default=(0, 0)), "ask": min(asks, default=(0, 0))}
    return b


def kalshi_ask(ticker, side):
    ob = get_json(f"{KREST}/markets/{ticker}/orderbook", tries=3).get("orderbook_fp") or {}
    other = ob.get("no_dollars" if side == "yes" else "yes_dollars") or []
    if not other:
        return 0, 0
    p, s = other[-1]
    return round(1 - num(p), 4), num(s)


def scan(arb, sent, hour):
    kq = kalshi_quotes(sorted({a["g"] for a in arb}))
    pb = poly_books({t for a in arb for t in (a["py"], a["pn"])})
    st = {"pairs": len(arb), "priced": 0, "candidates": 0, "confirmed": 0, "pings": 0}
    for a in arb:
        k, y, n = kq.get(a["k"]), pb.get(a["py"]), pb.get(a["pn"])
        if not k or not y or not n or not (0 < k["yes_bid"] < k["yes_ask"] < 1) or not (0 < y["bid"][0] < y["ask"][0] < 1):
            continue
        st["priced"] += 1
        if abs((k["yes_bid"] + k["yes_ask"]) / 2 - (y["bid"][0] + y["ask"][0]) / 2) > BAND:
            continue
        for leg, kside, ka, pbook, pname in (("K_YES+P_NO", "yes", k["yes_ask"], n, a["on"]),
                                             ("P_YES+K_NO", "no", k["no_ask"], y, a["oy"])):
            pa, ps = pbook["ask"]
            if not (0 < ka < 1 and 0 < pa < 1):
                continue
            if 1 - ka - pa - 0.07 * a["km"] * ka * (1 - ka) - pfee(pa, a["pf"]) < MIN_NET:
                continue
            st["candidates"] += 1
            ka2, ks = kalshi_ask(a["k"], kside)
            c = math.floor(min(ks, ps))
            if not ka2 or c < MIN_C:
                continue
            net = 1 - ka2 - pa - kfee(ka2, c, a["km"]) / c - pfee(pa, a["pf"])
            if net < MIN_NET:
                continue
            st["confirmed"] += 1
            row = {"ts_ms": now_ms(), "g": a["g"], "kt": a["kt"], "k": a["k"], "slug": a["slug"], "leg": leg,
                   "kalshi_ask": ka2, "kalshi_size": ks, "poly_ask": pa, "poly_size": ps, "contracts": c,
                   "net_per_contract": round(net, 4), "poly_outcome": pname}
            with open(OUT, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            key, now = f"{a['k']}|{leg}", now_ms()
            hour[:] = [t for t in hour if now - t < 3_600_000]
            if now - sent.get(key, 0) < DEDUPE_MS or len(hour) >= CAP_H:
                continue
            kbuy = f"Kalshi {kside.upper()} on {a['k']} at {ka2:.2f}"
            pbuy = f"Polymarket '{pname}' at {pa:.2f}"
            note = "\nNFL caveat: a tie pays Kalshi No on both sides but Polymarket 50/50." if a["g"] == "KXNFLGAME" else ""
            dlv = alert(f"xvenue GAP (read-only, no orders placed): {a['g']}\nBuy {kbuy} + {pbuy}\n"
                        f"Net {net * 100:.1f}c per contract after fees on {c} contracts (${net * c:.2f})\n"
                        f"Polymarket: https://polymarket.com/event/{a['slug']}\nPoly fee formula UNVERIFIED.{note}")
            sent[key] = now
            hour.append(now)
            st["pings"] += 1
            log(f"gap ping {key} net={net:.4f} c={c} delivered={dlv}")
    return st


def main():
    d = read_json(SENT, {})
    sent, hour, errs = d.get("sent") or {}, d.get("hour") or [], 0
    while True:
        t0 = time.time()
        try:
            arb = (read_json(UNIVERSE, {}).get("watch") or {}).get("arb") or []
            st = scan(arb, sent, hour)
            write_json(STATE / "gaps.json", {"ts_ms": now_ms(), "cycle_s": round(time.time() - t0, 1), "errors": errs, **st})
            sent = {k: v for k, v in sent.items() if now_ms() - v < DEDUPE_MS}
            write_json(SENT, {"sent": sent, "hour": hour})
        except Exception as e:
            errs += 1
            log(f"gaps cycle failed {type(e).__name__}: {str(e)[:200]}")
        time.sleep(max(1, LOOP_S - (time.time() - t0)))


if __name__ == "__main__":
    main()
