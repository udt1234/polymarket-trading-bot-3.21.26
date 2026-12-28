"""Ops for the cross-venue recorder.
  merge       finalize closed staged hours: validate chunks (quarantine corrupt), dedupe on the exchange
              event key, sort by market, write DATA/{venue}/{cat}/{YYYYMMDD}/{HH}.parquet (tmp + os.replace),
              record the unit in that day's _manifest.json, delete merged chunks, then enforce retention.
  check       outcome alert (Slack AND Telegram, delivered= logged): zero rows per instance, stale status,
              merge backlog, stale discovery, low disk, quarantined chunks. Streak + re-alert + recovery.
  test-alert  send one test message through both channels.
  stats [YYYYMMDD] [--post]   per venue/category coverage for a day.
  offload [YYYYMMDD]  copy finished days to the Shared Drive XV_DRIVE_ID (Drive-only SA XV_DRIVE_SA, cannot delete):
              md5 per file, skip same name + md5, else upload a new copy (append-only: an older copy with a stale md5
              stays, the manifest names the current file id), verify Drive md5 + size, then write the day manifest
              DATA/_ops/offload/{day}.json (also on Drive). A named day uploads even if unfinished (manifest
              complete=false). Fails closed: Drive ping or any list error raises and alerts.
  check also watches each watchlist group per venue (fresh data within a limit set by tier and market count; before
              alerting it probes the venue's last trade on the group's busiest markets, so a quiet group is not a fault),
              plus the gaps, copybot, copypaper and chainwatch daemons. A problem that persists 4+ min writes state/incident.json and starts
              xvenue-autofix.service.
  problems    print current problems.   probe [group]   watch rows (with venue trade probes for one group).
  snooze <watch key> <hours>   mute one watch key, max 12 h."""
import collections
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import pyarrow.parquet as pq

from xv_common import (APP, DATA, KREST, PLAIN, REC, STAGE, STATE, UNIVERSE, VENUES, alert, bullets, et, get_json, log,
                       now_ms, read_json, write_json)
from xv_watch import DATA_API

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
DRIVE_ID = os.environ.get("XV_DRIVE_ID", "")
DRIVE_SA = os.environ.get("XV_DRIVE_SA", "")
OFFLOAD = DATA / "_ops" / "offload"
LAG_H = float(os.environ.get("XV_OFFLOAD_LAG_H", "36"))
FOLDER = "application/vnd.google-apps.folder"
CHUNK = 32 * 1024 * 1024
SITE = {"kalshi": "Kalshi", "polymarket": "Polymarket"}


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


def local_days():
    return sorted({d.name for v in VENUES for d in (DATA / v).glob("*/*") if d.is_dir() and d.name.isdigit()})


def day_files(day):
    fs = [p for v in VENUES for p in (DATA / v).glob(f"*/{day}/*") if p.is_file() and not p.name.endswith(".tmp")]
    fs += [p for p in [DATA / "_pairs" / f"{day}.json", DATA / "_ops" / f"stats_{day}.json"]
           + [DATA / "_meta" / v / f"{day}.parquet" for v in VENUES] if p.is_file()]
    return sorted(fs)


def rel(p):
    return p.relative_to(DATA).as_posix()


def finished(day):
    m = read_json(STATE / "merge.json", {})
    return (day < dt.datetime.now(UTC).strftime("%Y%m%d") and not any(STAGE.glob(f"*/*/{day}/*"))
            and m.get("ok_ms", 0) / 1000 > hour_end(day, "23") + 300)


def in_sync(day, exact):
    m = read_json(OFFLOAD / f"{day}.json", {})
    files = m.get("files") or {}
    if not m.get("complete"):
        return False
    for p in day_files(day):
        f, st = files.get(rel(p)), p.stat()
        if not f or f["size"] != st.st_size or (exact and f.get("mtime_ns") != st.st_mtime_ns):
            return False
    return True


def drop_day(d):
    for v in VENUES:
        for p in (DATA / v).glob(f"*/{d}"):
            shutil.rmtree(p)
        (DATA / "_meta" / v / f"{d}.parquet").unlink(missing_ok=True)


def prune():
    today = dt.datetime.now(UTC).strftime("%Y%m%d")
    days = [d for d in local_days() if d < today]
    pruned = []
    for d in [d for d in days if in_sync(d, exact=False)]:
        free = shutil.disk_usage(DATA).free / 1e9
        if not ((RETAIN_GB and du(DATA) / 1e9 > RETAIN_GB) or free < MIN_FREE_GB):
            break
        drop_day(d)
        pruned.append(d)
        log(f"retention pruned {d} (offloaded, free {free:.1f} GB)")
    for d in [d for d in days if d not in pruned]:
        free = shutil.disk_usage(DATA).free / 1e9
        if free >= MIN_FREE_GB:
            break
        alert(f"🔴 {REC}: disk almost full ({free:.1f} GB free, needs {MIN_FREE_GB:.0f} GB). No backed-up day was left "
              f"to delete, so it deleted {day(d)} WITHOUT a Google Drive copy. That day's data is gone. "
              f"The Google Drive backup needs fixing.")
        drop_day(d)
        pruned.append(d)
        log(f"EMERGENCY pruned {d} without offload (free {free:.1f} GB)")
    return pruned


class DrivePingError(RuntimeError):
    pass


class Drive:
    def __init__(self):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        if not DRIVE_ID or not DRIVE_SA:
            raise DrivePingError("XV_DRIVE_ID or XV_DRIVE_SA not set")
        c = service_account.Credentials.from_service_account_file(DRIVE_SA, scopes=["https://www.googleapis.com/auth/drive"])
        self.s = build("drive", "v3", credentials=c, cache_discovery=False)
        self.folders, self.listing = {"": DRIVE_ID}, {}

    def ping(self):
        try:
            return self.s.drives().get(driveId=DRIVE_ID, fields="id,name").execute(num_retries=5)["name"]
        except Exception as e:
            raise DrivePingError(f"drives.get failed: {e!r}") from e

    def children(self, path):
        if path not in self.listing:
            out, tok = [], None
            while True:
                r = self.s.files().list(q=f"'{self.folder(path)}' in parents and trashed=false", corpora="drive",
                                        driveId=DRIVE_ID, includeItemsFromAllDrives=True, supportsAllDrives=True,
                                        pageSize=1000, pageToken=tok,
                                        fields="nextPageToken, files(id,name,mimeType,md5Checksum,size,createdTime)"
                                        ).execute(num_retries=5)
                out += r["files"]
                tok = r.get("nextPageToken")
                if not tok:
                    break
            self.listing[path] = {}
            for f in sorted(out, key=lambda f: f["createdTime"], reverse=True):
                self.listing[path].setdefault(f["name"], []).append(f)
        return self.listing[path]

    def folder(self, path):
        if path not in self.folders:
            parent, name = path.rsplit("/", 1) if "/" in path else ("", path)
            hits = [f for f in self.children(parent).get(name, []) if f["mimeType"] == FOLDER]
            if hits:
                self.folders[path] = hits[-1]["id"]
            else:
                body = {"name": name, "mimeType": FOLDER, "parents": [self.folder(parent)]}
                self.folders[path] = self.s.files().create(body=body, fields="id", supportsAllDrives=True).execute(num_retries=5)["id"]
                self.listing[path] = {}
        return self.folders[path]

    def put(self, path, drive_rel):
        from googleapiclient.http import MediaFileUpload
        parent, name = ("xvenue/" + drive_rel).rsplit("/", 1)
        h = hashlib.md5()
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(8 << 20), b""):
                h.update(b)
        md5, size = h.hexdigest(), path.stat().st_size
        have = [f for f in self.children(parent).get(name, []) if f["mimeType"] != FOLDER]
        same = [f for f in have if f.get("md5Checksum") == md5 and int(f.get("size", -1)) == size]
        if same:
            return {"md5": md5, "size": size, "drive_file_id": same[0]["id"]}, "skip"
        media = MediaFileUpload(str(path), mimetype="application/octet-stream", chunksize=CHUNK, resumable=True)
        req = self.s.files().create(body={"name": name, "parents": [self.folder(parent)]}, media_body=media,
                                    fields="id", supportsAllDrives=True)
        resp = None
        while resp is None:
            _, resp = req.next_chunk(num_retries=8)
        g = self.s.files().get(fileId=resp["id"], fields="id,name,mimeType,md5Checksum,size,createdTime,trashed",
                               supportsAllDrives=True).execute(num_retries=5)
        if g.get("trashed") or g.get("md5Checksum") != md5 or int(g.get("size", -1)) != size:
            raise RuntimeError(f"Drive verify failed for {drive_rel}: drive md5 {g.get('md5Checksum')} size {g.get('size')} "
                               f"trashed {g.get('trashed')}, local md5 {md5} size {size}")
        self.children(parent)[name] = [g] + have
        return {"md5": md5, "size": size, "drive_file_id": g["id"]}, "recreate" if have else "create"


def offload_day(drv, day):
    t0, complete = time.time(), finished(day)
    files, counts, up = {}, {"skip": 0, "create": 0, "recreate": 0}, 0
    for p in day_files(day):
        st = p.stat()
        rec, act = drv.put(p, rel(p))
        if p.stat().st_mtime_ns != st.st_mtime_ns:
            raise RuntimeError(f"{rel(p)} changed during upload; next run retries")
        files[rel(p)] = dict(rec, mtime_ns=st.st_mtime_ns)
        counts[act] += 1
        up += 0 if act == "skip" else rec["size"]
    if not files:
        raise RuntimeError(f"no local files for {day}")
    man = {"day": day, "complete": complete, "written_ms": now_ms(), "drive_id": DRIVE_ID, "counts": counts,
           "uploaded_bytes": up, "secs": round(time.time() - t0, 1), "files": files}
    out = OFFLOAD / f"{day}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(man, indent=1), encoding="utf-8")
    drv.put(tmp, f"_ops/offload/{day}.json")
    os.replace(tmp, out)
    log(f"offload {day}: {len(files)} files verified, {counts}, {up / 1e9:.2f} GB up in {man['secs']}s, complete={complete}")
    return {"day": day, "files": len(files), "complete": complete, **counts, "gb_up": round(up / 1e9, 3), "secs": man["secs"]}


def offload(day=None):
    import fcntl
    lock = open(STATE / "offload.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("offload already running")
        return
    t0, st = time.time(), read_json(STATE / "offload.json", {})
    try:
        drv = Drive()
        name = drv.ping()
        days = [day] if day else [d for d in local_days() if finished(d) and not in_sync(d, exact=True)]
        done = [offload_day(drv, d) for d in days]
        st.update(ok_ms=now_ms(), drive=name, secs=round(time.time() - t0, 1), last=done)
        write_json(STATE / "offload.json", st)
        write_json(DATA / "_ops" / "offload.json", st)
        log(f"offload ok: {len(done)} day(s) {[d['day'] for d in done]} in {st['secs']}s")
    except Exception as e:
        st.update(error_ms=now_ms(), error=repr(e)[:500])
        write_json(STATE / "offload.json", st)
        what = ("could not connect to Google Drive, so nothing was backed up" if isinstance(e, DrivePingError)
                else "the Google Drive backup run failed")
        alert(f"⚠️ {REC}: {what}. The data is still safe on the HP. The backup runs 3 times a day and tries again "
              f"on the next run. Technical detail: {e!r}"[:1500])
        raise


def limit_min(tier, n):
    return (30 if tier == 1 else 120) if n >= 20 else 180 if n >= 3 else 720


def watch_rows(now):
    w = read_json(UNIVERSE, {}).get("watch") or {}
    seen, start = {}, {}
    for inst in INSTANCES:
        s = read_json(STATE / f"status_{inst}.json") or {}
        v = "kalshi" if inst == "kalshi" else "polymarket"
        start[v] = max(start.get(v, 0), s.get("start_ms") or 0)
        for k, t in (s.get("watch") or {}).items():
            seen[k] = max(seen.get(k, 0), t)
    ids = collections.defaultdict(list)
    for v, m in (("kalshi", w.get("wk") or {}), ("polymarket", w.get("wp") or {})):
        for i, g in m.items():
            ids[f"{g}|{v}"].append(i)
    fp = STATE / "watch_first.json"
    first = {k: t for k, t in read_json(fp, {}).items() if k in ids}
    for k in ids:
        first.setdefault(k, now)
    write_json(fp, first)
    out = []
    for k, lst in sorted(ids.items()):
        g, v = k.split("|")
        tier = ((w.get("groups") or {}).get(g) or {}).get("tier", 2)
        last = max(seen.get(k, 0), start.get(v, 0), first[k])
        out.append({"key": f"watch:{g}:{v}:stale", "g": g, "v": v, "tier": tier, "n": len(lst), "last": last,
                    "seen": seen.get(k), "age_min": round((now - last) / 60000, 1), "limit_min": limit_min(tier, len(lst)),
                    "sample": lst[:5]})
    return out


def last_trade_ms(v, i):
    if v == "kalshi":
        t = ((get_json(f"{KREST}/markets/trades?ticker={i}&limit=1", tries=2).get("trades") or [{}])[0]
             .get("created_time"))
        return dt.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() * 1000 if t else 0
    d = get_json(f"{DATA_API}/trades?condition_id={i}&limit=1", tries=2)
    d = d.get("data") if isinstance(d, dict) else d
    return float((d or [{}])[0].get("timestamp") or 0) * 1000


def probe(r):
    res = []
    for i in r["sample"]:
        try:
            res.append(last_trade_ms(r["v"], i))
        except Exception as e:
            log(f"probe {r['v']} {i} failed {type(e).__name__}")
            res.append(None)
    return res


def who(inst):
    return "Kalshi price recorder" if inst == "kalshi" else f"Polymarket price recorder #{int(inst[4:]) + 1}"


def day(d):
    t = dt.datetime.strptime(d, "%Y%m%d")
    return f"{t:%b} {t.day}"


def problems(now, st):
    probs = {}
    for inst in INSTANCES:
        s = read_json(STATE / f"status_{inst}.json")
        if not s or not s.get("ts_ms") or now - s["ts_ms"] > 300_000:
            probs[f"{inst}:down"] = f"{who(inst)} is not running (no check-in for 5+ min)"
            continue
        last = s.get("last_rows_ms") or s["start_ms"]
        if now - last > ZERO_S * 1000:
            probs[f"{inst}:zero"] = f"{who(inst)} is running but saved no new prices for {(now - last) // 60000} min"
    oldest = min((hour_end(h.parts[-2], h.parts[-1]) for v in VENUES for h in STAGE.glob(f"{v}/*/*/*") if h.is_dir()),
                 default=None)
    if oldest and time.time() - oldest > 7200:
        probs["merge:backlog"] = (f"The hourly job that combines data files is behind: the oldest uncombined hour "
                                  f"ended {(time.time() - oldest) / 3600:.1f} hours ago")
    m = read_json(STATE / "merge.json", {})
    if m.get("ok_ms") and now - m["ok_ms"] > 3600_000:
        probs["merge:stale"] = "The hourly job that combines data files has not finished in over an hour"
    d = read_json(STATE / "discover.json", {})
    if not d.get("ok_ms") or now - d["ok_ms"] > 3 * 3600_000:
        probs["discover"] = ("The hourly refresh of which markets to record has not worked in 3+ hours"
                             + (f" (technical detail: {d['error']})" if d.get("error") else ""))
    free = shutil.disk_usage(DATA).free / 1e9
    if free < MIN_FREE_GB:
        probs["disk"] = f"HP disk almost full: {free:.1f} GB free, needs {MIN_FREE_GB:.0f} GB"
    lag = [d for d in local_days() if time.time() > hour_end(d, "23") + LAG_H * 3600
           and not read_json(OFFLOAD / f"{d}.json", {}).get("complete")]
    if lag:
        probs["offload:lag"] = (f"Google Drive backup is behind: {', '.join(map(day, lag))} ended {LAG_H:.0f}+ hours "
                                f"ago and is not fully backed up yet")
    snooze = {k: t for k, t in read_json(STATE / "snooze.json", {}).items() if t > now}
    for r in watch_rows(now):
        k = r["key"]
        if k in snooze or r["age_min"] < r["limit_min"]:
            continue
        site = SITE[r["v"]]
        msg = f"No new {site} data for {r['age_min']:.0f} min on {PLAIN.get(r['g'], r['g'])} ({r['n']} markets)"
        if k in (st.get("keys") or ()):
            probs[k] = msg
            continue
        ok = [x for x in probe(r) if x is not None]
        if not ok:
            probs[k] = msg + f". Could not reach {site} to check whether those markets are trading"
        elif max(ok) > r["last"] + 180_000:
            probs[k] = msg + f". {site} itself had a trade {(now - max(ok)) / 60000:.0f} min ago, so the recorder is missing data"
        else:
            log(f"{k}: quiet, no venue trade since last data")
    for name, label in (("gaps", "Price-gap scanner"), ("copybot", "Copied-wallet trade watcher"),
                        ("copypaper", "Copy paper test"), ("chainwatch", "Chain fill listener")):
        if now - (read_json(STATE / f"{name}.json", {}).get("ts_ms") or 0) > 300_000:
            probs[f"{name}:down"] = f"{label} is not running (no check-in for 5+ min)"
    cb = read_json(STATE / "copybot.json", {})
    bad = sorted(n for n, c in (cb.get("fail") or {}).items() if c >= 30)
    if bad:
        probs["copybot:wallets"] = (f"Copied-wallet trade watcher gets no answer for {len(bad)} of {cb['wallets']} "
                                    f"wallets for 5+ min: {', '.join(bad)}")
    if (cb.get("lag_s") or 0) > 60:
        probs["copybot:late"] = f"Copied-wallet trades arrive {cb['lag_s']:.0f} seconds late (normal is about 10)"
    cw = read_json(STATE / "chainwatch.json", {})
    if (cw.get("lag_s") or 0) > 20:
        probs["chainwatch:late"] = (f"Chain fill listener sees fills {cw['lag_s']:.0f} seconds after their block "
                                    "(normal is about 3)")
    return probs


def check():
    st = read_json(STATE / "check.json", {})
    now = now_ms()
    probs = problems(now, st)
    qn = len(list(QDIR.glob("*"))) if QDIR.exists() else 0
    if qn > st.get("qn", 0):
        alert(f"⚠️ {REC}: {qn - st.get('qn', 0)} damaged data file(s) were moved aside to {QDIR}. Recording "
              f"continues. No action needed unless this repeats.")
    st["qn"] = qn
    keys = sorted(probs)
    if probs:
        since = st.get("since") or now
        if (not st.get("active") or keys != st.get("keys") or not st.get("delivered_any")
                or now - st.get("alert_ms", 0) > REALERT_MS):
            dlv = alert(f"🔴 {REC}: something is wrong (since {et(since)})\n" + bullets(probs[k] for k in keys)
                        + "\nAuto-fix tries first if this lasts 4+ min. You get another ping if it needs you.")
            st.update(alert_ms=now, delivered_any=any(dlv.values()))
        st.update(active=True, keys=keys, since=since)
        log("check problems: " + "; ".join(probs[k] for k in keys))
        if now - since >= 240_000:
            write_json(STATE / "incident.json", {"since": since, "keys": keys, "lines": [probs[k] for k in keys]})
            r = subprocess.run(["systemctl", "--user", "start", "--no-block", "xvenue-autofix.service"],
                               capture_output=True, text=True)
            if r.returncode:
                log(f"autofix start failed rc={r.returncode} {r.stderr[:200]}")
    else:
        if st.get("active"):
            alert(f"✅ {REC}: back to normal. All checks pass (the problem started {et(st.get('since') or now)}).")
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
        alert(f"🧪 {REC}: test message. If you can read this, Slack and Telegram alerts work.")
    elif cmd == "stats":
        args = [a for a in sys.argv[2:] if not a.startswith("--")]
        stats(args[0] if args else None, "--post" in sys.argv)
    elif cmd == "offload":
        offload(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "problems":
        print(json.dumps(problems(now_ms(), read_json(STATE / "check.json", {})), indent=1))
    elif cmd == "probe":
        g = sys.argv[2] if len(sys.argv) > 2 else None
        for r in watch_rows(now_ms()):
            if not g or r["g"] == g:
                if g:
                    r["venue_trade_min_ago"] = [x if x is None else round((now_ms() - x) / 60000, 1) for x in probe(r)]
                print(json.dumps(r))
    elif cmd == "snooze":
        k, h = sys.argv[2], float(sys.argv[3])
        if not k.startswith("watch:") or not 0 < h <= 12:
            raise SystemExit("snooze: watch keys only, 0 < hours <= 12")
        sn = read_json(STATE / "snooze.json", {})
        sn[k] = now_ms() + int(h * 3600_000)
        write_json(STATE / "snooze.json", sn)
        print(f"snoozed {k} for {h} h")
    else:
        raise SystemExit(f"unknown command {cmd}")
