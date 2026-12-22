"""Tier 1 cross-venue price-gap scanner (HP). Read-only: public prices only, never places an order.
Every 60 s: reload the arb pairs from the universe (built by xv_discover), price both venues, and look at both legs:
  K_YES + P_NO   (buy Kalshi YES, buy the Polymarket token that wins when that outcome loses)
  P_YES + K_NO
Screen: 1 - cost - unrounded fees >= 1c. Confirm on the Kalshi orderbook: depth c >= 10 contracts on both venues and
net >= 1c per contract with Kalshi's rounded-up fee on c contracts. Confirmed gaps go to DATA/_ops/gaps.jsonl and ping
Slack + Telegram only when worth acting on: profit >= $5 total, settles within 30 days, Kalshi between 3c and 97c (not
decided), and the gap still holds on a fresh re-check of both books. The same market and leg pings again only after
24 h or when total profit doubles. Max 10 pings per hour. Pairs whose mids differ by more than 25c are skipped as a
likely mapping or stale-quote problem. Pairs whose Kalshi YES team name matches the Polymarket NO outcome better than
the YES outcome are skipped (logged once) as a likely wrong-team pairing. Polymarket fee = rate * (p(1-p))^exponent from the market's
feeSchedule (formula UNVERIFIED). NFL: a tie pays Kalshi No on both sides but Polymarket 50/50, so the hedge is imperfect.
Status: STATE/gaps.json, ts_ms = last successful cycle (xv_ops check alerts when it goes 5+ min stale)."""
import json
import math
import time
from datetime import datetime, timezone

from xv_common import DATA, KREST, PLAIN, STATE, UNIVERSE, alert, get_json, log, now_ms, post, read_json, write_json
from xv_watch import near

CLOB = "https://clob.polymarket.com"
MIN_NET, MIN_C, BAND = 0.01, 10, 0.25
REPING_MS, CAP_H, LOOP_S = 86_400_000, 10, 60
MIN_USD, MAX_LOCK_D, LIVE_LO, LIVE_HI = 5.0, 30, 0.03, 0.97
OUT = DATA / "_ops" / "gaps.jsonl"
SENT = STATE / "gaps_sent.json"
MISMATCH = set()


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
            q[m["ticker"]].update(title=m.get("title") or "", side=m.get("yes_sub_title") or "", rule=m.get("rules_primary") or "",
                                  exp=m.get("expected_expiration_time") or m.get("close_time") or "")
    return q


def cents(p):
    return f"{p * 100:.1f}".rstrip("0").rstrip(".") + "¢"


def poly_side(name):
    for s in (" Yes", " No"):
        if name.endswith(s):
            return f'"{name[:-len(s)]}" {s.strip().upper()}'
    return f'"{name}"'


def lock_days(iso):
    return (datetime.fromisoformat(iso.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days if iso else 0


def settle(iso):
    if not iso:
        return "an unknown date"
    t, d = datetime.fromisoformat(iso.replace("Z", "+00:00")), lock_days(iso)
    return f"{t:%b} {t.day}, {t.year} ({'today' if d < 1 else 'tomorrow' if d == 1 else f'in {d} days'})"


def gap_text(a, k, kside, ka, pa, pname, net, c):
    rule, cut = k["rule"], ", then the market resolves to Yes"
    rule = f"Kalshi YES wins if {rule[3:rule.index(cut)]}." if rule.startswith("If ") and cut in rule else f"Kalshi rule: {rule}"
    note = ("\nNFL note: if the game ends in a tie, Kalshi pays NO on both teams but Polymarket pays 50¢ each, "
            "so this hedge is not perfect." if a["g"] == "KXNFLGAME" else "")
    return (f"💰 Price gap: Kalshi and Polymarket disagree (alert only, nothing was bought)\n"
            f"{PLAIN.get(a['g'], a['g'])}: {k['title']}\n{rule[:300]}\n\n"
            f"The trade: buy opposite sides on each site. Exactly one side pays $1.\n"
            f"1. Kalshi: buy {kside.upper()} at {cents(ka)}\n"
            f"2. Polymarket: buy {poly_side(pname)} at {cents(pa)}\n"
            f"Cost {cents(ka + pa)} plus about {cents(1 - ka - pa - net)} fees. Payout $1.\n"
            f"Profit: {cents(net)} per pair. Available at these prices: {c} pairs, about ${net * c:.2f} total.\n"
            f"Money tied up until {settle(k['exp'])}.\n"
            f"Kalshi: https://kalshi.com/markets/{a['g'].lower()}/{a['kt'].lower()}\n"
            f"Polymarket: https://polymarket.com/event/{a['slug']}\n"
            f"Before trading: prices move in seconds, and the Polymarket fee is an estimate.{note}")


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


def recheck(a, kside, tok):
    ka, ks = kalshi_ask(a["k"], kside)
    pa, ps = poly_books({tok}).get(tok, {"ask": (0, 0)})["ask"]
    c = math.floor(min(ks, ps))
    if not ka or not pa or c < MIN_C:
        return None
    return ka, pa, c, 1 - ka - pa - kfee(ka, c, a["km"]) / c - pfee(pa, a["pf"])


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
        if near(k["side"], a["on"]) > near(k["side"], a["oy"]):
            if a["k"] not in MISMATCH:
                MISMATCH.add(a["k"])
                log(f"gap skip {a['k']} team mismatch: Kalshi YES {k['side']!r} vs Poly YES {a['oy']!r} / NO {a['on']!r}")
            continue
        for leg, kside, ka, pbook, pname, tok in (("K_YES+P_NO", "yes", k["yes_ask"], n, a["on"], a["pn"]),
                                                  ("P_YES+K_NO", "no", k["no_ask"], y, a["oy"], a["py"])):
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
            key, now, mid = f"{a['k']}|{leg}", now_ms(), (k["yes_bid"] + k["yes_ask"]) / 2
            last = sent.get(key)
            hour[:] = [t for t in hour if now - t < 3_600_000]
            if (net * c < MIN_USD or lock_days(k["exp"]) > MAX_LOCK_D or not LIVE_LO < mid < LIVE_HI
                    or len(hour) >= CAP_H or last and now - last["ms"] < REPING_MS and net * c < 2 * last["usd"]):
                continue
            r = recheck(a, kside, tok)
            if not r or r[3] < MIN_NET or r[3] * r[2] < MIN_USD:
                log(f"gap {key} gone on re-check {r}")
                continue
            ka2, pa, c, net = r
            dlv = alert(gap_text(a, k, kside, ka2, pa, pname, net, c))
            sent[key] = {"ms": now, "usd": round(net * c, 2)}
            hour.append(now)
            st["pings"] += 1
            log(f"gap ping {key} net={net:.4f} c={c} delivered={dlv}")
    return st


def main():
    d = read_json(SENT, {})
    sent, hour, errs = {k: v for k, v in (d.get("sent") or {}).items() if isinstance(v, dict)}, d.get("hour") or [], 0
    while True:
        t0 = time.time()
        try:
            arb = (read_json(UNIVERSE, {}).get("watch") or {}).get("arb") or []
            st = scan(arb, sent, hour)
            write_json(STATE / "gaps.json", {"ts_ms": now_ms(), "cycle_s": round(time.time() - t0, 1), "errors": errs, **st})
            sent = {k: v for k, v in sent.items() if now_ms() - v["ms"] < REPING_MS}
            write_json(SENT, {"sent": sent, "hour": hour})
        except Exception as e:
            errs += 1
            log(f"gaps cycle failed {type(e).__name__}: {str(e)[:200]}")
        time.sleep(max(1, LOOP_S - (time.time() - t0)))


if __name__ == "__main__":
    main()
