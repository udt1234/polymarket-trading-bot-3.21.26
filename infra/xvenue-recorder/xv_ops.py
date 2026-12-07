"""Ops for the cross-venue recorder.
  merge       finalize closed staged hours: validate chunks (quarantine corrupt), dedupe on the exchange
              event key, sort by market, write DATA/{venue}/{cat}/{YYYYMMDD}/{HH}.parquet (tmp + os.replace),
              record the unit in that day's _manifest.json, delete merged chunks, then enforce retention.
  check       outcome alert (Slack AND Telegram, delivered= logged): zero rows per instance, stale status,
              merge backlog, stale discovery, low disk, quarantined chunks. Streak + re-alert + recovery.
  test-alert  send one test message through both channels.
  stats [YYYYMMDD] [--post]   per venue/category coverage for a day."""
import datetime as dt
import os
import shutil
import sys
import time

import pyarrow.parquet as pq

from xv_common import APP, DATA, STAGE, STATE, UNIVERSE, VENUES, alert, log, now_ms, read_json, write_json

UTC = dt.timezone.utc
KEY = {"kalshi": "event_type, ticker, ts_ms, clock, side, price, size, trade_id",
       "polymarket": "event_type, asset_id, ts_ms, side, price, size, coalesce(hash, recv_ms::VARCHAR || ':' || rx_seq::VARCHAR)"}
ORDER = {"kalshi": "ticker, recv_ms, rx_seq", "polymarket": "asset_id, recv_ms, rx_seq"}
MKT = {"kalshi": "ticker", "polymarket": "asset_id"}
INSTANCES = os.environ.get("XV_INSTANCES", "kalshi,poly0,poly1,poly2,poly3").split(",")
ZERO_S = int(os.environ.get("XV_ZERO_S", "900"))
RETAIN_GB = float(os.environ.get("XV_RETAIN_GB", "0"))
MIN_FREE_GB = float(os.environ.get("XV_MIN_FREE_GB", "15"))
REALERT_MS = 2 * 3600 * 1000
QDIR = STAGE / "_quarantine"


def q(p):
    return "'" + str(p).replace("\\", "/").replace("'", "''") + "'"


def hour_end(day, hh):
    return dt.datetime.strptime(day + hh, "%Y%m%d%H").replace(tzinfo=UTC).timestamp() + 3600


def merge():
    import duckdb
    con = duckdb.connect()
    tmpdir = APP / "work" / "duck"
    tmpdir.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET memory_limit='{os.environ.get('XV_DUCK_MEM', '1500MB')}'; SET threads=2; "
                f"SET preserve_insertion_order=false; SET temp_directory={q(tmpdir)}")
    t0, units, rows_out, quarantined = time.time(), 0, 0, 0
    for venue in VENUES:
        for hdir in sorted(STAGE.glob(f"{venue}/*/*/*")):
            cat, day, hh = hdir.parts[-3:]
            if not hdir.is_dir() or time.time() < hour_end(day, hh) + 300:
                continue
            good = []
            for c in sorted(hdir.glob("*.parquet")):
                try:
                    if pq.read_metadata(c).num_rows:
                        good.append(c)
                    else:
                        c.unlink()
                except Exception:
                    QDIR.mkdir(parents=True, exist_ok=True)
                    os.replace(c, QDIR / f"{venue}_{cat}_{day}_{hh}_{c.name}.corrupt")
                    quarantined += 1
            out = DATA / venue / cat / day / f"{hh}.parquet"
            if good:
                out.parent.mkdir(parents=True, exist_ok=True)
                src = [q(c) for c in good] + ([q(out)] if out.exists() else [])
                tmp = out.with_name(out.name + ".tmp")
                con.execute(f"""COPY (SELECT * EXCLUDE (rn) FROM (
                        SELECT *, row_number() OVER (PARTITION BY {KEY[venue]} ORDER BY recv_ms, rx_seq) rn
                        FROM read_parquet([{','.join(src)}], union_by_name=true)) WHERE rn = 1
                        ORDER BY {ORDER[venue]}) TO {q(tmp)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 122880)""")
                n = pq.read_metadata(tmp).num_rows
                os.replace(tmp, out)
                man_p = out.parent / "_manifest.json"
                man = read_json(man_p, {})
                man[hh] = {"rows": n, "bytes": out.stat().st_size, "chunks": len(good) + man.get(hh, {}).get("chunks", 0),
                           "merged_ms": now_ms()}
                write_json(man_p, man)
                for c in good:
                    c.unlink()
                units += 1
                rows_out += n
            if not any(hdir.iterdir()):
                hdir.rmdir()
            for p in (hdir.parent, hdir.parent.parent):
                if p.exists() and not any(p.iterdir()):
                    p.rmdir()
    pruned = prune()
    st = {"ok_ms": now_ms(), "secs": round(time.time() - t0, 1), "units": units, "rows": rows_out,
          "quarantined": quarantined, "pruned_days": pruned}
    write_json(STATE / "merge.json", st)
    write_json(DATA / "_ops" / "merge.json", st)
    log(f"merge {units} units, {rows_out} rows, {quarantined} quarantined, pruned {pruned}, {st['secs']}s")


def du(p):
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def prune():
    days = sorted({d.name for v in VENUES for d in (DATA / v).glob("*/*") if d.is_dir() and d.name.isdigit()})
    today = dt.datetime.now(UTC).strftime("%Y%m%d")
    pruned = []
    while len(days) > 1 and days[0] < today:
        free = shutil.disk_usage(DATA).free / 1e9
        if not ((RETAIN_GB and du(DATA) / 1e9 > RETAIN_GB) or free < MIN_FREE_GB):
            break
        d = days.pop(0)
        for v in VENUES:
            for p in (DATA / v).glob(f"*/{d}"):
                shutil.rmtree(p)
            (DATA / "_meta" / v / f"{d}.parquet").unlink(missing_ok=True)
        pruned.append(d)
        log(f"retention pruned {d} (free {free:.1f} GB)")
    return pruned


def check():
    st = read_json(STATE / "check.json", {})
    now = now_ms()
    probs = {}
    for inst in INSTANCES:
        s = read_json(STATE / f"status_{inst}.json")
        if not s or not s.get("ts_ms") or now - s["ts_ms"] > 300_000:
            probs[f"{inst}:down"] = f"{inst}: no status for 5+ min (process down?)"
            continue
        last = s.get("last_rows_ms") or s["start_ms"]
        if now - last > ZERO_S * 1000:
            probs[f"{inst}:zero"] = f"{inst}: zero rows written for {(now - last) // 60000} min"
    oldest = min((hour_end(h.parts[-2], h.parts[-1]) for v in VENUES for h in STAGE.glob(f"{v}/*/*/*") if h.is_dir()),
                 default=None)
    if oldest and time.time() - oldest > 7200:
        probs["merge:backlog"] = f"merge backlog: oldest staged hour closed {(time.time() - oldest) / 3600:.1f} h ago"
    m = read_json(STATE / "merge.json", {})
    if m.get("ok_ms") and now - m["ok_ms"] > 3600_000:
        probs["merge:stale"] = "merge has not completed in 60+ min"
    d = read_json(STATE / "discover.json", {})
    if not d.get("ok_ms") or now - d["ok_ms"] > 3 * 3600_000:
        probs["discover"] = f"discovery stale or failing: {d.get('error')}"
    free = shutil.disk_usage(DATA).free / 1e9
    if free < MIN_FREE_GB:
        probs["disk"] = f"disk free {free:.1f} GB < {MIN_FREE_GB} GB"
    qn = len(list(QDIR.glob("*"))) if QDIR.exists() else 0
    if qn > st.get("qn", 0):
        alert(f"xvenue recorder (HP): {qn - st.get('qn', 0)} corrupt chunk(s) quarantined in {QDIR}")
    st["qn"] = qn
    keys = sorted(probs)
    if probs:
        if (not st.get("active") or keys != st.get("keys") or not st.get("delivered_any")
                or now - st.get("alert_ms", 0) > REALERT_MS):
            dlv = alert("xvenue recorder PROBLEM (HP):\n" + "\n".join(probs[k] for k in keys))
            st.update(alert_ms=now, delivered_any=any(dlv.values()))
        st.update(active=True, keys=keys, since=st.get("since") or now)
        log("check problems: " + "; ".join(probs[k] for k in keys))
    else:
        if st.get("active"):
            alert("xvenue recorder RECOVERED (HP): all instances writing again")
        st = {"qn": qn, "active": False}
        log("check ok")
    write_json(STATE / "check.json", st)


def stats(day=None, post=False):
    import duckdb
    day = day or dt.datetime.now(UTC).strftime("%Y%m%d")
    con = duckdb.connect()
    con.execute("SET memory_limit='1500MB'; SET threads=2")
    u = read_json(UNIVERSE, {})
    lines = [f"xvenue recorder stats {day} (UTC), universe built {u.get('pairs_day')} with {u.get('pairs')} pairs"]
    tot = {}
    for v in VENUES:
        for cdir in sorted((DATA / v).glob("*")):
            files = sorted((cdir / day).glob("*.parquet"))
            if not files:
                continue
            rows, mk = con.execute(f"SELECT count(*), approx_count_distinct({MKT[v]}) FROM read_parquet([{','.join(q(f) for f in files)}])").fetchone()
            b = sum(f.stat().st_size for f in files)
            uni = (u.get("counts") or {}).get(v, {}).get(cdir.name, 0)
            hours = len(files)
            lines.append(f"{v} {cdir.name}: universe {uni}, active {mk}, rows {rows:,}, {b / 1e9:.2f} GB over {hours} h "
                         f"(~{b / 1e9 * 24 / hours:.1f} GB/day)")
            t = tot.setdefault(v, [0, 0])
            t[0] += rows
            t[1] += b
    for v, (r, b) in tot.items():
        lines.append(f"{v} TOTAL rows {r:,}, {b / 1e9:.2f} GB")
    rec = {i: (read_json(STATE / f"status_{i}.json") or {}).get("reconnects") for i in INSTANCES}
    lines.append(f"reconnects since start: {rec}")
    text = "\n".join(lines)
    print(text)
    write_json(DATA / "_ops" / f"stats_{day}.json", {"day": day, "text": text, "reconnects": rec})
    if post:
        alert(text)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "merge":
        merge()
    elif cmd == "check":
        check()
    elif cmd == "test-alert":
        alert("xvenue recorder TEST alert (HP): Slack + Telegram delivery check")
    elif cmd == "stats":
        args = [a for a in sys.argv[2:] if not a.startswith("--")]
        stats(args[0] if args else None, "--post" in sys.argv)
    else:
        raise SystemExit(f"unknown command {cmd}")
