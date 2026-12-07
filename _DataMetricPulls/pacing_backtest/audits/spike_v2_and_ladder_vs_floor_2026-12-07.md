# Audit: backtest_spike_v2.py + backtest_spike_ladder_vs_floor.py
Date: 2026-12-07 | Branch: feat/newbot-step1-skeleton | Auditor: @backtest-auditor
Deferred from the prior two weekly audits ("needs a direct run to confirm FIXED/STILL PRESENT") — this is that run.

## VERDICT: FAIL (BLOCK) — do not trust either headline number, do not let either back a live Spike recommendation.

## Reproduced headline number: NO — UNAUDITABLE
`_DataMetricPulls/canonical/auctions/elonmusk/`, `.../prices/elonmusk/`, and `_DataMetricPulls/canonical/_backtests/spike_*.csv` do not exist on this branch/clone (confirmed via `find`/`ls`; dir is gitignored by design, so the absence isn't itself a code bug, but it means there is nothing to recompute from). No `RUN_META` stdout or sidecar exists anywhere in the repo for either script (`grep -rn RUN_META` on both files: no hits). No prior audit log existed for these two scripts before this one. Per policy: cannot-reproduce = BLOCK, not WARN, and this is money-adjacent (feeds the "which brackets should Spike trade" recommendation).

## Findings (most severe first)

**[CLASS A/B] FATAL — Unreproducible.** No canonical data, no output CSV, no RUN_META anywhere. Two straight weeks of "needs confirmation" were correct to defer rather than pass.

**[CLASS C] FATAL — Backtests don't test "Spike's real strategy"; they test an invented strawman, and contradict each other.**
`backtest_spike_v2.py:2,10` claims to be "Spike's REAL strategy" that "mirrors `api/modules/spike_trading/strategies/cheap_lottery_pacing.py`" — that module/path **does not exist** anywhere in the repo (`find api/modules -maxdepth 1` lists no `spike_trading` dir; confirmed). The actual spec, `_ImportantConfigFiles/spike_trading_module_spec.md` (header: "Status: Spec only. Do not implement until reviewed."), defines buy 0.5¢/0.3¢ 50/50, sell tiers at fixed absolute 3¢/7¢/15¢/30¢+ (25% each), **plus a tweet-count-driven HOLD/SELL/SELL-NOW override state machine it calls "the critical innovation."** Neither backtest implements that override at all, and the two disagree with each other and with the spec on tiers:
- `backtest_spike_ladder_vs_floor.py:43-45,99-110` — tiers 0.3/0.5/2/5/12¢, $20 flat/tier, pure hold-to-resolution, no sell ladder.
- `backtest_spike_v2.py:51-59,138-144` — tiers 3/5/7/10/15¢ at $3/$5/$7/$5/$5, sells at entry-relative multipliers 1.5x/2x/4x/8x, not the spec's fixed absolute tiers.
Three mutually-inconsistent definitions of "Spike" now exist (spec vs v1 vs v2), none implementing the signal the spec says is the actual edge. This is the same provenance rot the user flagged re: missing `SPIKE_BRACKETS.md` — there is currently no single coherent artifact in this repo that says what Spike trades, and these two P&L numbers are each answering a different, unendorsed, invented question while labeling it "the real strategy."

**[CLASS B] FATAL (confirmed by code read) — Optimistic full-notional touch-fill, no depth/queue model, on trade-print bars not L2 book.**
`canonical_data.py::_qa_prices` (lines 180-200) proves the canonical `prices` table's `low/high/close` are built from the **last trade print** inside each hourly window of raw `api_trades_v2` — trade-print extremes, not resting book depth.
- `backtest_spike_v2.py:121,125`: `if not ts["filled"] and hr_low <= ts["price"]:` → fills the **entire** tier notional (`notional/price`) the instant the hour's trade-print low merely touches the limit, no size/queue/depth check.
- `backtest_spike_ladder_vs_floor.py:93-96,105-107`: identical — `prices_for_bracket["low"].min() <= floor` → full $100 (or $20/tier) filled at the limit price on a single touch.
- Sell side identical pattern: `backtest_spike_v2.py:138-144` — full-size sells trigger the instant hourly HIGH crosses `entry*multiplier`.
This is exactly the "maker reality" violation named in the audit spec, and the same bug family that got `phase_wh_maker.py` stripped from trusted exemplars: it credits a fill from ambient print action rather than modeling whether OUR resting order, at OUR queue position, against real depth, would have been hit — on brackets the strategy's own spec admits are shallow ("Liquidity at the floor is shallow... $1,000+ may not fill at 0.5¢").

**[CLASS C] HIGH — v2's own universe claim contradicts its own code.**
`backtest_spike_v2.py:67` calls `load_auctions(..., confidence=("high",), ...)` — high-confidence ONLY — but the file's docstring (line 7: `confidence in ('high','medium')`) and its own printed banner (`line 170`: `"...resolved, conf high/medium)"`) both claim high+medium. `backtest_spike_ladder_vs_floor.py:70` correctly includes both. v2 silently understates/misdescribes its own sample composition in its own stdout.

**[CLASS D] HIGH, unconfirmed (no data to run) — No CI, no jackknife, no held-out split across a ≥3-way variant comparison.**
`backtest_spike_ladder_vs_floor.py:228` prints a bare "Winner: B (ladder)"; `backtest_spike_v2.py:231-245` prints a v1-vs-v2 ROI delta — neither with bootstrap CI or single-auction removal, on a strategy whose own spec admits "every ~20 cycles you lose 100%" (single-outlier-driven risk by the author's own description). Cannot escalate to confirmed-FATAL without running it — WARN, blocking the CLAIM.

**[CLASS A] MEDIUM, unconfirmed — Hourly-bar granularity** vs. a strategy whose spec names pre-liquidity front-running and a 5-min tweet-cycle override as the edge. Cannot dynamically confirm (no finer-grained data here) — WARN.

**[CLASS C] informational — no RUN_META emitted by either script** (grep: no hits). Reconstructed the recipe manually for this audit per policy.

**[CLASS C] LOW — v1 bypasses the QA-gated loader.** `backtest_spike_ladder_vs_floor.py:67-68,77-86` reads canonical parquet directly (still canonical-only, not a stray file) instead of `canonical_data.load_auctions/load_prices` used by v2 — no Gamma/raw-trade cross-check, no QA block threshold, while being compared head-to-head against v2 for a "winner."

**Context finding (not scored, confirms user's own note):** `_ImportantConfigFiles/SPIKE_BRACKETS.md` is absent from HEAD and has no distinct removal commit in `git log --all`; CLAUDE.md instructs reading it FIRST for any "which brackets should Spike trade" question. It cannot be read because it does not exist on this branch.

## What was checked and passed
- THE WALL: full read of `simulate_auction`/`simulate_floor`/`simulate_ladder` — no future_data, same_period_aggregate, global_fit, centered_window, or leaked_label; `winning_bucket`/`bracket_wins` used only for scoring payout, never as a feature or selection filter.
- Settlement truth: payout keyed off actual `winning_bucket` match, not "price touched" or favorite-assumption.
- Fee/rebate truth: maker-only, no taker crossing, no fee charged, no rebate booked as guaranteed P&L (correct by omission).
- Canonical-only reads: no non-canonical/one-off parquet reads found in either script.

## What could NOT be checked
- Could not run either script or reproduce any number (canonical/ data layer absent from this clone).
- Could not independently verify `winning_bucket` correctness beyond the QA gate's own self-report.
- Could not verify tick-size validity of ladder price levels against live tick-regime history (no L2 data here).
- Could not find any parameter-sweep artifact behind the chosen tier values (3/5/7/10/15¢ vs 0.3/0.5/2/5/12¢) — if one exists outside this clone, its absence here is itself a gap.
