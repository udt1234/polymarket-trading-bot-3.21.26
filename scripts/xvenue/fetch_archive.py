"""Pull archived cross-venue L2 days back from the Google Drive archive to the Dell.

The HP recorder keeps ~4 days hot and offloads finished days to the Shared Drive
"PM xvenue L2 archive". This restores days into _DataMetricPulls/l2_history/xvenue_archive/
(same layout as xvenue/), never into xvenue/ itself (Syncthing receiveonly folder).
Read-only login: Drive-only service account key with the drive.readonly scope.
The HP offload is append-only: a changed file gets a new same-name copy, so the newest
createdTime wins. The _ops/ bookkeeping folder is never restored.

  python scripts/xvenue/fetch_archive.py --list
  python scripts/xvenue/fetch_archive.py 20261207 20261209-20261211 --venue polymarket --category Sports
"""
import argparse
import datetime as dt
import hashlib
import os
import re
import sys
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

REPO = Path(__file__).resolve().parents[2]
DEST = REPO / "_DataMetricPulls" / "l2_history" / "xvenue_archive"
DRIVE = os.environ.get("XV_DRIVE_ID", "0AKNFhtsCTTZMUk9PVA")
KEY = os.environ.get("XV_DRIVE_SA", str(Path.home() / ".credentials" / "xv-drive-offload.json"))
ROOT_NAME = os.environ.get("XV_DRIVE_ROOT", "xvenue")
FOLDER = "application/vnd.google-apps.folder"
DAY = re.compile(r"^\d{8}$")


def drive():
    c = service_account.Credentials.from_service_account_file(KEY, scopes=["https://www.googleapis.com/auth/drive.readonly"])
    return build("drive", "v3", credentials=c, cache_discovery=False)


def children(d, parent):
    out, tok = [], None
    while True:
        r = d.files().list(q=f"'{parent}' in parents and trashed=false", corpora="drive", driveId=DRIVE,
                           includeItemsFromAllDrives=True, supportsAllDrives=True, pageSize=1000, pageToken=tok,
                           fields="nextPageToken,files(id,name,mimeType,md5Checksum,size,createdTime)").execute()
        out += r["files"]
        tok = r.get("nextPageToken")
        if not tok:
            return out


def root(d):
    top = [f for f in children(d, DRIVE) if f["mimeType"] == FOLDER and f["name"] == ROOT_NAME]
    if len(top) > 1:
        sys.exit(f"{len(top)} folders named {ROOT_NAME} at Drive root; refusing to guess")
    return top[0]["id"] if top else DRIVE


def walk(d, parent, days, venue, category, rel=()):
    for f in children(d, parent):
        path = rel + (f["name"],)
        if f["mimeType"] == FOLDER:
            if (DAY.match(f["name"]) and days is not None and f["name"] not in days) or path == ("_ops",):
                continue
            yield from walk(d, f["id"], days, venue, category, path)
            continue
        stem = f["name"].split(".")[0]
        day = next((p for p in path[:-1] if DAY.match(p)), stem if DAY.match(stem) else None)
        if day is None or (days is not None and day not in days):
            continue
        if venue and path[0] not in (venue, "_pairs") and not (path[0] == "_meta" and path[1] == venue):
            continue
        if category and path[0] not in ("_pairs", "_meta") and path[1] != category:
            continue
        yield path, f


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def fetch(d, f, path):
    if path.exists() and path.stat().st_size == int(f["size"]) and md5(path) == f["md5Checksum"]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "wb") as fh:
        dl = MediaIoBaseDownload(fh, d.files().get_media(fileId=f["id"], supportsAllDrives=True), chunksize=32 << 20)
        done = False
        while not done:
            _, done = dl.next_chunk(num_retries=5)
    if md5(tmp) != f["md5Checksum"]:
        tmp.unlink()
        sys.exit(f"md5 mismatch after download: {path}")
    os.replace(tmp, path)
    return True


def expand(specs):
    days = set()
    for s in specs:
        a, _, b = s.partition("-")
        lo = dt.datetime.strptime(a, "%Y%m%d").date()
        hi = dt.datetime.strptime(b or a, "%Y%m%d").date()
        days |= {(lo + dt.timedelta(n)).strftime("%Y%m%d") for n in range((hi - lo).days + 1)}
    return days


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("days", nargs="*", help="YYYYMMDD or YYYYMMDD-YYYYMMDD")
    ap.add_argument("--list", action="store_true", help="list archived days, download nothing")
    ap.add_argument("--venue", choices=["kalshi", "polymarket"])
    ap.add_argument("--category")
    ap.add_argument("--dest", type=Path, default=DEST)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.list and not a.days:
        ap.error("give days, or --list")
    d = drive()
    top = root(d)
    newest = {}
    for path, f in walk(d, top, None if a.list else expand(a.days), a.venue, a.category):
        if path not in newest or f["createdTime"] > newest[path]["createdTime"]:
            newest[path] = f
    files = list(newest.items())
    if a.list:
        per = {}
        for path, f in files:
            day = next(p for p in (*path[:-1], path[-1].split(".")[0]) if DAY.match(p))
            n, b = per.get(day, (0, 0))
            per[day] = (n + 1, b + int(f["size"]))
        for day in sorted(per):
            print(f"{day}  {per[day][0]:5d} files  {per[day][1] / 1e9:7.2f} GB")
        print(f"{len(per)} days archived")
        return
    if not files:
        sys.exit("nothing archived for those days and filters")
    total = sum(int(f["size"]) for _, f in files)
    if a.dry_run:
        print(f"{len(files)} files, {total / 1e9:.2f} GB would go to {a.dest}")
        return
    got = sum(fetch(d, f, a.dest.joinpath(*path)) for path, f in files)
    print(f"{got} downloaded, {len(files) - got} already current, {total / 1e9:.2f} GB, md5 verified, in {a.dest}")


if __name__ == "__main__":
    main()
