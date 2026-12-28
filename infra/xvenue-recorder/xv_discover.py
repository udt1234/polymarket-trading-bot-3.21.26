"""Hourly discovery: pull both venues' open markets, re-run the matcher once per UTC day, and write
the recording universe (state/universe.json), the day's pair snapshot (_pairs/) and per-market
metadata (_meta/). Universe = SUPERSET: every open market in a matched Kalshi series, and every open
market of a Polymarket event whose seriesSlug is matched (plus the matched events themselves)."""
import collections
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import xv_watch
from xv_common import (DATA, GAMMA, KREST, STATE, UNIVERSE, WORK, dumps, get_json, loads, log, now_ms, poly_cat,
                       read_json, write_json)

HERE = Path(__file__).resolve().parent
EV_KEYS = ("id", "slug", "title", "description", "endDate", "startDate", "startTime", "eventDate", "tags", "seriesSlug",
           "gameId", "negRisk", "parentEventId", "resolutionSource", "category", "closed", "active")
MK_KEYS = ("id", "question", "conditionId", "slug", "clobTokenIds", "outcomes", "groupItemTitle", "description", "endDate",
           "startDate", "gameStartTime", "eventStartTime", "closed", "active", "acceptingOrders", "enableOrderBook", "negRisk",
           "negRiskMarketID", "feesEnabled", "feeType", "feeSchedule", "makerBaseFee", "takerBaseFee",
           "orderPriceMinTickSize", "orderMinSize", "sportsMarketType", "resolutionSource", "rewardsMinSize",
           "rewardsMaxSpread", "clobRewards", "line", "gameId", "teamAID", "teamBID")
PX_KEYS = ("bestBid", "bestAsk", "lastTradePrice", "outcomePrices", "volume24hr")
MK_KEYS += PX_KEYS
MIN_KEEP = float(os.environ.get("XV_MIN_KEEP", "0.5"))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def trim(e):
    out = {k: e[k] for k in EV_KEYS if k in e}
    out["tags"] = [{"label": t.get("label"), "slug": t.get("slug")} for t in e.get("tags") or []]
    out["teams"] = [{k: t.get(k) for k in ("name", "alias", "abbreviation")} for t in e.get("teams") or []]
    out["markets"] = [{k: m[k] for k in MK_KEYS if k in m and (k != "description" or i < 3 or not m.get("closed"))}
                      for i, m in enumerate(e.get("markets") or [])]
    return out


def write_match_events(path, pe):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("[")
        for n, e in enumerate(pe):
            ms = [m if i < 3 else {k: v for k, v in m.items() if k != "description"} for i, m in enumerate(e["markets"])]
            f.write(("," if n else "") + json.dumps({**e, "markets": ms}))
        f.write("]")
    os.replace(tmp, path)


def poly_events():
    def url(a, b, off, lim):
        return f"{GAMMA}/events?limit={lim}&offset={off}&closed=false&end_date_min={iso(a)}&end_date_max={iso(b)}"

    def slices(a, b, out):
        r = get_json(url(a, b, 1999, 1))
        if isinstance(r, list) and r and (b - a) > dt.timedelta(minutes=5):
            m = a + (b - a) / 2
            slices(a, m, out)
            slices(m, b, out)
        else:
            out.append((a, b))

    def pull(w):
        ev = []
        for off in range(0, 2000, 100):
            r = get_json(url(*w, off, 100))
            if not isinstance(r, list) or not r:
                break
            ev += [trim(e) for e in r]
            if len(r) < 100:
                break
        return ev

    sl = []
    slices(dt.datetime(2000, 1, 1), dt.datetime(2100, 1, 1), sl)
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(pull, sl))
    return list({e["id"]: e for p in res for e in p}.values())


def kalshi_pages(path, key, limit, conv=None):
    out, cur = [], ""
    while True:
        r = get_json(f"{KREST}{path}{'&' if '?' in path else '?'}limit={limit}" + (f"&cursor={cur}" if cur else ""))
        items = r.get(key) or []
        out += [conv(m) for m in items] if conv else items
        cur = r.get("cursor")
        if not cur or not items:
            return out


def kalshi_agg(kmk):
    agg = {}
    for m in map(loads, kmk):
        a = agg.setdefault(m["event_ticker"], {"n": 0, "close_min": None, "close_max": None, "exp": None, "rules": None,
                                               "ticker": m["ticker"]})
        a["n"] += 1
        c = m.get("close_time")
        if c:
            a["close_min"] = min(a["close_min"] or c, c)
            a["close_max"] = max(a["close_max"] or c, c)
        e = m.get("expected_expiration_time") or m.get("expiration_time")
        if e and not a["exp"]:
            a["exp"] = e
        if not a["rules"]:
            a["rules"] = (m.get("rules_primary") or "")[:700]
    return agg


def run_matcher(day, pe, kev, kmk, series):
    d = WORK / "match"
    d.mkdir(parents=True, exist_ok=True)
    write_match_events(d / "poly_open_events.json", pe)
    for name, obj in (("kalshi_open_events", kev), ("kalshi_open_markets_agg", kalshi_agg(kmk)), ("kalshi_all_series", series)):
        write_json(d / f"{name}.json", obj)
    t = time.time()
    subprocess.run([sys.executable, str(HERE / "match_v2.py"), str(d)], check=True, timeout=3600)
    rows = json.loads((d / "all_rows.json").read_text(encoding="utf-8"))
    keep = ("cat", "purl", "ptitle", "pend", "kt", "kurl", "klabel", "kcat", "kclose", "conf", "score", "method", "note")
    pairs = [{k: r.get(k) for k in keep} for r in rows if r.get("conf") != "No Kalshi match"]
    write_json(DATA / "_pairs" / f"{day}.json", {"day": day, "built_ms": now_ms(), "events_scanned": len(rows),
                                                 "pairs": pairs})
    log(f"matcher {len(rows)} rows, {len(pairs)} pairs, {time.time() - t:.0f}s")


def latest_pairs():
    files = sorted((DATA / "_pairs").glob("*.json"))
    if not files:
        raise SystemExit("no pair snapshot")
    return files[-1].stem, json.loads(files[-1].read_text(encoding="utf-8"))["pairs"]


def num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def txt(v):
    return None if v is None else (v if isinstance(v, str) else json.dumps(v, sort_keys=True))


def write_meta(venue, day, rows, key):
    if not rows:
        return 0
    for r in rows:
        r["meta_hash"] = hashlib.sha1(json.dumps({k: v for k, v in r.items() if k not in ("snap_ms", "raw")},
                                                 sort_keys=True).encode()).hexdigest()
    path = DATA / "_meta" / venue / f"{day}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = pq.read_table(path) if path.exists() else None
    seen = set(zip(old.column(key).to_pylist(), old.column("meta_hash").to_pylist())) if old is not None else set()
    new = [r for r in rows if (r[key], r["meta_hash"]) not in seen]
    if not new:
        return 0
    cols = list(new[0])
    t = pa.table({c: [r[c] for r in new] for c in cols})
    if old is not None:
        t = pa.concat_tables([old, t.select(old.column_names)], promote_options="permissive")
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(t, tmp, compression="zstd")
    os.replace(tmp, path)
    return len(new)


def main():
    t0, dry = time.time(), "--dry" in sys.argv
    st = read_json(STATE / "discover.json", {})
    try:
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
        pe = poly_events()
        series = get_json(f"{KREST}/series").get("series") or []
        kev = kalshi_pages("/events?status=open", "events", 200)
        kmk = kalshi_pages("/markets?status=open&mve_filter=exclude", "markets", 1000, dumps)
        log(f"pulled poly events {len(pe)}, kalshi series {len(series)} events {len(kev)} markets {len(kmk)}")
        if not dry and (not (DATA / "_pairs" / f"{day}.json").exists() or "--rematch" in sys.argv):
            try:
                run_matcher(day, pe, kev, kmk, series)
            except Exception as e:
                log(f"matcher failed, keeping last pair snapshot: {e!r}")
                st["matcher_error"] = repr(e)[:300]
        pday, pairs = latest_pairs()

        ev_ser = {e["event_ticker"]: e.get("series_ticker") for e in kev}
        ser = {s["ticker"]: s for s in series}
        pairs = [r for r in pairs if xv_watch.keep_pair(r, ev_ser, ser)]
        cnt = collections.defaultdict(collections.Counter)
        for r in pairs:
            cnt[xv_watch.series_of(r, ev_ser)][r["cat"]] += 1
        kser = {s: c.most_common(1)[0][0] for s, c in cnt.items()}
        for s, w in xv_watch.WATCH.items():
            kser.setdefault(s, w[3])
        kalshi, kmeta, snap, wk, kev_mk = {}, [], now_ms(), {}, collections.defaultdict(dict)
        for raw in kmk:
            m = loads(raw)
            s = ev_ser.get(m["event_ticker"]) or m["event_ticker"].split("-")[0]
            if s not in kser:
                continue
            kalshi[m["ticker"]] = kser[s]
            if s in xv_watch.WATCH:
                wk[m["ticker"]] = s
                if xv_watch.WATCH[s][2]:
                    kev_mk[m["event_ticker"]][m["ticker"]] = m.get("yes_sub_title") or ""
            sr = ser.get(s, {})
            kmeta.append({"snap_ms": snap, "ticker": m["ticker"], "event_ticker": m["event_ticker"], "series_ticker": s,
                          "category": kser[s], "title": m.get("title"), "subtitle": m.get("subtitle"),
                          "yes_sub_title": m.get("yes_sub_title"), "no_sub_title": m.get("no_sub_title"),
                          "custom_strike": txt(m.get("custom_strike")), "market_type": m.get("market_type"),
                          "status": m.get("status"), "open_time": m.get("open_time"), "close_time": m.get("close_time"),
                          "expected_expiration_time": m.get("expected_expiration_time"),
                          "occurrence_datetime": m.get("occurrence_datetime"), "tick_size": num(m.get("tick_size")),
                          "price_level_structure": txt(m.get("price_level_structure")),
                          "price_ranges": txt(m.get("price_ranges")), "fee_type": sr.get("fee_type"),
                          "fee_multiplier": num(sr.get("fee_multiplier")), "rules_primary": m.get("rules_primary"),
                          "rules_secondary": m.get("rules_secondary"),
                          "settlement_sources": txt(sr.get("settlement_sources")), "raw": raw})
        del kmk, kev

        byslug = {e["slug"]: e for e in pe}
        found = [byslug[s] for s in (r["purl"].split("/event/", 1)[-1].split("/")[0].split("?")[0] for r in pairs)
                 if s in byslug]
        sslug = {e.get("seriesSlug") for e in found if e.get("seriesSlug")}
        ids = {e["id"] for e in found}
        eg, prev = xv_watch.event_groups(pe, pairs, ev_ser), read_json(UNIVERSE, {})
        try:
            cb = xv_watch.copybot_cids()
        except Exception as e:
            log(f"copybot wallet pull failed, keeping last set: {e!r}")
            cb = {c for c, g in ((prev.get("watch") or {}).get("wp") or {}).items() if g == "copybot"}
        bond_prev, bond_now, wp, ncrypto = read_json(STATE / "bond_seen.json", {}), {}, {}, 0
        poly, pmkt, pmeta = {}, {}, []
        for e in pe:
            c = poly_cat(e)
            if c == "Crypto":
                ncrypto += 1
                continue
            ge = eg.get(e["id"])
            inc = ge or e.get("seriesSlug") in sslug or e["id"] in ids
            for m in e["markets"]:
                if not m.get("enableOrderBook") or m.get("closed") or not m.get("clobTokenIds"):
                    continue
                cid = m.get("conditionId")
                g = ge or ("copybot" if cid in cb else None)
                if not g and c not in xv_watch.NO_BOND and m.get("acceptingOrders") and (cid in bond_prev or xv_watch.in_band(m)):
                    g = "bond"
                    bond_now[cid] = bond_prev.get(cid) or snap
                if not (inc or g):
                    continue
                if g:
                    wp[cid] = g
                tok = json.loads(m["clobTokenIds"])
                poly[tok[0]] = c
                pmkt[m.get("conditionId")] = c
                fs = m.get("feeSchedule") or {}
                pmeta.append({"snap_ms": snap, "token_yes": tok[0], "token_no": tok[1] if len(tok) > 1 else None,
                              "condition_id": m.get("conditionId"), "market_id": str(m.get("id")),
                              "event_id": str(e["id"]), "event_slug": e.get("slug"), "series_slug": e.get("seriesSlug"),
                              "category": c, "question": m.get("question"), "group_item_title": m.get("groupItemTitle"),
                              "outcomes": txt(m.get("outcomes")), "game_start_time": m.get("gameStartTime"),
                              "event_start_time": e.get("startTime") or e.get("eventDate"), "end_date": m.get("endDate"),
                              "tick": num(m.get("orderPriceMinTickSize")), "min_size": num(m.get("orderMinSize")),
                              "neg_risk": bool(m.get("negRisk")), "accepting_orders": bool(m.get("acceptingOrders")),
                              "fees_enabled": bool(m.get("feesEnabled")), "fee_type": m.get("feeType"),
                              "fee_rate": num(fs.get("rate")), "fee_exponent": num(fs.get("exponent")),
                              "taker_only": fs.get("takerOnly"), "rebate_rate": num(fs.get("rebateRate")),
                              "maker_base_fee": num(m.get("makerBaseFee")), "taker_base_fee": num(m.get("takerBaseFee")),
                              "sports_market_type": m.get("sportsMarketType"), "rules": m.get("description"),
                              "resolution_source": m.get("resolutionSource") or e.get("resolutionSource"),
                              "raw": dumps({k: v for k, v in m.items() if k not in PX_KEYS})})
        arb = xv_watch.arb_entries(pairs, ev_ser, byslug, kev_mk,
                                   {s: num((ser.get(s) or {}).get("fee_multiplier")) for s in xv_watch.WATCH})
        man = xv_watch.manifest(wk, wp, arb)
        if dry:
            un, ex = collections.Counter(), {}
            for e in pe:
                if poly_cat(e) == "Sports" and e["id"] not in eg:
                    p = e["slug"].split("-")[0]
                    un[p] += 1
                    ex.setdefault(p, e["slug"])
            print(json.dumps({"kalshi": len(kalshi), "poly": len(poly), "pairs": len(pairs), "crypto_events_skipped": ncrypto,
                              "prev": {v: len(prev.get(v) or {}) for v in ("kalshi", "poly")}, "groups": man["groups"],
                              "arb": dict(collections.Counter(a["g"] for a in arb)), "arb_sample": arb[:4],
                              "unassigned_sports": [(p, n, ex[p]) for p, n in un.most_common(30)]}, indent=1, default=str))
            return
        del pe, byslug, found

        if prev.get("rules") == xv_watch.RULES:
            for v, cur in (("kalshi", kalshi), ("poly", poly)):
                n0 = len(prev.get(v) or {})
                if n0 and len(cur) < MIN_KEEP * n0:
                    raise SystemExit(f"{v} universe shrank {n0} -> {len(cur)}; kept previous universe (upstream format?)")
        counts = {"kalshi": dict(collections.Counter(kalshi.values())), "polymarket": dict(collections.Counter(poly.values()))}
        write_json(UNIVERSE, {"built_ms": now_ms(), "rules": xv_watch.RULES, "pairs_day": pday, "pairs": len(pairs),
                              "kalshi": kalshi, "poly": poly, "pmkt": pmkt, "counts": counts, "watch": man})
        write_json(STATE / "bond_seen.json", bond_now)
        nk, npm = write_meta("kalshi", day, kmeta, "ticker"), write_meta("polymarket", day, pmeta, "token_yes")
        st.update({"ok_ms": now_ms(), "secs": round(time.time() - t0), "pairs_day": pday, "pairs": len(pairs),
                   "kalshi_markets": len(kalshi), "poly_tokens": len(poly), "kalshi_series": len(kser),
                   "poly_series": len(sslug), "meta_new": {"kalshi": nk, "polymarket": npm}, "counts": counts,
                   "watch": {g: [v["nk"], v["np"]] for g, v in man["groups"].items()}, "arb": len(arb),
                   "crypto_events_skipped": ncrypto, "error": None})
        write_json(STATE / "discover.json", st)
        write_json(DATA / "_ops" / "universe.json", {k: v for k, v in st.items() if k != "error"})
        log(f"universe kalshi {len(kalshi)} ({len(kser)} series) poly {len(poly)} ({len(sslug)} series), "
            f"meta new {nk}/{npm}, {time.time() - t0:.0f}s")
    except BaseException as e:
        if not dry:
            st.update({"error": repr(e)[:300], "error_ms": now_ms()})
            write_json(STATE / "discover.json", st)
        raise


if __name__ == "__main__":
    main()
