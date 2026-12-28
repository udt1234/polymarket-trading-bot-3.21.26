# AUDIT: xvenue sports leg-in backtest (2026-12-07)
Scripts: .claude/worktrees/fix-sdk-wallet/scripts/xvenue/01..09 (uncommitted). Scope: (c)+(d) maker-resting + taker hedge, claims P&L.
NOTE: written to the fix-sdk-wallet worktree copy of audits/ because the write to the main repo path was denied by the permission system. Copy to the main repo audits/ folder.

## VERDICT: WARN (no fatal; negative headline reproduces and survives every non-oracle assumption)
Read as: no edge detectable at 1-minute Kalshi resolution with valid fills. Not read as: no cross-venue edge exists.

## Reproduced headline: YES
Ledger out/ledger_fills_ffill.parquet, heldout, m50, THROUGH, pooled: n=385, games=190, dates=21, mean -1.464c. Independent recompute of net from X, hedge_worst, s_p, s_k, fee: max abs diff 0.0. Date-clustered bootstrap (my seed) CI [-2.126,-0.894]; game-clustered [-2.152,-0.888]. Builder: [-2.111,-0.899].

## Findings
1. [B][MEDIUM] Minute resolution: stale-quote fills overstate adverse selection for a live quoter. 44.4% of held-out THROUGH fills (55.5% dev) have the Kalshi bid (A) or ask (B) move against us INSIDE the fill minute. A bot repricing on Kalshi ticks would cancel some; candles cannot show ordering. Oracle bound (drop all moved-in-minute fills, hedge at fill-minute close): heldout +0.47c CI[-0.48,+0.98] n=214; dev +0.65c CI[0.19,1.10]. Positive BY CONSTRUCTION (selected on same-minute outcome): a bound, not evidence. Sub-minute live quoting is UNTESTED, not refuted. Fix: forward test on recorded Kalshi+Poly L2.
2. [B][MEDIUM] Hedge timing pessimistic: priced in the minute AFTER the fill minute at worst-in-candle. Hedge at fill-minute close (valid): heldout THROUGH -0.92c CI[-1.47,-0.45]; hedge_close -1.16; best-in-next-candle (unattainable) -0.77. Sign does not flip.
3. [B][MEDIUM] Kalshi fee multiplier 1.0 and fee_type are asserted in RUN_META but not in any stored data. Mean modeled fee 1.13c/fill. Heldout THROUGH worst: zero fee -0.33c CI[-0.96,+0.23]; half fee -0.90 CI[-1.53,-0.34]. Fix: persist the Kalshi series fee schedule.
4. [A][LOW] Gap policy: ffill is VALID. 72% of candles have vol=0 yet show bid/ask changes, so candles are emitted on quote change. Over 600 sampled markets, the previous candle close lies inside the next candle [lo,hi] 99.96% (adjacent) and 100.00% for gaps of 2, 3-5, 6-30 and >30 min (n=22,938 for >30). Absent minute = unchanged quote. The strict run is therefore an invalid degradation (39 of 219 fills UNHEDGED and held to settlement; selects Kalshi-active minutes); do not cite -2.10c as gap sensitivity.
5. [C][LOW] THE WALL holds. Entry uses bid_c[k-1] (candle ending at quote start); fill in (e-60,e]; hedge candle k+1. One mild gate: base_ok requires e-60 >= first Poly print over the WHOLE file (06_sim.py:131); drops the first-print minute; negligible.
6. [B][LOW] THROUGH is side-agnostic (complement-converted), so the unverified taker-side field matters only for STRICT (side field 95% BUY / 5% SELL; semantics UNVERIFIED). On-grid filter drops 3.8% of prints. Tick rule inferred. Post-only reject (bid >= Poly ask) and 20-contract Kalshi depth are not modeled; both favor the strategy, so the negative result is conservative on them.
7. [A][LOW] Outcome mapping CORRECT. Median |Poly token0 price - Kalshi ticker0 mid| = 0.5c over 2736 pairs, same (0.5c) for listing-order-agree and disagree; swapped mapping fits better in 12 pairs, all tiny-n or near 0.5. The 30 settlement disagreements: 25 Oct-17 CFB Kalshi scalar 0.50/0.50 (dev); 4 CBB Poly 0.5/0.5 vs Kalshi scalar; 1 genuine MISMATCH (cbb-minc-ndkst: prefix rule in 03_match.py same_team matches Kalshi "Minnesota"/"North Dakota" to Minnesota-Crookston/North Dakota State). Only cbb-oral-creigh (2 held-out fills, Poly 0.5/0.5 vs Kalshi 0.04) matters: -92c = -0.24c of the -1.46c; ex those mean -1.23c. Fix: exact-name map for college; exclude Poly 0.5/0.5 and Kalshi scalar games.
8. [D][LOW] n = 190 games / 21 dates. 6 configs x 3 fill modes disclosed; all negative so argmax inflation moot. NBA drives the loss (n=190, -2.54c CI[-3.20,-1.90]); non-NBA pooled n=195 -0.42c CI[-1.60,+0.31] is unproven-neutral, not proven negative. League split is post hoc. Hold-no-hedge +1.83c CI[-3.30,+6.68] (dev -2.33) is noise.
9. [D][LOW] Controls (placebo, hold) not profitable. No POSITIVE control (inject known edge), so the harness cannot bound the finding-1 blind spot.
10. [C][LOW] Provenance. Scripts untracked. ffill RUN_META is in scripts/xvenue/audit_out3/07_report.run_meta.json, not out/ (out/ has only run_meta_strict.json). Its git_sha 755135d disagrees with its own notes HEAD=3ef862b. No file hashes. Numbers match the report.

## Does "no edge" hold under the most charitable valid assumptions?
- Gap policy: holds (ffill valid).
- Valid THROUGH fills + fill-minute-close hedge: -0.92c CI[-1.47,-0.45]. Holds.
- Plus zero Kalshi fee: +0.21c CI[-0.33,+0.69]. Indistinguishable from 0.
- TOUCH fills (optimistic queue) + fill-minute hedge: -0.19c CI[-0.50,+0.05].
- Oracle in-minute cancel + TOUCH + fill-minute hedge: +0.72c CI[+0.28,+0.93] n=498, positive by construction.
Only the oracle case shows an edge, about 0.5 to 0.7c per fill before depth, queue and latency.

## Checked and passed
Headline reproduction; net formulas both sides; worst-in-candle direction both sides; Kalshi fee formula at C=20; team mapping by price; date and game cluster bootstrap; token coverage (3446 pair files, 38 with zero Poly rows, 1 not reached_end); canonical raw-import path; UTC clocks; entry/hedge ordering.
## Not checked
Kalshi fee schedule truth; Poly tick rule and taker-side truth; sub-minute ordering; order depth; candle end_period_ts semantics (assumed inclusive end per docs); live post-only behavior.
