import argparse
import datetime as dt
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

from xv_watch import WALLETS

CAP_T = dt.datetime(2027, 6, 30, tzinfo=dt.timezone.utc).timestamp()
N_GATE, MIN_EVENTS, N_BOOT, SEED = 375, 100, 2000, 20261228
GATE, CONTROL, NAMED_ARMS = "index20", "coinflip", ("index20", "strict3", "random20")
NAMED = "Parkan312"
NAMED_ADDR = WALLETS[NAMED].lower()
NAMES = {a.lower(): n for n, a in WALLETS.items()}
HEAVY = ("evidence", "book_at_post", "params", "fee_note")
HORIZON_KEYS = ("m1m", "m5m", "m1h")


def load(paper, arm, shadow=False):
    path = Path(paper) / f"ledger_{arm}{'_shadow' if shadow else ''}.jsonl"
    rows, lines, bad, sha = {}, 0, 0, None
    if path.exists():
        sha = hashlib.sha256()
        with open(path, "rb") as f:
            for line in f:
                sha.update(line)
                if not line.strip():
                    continue
                lines += 1
                try:
                    q = json.loads(line.decode("utf-8", errors="replace"))
                    rows[q["id"]] = {k: v for k, v in q.items() if k not in HEAVY}
                except (ValueError, KeyError, TypeError, AttributeError):
                    bad += 1
    return list(rows.values()), {"lines": lines, "rows": len(rows), "superseded": lines - bad - len(rows), "bad": bad,
                                "sha256": sha.hexdigest()[:12] if sha else "missing"}


def flagged(q):
    return bool(q.get("sweep_failed") or q.get("truncated"))


def settled(rows, cut):
    return [q for q in rows if q["kind"] == "entry" and q["status"] in ("settled", "settled_unfilled")
            and q["settled_t"] <= cut]


def positions(rows, cut):
    out = [q for q in settled(rows, cut) if q["status"] == "settled" and q["counted"] and not flagged(q)]
    return sorted(out, key=lambda q: (q["settled_t"], q["id"]))


def staked(q):
    return q["filled"] * q["price"]


def ratio(num, den):
    return num / den if den else None


def roi(ps):
    return ratio(sum(q["pnl_gross"] for q in ps), sum(map(staked, ps)))


def evaluation(index_rows, now):
    ps = positions(index_rows, CAP_T)
    if len(ps) >= N_GATE and ps[N_GATE - 1]["settled_t"] <= now:
        return ps[N_GATE - 1]["settled_t"], True
    return (CAP_T, True) if now >= CAP_T else (now, False)


def slug_events(ps):
    return len({q["event"] for q in ps if q["event"] != q["cid"]})


def fallbacks(ps):
    return sum(q["event"] == q["cid"] for q in ps)


def terms(ps):
    return [(q["event"], q["pnl_gross"], staked(q)) for q in ps]


def boot(*sides):
    events = sorted({e for side in sides for e, _, _ in side})
    out = {"lo": None, "hi": None, "dropped": N_BOOT}
    if not events:
        return out
    at = {e: i for i, e in enumerate(events)}
    sums = np.zeros((len(sides), 2, len(events)))
    for s, side in enumerate(sides):
        for e, num, den in sorted(side):
            sums[s, 0, at[e]] += num
            sums[s, 1, at[e]] += den
    draws = np.random.default_rng(SEED).integers(0, len(events), size=(N_BOOT, len(events)))
    tot = [(num[draws].sum(axis=1), den[draws].sum(axis=1)) for num, den in sums]
    ok = np.logical_and.reduce([den > 0 for _, den in tot])
    out["dropped"] = int(N_BOOT - ok.sum())
    if ok.any():
        vals = [num[ok] / den[ok] for num, den in tot]
        stat = vals[0] - vals[1] if len(vals) == 2 else vals[0]
        out.update(lo=float(np.percentile(stat, 2.5)), hi=float(np.percentile(stat, 97.5)))
    return out


def adverse(rows, cut):
    live = [q for q in settled(rows, cut) if not flagged(q)]
    filled = [q for q in live if q["status"] == "settled" and q["counted"]]
    missed = [q for q in live if q["status"] == "settled_unfilled"]
    miss = [(q["event"], q["size"] * q["mark_settlement"] / q["price"], q["size"]) for q in missed]
    held = [(q["event"], q["filled"] * q["mark_settlement"] / q["price"], q["filled"]) for q in filled]
    exits = [(q["event"], q["pnl_gross"] / q["price"], q["filled"]) for q in filled]

    def point(side):
        return ratio(sum(n for _, n, _ in side), sum(d for _, _, d in side))

    def line(side):
        a, b = point(side), point(miss)
        return {"filled": a, "unfilled": b, "gap": None if a is None or b is None else a - b}

    return {"n_filled": len(filled), "n_unfilled": len(missed),
            "n_dust": sum(q["status"] == "settled" and not q["counted"] for q in live),
            "main": line(held), "with_exits": line(exits), "sides": (held, exits, miss)}


def wallet_table(ps):
    out = {}
    for q in ps:
        w = q["wallet"].lower()
        r = out.setdefault(w, {"name": NAMES.get(w) or q.get("wallet_name") or w, "n": 0, "pnl": 0.0, "staked": 0.0})
        r["n"] += 1
        r["pnl"] += q["pnl_gross"]
        r["staked"] += staked(q)
    return out


def top_wallet(table):
    return min(table, key=lambda w: (-round(abs(table[w]["pnl"]), 6), -round(table[w]["staked"], 6), w)) if table else None


def without(ps, wallet):
    return [q for q in ps if q["wallet"].lower() != wallet]


def wallet_report(ps, wallet):
    table = wallet_table(ps)
    r = table.get(wallet, {"name": NAMES.get(wallet) or wallet, "n": 0, "pnl": 0.0, "staked": 0.0})
    return {"wallet": wallet, "name": r["name"], "n": r["n"], "pnl": r["pnl"],
            "total_pnl": sum(q["pnl_gross"] for q in ps),
            "stake_share": ratio(r["staked"], sum(x["staked"] for x in table.values())),
            "pnl_share": ratio(abs(r["pnl"]), sum(abs(x["pnl"]) for x in table.values())),
            "roi": roi(ps), "roi_without": roi(without(ps, wallet))}


def over_min(rows, cut):
    entries = {q["id"]: q for q in rows if q["kind"] == "entry"}
    exits = sorted((q for q in rows if q["kind"] == "exit" and q["post_t"] <= cut), key=lambda q: q["post_t"])
    over = unknown = 0
    for i, x in enumerate(exits):
        parents, t = set(x["parents"]), x["post_t"]
        if not parents <= entries.keys():
            unknown += 1
            continue
        free = sum(sh for p in parents for ft, sh in entries[p]["fills"] if ft <= t)
        for y in exits[:i]:
            if parents & set(y["parents"]):
                free -= y["size"] if y["exp_t"] > t else sum(sh for _, sh in y["fills"])
        over += x["size"] > x["leader"]["frac"] * free + 1e-4
    return {"exits": len(exits), "over": int(over), "unknown": unknown}


def markouts(filled, orders):
    out, zero = {}, 0
    for label, group, key, weight in (("fill", filled, "marks", "filled"), ("post", orders, "pmarks", "size")):
        for h in HORIZON_KEYS:
            got = [(q[key][h], q[weight]) for q in group if h in q.get(key, {})]
            zero += sum(m["src"] == "book" and m.get("bid") == 0 for m, _ in got)
            cells = {}
            for src in ("all", "book", "settlement") if h == "m1h" else ("all",):
                use = [(m["markout"], w) for m, w in got if "markout" in m and src in ("all", m["src"])]
                cells[src] = (len(use), ratio(sum(m * w for m, w in use), sum(w for _, w in use)))
            out[f"{label} {h}"] = cells
    return out, zero


def reported(rows, cut):
    done = settled(rows, cut)
    live = [q for q in done if not flagged(q)]
    ps = positions(rows, cut)
    cancel = [q for q in live if q.get("cancel") == "leader_sold" and q["filled"] > 0]
    marks, zero = markouts(ps, live)
    exits = [q for q in rows if q["kind"] == "exit" and q["post_t"] <= cut]
    fills = sum(bool(q["counted"]) for q in live)
    return {"n": len(ps), "events": slug_events(ps), "roi": roi(ps), "pnl": sum(q["pnl_gross"] for q in ps),
            "staked": sum(map(staked, ps)), "orders": len(live), "fills": fills, "fill_rate": ratio(fills, len(live)),
            "excluded_sweep_failed": sum(bool(q.get("sweep_failed")) for q in done),
            "excluded_truncated": sum(bool(q.get("truncated")) for q in done),
            "excluded": len(done) - len(live),
            "exit_sweep_failed": sum(bool(q.get("sweep_failed")) for q in exits),
            "exit_truncated": sum(bool(q.get("truncated")) for q in exits),
            "cancel_n": len(cancel), "cancel_pnl": sum(q["pnl_gross"] for q in cancel),
            "f13": over_min(rows, cut), "markouts": marks, "zero_bid": zero, "wallets": wallet_table(ps),
            "event_is_cid": fallbacks(ps)}


def build(paper, arms, now):
    main, shadow, files = {}, {}, {}
    for arm in arms:
        main[arm], files[arm] = load(paper, arm)
        shadow[arm], files[arm + "_shadow"] = load(paper, arm, True)
    cut, final = evaluation(main.get(GATE, []), now)
    pos = {arm: positions(rows, cut) for arm, rows in main.items()}
    index, coin = pos.get(GATE, []), pos.get(CONTROL, [])
    adv = adverse(main.get(GATE, []), cut)
    held, exits, miss = adv.pop("sides")
    table = wallet_table(index)
    top = top_wallet(table)
    rest = [(roi(without(index, w)), w) for w in table]
    low = min(((r, w) for r, w in rest if r is not None), default=None)
    out = {"now": now, "cut": cut, "final": final, "files": files, "n": len(index),
           "events": slug_events(index), "fallback": fallbacks(index), "roi": roi(index), "coin_roi": roi(coin),
           "coin_n": len(coin), "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12],
           "adverse": adv, "verdict": None, "one_wallet": False,
           "arms": {arm: reported(rows, cut) for arm, rows in main.items()},
           "shadow": {arm: reported(rows, cut) for arm, rows in shadow.items() if rows},
           "combined": reported(main.get(GATE, []) + shadow.get(GATE, []), cut),
           "top": {arm: wallet_report(ps, top_wallet(wallet_table(ps))) for arm, ps in pos.items() if ps},
           "named": {arm: wallet_report(pos[arm], NAMED_ADDR) for arm in NAMED_ARMS
                     if arm in arms and NAMED_ADDR in arms[arm]},
           "loo": low and {"roi": low[0], "wallet": low[1], "name": table[low[1]]["name"]},
           "overlap": len(arms.get("random20", set()) & arms.get(GATE, set()))}
    if not final:
        return out
    a, b = boot(terms(index)), boot(terms(index), terms(coin))
    adv["main"].update(boot(held, miss))
    adv["with_exits"].update(boot(exits, miss))
    passed = {"a": a["lo"] is not None and a["lo"] > 0, "b": b["lo"] is not None and b["lo"] > 0,
              "c": out["events"] >= MIN_EVENTS}
    if len(index) < N_GATE:
        verdict = "NO EDGE SHOWN (underpowered)"
    elif not all(passed.values()):
        verdict = "NO EDGE SHOWN"
    elif adv["main"]["hi"] is not None and adv["main"]["hi"] < 0:
        verdict = "WARN"
    else:
        verdict = "PASS"
    out.update(a=a, b=b, passed=passed, verdict=verdict)
    if top:
        ex_i, ex_c = without(index, top), without(coin, top)
        out["top_removed"] = {"a": boot(terms(ex_i)), "b": boot(terms(ex_i), terms(ex_c)), "roi": roi(ex_i),
                              "coin_roi": roi(ex_c)}
        lo = out["top_removed"]["a"]["lo"]
        out["one_wallet"] = verdict == "PASS" and (lo is None or lo <= 0)
    return out


def pct(x, sign="+"):
    return "n/a" if x is None else f"{100 * x:{sign}.2f}%"


def ci(x):
    return f"95% CI [{pct(x['lo'])}, {pct(x['hi'])}], dropped resamples {x['dropped']} of {N_BOOT}"


def cents(cell):
    n, v = cell
    return f"n/a (n={n})" if v is None else f"{100 * v:+.2f}c (n={n})"


def wallet_line(r):
    return (f"{r['name']} ({r['wallet']}): positions {r['n']}, stake share {pct(r['stake_share'], '')}, pnl ${r['pnl']:+.2f} "
            f"of arm ${r['total_pnl']:+.2f}, pnl share {pct(r['pnl_share'], '')}, ROI {pct(r['roi'])}, "
            f"ROI without {pct(r['roi_without'])}")


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def arm_lines(label, r):
    lines = [f"{label}: positions {r['n']}, events {r['events']}, ROI {pct(r['roi'])}, pnl ${r['pnl']:+.2f}, "
             f"staked ${r['staked']:.2f}, fill rate on settled orders {pct(r['fill_rate'], '')} ({r['fills']}/{r['orders']})",
             f"  excluded {r['excluded']} (sweep_failed {r['excluded_sweep_failed']}, truncated {r['excluded_truncated']}), "
             f"flagged exit rows (sweep_failed {r['exit_sweep_failed']}, truncated {r['exit_truncated']}), "
             f"leader_sold with fill {r['cancel_n']} pnl ${r['cancel_pnl']:+.2f}",
             f"  F13 approx: exits above frac x free {r['f13']['over']} of {r['f13']['exits']} "
             f"(not rebuildable {r['f13']['unknown']}), zero-bid marks {r['zero_bid']}, "
             f"events falling back to condition_id {r['event_is_cid']}"]
    for name, cells in r["markouts"].items():
        lines.append(f"  markout from {name}: " + ", ".join(f"{k} {cents(v)}" for k, v in cells.items()))
    for _, x in sorted(r["wallets"].items(), key=lambda kv: -kv[1]["pnl"]):
        lines.append(f"  wallet {x['name']}: positions {x['n']}, pnl ${x['pnl']:+.2f}, ROI {pct(ratio(x['pnl'], x['staked']))}")
    return lines


def render(d):
    adv = d["adverse"]
    if d["final"]:
        verdict = d["verdict"] + (". PASS depends on one wallet" if d["one_wallet"] else "")
        lines = [f"Verdict (D14.9): {verdict}", f"Evaluation timestamp {iso(d['cut'])}",
                 f"(a) index20 ROI {pct(d['roi'])}, {ci(d['a'])}: {'met' if d['passed']['a'] else 'not met'}",
                 f"(b) index20 {pct(d['roi'])} minus coinflip {pct(d['coin_roi'])}, {ci(d['b'])}: "
                 f"{'met' if d['passed']['b'] else 'not met'}",
                 f"(c) distinct events {d['events']} of {MIN_EVENTS}: {'met' if d['passed']['c'] else 'not met'} "
                 f"(positions fallen back to condition_id, not counted: {d['fallback']})",
                 f"Settled counted positions {d['n']} of {N_GATE}"]
    else:
        lines = [f"PRELIMINARY. No verdict before the evaluation point ({N_GATE} index20 positions or {iso(CAP_T)}).",
                 f"Rows through {iso(d['cut'])}. index20 positions {d['n']} of {N_GATE}, events {d['events']}, "
                 f"coinflip positions {d['coin_n']}",
                 f"index20 positions fallen back to condition_id, not counted as events: {d['fallback']}"]
    lines += [f"xv_copyreport.py sha256 {d['code_sha256']}"]
    lines += [f"{n}.jsonl: sha256 {f['sha256']}, rows {f['rows']}, lines {f['lines']}, superseded {f['superseded']}, "
              f"unreadable {f['bad']}" for n, f in ((f"ledger_{k}", v) for k, v in d["files"].items())]
    lines += ["", "Concentration (reporting only, not gating)"]
    if not d["top"]:
        lines.append("no settled counted position in any arm")
    lines += [f"{arm} top wallet {wallet_line(r)}" for arm, r in d["top"].items()]
    if d["loo"]:
        lines.append(f"index20 lowest leave-one-wallet-out ROI {pct(d['loo']['roi'])} without {d['loo']['name']} "
                     f"({d['loo']['wallet']})")
    if "top_removed" in d:
        t = d["top_removed"]
        lines += [f"index20 top wallet removed, (a) ROI {pct(t['roi'])}, {ci(t['a'])}",
                  f"index20 top wallet removed, (b) {pct(t['roi'])} minus coinflip {pct(t['coin_roi'])}, {ci(t['b'])}"]
    lines += [f"{arm} named {wallet_line(r)}" for arm, r in d["named"].items()]
    lines += ["", f"Adverse selection, index20 (D14.10): filled {adv['n_filled']}, unfilled {adv['n_unfilled']}, "
                  f"dust left out {adv['n_dust']}"]
    for key, label in (("main", "held to settlement"), ("with_exits", "exits included, not gating")):
        x = adv[key]
        lines.append(f"{label}: filled {pct(x['filled'])}, unfilled {pct(x['unfilled'])}, gap {pct(x['gap'])}"
                     + (f", {ci(x)}" if d["final"] else ""))
    lines += ["", f"Reported, not gating (D14.11). random20 is one labeled draw that shares {d['overlap']} wallets "
                  "with index20."]
    for arm, r in d["arms"].items():
        lines += arm_lines(arm, r)
    for arm, r in d["shadow"].items():
        lines += arm_lines(arm + " shadow", r)
    lines += arm_lines("index20 main plus shadow", d["combined"])
    return "\n".join(lines)


def summary_parts(paper, arms, now):
    rows = {arm: load(paper, arm)[0] for arm in arms}
    cut = evaluation(rows[GATE] if GATE in rows else load(paper, GATE)[0], now)[0]
    counts, out = {}, []
    for arm in arms:
        ps = positions(rows[arm], cut)
        counts[arm] = len(ps)
        if not ps:
            continue
        r = wallet_report(ps, top_wallet(wallet_table(ps)))
        out.append(f"• PRELIMINARY concentration {arm}: top wallet {r['name']}, stake share {pct(r['stake_share'], '')}, "
                   f"pnl share {pct(r['pnl_share'], '')}, ROI {pct(r['roi'])} with, {pct(r['roi_without'])} without")
    return counts, out


def main():
    from xv_copypaper import rosters

    p = argparse.ArgumentParser()
    p.add_argument("--paper", required=True, type=Path)
    p.add_argument("--now", type=float)
    a = p.parse_args()
    if not a.paper.is_dir():
        p.error(f"not a directory: {a.paper}")
    sys.stdout.reconfigure(encoding="utf-8")
    print(render(build(a.paper, rosters(), time.time() if a.now is None else a.now)))


if __name__ == "__main__":
    main()
