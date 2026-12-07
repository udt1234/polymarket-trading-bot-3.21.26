"""Unified reader for our Polymarket L2 order-book history repository.

TWO redundant sources, ONE normalized schema (verified 100% match 2026-07-02):
  - 'pmxt'    : free archive.pmxt.dev backfill + forward, COMPLETE tick-level L2 for every market,
                2026-04-13 -> now. Dirs: _DataMetricPulls/l2_history/pmxt + _DataMetricPulls/pmxt_pulled.
                This is the COMPLETE history -> default source for backtests.
  - 'recorder': OUR OWN 24/7 Railway recorder (`tweet-recorder`), 2026-06-23 -> now, at
                _DataMetricPulls/recordings_pulled. Redundant copy so we never depend on a 3rd party.

Schema (both): recv_ts(sec float), ts(ms UTC int), event_type(book|price_change|last_trade_price|
tick_size_change), series, slug, bucket, outcome(YES|NO), asset_id, market(0x conditionId), price,
size, side, best_bid, best_ask, data(book depth JSON {"bids":[{price,size}],"asks":[...]}).
"""
import glob
from pathlib import Path
import duckdb
ROOT = Path(__file__).resolve().parents[3]
DM = ROOT / '_DataMetricPulls'
SRC = {'pmxt': [DM/'l2_history'/'pmxt', DM/'pmxt_pulled'], 'recorder': [DM/'recordings_pulled']}

def _files(source):
    dirs = SRC['pmxt'] + SRC['recorder'] if source == 'both' else SRC[source]
    import os
    # recorder {series}.parquet entries are DIRECTORIES of per-day files (since 2026-07-03)
    hits = [f for d in dirs for f in glob.glob(str(d/'*.parquet')) + glob.glob(str(d/'*.parquet'/'*.parquet'))]
    return [f for f in hits if os.path.isfile(f)]

def read_l2(tokens=None, since_ms=None, until_ms=None, event_types=None, series=None, source='pmxt', cols='*'):
    """Filtered read across the L2 repository. ALWAYS pass tokens and/or a time range; the files
    are huge. Returns a pandas DataFrame (or None if the repo is empty)."""
    files = _files(source)
    if not files:
        return None
    arr = '[' + ','.join("'" + f.replace('\\', '/') + "'" for f in files) + ']'
    w = []
    if tokens: w.append("asset_id IN (" + ','.join("'" + str(t) + "'" for t in tokens) + ")")
    if since_ms is not None: w.append(f"ts >= {int(since_ms)}")
    if until_ms is not None: w.append(f"ts < {int(until_ms)}")
    if event_types: w.append("event_type IN (" + ','.join("'" + e + "'" for e in event_types) + ")")
    if series: w.append("series IN (" + ','.join("'" + s + "'" for s in series) + ")")
    where = ' AND '.join(w) or 'TRUE'
    return duckdb.connect().execute(f"SELECT {cols} FROM read_parquet({arr}) WHERE {where}").df()

XV = DM / 'l2_history' / 'xvenue'
XV_ARCHIVE = DM / 'l2_history' / 'xvenue_archive'
XV_KEY = {'kalshi': 'ticker', 'polymarket': 'asset_id'}

def _xv_glob(sub, pattern):
    """Live Syncthing copy plus days restored from Drive (scripts/xvenue/fetch_archive.py); live wins per relpath."""
    seen = {}
    for root in (XV_ARCHIVE, XV):
        for f in (root / sub).glob(pattern):
            seen[f.relative_to(root).as_posix()] = f
    return [seen[k] for k in sorted(seen)]

def _xv_files(venue, since_ms, until_ms, categories):
    import datetime as dt
    day = lambda ms: dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime('%Y%m%d')
    lo = day(since_ms) if since_ms is not None else '00000000'
    hi = day(until_ms) if until_ms is not None else '99999999'
    return [str(f).replace('\\', '/') for f in _xv_glob(venue, '*/*/*.parquet')
            if lo <= f.parent.name <= hi and (not categories or f.parent.parent.name in categories)]

def read_xvenue(venue, since_ms=None, until_ms=None, markets=None, event_types=None, categories=None, cols='*'):
    """Cross-venue recorder (HP `xvenue-recorder@*`, 2026-12-07 -> now), Kalshi + Polymarket books and
    trades for every market in a matched series. venue 'kalshi' (key `ticker`) or 'polymarket' (key
    `asset_id`). Files: xvenue/{venue}/{category}/{YYYYMMDD}/{HH}.parquet, filtered on recv_ms.
    Kalshi: orderbook_snapshot (data=book JSON) then orderbook_delta (price, size=delta) per ticker in
    seq order; trade (price=yes price, size=count, side=taker_side). Polymarket: YES token only (the NO
    book is an exact mirror: price 1-p, same size, side flipped): book (data=bids/asks), price_change
    (size = new absolute level size), last_trade_price, tick_size_change. Order by recv_ms, rx_seq."""
    files = _xv_files(venue, since_ms, until_ms, categories)
    if not files:
        return None
    w = []
    if markets: w.append(f"{XV_KEY[venue]} IN (" + ','.join("'" + str(m) + "'" for m in markets) + ")")
    if since_ms is not None: w.append(f"recv_ms >= {int(since_ms)}")
    if until_ms is not None: w.append(f"recv_ms < {int(until_ms)}")
    if event_types: w.append("event_type IN (" + ','.join("'" + e + "'" for e in event_types) + ")")
    arr = '[' + ','.join("'" + f + "'" for f in files) + ']'
    return duckdb.connect().execute(f"SELECT {cols} FROM read_parquet({arr}, union_by_name=true) WHERE "
                                    f"{' AND '.join(w) or 'TRUE'} ORDER BY {XV_KEY[venue]}, recv_ms, rx_seq").df()

def xvenue_meta(venue, day=None):
    """Market metadata captured at record time (fees, rules, tick, start time, outcome names). Map
    outcomes across venues by NAME (Kalshi yes_sub_title vs Polymarket group_item_title/outcomes),
    never by ticker order. One row per market per change (meta_hash); day='YYYYMMDD' or all days."""
    files = _xv_glob(f'_meta/{venue}', f"{day or '*'}.parquet")
    if not files:
        return None
    arr = '[' + ','.join("'" + str(f).replace('\\', '/') + "'" for f in files) + ']'
    return duckdb.connect().execute(f"SELECT * FROM read_parquet({arr}, union_by_name=true)").df()

def coverage(source='both'):
    """{source: {files, rows, min_ts, max_ts}} so we always know what the repository holds."""
    out = {}
    for src in (['pmxt', 'recorder'] if source == 'both' else [source]):
        files = _files(src)
        if not files:
            out[src] = {'files': 0}; continue
        arr = '[' + ','.join("'" + f.replace('\\', '/') + "'" for f in files) + ']'
        r = duckdb.connect().execute(f"SELECT count(*) n, min(ts) mn, max(ts) mx FROM read_parquet({arr})").fetchone()
        out[src] = {'files': len(files), 'rows': int(r[0]), 'min_ts': r[1], 'max_ts': r[2]}
    return out
