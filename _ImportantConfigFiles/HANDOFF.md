# PolyMarket Bot — Handoff

## 2026-11-24: Recorders blind Nov 12 to 25 (Gamma gzip rule, FIXED Nov 25), Tier 3 status, White House study

- DATA FACT, root cause: Gamma `/events` now returns HTTP 406 `gzip_required` for any page with limit > 50 unless the request sends `Accept-Encoding: gzip`. Probed 2026-11-24: limit 50 OK, limit 51/100/500 fail; `/markets?limit=100` still OK. The switch happened between Nov 12 07:25 and 17:07 UTC.
- DATA FACT, impact: `polymarket-tweet-recorder/tweet_market_recorder.py` `gget()` uses urllib with no gzip header, and `discover()` calls `/events?...&limit=500`. Every rediscover fails, logs once and keeps the old token map. Last token maps: main 2026-11-12 07:25 UTC, thin 2026-11-11 20:25 UTC. No market created after that was ever subscribed. `/health` still says ok on both services.
  - Main recorder fell from about 2,878 chunks and 100 to 430 MB/day (through Nov 19) to 16 to 23 MB/day from Nov 21. Only the November monthly Elon market is still captured.
  - Thin recorder fell to 1 to 7 chunks/day from Nov 21.
  - Lost for good: Elon weekly and 48h from about Nov 14, Trump Truth Social from Nov 14, White House Nov 17-24.
- FIXED 2026-11-25. Recorder commits fd4030a (gzip header, plus a throttled Telegram alert after repeated discover failures) and 4d47d05 (`pull_and_merge.py` now merges one day at a time, writes atomically, dedupes, and quarantines a corrupt day file as `.corrupt`). Both Railway recorders redeployed; fresh token maps and normal chunk counts confirmed. Bot PR 125 fixes `ev_pacer.py` and `10_fresh_gamma_rebuild.py` the same way. `PolyMarket/data-tools/pull_trades.py` is not affected (httpx, `/markets`).
- Lost for good: Elon weekly, Elon 48h and Trump about Nov 14 to 25; White House Nov 17 to 24.
- Recurring jobs MOVED to the HP Laptop (Sir 2026-11-25). openclaw systemd user timers: `polymarket-recorder-pull.timer` daily 05:00 ET (main then thin, both `--prune`) and `polymarket-foretest.timer` 08:00 and 20:00 ET. Runner `/srv/polymarket/run_job.py`, logs `/srv/polymarket/logs/`, Slack DM on failure. Redeploy from the Dell with `python scripts/hp_laptop/deploy.py`.
- Syncthing sends `recordings_pulled` and `foretest` from the HP Laptop (send-only) to the Dell (receive-only). The Dell copies are a read-only mirror now. udt123's Syncthing reads the openclaw files through POSIX ACLs (`u:udt123:rX`, default plus recursive), because its user manager predates the `polymarket` group. `.stignore` skips `*.tmp` and `.*.corrupt`.
- Dell tasks `\Polymarket Recorder Chain` and `\ElonShadowForetest` are DISABLED, not deleted. Never re-enable them: two pullers with `--prune` race on the same server files.
- 2026-11-30: the thin pull was OOM-killed every night Nov 25 to 30 with no alert (default `OOMPolicy=stop` killed the runner too). Thin backlog about 34k chunks from Nov 14. Fix: recorder PR udt1234/polymarket-tweet-recorder#1 merges in 1M-row batches and splits big days into `{day}-N.parquet` parts; PR 125 adds `MemoryMax=6G`, `OOMPolicy=continue` and moves RECORDER_TOKEN from argv to env. Deployed to the HP Laptop 2026-11-30 17:23 ET. VERIFIED 2026-12-01: the Nov 30 catch-up thin pull hit the 4 h runner timeout with no OOM (batches kept), and the Dec 1 05:00 run finished `[ok] thin_pull` in 5,794 s, MemoryPeak 3.06 GB; thin day files through Nov 25 (trump-truth-social through Dec 1) are on the HP and the Dell mirror. Recorder PR 1 merge redeploys both Railway recorders (brief capture gap).
- OPEN (owner vAI, tracker work_state `hp-laptop-migration`): Elon shadow foretest has logged `count=0 proj=0` since about July 2 (IFTTT sheet returned 0, then 404 since October; X-API parquet fallback is stale), so its output is unusable. Fix = xTracker official count, fail closed. Also: foretest `refresh_recorder` 120 s timeout always fires; optional RECORDER_TOKEN rotation.

**Tier 3 (recorder-thin real L2):** cz, khamenei, nycmayor and ted-cruz have about 3.5 weeks (Oct 27 to about Nov 20). trump-truth-social and zelenskyy have about 2.5 weeks locally. Capture is now dead, and Polymarket listed no new thin-series markets after Nov 17-24. The thin-series NO-tail rescore is capped at that window.

**White House study (Sir's hypothesis: WH posting is steadier than Elon):**
- DATA FACT (xTracker posts, Jun 5 to Oct 27): weekly total CV 0.123 WH vs 0.484 Elon; rolling 7-day CV 0.147 vs 0.279; daily CV only 0.42 vs 0.54. Hypothesis CONFIRMED on the settlement quantity (the weekly count).
- WH is schedule driven: weekdays about 36/day, weekends about 17 to 18, 99% of posts 6am to midnight ET. No auto-pinger signature: 2.6% of posts land on :00 seconds, which looks random.
- The catch: the ladder is fixed (<20 up to 180-199, then 200+; 11 brackets). Winners since June: 200+ 27 times, 180-199 11 times, 160-179 3 times. Every week since Sep 4 resolved 200+. The regularity turned it into a near-binary, thin market: canonical volume fell from $150k to $265k/week in spring to a $13k median over the last 5 weeks (Elon about $3.5M).
- Polymarket listed NO WH weekly market after Nov 17-24 (Gamma and public search). Discontinued or paused is UNVERIFIED.
- Data on hand: about 40 full-lifecycle WH events with real recorder L2 (43 events, Jun 19 to Nov 20; 171 to 2,040 trade prints per event, about 170 to 500 in Oct; $3k to $35k recorded notional per event). That clears the n >= 20 to 30 bar.
- Count rule NOT locked: canonical `event_tweetcount` matches xTracker in only 23 of 62 resolved WH events, and xTracker often matches the winning bracket when `event_tweetcount` does not. `whitehouse-daily-tweets.parquet` also holds a duplicate `arch-white-house-of-tweets-may-19-may-26-2026` row with count 0. Lock the WH count rule before any WH backtest.
- NEXT (owner vAI, needs Sir's pick):
  1. DONE 2026-11-25: recorder fixed and capture verified.
  2. Run the same regularity test on Trump Truth Social (still listed, Nov 17-24 volume about $230k) and Elon 48h.
  3. The historical WH question ("was 200+ underpriced at T-k hours?") goes to @backtest-builder, then @backtest-auditor, on the about 40 recorded events, after the count rule is locked. Record only: the market is not listed now.

## 🔥 2026-11-03: Supabase Disk IO budget alert (project `xdonwowgqvmtrduikaon`): cause found, fixes NOT applied
Alert email Nov 2 11:50 PM ET: "running out of Disk IO Budget". Instance (pg_settings): shared_buffers 320 MB, effective_cache_size 960 MB, max_connections 60, work_mem 3.5 MB, so a Micro-class box (INFERRED) holding a 5 GB DB. Most reads miss RAM and hit disk.
- DATA FACT, cause #1, the tracker dashboard (PolyPulse_Web `/api/data`, `app/lib/supa_auctions.ts:163`). In the last 24h: 23,592 GETs on `tracker_prices` and 6,750 on `tracker_orderbook`. That is about one board load every 44s, which matches the client poll (`useDashboardData.ts:6`, REFRESH_MS 45000). `/api/data` is `force-dynamic` with no server cache. The poll keeps running while the tab is hidden, so one open tab polls 24/7. Each load pages 12 times with `limit=1000&offset=N` (`sbAll`, line 101). Every page re-runs the whole query. EXPLAIN on page 12: 73,164 rows read through `tracker_prices_latest (slug, range, ts DESC)`. `range` sits between slug and ts, so the index walks about 5,700 index pages. The sort then spills 6 MB to temp disk. Totals since Aug 31 (pg_stat_statements): 818.7M blocks read (about 6.5 TB) and 20M temp blocks written. The old unscoped `order=ts.asc` read wrote another 77.9M temp blocks; it is gone from the 24h logs.
- DATA FACT, cause #2, poller retention (`PolyPulse_Web/poller/poll.py:395` `prune()`). It runs `DELETE ... WHERE ts < now-14d` on `tracker_prices` and `tracker_orderbook` every cycle: 229 times a day, about every 6 min. No index leads with `ts`, so each run scans the whole table: about 65 MB and 51 MB of disk reads per call, 2.5 s and 2.0 s each.
- DATA FACT, size: `price_snapshots` is 2.6 GB / 11.9M rows (new-bot `engine.py:273`, hourly upsert, 6 indexes). Retention is 180d (`api/services/retention.py:13`) and the oldest row is Jul 6, so 0 deletes is correct. It keeps growing until about Jan 2. `whale_movements` is 949 MB (`scripts/track_whales.py`) with NO retention entry at all. Lower priority: hot upsert churn on small tracker tables (tracker_brackets 5.97M updates); `signals` approved read at 846 ms (no created_at index).
- FIX PLAN, ranked, owner vAI, blocked on Sir's go. All free.
  1. Dashboard: skip the poll while `document.hidden` and reload on visibilitychange. Cache the Supabase payload server-side for 30 to 60s.
  2. Dashboard: replace the 12-page OFFSET read with one Postgres RPC that returns a 15-min downsampled series per (slug, range) plus the latest bid/ask per bracket. That cuts about 73k rows per load to a few thousand.
  3. DB: `create index concurrently` on `tracker_prices (slug, ts desc)`, `tracker_prices (ts)` and `tracker_orderbook (ts)`.
  4. Poller: prune hourly, not every cycle.
  5. Add `whale_movements` to retention. Cut the `price_snapshots` window to 60d after a parquet archive (`scripts/archive_supabase_to_parquet.py`).
  6. Upgrade compute only if the alert repeats after 1 to 4.
  Deploy targets are UNVERIFIED: the tracker.xagency.com host and the poller's Railway service must be confirmed before shipping.

## ⚰️ 2026-10-27: Pure-maker momentum scalp: @backtest-auditor FAIL

- Script `_DataMetricPulls/pacing_backtest/pure_maker_momentum_scalp.py` comes from branch `claude/polymarket-momentum-backtest-2IDby` (f1a8d85). It was not built by @backtest-builder. It was run on canonical `api_trades_v2`, and the audit log is `_DataMetricPulls/pacing_backtest/audits/pure_maker_momentum_scalp_2026-10-27.md`.
- **Why it is dead (numbers after the 3 Codex fixes, @backtest-builder rerun, @backtest-auditor FAIL unchanged):**
  - Spec TOTAL +0.886 is below its own booked rebate (+10.190); never quote it. Ex-rebate it is -9.304, 95% CI [-13.823, -4.640] by auction (n=152), negative in 2024, 2025 and 2026.
  - The problem is structural. 0 of 289 resolution holds won. Break-even needs 63.3% target hits and it got 55.8%.
  - Per fill ex-rebate the trigger (-0.0142) is worse than the zero-edge control (-0.0059). Control "profit" +20.52 is +31.16 rebate on -10.64.
  - Pre-fix numbers (ex-rebate -4.446, CI [-8.19, -0.56]) are superseded: the liquidity filter understated No-print USD, which cut the universe in half.
- **Branch state:** fixes, regenerated results and the appended rerun audit section committed (27b6d04) and pushed on `claude/polymarket-momentum-backtest-2IDby`, PR https://github.com/udt1234/polymarket-trading-bot-3.21.26/pull/119 (record only, nothing deploys). All 3 Codex threads answered and resolved. MERGED to master 2026-10-29 (ac28d4f). Ledger and equity are gitignored.
- **OPEN (owner vAI, low priority, record-only script): auditor leftovers on PR #119.** HIGH: `control_verdict` and the results.md header test control profit WITH rebate (lines 394 to 396), so the "FILL MODEL IS FANTASY" label is right for the wrong reason. MEDIUM: RUN_META `git_sha` is ac0b116 although the run came from a dirty tree, and `net_pnl_usdc` leads with the rebate-inflated 0.886. Fix through @backtest-builder only if the script is reused.
- **DONE 2026-10-27: stale doc fixed.** CLAUDE.md named `_raw_imports/whale_analysis/` (969 files) as the frozen raw archive in three places. That directory does not exist; every canonical builder reads `_raw_imports/api_trades_v2/` (300 files).
  - CLAUDE.md was split from 258 to 142 lines so `context_budget_guard.py` allows edits. Detail moved verbatim to `_ImportantConfigFiles/SPIKE_BRACKETS.md`, `_ImportantConfigFiles/DATA_LAYER.md` (retention + canonical) and `_ImportantConfigFiles/MODULE_QUICK_RULES.md`, with one-line pointers left in CLAUDE.md.
  - All three whale_analysis references now point at `api_trades_v2`. Committed (86e2052) on `docs/claude-md-split`, PR https://github.com/udt1234/polymarket-trading-bot-3.21.26/pull/118, MERGED to master 2026-10-29 (287cdc0).
- **OPEN (owner vAI, needs Sir's pick): builder 09 is disconnected from the pipeline.** `scripts/canonical/09_repull_trades_from_api.py:34` writes `_raw_imports/api_trades/`, but 03 and 04 read `_canon.RAW_DIR` = `api_trades_v2/`, so a 09 re-pull is silently ignored by every rebuild. Options: repoint 09 to `RAW_DIR` (then run 04), or delete 09. Documented in `DATA_LAYER.md` (Codex P1 on PR #118).
- **OPEN (needs Sir's pick): .md line cap conflict.** Project CLAUDE.md says all .md files max 150 lines; Sir's global rule caps on-demand files at 500. 9 files in `_ImportantConfigFiles/` exceed 150 (HANDOFF 452, BUILD_SPEC 361, MODULE_ARCHITECTURE 190, others). Pick one rule; if 150, split those files.
- **OPEN (owner vAI, fix when next touched): two latent bugs in `bracket_hit_backtest.py:38`.**
  - It uses `start_utc` to get the year, which puts `january-1-january-3` and `january-2-january-9` a year early.
  - Gate any new tape-replay backtest on tape end before window end. 30 of 273 tapes stop more than 1h early.
  - NEW from the rerun audit: the sibling-event regex `arch-|higher-bra|lower-bra` at `bracket_hit_backtest.py:35` matches "march-", so it drops every March auction.
- **Lead gone:** the old matched momentum-vs-non-momentum +0.016 per fill did not survive the fixes. The rerun matched diagnostic is +0.0015 per order, CI [-0.0036, +0.0062], and its sign flips by band and by year. Do not re-open without a new information source.

## 🧪 2026-10-27: "Buy NO on the tail" study (DONE: auditor WARN, no edge, no bot)

Sir's idea: buy NO on Elon 2-day 115-139 every auction, then find the same play on every tweet series, then build a bot.
- VERIFIED: Elon 2-day auctions resolving at 115+: Jan 10/13, Feb 3/12, Mar 2/13, Apr 1/13, May 1/13, then 0 of 65 from June through Oct 26. Frequency claim holds; the audit found no edge at the NO price (verdict below).
- DONE: @backtest-builder built `scripts/canonical/16_build_tweet_markets_all.py` (all tweet series to canonical) plus the NO-tail backtest under `_DataMetricPulls/pacing_backtest/no_tail/`, then @backtest-auditor returned WARN (verdict below). Bot build was gated on an audited PASS, so no bot. Do not relaunch either job.
- STALLED 2026-10-27 18:36 UTC, relaunched 21:45 UTC: the first @backtest-builder died mid-run (its last API call got no reply). Its Tier A rebuild reached 5 of 201 auctions (cache `_tierA_cache/c59a63d5`; default and `_harsh` runs unfinished) and builder 16's clob prices pull stopped at 4443 of 11321 tokens. Both resume from cache/state. An earlier Tier A report (71 auctions) exists but is UNAUDITED: do not quote it. Owner: vAI. UPDATE about 20:20 EDT: the relaunched builder FINISHED all runs (builder 16 prices 11321/11321; recorder days Jun 23 to Oct 27 pulled via new `no_tail/pull_recorder_missing.py`; Tier A default cache c59a63d5 and `_harsh` cache 356de3e7; both Tier A reports; Tier B; RUN_META). @backtest-auditor then audited them (log `audits/no_tail_2026-10-27.md`). Risks the builder flagged for the auditor: survivorship (the Apr 13 and May 20 Elon 48h auctions sit in the L2 gap); RUN_META git_sha 8c39a03 predates the script edits; zero-edge control passes pooled but fails 1 of 116 literal sub-cells (default run). Nothing committed; all `no_tail/` files untracked. VERDICT 2026-10-27 (@backtest-auditor, log `audits/no_tail_2026-10-27.md`): WARN on all three (Tier A default, Tier A harsh, Tier B), no fatal. Sir's 115-139 NO play: NO EDGE ESTABLISHED. V1 pooled +2.69% over 77 auctions with 0 losses, but fair pricing gives 0 losses about 12% of the time (P=0.124), one loss erases about 37 wins, and adding the Apr 11-13 loss (no L2, so excluded) cuts ROI to about +0.8%, negative at the 50% decision point. INFERRED: regime-contingent carry (115+ hit 10 of 13 in January, 0 from June to October). Tier A's only TRAIN-passing cell is a regime effect (-10.9% before Apr 13, +9.3% after). Tier B thin-series winners (ted-cruz, nycmayor) are overround artifacts at unfillable displayed prices. Decision: no bot and no foretest as an edge test. OPEN, owner vAI, to turn WARN into PASS: commit the scripts and re-emit RUN_META; report the play with and without a proxied Apr 11-13 auction; drop the `noseries` bucket and dedupe the twice-listed Aug 20-22 window; pre-register the exact-test control gate. OPEN, owner vAI, blocked on data: once recorder-thin has several weeks of L2 (started Oct 27 19:21 UTC), re-score the thin series on real spreads and fills.
- DONE 2026-10-29: trade-by-trade audit Sheet for Sir (he asked to see the math): https://docs.google.com/spreadsheets/d/1bz5yYsWxJ4qfBuNtgkL1ECxI3Z6QM9yxKg9r7VTsk5s/edit . Tabs Read Me / Summary / Trades (257 V1 buys, live formulas) / By Auction / Apr 11-13 What-If. Build script in the session scratchpad (`build_sheet.py`); copy it into `no_tail/` when the scripts get committed. VERIFIED this session: (1) entry prices match the Polymarket data-api `/trades` tape: 212 of 257 buys had real taker NO buys within 30 min, median entry minus real VWAP 0.0000, mean +0.0011, 200 of 212 within 1 cent; (2) Gamma/CLOB report 75 of 78 markets `culture_fees` rate 0.05 takerOnly, 3 report `zero_fees` (Oct 19-21, Oct 22-24, Oct 24-26); (3) Apr 11-13 at real taker prices (0.986 / 0.987 / 0.878 / 0.711) loses $201.09, so combined profit is $89.21 on $10,944.96 (+0.82%), negative at the 50% buy point (-0.28%). OPEN, owner vAI, folds into the WARN-to-PASS rerun: the builder charged 0.05 on the 3 zero-fee markets (+$0.95 understated profit, immaterial); use the real-API Apr 11-13 prices in place of the Tier B proxy; Aug 20-22 is listed twice on Polymarket (dedupe). OPEN, Sir decides: shelve the play, or paper test it as a fill and execution measurement only.
- DONE 2026-10-31: Sir's regime-ladder idea for the Elon 2-day market: buy YES on the 2 low brackets (<40, 40-64) in the low regime, slide the pair up in the high regime following his trend. DATA FACT (probe, `canonical/tweet_markets/events/elon-tweets-48h.parquet`, 129 resolved windows Jan 1 to Oct 24): bracket layout is fixed 25-wide (<40, 40-64, 65-89, 90-114, 115-139, ...); a bracket at or below 64 won 0 of 14 in Jan, 4/12 Feb, 4/13 Mar, 5/13 Apr, 9/13 May, 9/13 Jun, 8/13 Jul, 12/15 Aug, 10/12 Sep, 3/11 Oct. Regime is persistent month to month and turned up in October. The clean X-API post file ends Jun 29, so the trend signal must come from settled winning brackets (always known at the next window's open), not post counts. Draft pre-registered spec, fixed params, no search: signal = median winning-bracket index of the last 3 resolved windows; Arm A (Sir's rule) buys the pair (median-1, median), so a 40-64 median buys <40 + 40-64; Arm B slides to (median, median+1) above the low regime; Arm C control always buys <40 + 40-64; Arm D control buys the adjacent pair the market prices highest at entry. Entry at window open, $50 per bracket, hold to resolution, maker post-only primary (zero fee) with taker reference, real L2 Apr 13 to Oct 26 only, train Apr 13 to Jul 31, held-out Aug 1 to Oct 26, n>=10 gate, report N arms and W windows. HISTORY risk: market priced Elon efficiently in every prior test and Kelly static-combo died to the winner's curse, so the test is whether the pair's price at open is below its hit rate. Owner: @backtest-builder builds, @backtest-auditor audits. APPROVED by Sir 2026-10-31, with two additions: Arm E (Arm A but skip the window after a regime break, last winner 2+ brackets from the prior 3-window median) and a discount ladder answering "what minimum entry gives an edge" (Sir says his limit buys 20-30% under the average price have filled). Levels per bracket: T (taker at ask, reference), M0 (post-only at best bid), M10/M20/M30/M40 (post-only at trailing-24h-VWAP x (1-d)), GTC until window end, through-print fills, 30% queue haircut. N = 5 arms x 6 levels = 30 cells. Key outputs: `breakeven.csv` (fill-conditional win rate vs mean fill price per level) and `adverse_selection.csv` (win rate of filled vs unfilled bids; deep bids may fill only on losing brackets). Output folder `_DataMetricPulls/pacing_backtest/regime_ladder/`. RESULT 2026-10-31: @backtest-auditor verdict WARN (log `_DataMetricPulls/pacing_backtest/audits/regime_ladder_2026-10-31.md`), reproduced to 1e-16. Primary negative result stands: 0 of 60 TRAIN/HELD cells pass; Arm A ALL span T -10.8%, M0 -24.5%, M20 -21.2%, M40 -27.0% (@backtest-builder, confirmed by auditor). No discount level gives an edge: deeper bids fill less often on winners, so the fill-conditional win rate falls about as fast as the price (Arm A <40 leg: fill price 0.272 at T to 0.152 at M40, filled win rate 0.292 to 0.132; edge gap -1c to -4c at every level, CI lower bound -9c to -16c). Unfilled bids won 100% (structural: a winning bracket drifts up and rarely prints under an early bid). Arm D's HELD profit FAILS: an artifact of the transient noon-open book; re-picked from a pre-entry snapshot D is -4.7% to -12.2%. Near-miss, NOT proven: the static 40-64 leg (Arm C upper) shows a point edge of +4c to +6.5c at M10 to M40 (n 47 to 53, CI lower bound -6c to -9c), and the exploratory high-regime 40-64 M20/M30 cell (n=15) is 1 of 324 rows; both are hypotheses for a fresh span, not trades. Survivorship WARN: all 17 excluded windows are in TRAIN. Next: score Sir's real manual-wallet limit fills on these brackets (real queue position, which the backtest cannot model), pending Sir's yes; re-spec Arm D on a settled snapshot only if Sir wants it.
- OPEN 2026-10-27: move backtest compute off the PC so a shutdown never kills a run. Why: the builder agent and its Python jobs run on Sir's PC; recorders already run 24/7 on Railway and are unaffected. NOT Supabase: Edge Functions cap at 256MB RAM, 150s wall clock (free) and 2s CPU per request; free DB caps at 500 MB and storage at 1 GB, and the DB already choked on Disk IO 2026-05-22. Data is ~13 GB of gitignored parquet (recordings_pulled 5.9G, l2_history 3.3G, pmxt_pulled 3.5G), so a cloud box first needs it uploaded to a bucket (Railway bucket pattern already in use). Options: (a) Railway worker service plus bucket, (b) bigger EC2 than the t3.small Dublin box (2 GB, runs the paper bot, too small). Also confirm the irreplaceable pmxt Apr 13 to Aug 1 data has an off-PC copy (OneDrive sync UNVERIFIED). If the builder dies on shutdown: relaunch @backtest-builder with the same brief; Tier A cache and builder 16 state resume. Owner: vAI. APPROVED by Sir 2026-10-27: Railway worker plus data bucket, build it next session. Plan: (1) confirm pmxt off-PC copy: upload `l2_history/pmxt` and `pmxt_pulled` to the new bucket and match file count and bytes, and check OneDrive web shows the folder; (2) verify Sir's Railway plan limits for per-service RAM and volume size (UNVERIFIED; 13 GB may exceed a volume cap, so the worker may only get the series the backtest needs); (3) create the bucket and upload the data; (4) commit the untracked `no_tail/` scripts on a branch so the worker can run them; (5) create the worker service for future long backtest runs, writing outputs back to the bucket (this study's runs finished locally 2026-10-27, so they no longer need it); (6) pull worker results locally for @backtest-auditor. Reads only, no orders, so the Railway geoblock does not apply.
- GAP (root cause found 2026-10-27): pmxt's public archive is DEAD for us. Its hourly files carry 0 rows for our markets from 2026-08-01T09 UTC and return 404 from 2026-08-10T01; archive.pmxt.dev refuses connections. `pmxt_forward.py` never checked the subprocess return code and empty hours write no file, so the daily task "succeeded" with 0 rows for 3 months. Full-depth L2 for Aug 1 to now does not exist anywhere. Done: `PolymarketPmxtForward` task DISABLED; new builder `scripts/canonical/17_build_tweet_trades_all.py` backfills every taker fill from data-api `/trades` into `canonical/tweet_markets/trades/{series}/{YYYY-MM}.parquet` (trade-through fill sim, no depth). Clob prices-history for all series already comes from builder 16.
- DONE 2026-10-27 19:21 UTC: forward full L2 for cz, cruz, khamenei, zelenskyy, nycmayor, trump, elon-tweet-mention now runs on a second Railway service `tweet-recorder-thin` (id `bb398e53-7322-4297-8f67-4389522a532f`, project Polymarket-Manual-2026, own volume + bucket `tweet-recorder-thin-archive`, URL https://tweet-recorder-thin-production.up.railway.app). Same repo (commit aa1b04e) with `PER_SERIES_STALE=0`. Verified: 392 tokens / 6 open series, flushing, `/health` ok, first local pull wrote 6 series to `recordings_pulled/` (+ `tokenmap_thin.json`, `_manifest_thin.json`), `read_l2(source='recorder')` reads it. Daily pull = Windows task `PolymarketRecorderPullThin` 6:30am. Main `tweet-recorder` redeployed on the same commit, unchanged behavior, ~90s capture gap 19:20:23 to 19:21:53 UTC. elon-tweet-mention has no open event yet; rediscovery picks it up within 30 min of creation.
- OPEN: recorder repo commit b1765f9 (`setup_schedule.ps1` registers both pull tasks, fixes the stale `scripts\recorder\` path) is local only. Pushing to `main` redeploys BOTH recorders (~90s gap each). Sir decided 2026-10-27: HOLD, push it together with the next real recorder code change (no standalone push). Owner: vAI.

## ⏸️ 2026-09-07 — ALL MODULES PAUSED BY OWNER

**Sir's instruction.** Every module on the bench is loss-making, so all 7 are `status='inactive'`, `inactive_reason='paused_by_owner'`. The watchdog now honours that reason and will NOT auto-revive them to paper. To resume, set a module back to `status='paper'` and clear `inactive_reason`.

**Why (DATA FACT, computed 2026-09-07 from `positions`):** the bench is down **-$1,217 on a $10k bankroll (-12.2%)**. Not legacy damage from the 22-day dead window: since the 2026-09-04 redeploy it closed 29 positions for **-$182** at a 17% win rate, roughly -$60/day.

| Module | Closed | Realized | Win % |
|---|---|---|---|
| S2 Basket-Hold | 62 | -$398.27 | 14.5% |
| Copytrader | 89 | -$281.87 | 4.5% |
| Arb Scanner | 25 | -$258.65 | 20.0% |
| Market Maker | 4 | -$35.36 | 75.0% |
| Sports Sweep | 10 | -$5.12 | 90.0% |

**Retire the claim that S2 Basket-Hold is the validated survivor.** Live paper says it is the single biggest loser.

### Shipped with the pause
- **Budget freed.** The 4 orphaned Arb Scanner monthly legs opened 2026-07-24 were closed at the touch, realising **-$176.16** that had been sitting unrecognised in unrealised. They were holding $409 of a $500 budget and caused 1,907 `module_budget_cap_500` rejections in 24h. Their post-only unwind asks had been resting since July on books that never came to them, which is why the module's own `_orphan_exits` never cleared them.
- **Circuit breaker fixed (PR #107).** It was ONE global counter, so Arb Scanner's losses blocked 21 S2 and 1 Copytrader signal in a day; state is now keyed `circuit_breaker:<module_id>` and evaluated per module. It also never concluded anything (87 trips, each a 60-min nap, for two months), so 5 trips in 24h now pauses the module with `dead_thesis` and alerts instead of another cooldown.
- **`daily_pnl` is the bot's again (PR #106).** Nothing in the rebuilt bot ever wrote it; the only writer was the rogue JaxBot deploy, which walked `portfolio_value` to -$21,652 on a $10k bankroll. Now computed hourly from positions, unrealised marked to the bid we could actually hit, 62 days of history rebuilt.
- All resting paper orders cancelled. 0 resting, 20 open positions left holding $152 notional.

### State to be aware of
- **20 open positions remain** ($152 notional). A paused module cannot exit its own positions, so they will sit until Sir either resumes a module or flattens them manually.
- `module_health` is an empty table that nothing reads any more. Safe to drop.

## 🚀 2026-09-04 — Dublin box was 100 commits stale; fills restored

**What was wrong:** the bot placed ZERO fills for 22 days (last fill 2026-08-13 10:46 UTC). Root cause was not logic: `polybot@34.245.42.217:~/bot` was sitting on `0f23f10` / branch `feat/newbot-step1-skeleton` (2026-07-26), **100 commits behind master**. The 2026-09-01 nightly-QA fixes (slug year regex, four silent modules, SELL sweep) were merged and never deployed.

**Fixed this session:**
- Box redeployed to `master` (`c093f67`), deps reinstalled, `polybot` restarted. Box hotfix diff saved at `~/prehotfix-20260904.patch` (both hotfixes were already in master).
- Purged 8,448 zombie paper SELL orders (2026-07-10 → 2026-08-20) that the 6h stale sweep never touched.
- RLS enabled on `whale_movements`, `tracker_posts`, `ghost_trap{,2,3}` (Supabase critical advisory). `tracker_posts` keeps a public SELECT policy so the tracker dashboard still reads it; anonymous writes are now blocked.
- PR #102: `risk_manager` duplicate-BUY guard now includes `token_id` (complement-pair arbs were permanently one-legged); `daily_verify` alert now goes to Telegram AND Slack, records `delivered=` in `logs`, and escalates with a consecutive-broken-days streak. `SLACK_WEBHOOK_URL` added to the box `.env`.

**Verified after deploy:** `signals=28 approved=12 paper_fills=4`, then `signals=20 approved=4 paper_fills=7`. S2 Basket-Hold and Copytrader quoting again after weeks of silence; S2 took 2 partial fills, Copytrader 1.

### 👻 Ghost writer FOUND AND KILLED (2026-09-07)
It was **Sir's own Railway account all along**: project `JaxBot`, service `JaxBot`, deployment `6d1fbc46` created 2026-07-26. The service is *configured* as n8n (image `n8nio/n8n`, start command `n8n start`, n8n/Postgres/Redis env only) but had the OLD PolyMarket bot pushed into it, almost certainly a `railway up` from this repo against the wrong linked service. It ran `TradingEngine._run_cycle` every 5 min and `_run_instabuy_check` every 1 min against production Supabase for six weeks.

**Why three key rotations never killed it:** a running container keeps the environment it started with. Rotating the key in Railway, or minting a new one for our own services, does nothing to a process that already holds the old value in memory. Nothing was ever revoked and nothing was ever restarted, so it just kept going.

**Fix applied:** `deploymentRemove(6d1fbc46-6cd0-4be8-b25f-ceefc194fc67)`. No Supabase key deletion was needed and no third party was involved.

**Correction to the 2026-09-04 note:** the earlier claim that the ghost was a FOREIGN deploy not in Sir's Railway was wrong. It came from enumerating Railway with `RAILWAY_API_TOKEN`, which is a **project-scoped** token that only sees 5 projects and cannot even query `me`. Use the account-authed CLI instead: `env -u RAILWAY_API_TOKEN railway list --json` (logged in as darwin@xagency.com). Then log-check EVERY service, including ones whose name has nothing to do with the app.

**Side effect Sir should know:** JaxBot's n8n has therefore been down since 2026-07-26, and the project's Postgres and Redis deployments are also REMOVED. If n8n is wanted back it needs rebuilding.

### Still open after this session
- `polybot-mlb-recorder` volume is FULL — "No space left on device: /data/mlb" every 30s. Recorder has no pruning; needs retention or a bigger volume.
- TwitterAPI.io **WebSocket** returns HTTP 403 on connect (the REST key is valid, 1.8M credits). Hot-path tweet stream is dormant; the 5-min xTracker slow path is unaffected.
- Test suite is stale from the PR #95 rewrite: `test_copy_trading/test_engine/test_risk_manager` fail to import, 9 more fail in `test_executor`/`test_signals`. 70 pass. Same on clean master.
- Arb Scanner still emits ~1,000 signals/day that are rejected on `spread>tol_0.3` for keyword markets with empty books (bid `None`, ask 0.001). Consider gating on a two-sided book before scoring edge.

## 🗄️ Tracker migrated Sheets → Supabase (2026-08-27) — RETIRE THE SHEET
MyPolyTracker (tracker.xagency.com / `PolyPulse_Web`) is now **Supabase-first**, off the Google Sheet in the live path. Store = `PolyMarket Bot` Supabase (`xdonwowgqvmtrduikaon`), `tracker_*` tables, fed 24/7 by Railway service **`tracker-poller`** (project Polymarket-Manual-2026, `PolyPulse_Web/poller/poll.py`). Counts, auctions, pacing/odds/edge, order book, prices, volume, resolved auctions from Supabase; account/positions/portfolio from the bot's `daily_pnl`/`positions`. `buildDashboard` reads the sheet ONLY as fallback. Full detail: `PolyPulse_Web/MIGRATION.md`.

### ⏳ TODO — retire the sheet + Apps Script
1. ✅ DONE 2026-08-27: Supabase path confirmed live — `/api/data` `_source` reports `supabase` (fully off the sheet in the request path). Watch it stays `supabase` day-to-day.
2. ✅ DONE 2026-08-27: `PolyBackup_TweetCounts` Apps Script triggers DELETED (ran `removeAllTriggers` from the editor; Triggers page shows "No results"). The sheet no longer receives writes. Re-install if ever needed via `setupAll`.
3. Optionally archive the `❗PolyMarket // Tracker` sheet read-only for reference.
4. Remove the sheet-fallback path from `PolyPulse_Web/app/lib/sheet.ts` `buildDashboard` + the `GOOGLE_SERVICE_ACCOUNT_JSON` Vercel env var (safe now that Apps Script is off — do after a few days of stable `_source: supabase`).
5. Backfill remaining priors / monthly history if longer averages are wanted (canonical parquet).

## ⏸️ PAUSED MID-RUN (2026-07-26): post-cadence pattern discovery
Sir paused for a machine restart. Nothing is broken, nothing is live, no results were produced yet.

**Where it stopped:** `@backtest-builder` was building the pattern-discovery study and was stopped cleanly during its smoke test. It had written 3 scripts, none validated, none run to completion:
`_DataMetricPulls/pacing_backtest/pattern_discovery_2026-07-26.py`, `pattern_discovery_lib.py`, `pattern_discovery_methods.py`.

**The contract it must obey:** `_DataMetricPulls/pacing_backtest/prereg/pattern_discovery_2026-07-26.md` (written BEFORE any sealed data was opened; fixes the wall dates, the 7 methods, the 4 baselines, the scoring, the trial count and the success criteria).

**To resume:** re-invoke `@backtest-builder` pointing at the prereg + the 3 existing scripts, then `@backtest-auditor`. Two addenda were sent mid-run and must be restated: (1) no silently substituting heuristics for the declared HMM / hazard / Hawkes methods, mark UNVERIFIED instead, and report the exact estimator + hyperparameters + convergence per method; (2) respect the small-sample complexity caps (tree depth 4, k<=8, HMM states<=4).

**Targets locked:** Elon daily = research substrate (300 clean days, 2025-09-01 to 2026-06-27). Elon 2-day = primary tradeable test (68 auctions, 10 brackets). Trump 7-day = independent confirmation (52 auctions, 11 brackets; Trump has NO 2-day market). Elon 7-day = reported, not leaned on (80 usable, 26 brackets).

**Standing rules set this session:** all past strategy conclusions are HISTORY (unverified) and may not be used to skip work; `@backtest-builder` builds and `@backtest-auditor` audits by default, always named out loud. See `CLAUDE.md` § "Backtest Agents Are The Default" and `lessons.md` 2026-07-26.

## 📣 Related repo: polymarket-telegram-alerts (Sir's MANUAL account)
Separate Railway service (`Polymarket-Manual-2026` → `telegram-alerts`), separate repo (`udt1234/polymarket-telegram-alerts`), separate wallet (`0x2eEF3A…8eAca`). Runs 24/7 as Sir's manual-trade cockpit: fills, P&L tiers, mode-shift, direction-change, whale detection, Elon post auto-buy, Elon calendar events. All sell/buy actions fire via inline Telegram buttons through the CF Worker proxy (`polymarket-proxy.darwin-38f.workers.dev`) using `polymarket-client==0.1.0b13` SecureClient (`place_limit_order(post_only=False)` at top-of-book). Full detail: `../polymarket-telegram-alerts/HANDOFF.md`. Auto-bot build below is a **different** wallet + **different** service and does not share code, state, or credentials with the alerter.
- **Command + button reference (2026-08-05):** full Telegram command list + inline-button behavior documented in the **"Telegram Alerts"** tab of the Backtest workbook: https://docs.google.com/spreadsheets/d/1aApOzCaK7nbg2PRrNW_N1apVv1GWxjd6BHJZD9L7Feg/edit#gid=1565168051 . Bot `@PolymarketActivitiesBot`. Commands: `/sell` (sweep positions in auctions ending soon; window arg like `/sell 2h`, `/sell 30m`; LIMIT at top-of-book, 100% = 3-tier ladder 50/30/20), `/exit` (alias), `/positions` + `/pos` (open positions + P&L, manual wallet only; bot wallet view-only), `/help`, `/start`. Inline buttons (Sell 25/50/75% single limit at best bid, Sell 100% 3-tier ladder, Skip; two-tap confirm) auto-attach to `sell_dip` / `sell_convergence` / `sell_time_decay` / `mode_shift` / `direction_change` alerts for manual-wallet positions only.

## 🚧 BUILD PROGRESS (PART J of BUILD_SPEC.md) — updated 2026-07-06
All on branch `feat/newbot-step1-skeleton` (steps 1-6, one commit each). Migrations 022 (orders lifecycle) + 023 (positions 'closing') APPLIED to prod Supabase.
- **Step 1 Skeleton: DONE** — boot + registry + unauth healthz. ACCEPT PASS.
- **Step 2 Execution core: DONE, ACCEPT PASS 2026-07-06 from the Dublin VPS** — post-only rested, user-WS PLACEMENT + CANCELLATION captured, clean cancel, orders row lifecycle correct. CRITICAL SDK SWAP: py_clob_client is ARCHIVED (orders rejected 'invalid order version'); execution now runs on the official `polymarket-client` SDK (SecureClient, derived creds, GTD >= 3min, heartbeat dormant/opt-in). See memory `lesson_polymarket_client_sdk`.
- **Step 3 Data + brain: DONE** — discovery (tag 972), slug noon-ET windows, xTracker count, Gamma-Poisson projection, bracket distribution. ACCEPT PASS live (6 auctions, sum=1, impossible=0).
- **Step 4 S2 + Copytrader (paper): DONE** — fail-closed risk gate, aggregate price ceiling, paper maker fills, positions + accumulating realized P&L, 5-min engine. ACCEPT PASS live (2 S2 signals approved + rested; simulated dip filled; P&L exact). Copytrader = Option B, whale 0xd218e474...5c9 verified active ($473k).
- **Step 5 Speed: CODE DONE, acceptance GATED** — tweet_stream.py (needs TWITTERAPI_IO_KEY + verified WS URL), pre-sign loop (20s refresh) + hot path (batch cancel + pre-signed POST). SDK already keeps a warm http2 client.
- **Step 6 Observability + safety: DONE** — breaker (persisted, trips on 5 losses, fail-closed read), Telegram heartbeat (delivered ✓), per-module /api/engine/health, kill-switch CLI (pause / cancel-all only). ACCEPT PASS.
- **🟢 DUBLIN VPS LIVE (2026-07-06):** EC2 `i-05a8f18c02960b74f` (polybot-dublin), eu-west-1, t3.small, Ubuntu 24.04, IP `34.245.42.217`. SSH: `ssh -i ~/.ssh/polybot_dublin polybot@34.245.42.217`. systemd service `polybot` (uvicorn api.main:app :8000), UTC+chrony, UFW SSH-only from Sir's IP. **PAPER TRADING RUNNING 24/7** — S2 resting paper quotes on the live 2-day auction; order placement from this box VERIFIED (geoblock cleared). Deploy updates: git push -> ssh git pull -> systemctl restart polybot.
- **🟢 DASHBOARD LIVE (2026-07-08):** https://polybot-web-production-8f5a.up.railway.app — Railway project `polybot-dashboard` (id 2a6bf784-b716-4dd0-ab74-9cdf87577dd7), service `polybot-web`, deploys from `web/` (branch feat/newbot-step1-skeleton). Password-gated (SHA-256 cookie; `DASHBOARD_PASSWORD` env + URL in `~/.credentials/shared.env`). Reads Supabase only; health derived from cycle-log freshness + 24h trades (bot API is firewalled, no HTTP). Has a Fills Tape (trades in/out), positions, resting orders, price chart, signals. Fixed a Next fetch-cache freeze that faked "engine stale" (memory `lesson_next_fetch_cache_stale_dashboard`). Redeploy: `cd web && railway up`.
- **🟢 WATCHDOG LIVE (2026-07-08):** Railway service `polybot-watchdog` (same project), from `infra/watchdog/`. Pure-httpx always-on loop polling Supabase every 10m; Telegram alerts on engine-stale (>15m no cycle) / module-down / breaker-trip / error-spike, edge-triggered with de-dup + recovery (state in settings row `watchdog_state`). External to the Dublin bot so it fires even if the bot dies. Redeploy: `cd infra/watchdog && railway up`.
- **Copytrader fix (2026-07-08):** ROI gate now scores the whale's live book (was filtering `/positions` for size==0 closed trades that endpoint never returns -> benched forever). Verified: whale healthy 128%, trades on tweet-market overlap, logs "idle by design" when the whale is in non-tweet markets.
- **BLOCKED ON SIR:** (1) fund BOT wallet 0xD0f99f...d400 (0 POL / 0 USDC / 0 pUSD) + approvals + pUSD; (2) TwitterAPI.io key; (3) bless bankroll ($1000 env / S2 $300 / Copytrader $150 budgets).
- ⚠️ Alerter risk: manual /sellnow path uses the same CF worker for order POSTs — likely geoblocked now too (untested). Also its PnL Telegram send is failing 400 every minute (separate bug, chip spawned).

## 🏗️ CURRENT: New maker-only bot build spec (2026-07-03)

Full self-contained build spec (hand to a dev): https://docs.google.com/document/d/1TG4tdWR07Ob-vm4MD9dJpomoFwoIR8e5CUka3OvkLfM/edit (Parts A-O). Plain-English: 1yEkXd7xQe3-frnntb_Oh4617kQ5lb_0JRmY41wB9oKo. Diagram + everything else in memory `new_bot_master_build_2026_07_01` and `NEW_BOT_PLAYBOOK.md`.

**Locked decisions:** MAKER-ONLY, post-only limit orders, never takes. Ship first (paper): S2 Basket-Hold + Copytrader. Copytrader = OPTION B (2026-07-03): a MAKER-QUOTING module using a proven MM whale only as a market/bracket SELECTOR, quoting its own two-sided post-only limits (NOT a passive fill-mirror, which is adversely selected). Cut Spike. Gated behind ~July-9 L2 backtest: S4 finish-line, S1, S3, speed/overreaction. S5 sweeper ON HOLD.

**Hosting:** now = Railway EU-West (Amsterdam) + Cloudflare Worker proxy for the geoblock (good enough for sub-second maker). Dublin VPS (AWS eu-west-1) is GATED, only for the microsecond crypto sweep.

**DEFERRED - Rust hot path for the crypto sweep:** if/when we test the 3-second sweep on crypto Up/Down (BTC/ETH), it slots in as a new module but needs (a) its own crypto price feed + resolution clock and (b) the microsecond speed stack: port ONLY the hot-path execution worker to Rust (polymarket_client_sdk_v2 or polyfill-rs) on the Dublin VPS. Python loses a FIFO queue race by 15-40ms. Build only after the July-9 backtest justifies it. Everything else stays Python + maker-only.

**Dashboard:** upgrade the read-only Next.js dashboard to a TradingView-style live terminal (lightweight-charts): per-bracket charts, live book depth with OUR resting orders overlaid, positions + P&L, fills tape, per-module health + start/stop toggles. Behind a login.

**Pre-build gaps closed 2026-07-03:** paper/prod Supabase isolation; on-chain redemption/claim flow + gas reserve; API rate-limit backoff; capital/funding plan; concurrent-auction handling; VPS key security. External-AI QA of the spec triaged in Part K.

## 🎯 SPORTS SWEEP + BACKLOG (2026-07-11)

Sports garbage-time sweep validated (5-day OOS, +2-3% ROI real fills+fees, MLB). Modules live in PAPER: `sports_sweep` (deep-discount maker bids on decided favorites, HOLD to resolution - a price stop-loss BACKFIRES, +$290 hold vs -$6,791 stopped; game-state gate via free MLB StatsAPI to skip high-leverage spots) + `arb_scanner` (complete-set arb detector, paper). Recorder `polybot-mlb-recorder` on Railway EU banking all 4 US sports.

**Backlog (Sir-requested, prioritized):**
1. **Portfolio sizing / cross-strategy Kelly (#4)** — size each strategy's bets by edge/variance with correlation (sweep games correlated within a night; Elon vs sports uncorrelated). Add a portfolio allocator: per-strategy budgets (modules.budget) + fractional Kelly within each + a portfolio-level exposure cap. Design before code.
2. **Position-sizing experiments (#9)** — backtest different buy-in schemes (fixed-$, fixed-%, Kelly, ladder) on the sweep to maximize risk-adjusted return / minimize drawdown. Build a sizing-sweep harness over the phase6 data.
3. **Live game-state for NBA/NHL/NFL** — extend game_state.py to ESPN's feed (StatsAPI is MLB-only) so the sweep's leverage gate works for all sports.
4. **Redundancy / hot-standby** — a second execution box in another allowed region that takes over if Dublin dies (so we never miss a sweep window or get stuck in a position). Watchdog already alerts; add failover.
5. **Maker LP-reward layer** — a market-making posture (tight two-sided quotes NEAR mid on liquid markets) to harvest Polymarket's Liquidity Rewards (paid daily for resting near mid, fill-or-not). Distinct from our current far-from-mid sweeps. New strategy.
6. **BOT wallet collateral access (BLOCKER for live).** Polymarket UI shows $921.74 available on the BOT proxy 0xD0f99f553...d400 (signer EOA 0xbB82715E68cc48Aa0726fA344b930d83fA1618db controls it; SDK classifies POLY_PROXY correctly). BUT the bot's SDK reads $0 collateral AND on-chain shows $0 pUSD/USDC/USDC.e on both proxy + signer. Discrepancy = the deposited balance is not yet spendable on-chain collateral for the bot (likely: one-time exchange APPROVALS not set for pUSD + the V2 CTF/Neg-Risk exchanges, and/or deposit not settled to on-chain pUSD in the proxy). Resolve before live: confirm deposit form + run the one-time approvals from the signer. Definitive test = one $1 post-only from Dublin (rests or errors 'insufficient balance').
7. **Game-state as WIN-PROBABILITY (elite upgrade).** Turn score/inning/outs/bases into p_true via an MLB win-probability table, then trade on edge = p_true - market_price (BUY when price < p_true - margin). Unifies the sweep (cheap ask below true value) AND overreaction-buys (price panics on a scare but the game is still safe). Current game_state.py is a binary decided/danger gate (v1); the win-prob is the elite version.
8. **Fast poll for overreaction-buys.** The sweep (rest bid) needs no speed. But catching a price OVERREACTION to a scare (price 0.80, true still 0.95) is a seconds-window edge -> add a fast poll loop (~5-10s) for LIVE games only. No co-location / microseconds needed (nobody HFT-races baseball).
### ⚡ LATENCY BASELINE (measured on Dublin VPS 2026-07-11)
Dublin (AWS eu-west-1) → Polymarket, reads + signing (no orders placed):
- **CLOB authed round-trip (balance / open-orders): ~26ms p50, ~31-40ms p95.** This is one order-POST leg.
- TCP+TLS cold connect: ~35ms (amortized away by keep-alive).
- Gamma /events read: ~54ms p50, 232ms p95 tail (data path, not hot-path critical).
- **Order SIGNING (create_signed, not posted): ~43ms p50, spikes to ~990ms** when the SDK fetches market metadata/tick over the network.
Interpretation: hot-path fire (cancel + post pre-signed) ≈ **2×26 ≈ ~52ms network**, signing kept OFF the timed path. The ~43ms-to-1s signing jitter VALIDATES the pre-sign design (never sign in-path). Our latency foundation is solid (ref desk showed 344ms; we're ~26ms/leg). Re-run harness: reads/sign timing block (keep in `scripts/`), never place real orders in a benchmark.

### 🧭 DECISIONS (Sir 2026-07-11)
- **TwitterAPI.io / tweet strategies: ON HOLD** — no tweet strategy has survived backtests yet. Do NOT buy the key or build the tweet stream until a tweet edge is proven. Tweet-specific speed lane (warm pool, pre-signed ladder wiring, hot-path activation) is parked with it.
- **BUT build the NON-tweet speed/quality hardening NOW** (applies to the sports sweep + arb + any maker strategy): adverse-selection modeling in backtests, TCP_NODELAY on the CLOB transport, the `feed_guard` price-validation util. These don't need TwitterAPI.
- **Win-prob model: sharpen** (calibrate vs recorded MLB finals). **Dashboard: add live-latency logging + realtime**, and DEPLOY the redesign to Railway `polybot-dashboard`.
- **Backtest session (`polymarket // backtestsrun`): QA DONE 2026-07-11.** Independent audit results:
  - ✅ **TRUST the REJECTED verdicts** — seesaw (sweep_grid walk-forward, bracket-hit ≈61% for every projection model), arb (arb_july6, YES+NO≈1), Elon books -EV (backtest_books) are CLEAN and correctly rejected. Don't re-litigate.
  - ⚠️ **DO NOT TRUST two positive claims:** (1) **MLB sports-sweep "+2.35% CONFIRMED +EV"** is OVERSTATED — it's a per-FILL band ROI (pseudo-replication); honest unit is per-GAME (n≈29, 1 collapse), fat tail (-96%) wider than the edge, 95% CI spans zero, and phase5 (fee=0) vs phase6 (real fee) disagree. → **sports_sweep stays PAPER-ONLY until re-validated per-game on forward OOS data with a bootstrap CI (lower bound must be > 0).** (2) **Tweet-reaction "speed Test B viable / first non-efficient edge"** RETRACTED — top-of-book full-clip fill artifact (depth sim loses on both auctions); the +2.9c is forward-conditioned. Memories [[crypto-sweep-backtest]] + [[tweet-reaction-speed-test]] corrected.
  - KNOWN FIX PENDING: reconcile phase5_mlb_slate fee (=0) with phase6 (real sports taker fee); phase6 is correct.

### 🤖 AUTONOMOUS SESSION 2026-07-11 (Sir away 2h) — shipped
- ✅ **Dashboard redesign LIVE** at **https://polybot.xagency.com** (custom domain; `railway up` from web/). Overview + per-module tabs + Latency. Favicon fixed (was behind the auth gate → 401'd; now icon.svg + favicon.ico serve publicly, verified 200).
- ✅ **Speed hardening** built + deployed to Dublin: `net_tuning.enable_tcp_nodelay()` (Nagle off, all sockets, at boot) + `FeedGuard` util (drop-first/dedup/stale/delta-reject) for the recorder + speed lane.
- ✅ **Backtest QA** (above) + memory corrections.
- ⏳ Still queued: win-prob calibration (needs OOS game-outcome data; deferred to avoid a rushed bad calibration), live-latency logging + realtime dashboard, per-game sweep OOS rerun (phase6 pmxt pulls too slow this session).

### 📋 TWEET-HARDENING → folded into Step 5 (Speed lane) (2026-07-11)
From @0xSurferX's 6-failure-pattern thread. Scorecard: we COVER backtest-realism, win-rate-vs-entry (edge=p_true-price), simplicity, break-even discipline. The 2 partials + extras below are INCLUDED in Step 5 (not built now - the 5-min sweep doesn't stream, so streaming-validation would be speculative until the speed lane exists):
1. **Feed-validation layer** (Part 1): warm connections ~15s before a window opens; run N parallel connections and take the first clean deduped tick; DROP the first (cached) tick per connection (already in `tweet_stream.py`); reject any tick >~15c delta from last-known-good; stagger connection startups across ~1s. Build as `api/modules/shared/feed_guard.py`, consumed by tweet_stream + recorder + speed lane.
2. **TCP_NODELAY + zero-serialization on the hot path** (Part 5): set TCP_NODELAY on WS + the CLOB transport; keep the timed fire section free of JSON build / logging (hot_path.py already clones + sends pre-signed).
3. **Adverse-selection modeling in backtests** (Part 2): model that resting bids fill DISPROPORTIONATELY when the market is about to move against us. The sweep is largely immune (hold-to-resolution + game-state danger-skip), but any quote-and-flip strategy (S1/S3) must price it.
4. **Regime / entry-price testing** (Part 4/6): test the sweep's edge by window-open vs 60s-in, US vs Asian hours, weekday vs weekend; add a time-of-day / weekend filter where the edge concentrates. Pure backtest on recorded L2 + finals; run before scaling.

9. **✅ BUILT (2026-07-11) — trading-desk dashboard redesign.** `web/` now has a tab bar: Overview + one tab per active module + Latency. Overview = P/L hero (lightweight-charts area chart + 1D/1W/1M/1Y/YTD/ALL toggles) + performance stat cards (closed 24h, avg edge, fill rate, breaker trips, CLOB RTT, unrealized) + live Scan Engine signal feed + live orders + status bar. Per-module tabs filter P/L/signals/orders/positions. Reads Supabase only (zero bot-API coupling). Per-panel ErrorBoundary; chart-time dedupe fix. Verified live in paper. **Remaining polish:** live-latency logging into the Latency tab (currently the measured baseline), realtime (Supabase subscription vs 15s poll), deploy to a host (Vercel) behind the password gate. Original spec kept below for reference.
   **⏸️ Original spec (now built):** Restyle `web/` into a single OVERVIEW page + a TAB per module (Overview | Sports Sweep | Basket Hold | Copytrader | Arb Scanner | Latency/Monitor). Target look (Sir's ref screenshot): dark theme, gold+green accents, big all-time P/L with 1D/1W/1M/1Y/YTD/ALL toggles, cumulative P/L area chart, a live streaming engine-log panel ("scan/probe/EDGE" lines), a LIVE ORDERS table (token/side/size/price/scoring), and PERFORMANCE stat cards (pairs/positions closed 24h, avg edge, fill rate, leg-risk events, avg latency, uptime) + a bottom status bar (orders/scoring/inv uPnL/fills/merges/rewards). Adapt METRICS to our maker strategies (not arb-pairs). **ZERO bot-speed impact** by design: dashboard is a separate read-only Next.js app that reads Supabase (bot state), never the Dublin execution box or the signing/hot path. Only rule: dashboard reads Supabase, never polls the bot's own trading API. **HOLD until current issues clear** (real-money $1 confirm + latency benchmark + first strategy micro-live). See [[reminder-dashboard-redesign]].

## 🧭 NEXT STEPS / PARKED (2026-07-02) — cross-market expansion (do AFTER Elon is shipped)

The reconstruction engine (brackets -> implied fair value) is validated and market-agnostic, and Elon is efficient, so the real upside is OTHER markets. Parked, focus is Elon right now:
- **Market SCANNER (build this):** run the reversion-corr screen (`scratchpad/reconstruct_other_markets.py` prototype) weekly across EVERY bracketed Polymarket market -> an auto-ranked watchlist of the least-efficient crowds. Catches baseball / weather / new bracketed markets the moment they list. Highest-leverage infra we can build.
- **Player-prop lead (validate):** the scan flagged soccer PLAYER-PROP markets as mean-reverting (revert_corr +0.22 to +0.28 vs efficient Elon +0.037). MUST validate on real L2 depth (pmxt has these markets) before trusting, the reversion may be thin-book bid-ask bounce that doesn't survive spread. If real, this is a fadeable market.
- **Baseball / weather:** not currently listed as bracket markets (seasonal). The scanner picks them up automatically when live. Same engine, each market recovers its OWN formula (the Elon formula `0.38*count+0.46*naive+25` is Elon-specific).
- **Reconstruction engine** lives in `_DataMetricPulls/pacing_backtest/pace_reconstruction.py` (Elon) and is the transferable asset. See memory `edge_map_elon_efficient`.
- **How to point it at any market:** give the market name / URL / tag / condition ID + a date range; resolve to condition IDs via Gamma; pull L2 from pmxt into `l2_history/`.

## 🤖 BOT MECHANICS: how it works start to finish + where the edge is (saved 2026-06-29)

Companion artifact: the **'Strategy Walkthrough' tab** in the Elon pacing sheet (gid 1854179039) walks one mock 2-day auction scenario-by-scenario for both strategies below.

**The two candidate strategies**
- **S1 Pace-Scalp (active microstructure):** continuously compare each bracket's live PRICE to its model FAIR value; buy too-cheap, sell too-rich, flip on the seesaws. Monetizes the market's repricing MISTAKES (needs the market to converge). Needs automation + speed + liquidity. Many small wins, small frequent losses, dies in thin books.
- **S2 Basket-Hold (range bet):** pick the 2 brackets around the projection, accumulate at dips BELOW fair via limit orders, HOLD to resolution. Monetizes the TRUTH (does NOT need the market to converge). Rare but large losses if the count escapes the band. Human-friendly, robust at today's liquidity.

**The core loop (S1, step by step)**
1. Live X feed + L2 book recorder see a new Elon tweet.
2. Counter updates the in-window count (noon-ET window; originals + quotes + reposts + self-replies).
3. Model re-projects final count + uncertainty band (AccrualCurve embeds sleep; regime detector adjusts the level).
4. Convert projection to a fair probability per bracket.
5. Compare fair vs live price. Bracket cheaper than fair by more than spread+fees, fire a LIMIT buy at/inside best. Richer than fair, sell/skip.
6. On overshoot, sell into the spike and rebuy lower (seesaw). Stop out if the move is momentum, not reversion.
7. Size each bet by fractional Kelly scaled to confidence (narrow band = bigger, wide band = ~0).

**Where the edge actually is (proven 4x):** the POINT forecast is saturated. The market out-forecasts every pacing model (Kalman / Accrual / Particle Filter all land at ~market accuracy at the bracket level). So the edge is NOT a better forecast, it is MICROSTRUCTURE: (a) speed / repricing-lag right after a tweet, (b) overshoot mean-reversion (the seesaw), (c) boundary coin-flips late, (d) structural full-set arb when bracket prices sum under $1. All of these need the L2 tick data the recorder is now capturing. Backtest scheduled ~2026-07-09.

**Dark-zone / regime handling (real vs myth):**
- SLEEP (3-9am ET): already handled. The AccrualCurve advances ~0 in those hours, so the projection does not drift. No manual rule needed.
- BIRTHDAY (Jun 28): NO suppression. Clean X-API: 2024 = 184% of baseline, 2025 = 90%. Do NOT add a birthday multiplier, it would hurt accuracy. ("He's quiet on his birthday" is not supported by data.)
- EVENTS (217 tested): mostly weak. Only validated event signal is the SpaceX launch-repost (~50% of launches, +1 about 87 min after liftoff).
- STRONGEST un-wired signal = EARLY-BURST predicts a heavy day (45 vs 21 avg). This is the regime filter worth wiring next (a LIVE detector, not a calendar of beliefs).
- RULE: only apply an event/regime multiplier the DATA confirms across 2-3 clean instances. The `_Config` modifiers (GOLF / RALLY / etc.) are unvalidated guesses, validate before trusting.

**Posting-rate context (so baselines do not confuse):** his counting-rate GREW over time. June 2024 ~9/day, June 2025 ~23/day, 2026 ~27-30/day (matches the dashboard's 30.7). The Jan 2026 peak hit 68/day. Always state which era a baseline came from.

**vAI's recommended build order:** ship S2 first (sturdy, works at today's liquidity), size off model + band, accumulate only on dips below the band's fair sum. Layer S1 on top only after the recorder L2 backtest proves the speed/seesaw edge survives spread + fees.

---

## 🏎️ NEXT-STEP — World-class Elon-tweet trading bot architecture (saved 2026-06-25)

**Goal:** sub-300ms tweet-to-fill on Elon tweet auctions. Compete with the pro Polymarket bots.

**Current state (2026-06-25):** Tier 1A is shipped — pre-signed orders at arm time, faster polling (2s), CF Worker proxy for geo-bypass. End-to-end ~1.5s. The roadmap below is for when Sir wants to push to world-class.

### Tier 1A — shipped (~1.5s tweet → order)
- ✅ X API polling 2s (was 8s) — was Sir's "I pay per poll" insight
- ✅ Pre-sign order at arm time (stores SignedOrder dict in Supabase)
- ✅ Token_id pre-cached at arm time (no Gamma lookup on fire)
- ✅ CF Worker proxy at `polymarket-proxy.darwin-38f.workers.dev`
- ✅ On fire: ONLY POST the pre-signed order (skip sign step, skip book read)

### Tier 2 — pro-grade target (~400-600ms tweet → order, ~1 day work)
- **X Streaming API** (`POST /2/tweets/search/stream`) with filtered rule `from:elonmusk` — sub-300ms push delivery, replaces polling entirely. Requires X API Pro plan.
- **Pre-sign 5 staggered orders** at arm time: prices at best_ask, +1c, +3c, +5c, +10c. At fire time, pick the right one based on tweet metadata/current ask. Eliminates the "stale pre-sign" risk.
- **WebSocket CLOB book subscription** — `wss://ws-subscriptions-clob.polymarket.com` keeps best_ask in memory continuously. Pre-decide which pre-signed order to submit before fire.
- **Local LLM tweet classifier** — small model (Qwen/Llama 3B) running on the box, classifies tweet sentiment in <50ms. Picks the right pre-signed order without a Gamma round-trip.

### Tier 3 — world-class (~150-300ms tweet → order, ~1 week + infra cost)
- **Bare-metal in Equinix NY4 / NJ datacenter** ($100-200/mo) — single-digit ms RTT to Polymarket's CLOB infra (also in NJ). Railway US East is ~50ms away; co-located drops it to ~5ms.
- **Non-US wallet** — bypass the geo-block at the wallet level (CFTC scope is jurisdiction-based, not IP-based). Singapore/Cayman/Estonia LLC owns the wallet, EOA signs from non-US. Removes proxy hop entirely. Legal review required.
- **X mobile-API tap** — some pro bots watch X's `home_timeline.json` mobile endpoint via authenticated session cookies. Sees tweets ~100ms BEFORE public streaming API delivery because CDN edge replication.
- **Multi-wallet parallel submission** — 3-5 sub-wallets pre-funded with bracket budget. On tweet: submit pre-signed orders in parallel from each → wins racing other reactive bots. Atomic dedup via on-chain conditional execution.
- **Order-book imbalance front-runner** — watch the book for OTHER bots' reactive orders forming. Their orders leak intent ~20ms before fill. Front-run by submitting milliseconds earlier.
- **Pre-signed cancel orders** — if the tweet shifts thesis the wrong way, instantly cancel the pre-signed buy (also pre-signed at arm time).

### Tier 4 — moonshot (sub-100ms, ~1 month + significant infra)
- **Custom mempool monitor on Polygon** — see other bots' transactions before block inclusion. Pre-empt their orders.
- **Private order routing** with Polymarket — talk to Polymarket Pro / institutional desk for priority API access.
- **Multi-region failover** — bare-metal in NY, Singapore, EU; pick fastest path per request.

### Hard constraints
- **Polymarket CFTC block on US IPs**: must use CF Worker proxy OR non-US server. No way around for US-based wallet operation.
- **Polymarket CLOB matching engine throttling**: even with sub-100ms detection, the matching engine processes orders FIFO with some latency. Floor is likely ~50-100ms even with co-location.
- **X API tier limits**: Streaming requires Pro plan (~$5k/mo) or Enterprise. Polling is Basic-tier OK but caps detection floor at ~250-500ms.

### vAI's recommended priority order
1. **Tier 1A** (shipped) — get it working, validate the loop end-to-end
2. **Tier 2 WebSocket book** — biggest single latency win (~500ms saved)
3. **Tier 2 Streaming X** — only if Sir wants to scale beyond reactive (and is OK with Pro plan cost)
4. **Tier 3 co-located server** — only if Sir is competing with other top bots and wants to win race conditions

---

## 🛑 PRIOR STATE (2026-06-16) — BOT TORN DOWN FOR FRESH REBUILD

The bot is **NOT live**. Everything below this banner describes the PRIOR running system and is kept for rebuild reference only — do not assume any of it is currently deployed.

**Removed**
- Railway project `Polymarket-Bot` (`e9d87bab-d38a-42e3-b57a-f197c4b081cb`): all 4 services deleted (Bot-API, Bot-Dashboard, cron-spike-alert, cron-anchor-alert). Empty project shell kept. In-process schedulers gone.
- Supabase `xdonwowgqvmtrduikaon`: all public tables TRUNCATEd (0 rows, verified). Schema + 23 migrations + keys intact.

**Kept (do NOT delete)**
- All credentials in `~/.credentials/shared.env` (`POLYMARKET_*` + `SUPABASE_*` blocks; wallet key verified). `LUNARCRUSH_API_KEY` + `WEBHOOK_SECRET` appended during teardown.
- Supabase project (reused — deleting = new keys), GitHub repo `udt1234/polymarket-trading-bot-3.21.26`.

**To rebuild**: deploy a fresh Railway service, reconnect the GitHub repo, re-paste env vars from shared.env, point at the same Supabase URL. Optionally downgrade Supabase to free tier to pause billing during the gap.

---

## 🎯 Next Session — Configure Exit Rules (Elon + Truth Social)

**Status (2026-05-21)**: Both ensemble modules currently have NO exit logic.
Live config has `stop_loss_pct = 0`, no `take_profit_pct`, no
`trailing_stop_pct`. Bot enters positions and HOLDS TO AUCTION RESOLUTION.

**Implications**:
- Bracket wins → position pays $1 → realized P&L = (size × $1) − cost
- Bracket loses → position settles at $0 → realized P&L = −cost (full loss)
- Bot does NOT exit early on adverse price moves
- Bot does NOT lock in gains when price runs up

**Sir to decide**:
1. Add stop-loss? (e.g. exit if price drops -30% from entry)
2. Add take-profit? (e.g. exit if price runs +50% from entry)
3. Add trailing stop? (e.g. lock in 25% retracement of peak gain)
4. Or keep hold-to-resolution as the thesis?

**Spike Trading reference** — already has active exit logic: stop_loss,
take_profit, trailing_stop, sellnow_grid, pacing-based classifier.
Could port that pattern to Elon + Truth Social if Sir wants active exits.

**Files to touch when implementing**:
- `api/modules/elon_tweets/module_config.py` — add exit-rule defaults
- `api/modules/truth_social/module_config.py` — same
- `api/services/exit_manager.py` — already wired to module_config exit
  fields; just need values set

---

## 🔮 Backlog (parked, prioritized later)

### Gnosis-Safe Deployer Watcher — front-running new market listings (deferred 2026-05-18)
**Status**: Researched + scoped. NOT building yet — current modules' fill problems must clear first.

**Edge thesis** (validated via outside research):
Polymarket deploys new auction markets from a deterministic gnosis-safe wallet
on Polygon. Other bots wait for the Polymarket REST API to surface new
markets, which lags the on-chain deploy by 5-30 min. A bot watching the
deployer wallet directly on Polygon catches a new listing 5-15 min before
the REST-polling bots, hitting the order book while it is still thin.

**Build plan when prioritized**:
1. Identify the deployer wallet (Polygonscan trace on 5-10 recent Polymarket
   market contracts; confirm a single deterministic source address).
2. Subscribe to Polygon `newPendingTransactions` via Alchemy free tier
   (300M compute units / mo, plenty for one-address filter).
3. Decode calldata on detection -> extract new conditionId / market slug.
4. Bridge to existing `engine.insta_buy()` ladder once Polymarket CLOB API
   exposes the new market (poll for ~30-120s after on-chain confirmation).

**Effort**: ~1 day of focused work.

**Why deferred**: insta-buying new auctions is solving the wrong problem
when the bot is rejecting ~1000+ signals/day on auctions that ARE already
listed. Fix existing-market fill quality first (PRs #71-75 + this PR),
then revisit.

---

## 2026-05-18 — Module fill quality + observability sprint (PRs #68-76)

**Outcome**: Truth Social trading actively (12+ fills/24h). Elon + Copy Trading cycling cleanly with new gates. Dashboard now surfaces "is this module ACTUALLY working" separately from operator-intent status. Daily QA agent scheduled (free, runs under subscription).

### Shipped
- **PR #68** copy_trading — shadow_mode default → False, heartbeat log, strategy string aligned
- **PR #69** elon_tweets — pre-emit MIN_PRICE_FLOOR + empty-book diagnostic
- **PR #70** truth_social — tick-snap at emit + pre-emit floor filter
- **PR #71** spike — CLOB ApiCreds dataclass fix (was crashing 100% of cycles)
- **PR #72** spike — health hook moved out of per-row loop (later removed in PR #76, methods never existed)
- **PR #73** spike — removed 24h `buy_cancel_after_hours` cutoff on Cheap_Lottery_Pacing (lottery = hold to resolution, no cutoff needed)
- **PR #74** dashboard — `realtime_health` field + HealthBadge component (Trading/Cycling/Stuck)
- **PR #75** risk_manager — thin-book BUY bypass for cheap-lottery (<10¢) signals + Elon QUIET regime damp disabled + min_edge_threshold lowered 0.02→0.01
- **PR #76** cleanup — orphan `_record_cycle` calls removed + migration 020 added `positions.updated_at` column + auto-bump trigger (was erroring exit_manager every cycle) + Spike Trading dropped active→paper to clear Polymarket regional geoblock

### Live config patches (not just code — applied directly to Supabase)
- Copy Trading: `max_trade_age_sec` 300→900, `max_price_drift_pct` 20→10, `shadow_mode` true→false
- Elon Tweets: `use_regime_modifier` true→false, `min_edge_threshold` 0.02→0.01
- Spike Trading: `status` active→paper (Polymarket 403 geoblock)

### Daily QA agent scheduled
- `polymarket-bot-daily-qa` runs every day at 9 AM ET local
- Cost $0 (runs under Sir's Claude Code subscription, NOT paid API)
- Notify-only-on-failure: outputs `silent_pass` when all 8 checks green
- 8 checks: cycles flowing, no critical errors, Truth Social fills, Copy whale polling, engine cycle freshness, rejection-volume sanity, geoblock watch, migration sanity
- Caveat: only runs while Claude Code is open; if missed, fires on next launch
- Task file: `C:\Users\darwi\.claude\scheduled-tasks\polymarket-bot-daily-qa\SKILL.md`

### Known issues remaining
- Spike Trading + V2 don't write a `Cycle:` heartbeat log — Health Badge shows "Stuck" even when they're cycling. Next session: add a heartbeat log line at end of Spike's `_evaluate_async`.
- APScheduler skipping some Spike cycles ("max running instances reached") — cycle takes >30s. Throughput half what config suggests. Investigate cycle latency.
- Google Trends 429 rate-limited every Truth Social cycle. Cosmetic, falls back. Add caching or accept the noise.

---

## Current State (2026-05-13)
Bot LIVE on Trump + Elon (ensemble) + Spike Trading (multi-auction multi-strategy plugin architecture; paper-trading via global `PAPER_MODE=true`). All on Railway. **Copy Trading module Phase 1 shipped 2026-05-13** — paper/shadow only, no wallets registered yet; user adds via SQL insert into `copy_trade_wallets` to activate. Dashboard + live promotion in Phase 2/3.

## ⭐ Cross-Module Patterns
Documented in code. See: spike_trading/strategies/ (plugin registry), modules.py:get_pacing (pacing blend), pacing-analysis.tsx (Confidence Bands), BaseModule.get_config_schema, realtime_health endpoint. 11 patterns total.

---

## Module Status (as of 2026-05-18)

| Module | Strategy | Status | Notes |
|---|---|---|---|
| **Truth Social Posts** | ensemble | paper | 🟢 Trading — 12+ fills/24h |
| **Elon Tweets** | ensemble | paper | 🟡 Cycling — QUIET regime + lowered edge threshold |
| **Spike Trading** | pluggable plugins | paper | Dropped from active 2026-05-18 (Polymarket geoblock) |
| **Spike Trading V2** | pluggable plugins | paper | Shares Python class with V1 |
| **Copy Trading** | copy_trading | paper | 🟡 Cycling, polling Pestle wallet |

Spike plugin inventory: `Cheap_Lottery_Pacing` (5-tier `<40`), `Mid_Range_Spike` (6h delayed, arc 65-89/90-114/40-64), `Big_Hold_Monthly` (1400+).

---

## Open Work

### 🚦 LIVE-FLIP PROCEDURE (Spike Trading)
1. **Polymarket geoblocks Railway US IP** (confirmed 2026-05-18 via 403 errors). Need VPN/region change BEFORE flipping live.
2. Run `python scripts/backfill_position_token_ids.py --apply` (lives SELLs need `positions.token_id`).
3. Apply migration 015 (`positions_token_id.sql`).
4. Railway env: `PAPER_MODE=false`, `ENV=production`; `SLACK_WEBHOOK_URL` set.
5. Dashboard → Spike module → status → "Real $ Trades" (writes `status='active'`).
6. Watch next cycle log for `"Live executor ready"`.

### Whale Watching card (Phase 2 of `WHALE_BRACKET_CARDS_SPEC.md`)
Zero files exist yet. Needs: `whale_snapshots` + `whale_wallet_profiles` Supabase tables, `whale_classifier.py` (5-archetype detection: Market-Maker / Tail Scooper / Spike Trader (=us) / Pace Chaser / Tail Punter), `whale_snapshot.py` orchestrator, nightly Railway cron, `/api/modules/{id}/whales` endpoint, 5 TSX components. Recommend: Spike-only first + 90-day backfill (~half a day). Spec estimate: 8-10 hr full Phase 2.

### Other priority work
- Configure exit rules (top of file) — Elon + Truth Social have none
- Bot-vs-market disagreement gating (warn when bot top diverges >30pp from PM top)
- Bracket arc analysis for monthly auctions (need more samples)
- Cache `_first_enabled_auction()` in spike module (QA-flagged perf)
- Auth on `/modules/*` router (pre-existing security gap)

---

## Key Config

| | Value |
|---|---|
| Trump module ID | `e858d9ed-da0d-4e9a-8bef-2c2830686a5a` (Truth Social Posts) |
| Elon module ID | `cac300cb-5af2-4c25-a7df-3069478aefdb` (Elon Tweets) |
| Spike module ID | `4faba37c-906b-405f-ad49-737b12e75b16` (Spike Trading) |
| Slippage tolerance | 0.05 |
| Auto-pause threshold | 5 consecutive losses |
| Order TTL | 5min default; 24h for Spike BUYs |
| Dashboard widths | full / 1/2 / 1/3 (CSS grid) |
| Daily Slack digests | 9 AM ET + 5 PM ET (UTC 13:00 + 21:00) |

## URLs
- Dashboard: polybot-dashboard.up.railway.app
- API: polymarket-trading-bot-32126-production.up.railway.app
- Prod Supabase: xdonwowgqvmtrduikaon.supabase.co

## Operational
- Trump backfill: ✅ complete (32,880 posts, walked to 2022). `backfill_progress.is_complete=true`.
- IFTTT webhook for Elon X: needs `WEBHOOK_SECRET` env var; payload spec in `api/routers/webhooks.py`.
- Backfill scripts: `scripts/backfill_xtracker_history.py` (idempotent, ~5min) + `scripts/backfill_truth_social.py` (idempotent, 8-24h, `--forward` for incremental).
- Parquet historical: streamed via `_DataMetricPulls/duckdb_remote.py` — HF token in `~/.credentials/shared.env`.
- Pre-2026-05-05 session history preserved in git (`git log --before=2026-05-05`).
