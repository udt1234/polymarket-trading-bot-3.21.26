# Weekly Audit — 2026-12-28

Branch audited: `feat/newbot-step1-skeleton` (live production, per CLAUDE.md). Supabase project `xdonwowgqvmtrduikaon`. Railway MCP was not connected this session, so deploy status/logs could not be checked directly from here — see recommendation below.

## Headline

**The bot's main engine has not written anything to Supabase in 36 days (last log: 2026-11-22 03:46 UTC).** All 11 trading modules are currently inactive. This is not a "signals exist but get rejected" problem — it's a dead/paused system. A half-finished teardown from June 2026 (`TEARDOWN_NOTES.md`, `HANDOFF_DELETE_BOT.md`, both still in the repo root) explains why: the old bot was meant to be deleted and rebuilt, but the Railway service/crons were never actually deleted, so it kept running on borrowed time after a partial Supabase wipe, and then died quietly in November.

---

## LIVE FINDINGS (Supabase, `xdonwowgqvmtrduikaon`)

### CRITICAL — Engine has not cycled in 36 days
- `logs` table's single newest row of **any** kind is `2026-11-22 03:46:41 UTC` ("Cycle: {modules: 0, signals: 0, approved: 0, paper_fills: 0, errors: 0}"). Nothing has been written since — not even a watchdog heartbeat.
- `settings.watchdog_state` shows `engine: {bad: true, last_alert_at: "2026-11-23T22:12:19Z"}` — the external watchdog itself flagged the engine as bad the day after logging stopped, and that is the last update to that key.
- A watchdog auto-restart fired twice just before the silence (`2026-11-20 15:11` and `2026-11-21 03:06`: *"watchdog fixed: engine not cycling (age=Nonem) -> systemctl restart polybot.service"*), then the engine ran ~24h more and went permanently dark.
- **Separately**, a Telegram daily-P&L-summary job kept running after the main engine died — last send `2026-12-22 02:00 UTC` for 2026-12-21, reporting `Trades: 0`. That job has now also been silent for 6 days (as of this audit).
- Net effect: nobody has been getting *any* signal — not logs, not Telegram — for the last 6 days, and the core trading loop for over a month.

**Recommendation:** Check the Railway deployment directly (not reachable from this session — `railway` CLI/MCP did not connect). Either the service crashed and needs a restart, or it should be formally decommissioned per the plan below.

### CRITICAL (context) — Teardown from June 2026 was never finished
- `TEARDOWN_NOTES.md` and `HANDOFF_DELETE_BOT.md` (repo root, dated 2026-06-15) record a plan to fully retire the old bot: truncate Supabase, then **delete the Railway project** (`Bot-API`, `Bot-Dashboard`, `cron-spike-alert`, `cron-anchor-alert`) and the in-process schedulers.
- The Supabase truncation happened. The Railway deletion step is explicitly marked `⏳ TODO (user)` and was evidently never done — the same notes warn *"the Railway process is alive... it will start re-writing rows on its next cycle"* once the DB was wiped, and that is exactly what the data shows: fresh modules, circuit-breaker trips, orders and signals from July through November all post-date the June 15 wipe.
- So the system has been running un-decommissioned, un-rebuilt, for 6+ months, then quietly died. This is worth a deliberate decision (finish the teardown and rebuild, or resume operating it) rather than another silent drift.

### HIGH — Approval health / signal volume
- 0 signals of any kind created in the last 7 days; 0 since 2026-11-01. This is fully explained by the above (engine not cycling), **not** a rejection-gate bug — there's nothing to group by `rejection_reason` because nothing fired. Flagging only so it isn't mistaken for the "approved≈0 while signals>0" failure mode this check exists to catch; that specific failure mode is **not** present.

### HIGH — All 11 modules inactive
| Module | Status | Reason |
|---|---|---|
| Arb Scanner, Copytrader, Elon Late Arb, Elon Reversion, Market Maker, S2 Basket-Hold, Sports Sweep | inactive | `paused_by_owner` (7) |
| elon_tweets, truth_social | inactive | `decommissioned` (2) |
| LP Rewards, Mirror Trader | inactive | `dead_thesis` (2) |

No module is active; none emits signals that are never approved (the "emits but never approved" failure mode also doesn't apply — nothing is emitting).

### MEDIUM — All-time P&L is negative on every module that traded
| module_id | all-time realized P&L | total positions |
|---|---|---|
| 49edfaf2… (S2 Basket-Hold) | **-$486.27** | 67 |
| 508c534b… (Arb Scanner) | **-$458.11** | 33 |
| 2611efa9… (Copytrader) | **-$321.73** | 100 |
| 72a795d3… (Market Maker) | **-$35.36** | 4 |
| c9e1843a… (Sports Sweep) | **-$5.12** | 10 |
| (remaining modules: 0 positions) | — | 0 |
No positive performer. 7-day P&L is null across the board (no activity in the window — consistent with the engine being down). `settings.circuit_breaker` keys per module show trips recorded back in September for S2 Basket-Hold/Arb Scanner/Copytrader — i.e. these three were already flagged as loss-prone months before they were paused.

### LOW — Foreign writer check: clean
No `logs` rows matching `%enabled_wallets%` found. No evidence of a second, unrelated bot writing into this database.

### MEDIUM — Duplicate Telegram daily-summary sends
`telegram_alert_log` shows two near-identical `daily_summary` messages sent ~10-30 seconds apart every day (one prefixed `<b>[BOT]</b>`, one not), e.g. 2026-12-21 02:00:04 and 02:00:17 both reporting the 2026-12-20 summary. Looks like two separate senders (old + new bot code, or a duplicated cron) rather than one job double-firing. Worth a one-time check of where the digest is scheduled (CLAUDE.md lists an in-process 03:30 UTC cleanup / Sunday 03:00 UTC archive scheduler, plus whatever Railway cron jobs still exist per the teardown notes).

---

## CODE FINDINGS (`feat/newbot-step1-skeleton`, HEAD `4820dd3`, last commit 2026-09-03)

### HIGH — Core test suite doesn't even import for the money-critical modules
`python -m pytest` fails to collect:
- `tests/test_engine.py` — `ImportError: cannot import name 'TradingEngine' from api.services.engine` (no such class exists anymore).
- `tests/test_risk_manager.py` — `ImportError: cannot import name 'RiskManager' from api.services.risk_manager` (the module now exposes a `check()` function + `Signal`/`RiskVerdict` dataclasses, not a `RiskManager` class).
- `tests/test_copy_trading.py` — `ModuleNotFoundError: No module named 'api.modules.copy_trading'` (the actual package is `api.modules.copytrader`).

These three files test exactly the engine, risk gate, and a trading module — the paths CLAUDE.md is strictest about. They are stale against refactors and have not been exercised by CI in their current form. **Recommend**: either update them to the current APIs or delete them if superseded, so `pytest` actually gates these paths again.

### MEDIUM — `tests/test_executor.py`: 7 failures, all stale-API (not new bugs)
`LiveExecutor.__init__()` no longer takes a `profile` kwarg; it now reads `get_settings()` and enforces a "dual live guard" (`environment == "production" and not paper_mode and allow_live_trading`) before it will even construct, raising otherwise. That's a *safer* pattern than what the tests assume — but it means `LiveExecutor`/`PaperExecutor` are currently **untested** against their real constructor. Recommend updating these tests to the new signature rather than leaving them red (a consistently-red suite trains people to ignore failures, which is how a real regression slips through later).

### MEDIUM — Kelly sizing never reaches zero at 100% elapsed (`api/modules/shared/signals.py:61-63`)
```python
if elapsed_pct > 0.7:
    time_decay = max(1.0 - elapsed_pct, 0.30)   # floors at 30%, even at elapsed_pct=1.0
    sized_kelly *= time_decay
```
`test_elapsed_100pct_zeros_kelly` expects `kelly_pct == 0` once the auction window is fully elapsed; the code instead floors the time-decay multiplier at 30%, so a fully-elapsed (i.e., closed) auction still sizes a position at 30% of full Kelly. Comment says the floor is intentional ("reduce sizing late... floor at 30%"), but sizing *any* position once `elapsed_pct=1.0` (auction over) looks like it could put on a position for a decided market. **Flagging for `@strategy-reviewer`** to confirm whether the 30% floor should still apply at 100% elapsed, or whether it should go to 0 past some cutoff — not changing this myself per the non-negotiable rule against touching signal logic directly.

### LOW — `rank_brackets()` default `top_n=5` vs. test expecting 3 (`api/modules/shared/signals.py:81`)
`test_returns_top_3` asserts `len(result) <= 3` with the function's own default (`top_n=5`). Either the test is stale against an intentional widening from 3→5 brackets, or the default drifted without a STRATEGY.md update. Flagging for human reconciliation, not changing.

### HIGH — `backtest/engine.py` does not read the canonical data layer
`DATA_ROOT = _DataMetricPulls/historical` (not `_DataMetricPulls/canonical/`), and the file has no `RUN_META` emission, no fee-model declaration, and no explicit noon-ET window handling visible anywhere in its 580 lines. Per CLAUDE.md's Canonical Data Layer rule and `.claude/agents/backtest-auditor.md`, a backtest with no RUN_META is a class-C finding by itself, and reading outside `canonical/` is a separate violation. **Mitigating factor:** nothing under `api/` or `scripts/` imports `backtest/engine.py` — it isn't wired into production and appears to be a leftover/standalone script (last touched 2026-07-13) rather than something the live bot or `@backtest-builder` currently produces. Recommend either retiring it or bringing it in line with `BACKTEST_RULES.md` before anyone runs it and trusts a number out of it.

### GOOD — Risk gate (`api/services/risk_manager.py`) looks sound
- Fails closed on every path checked: bad price/size/missing token id rejected immediately; missing spread/depth data rejected (`no_spread_data`, `no_depth_data`); any DB exception in the exposure/PnL block is caught and returns `db_error:...` rather than defaulting open.
- The exact denominator bug class CLAUDE.md calls out (dust floor scaled by global bankroll instead of module budget) is **not present** — it's already fixed: the dust floor is an absolute `$1` notional check (`signal.notional < 1.0`), with a comment citing the 2026-07-29 starvation incident, and the per-module budget cap (`module_budget_cap_...`) is checked against `module_bankroll(signal.module_id)`, not the global bankroll.
- Caps are layered coherently: duplicate-order guard → single-market cap → correlated-auction cap → per-module budget cap → portfolio cap → daily/weekly loss limits → drawdown → book-depth check, each against its own correct denominator.
- No evidence of market orders — `Signal.price` is always a limit price and is validated to `(0, 1)` exclusive.

### GOOD — Module isolation clean
Every module (`arb_scanner`, `copytrader`, `demo`, `elon_late_arb`, `elon_reversion`, `lp_rewards`, `market_maker`, `mirror_trader`, `s2_basket_hold`, `sports_sweep`) imports only `api.modules.base.BaseModule` and `api.modules.shared.*`. No module imports another module's package.

### GOOD — No silent-failure smells in money-path services
No bare `except: pass`, no `.single()` calls (the PGRST116-on-empty-result trap), and no `TODO`/`FIXME` found in `risk_manager.py`, `executor.py`, `position_manager.py`, `fills.py`, or `order_state.py`.

### LOW / environment note — `pytest` needed `pip install -r requirements.txt` first
`pydantic-settings` (correctly listed in `requirements.txt`) wasn't pre-installed in this audit container; installing it let the suite run. Not a code issue. Separately, bare `pytest -q` from the repo root also collects unrelated analysis scripts under `_DataMetricPulls/pacing_backtest/` and `scripts/canonical/` that aren't unit tests (they fail on missing `duckdb`/`google.oauth2` or hardcoded `C:/Users/darwi/...` paths from the original developer's machine). Recommend a `[tool.pytest.ini_options] testpaths = ["tests"]` so `pytest` only ever runs the real suite.

### Test run summary
`tests/` (excluding the 3 non-importable files above): **70 passed, 9 failed** — all 9 failures are the stale-API / sizing-floor items above, not newly-introduced bugs.

---

## Summary table

| # | Area | Severity | Finding |
|---|---|---|---|
| 1 | Live engine | CRITICAL | No log/signal/trade activity in 36 days; engine appears dead |
| 2 | Live/history | CRITICAL | June 2026 teardown never finished — Railway service was never deleted |
| 3 | Live modules | HIGH | All 11 modules inactive (paused/decommissioned/dead_thesis) |
| 4 | Live P&L | MEDIUM | Every module with positions is net negative all-time |
| 5 | Live alerting | MEDIUM | Telegram daily summary double-sends, then also went silent 6 days ago |
| 6 | Code / tests | HIGH | test_engine/test_risk_manager/test_copy_trading don't import (stale APIs) |
| 7 | Code / backtest | HIGH | backtest/engine.py reads non-canonical data, no RUN_META (orphaned, not wired into prod) |
| 8 | Code / tests | MEDIUM | test_executor.py stale against safer LiveExecutor constructor |
| 9 | Code / strategy | MEDIUM | Kelly time-decay floors at 30% even when auction 100% elapsed |
| 10 | Code / strategy | LOW | rank_brackets default top_n=5 vs. test expecting 3 |
| 11 | Code / risk gate | — (clean) | Fail-closed, correct denominators, limit-only confirmed |
| 12 | Code / modules | — (clean) | No cross-module imports |
| 13 | Live | — (clean) | No foreign-wallet writer detected |

No code changes were made to trading logic, risk limits, or module behavior. No low-risk (typo/dead-code) fixes were identified this cycle that were safe to apply without touching the items above, so none were committed.
