# Shadow Foretest: 2-day Elon calibrated pace edge

Forward (out-of-sample) test of the one edge that survived backtesting: on **2-day**
Elon tweet-count markets, at **~50% of the window**, the calibrated pace model called
the winning bracket **77% vs the market's 55%** (backtest, n=22). This harness checks
whether that holds live. No capital, no orders. It only logs and scores.

Harness: `scripts/foretest/shadow_foretest.py`

## How it works
- **Model dispersion** is learned from realized 2-day projection errors (historical
  auctions, X-API counts). At the halfway mark: `proj = count_so_far / 0.5`, predictive
  final `= proj * {historical ratios}`, bracket prob = share of samples landing in it.
- **Prices** are pulled LIVE from the Polymarket CLOB order book at snapshot time
  (per-bracket YES best bid/ask -> mid). Bracket->YES-token map comes from the
  recorder parquet (token IDs are stable). Falls back to the recorder slice if CLOB
  is unreachable.
- **Count** comes from xTracker, the market's resolution source (free, no auth). The
  tracking is matched by its noon-ET window, then its hourly stats are summed over
  [window start, min(now, halfway)). Fails closed: an API error, a count of 0, or a
  count below the last snapshot for the same market exits nonzero and logs nothing, so
  the HP job DMs Slack.
- Each snapshot logs model vs market argmax + disagreement bets to `shadow_log.parquet`.
  `--score` joins logged snapshots to resolved winners and prints the running tally.

## Run it live (the two refresh steps + snapshot)
```
# 1) refresh recorder prices off Railway (free; needs the recorder URL + token)
python ../polymarket-tweet-recorder/pull_and_merge.py --url https://<recorder>.up.railway.app --token <RECORDER_TOKEN>

# 2) see which 2-day markets are live and their elapsed %
python scripts/foretest/shadow_foretest.py --list

# 3) snapshot a market that is ~50% elapsed (live xTracker count, free)
python scripts/foretest/shadow_foretest.py --snapshot <slug>

# 4) after the market resolves, score it (re-run any time; accumulates)
python scripts/foretest/shadow_foretest.py --score
```

## Hands-free (already scheduled)
The HP Laptop systemd timer `polymarket-foretest.timer` runs `--auto` at 08:00 and 20:00 ET
(deployed by `scripts/hp_laptop/deploy.py`, log `/srv/polymarket/logs/foretest.log`). It
snapshots any live 2-day market at 40-70% elapsed that isn't already logged in the last
18h. Count = xTracker (free), prices = live CLOB (free). A nonzero exit DMs Slack.
NOTE: `--auto` only sees markets already in the local recorder parquet; the 05:00 ET
recorder pull keeps it current so new markets get their YES-token map.

## Invalid rows (2026-07-02 to 2026-12-01)
The count source broke on 2026-07-02: the IFTTT sheet returned 0, then 404 from October,
and the old code logged count=0 instead of failing. Every row logged from 2026-07-02
until the xTracker fix (2026-12-01) has count=0 and no model probabilities. They stay in
`shadow_log.parquet` as history but are not a foretest sample. `--score` drops them
(`INVALID_FROM` in the harness keeps only pre-July rows and `count_src == 'xtracker'`).

## Promotion gate (before risking any capital)
Hold the snapshot for ~15-20 fresh 2-day markets. Only promote to micro-size live
trading if the live **model argmax-picks-winner rate stays clearly above the market's**
(target ~70%+ vs ~55%), maker-fills only. If it collapses to parity, the backtest edge
was small-sample noise. Stop.
