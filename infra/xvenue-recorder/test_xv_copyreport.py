import hashlib
import json
import sys
from pathlib import Path

import numpy as np

import xv_copypaper as cp
import xv_copyreport as cr
from xv_watch import WALLETS

PARKAN = WALLETS["Parkan312"].lower()
A, B = "0x" + "a" * 40, "0x" + "b" * 40
T0 = 1_800_000_000.0
NOW = T0 + 10_000
ARMS = {"index20": {A, B, PARKAN}, "strict3": {PARKAN}, "random20": {B}, "coinflip": {A, B, PARKAN}}


def pos(i, pnl=1.0, wallet=A, event=None, arm="index20", filled=50, price=0.4, **kw):
    row = {"id": f"entry|{arm}|k{i}", "kind": "entry", "arm": arm, "status": "settled", "counted": True,
           "wallet": wallet, "wallet_name": "n" + wallet[-2:], "event": event or f"e{i}", "cid": f"c{i}",
           "price": price, "size": 60, "filled": filled, "exited": 0, "fills": [[T0, filled]], "post_t": T0 + i,
           "settled_t": T0 + 100 + i, "pnl_gross": pnl, "mark_settlement": 0.1, "cancel": None, "truncated": False,
           "sweep_failed": False, "marks": {}, "pmarks": {}}
    return {**row, **kw}


def miss(i, mark, **kw):
    return pos(i, 0.0, status="settled_unfilled", counted=False, filled=0, fills=[], mark_settlement=mark, **kw)


def write(path, arm, items, shadow=False):
    path.mkdir(parents=True, exist_ok=True)
    with open(path / f"ledger_{arm}{'_shadow' if shadow else ''}.jsonl", "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(x) + "\n" for x in items))


def build(path, now=NOW, arms=ARMS):
    return cr.build(path, arms, now)


def book(path, pnl, n=375, events=120, coin=-1.0):
    wallet = [A if i % 3 == 0 else B for i in range(n)]
    write(path, "index20", [pos(i, pnl(i), wallet[i], f"e{i % events}") for i in range(n)])
    write(path, "coinflip", [pos(i, coin, wallet[i], f"e{i % events}", arm="coinflip") for i in range(n)])


def passing(path, **kw):
    book(path, lambda i: 2.0, **kw)


def test_dedupe_last_row_wins_and_bad_line_counted(tmp_path):
    write(tmp_path, "index20", [pos(1, 1.0), pos(1, 7.0)])
    with open(tmp_path / "ledger_index20.jsonl", "a") as f:
        f.write('{"id": "torn\n')
    rows, info = cr.load(tmp_path, "index20")
    assert [q["pnl_gross"] for q in rows] == [7.0]
    assert info.pop("sha256") != "missing"
    assert info == {"lines": 3, "rows": 1, "superseded": 1, "bad": 1}


def test_each_exclusion(tmp_path):
    exit_row = {"id": "exit|index20|x", "kind": "exit", "status": "done", "post_t": T0, "exp_t": T0 + 300,
                "parents": ["entry|index20|k5"], "size": 5, "fills": [], "leader": {"frac": 0.5}, "truncated": True,
                "sweep_failed": False}
    write(tmp_path, "index20", [pos(1, sweep_failed=True), pos(2, truncated=True), pos(3, counted=False),
                                miss(4, 0.1), pos(5, 3.0, cancel="leader_sold"), exit_row])
    r = build(tmp_path)["arms"]["index20"]
    assert (r["n"], r["pnl"], r["excluded"], r["excluded_sweep_failed"], r["excluded_truncated"]) == (1, 3.0, 2, 1, 1)
    assert (r["cancel_n"], r["cancel_pnl"], r["exit_truncated"], r["orders"], r["fills"]) == (1, 3.0, 1, 3, 1)


def test_exit_rows_above_fraction_of_free_are_counted():
    def ex(i, size, frac, parent="entry|index20|k1", t=200):
        return {"id": f"exit|index20|{i}", "kind": "exit", "post_t": T0 + t, "exp_t": T0 + t + 10, "parents": [parent],
                "size": size, "fills": [[T0 + t + 1, size]], "leader": {"frac": frac}}
    rows = [pos(1, filled=20), ex(1, 5, 0.1), ex(2, 7.5, 0.5, t=300), ex(3, 5, 0.5, "entry|index20|gone")]
    assert cr.over_min(rows, NOW) == {"exits": 3, "over": 1, "unknown": 1}


def test_shadow_stays_out_of_gate(tmp_path):
    write(tmp_path, "index20", [pos(1, 1.0)])
    write(tmp_path, "index20", [pos(2, -9.0)], shadow=True)
    d = build(tmp_path)
    assert d["n"] == 1 and d["roi"] == 1.0 / 20
    assert d["shadow"]["index20"]["pnl"] == -9.0 and d["combined"]["pnl"] == -8.0


def test_top_wallet_by_absolute_pnl_and_ties():
    assert cr.top_wallet(cr.wallet_table([pos(1, -5.0, B), pos(2, 4.0, A)])) == B
    assert cr.top_wallet(cr.wallet_table([pos(1, 5.0, A), pos(2, -5.0, B, filled=60)])) == B
    assert cr.top_wallet(cr.wallet_table([pos(1, 5.0, B), pos(2, -5.0, A)])) == A


def test_shares_and_leave_one_wallet_out(tmp_path):
    write(tmp_path, "index20", [pos(1, 6.0, A), pos(2, -2.0, B), pos(3, -2.0, PARKAN)])
    d = build(tmp_path)
    top = d["top"]["index20"]
    assert top["wallet"] == A and abs(top["pnl_share"] - 0.6) < 1e-9 and abs(top["stake_share"] - 1 / 3) < 1e-9
    assert d["loo"]["wallet"] == A and abs(d["loo"]["roi"] + 0.1) < 1e-9 and abs(top["roi_without"] + 0.1) < 1e-9


def test_parkan_line_present_and_absent(tmp_path):
    write(tmp_path, "index20", [pos(1, 6.0, A), pos(2, 2.0, PARKAN)])
    d = build(tmp_path)
    assert set(d["named"]) == {"index20", "strict3"}
    assert abs(d["named"]["index20"]["roi_without"] - 0.3) < 1e-9 and "index20 named Parkan312" in cr.render(d)
    assert "random20 named" not in cr.render(d) and "coinflip named" not in cr.render(d)
    none = build(tmp_path, arms={"index20": {A}, "coinflip": {A}})
    assert none["named"] == {} and " named " not in cr.render(none)


def test_coinflip_is_paired_by_event_in_b():
    index = [("e1", 2.0, 20.0), ("e2", -4.0, 20.0)]
    assert cr.boot(index, index) == {"lo": 0.0, "hi": 0.0, "dropped": 0}
    better = cr.boot(index, [(e, n - 1.0, d) for e, n, d in index])
    assert abs(better["lo"] - 0.05) < 1e-9 and abs(better["hi"] - 0.05) < 1e-9


def test_bootstrap_reproducible_with_fixed_seed():
    side = [(f"e{i:02d}", float(i % 5 - 2), 10.0) for i in range(30)]
    first = cr.boot(side)
    cr.boot(side[:3])
    assert cr.boot(side) == first and cr.boot(side[::-1]) == first
    draws = np.random.default_rng(20261228).integers(0, 30, size=(2000, 30))
    stat = np.array([n for _, n, _ in side])[draws].sum(axis=1) / 300
    assert abs(first["lo"] - np.percentile(stat, 2.5)) < 1e-12 and abs(first["hi"] - np.percentile(stat, 97.5)) < 1e-12


def test_dropped_resamples_are_counted():
    out = cr.boot([("e1", 1.0, 10.0)], [("e2", 1.0, 10.0)])
    draws = np.random.default_rng(20261228).integers(0, 2, size=(2000, 2))
    assert out["dropped"] == int((draws[:, 0] == draws[:, 1]).sum()) > 0


def test_preliminary_before_evaluation_point(tmp_path):
    passing(tmp_path, n=374)
    d = build(tmp_path)
    text = cr.render(d)
    assert not d["final"] and d["verdict"] is None and "a" not in d and "top_removed" not in d
    assert text.startswith("PRELIMINARY") and "Verdict" not in text and "PASS" not in text
    assert "EDGE" not in text and "95% CI" not in text


def test_pass_cuts_both_arms_at_the_375th_position(tmp_path):
    passing(tmp_path)
    write(tmp_path, "index20", [pos(900, -5000.0)])
    write(tmp_path, "coinflip", [pos(900, 5000.0, arm="coinflip")])
    d = build(tmp_path)
    assert d["final"] and d["cut"] == T0 + 100 + 374 and (d["n"], d["coin_n"]) == (375, 375)
    assert d["verdict"] == "PASS" and not d["one_wallet"]
    text = cr.render(d)
    assert text.splitlines()[0] == "Verdict (D14.9): PASS"
    assert text.index("Verdict") < text.index("Concentration (reporting only, not gating)")
    assert "PASS depends on one wallet" not in text


def test_positions_tied_with_the_375th_are_included(tmp_path):
    passing(tmp_path)
    write(tmp_path, "index20", [pos(375, 2.0, settled_t=T0 + 100 + 374)])
    assert build(tmp_path)["n"] == 376


def test_date_cap_under_375_is_underpowered(tmp_path):
    passing(tmp_path, n=200)
    write(tmp_path, "index20", [pos(999, 2.0, settled_t=cr.CAP_T + 1)])
    d = build(tmp_path, now=cr.CAP_T + 100)
    assert d["final"] and d["cut"] == cr.CAP_T and d["n"] == 200
    assert d["verdict"] == "NO EDGE SHOWN (underpowered)"


def test_c_fails_under_100_events(tmp_path):
    passing(tmp_path, events=99)
    d = build(tmp_path)
    assert d["passed"] == {"a": True, "b": True, "c": False} and d["verdict"] == "NO EDGE SHOWN"


def test_c_ignores_condition_id_fallbacks(tmp_path):
    write(tmp_path, "index20", [pos(i, 2.0, event=f"c{i}") for i in range(120)])
    write(tmp_path, "coinflip", [pos(i, -1.0, event=f"c{i}", arm="coinflip") for i in range(120)])
    d = build(tmp_path, now=cr.CAP_T + 100)
    assert (d["n"], d["events"], d["fallback"]) == (120, 0, 120)
    assert d["passed"] == {"a": True, "b": True, "c": False} and d["a"]["dropped"] == 0
    assert "not counted: 120)" in cr.render(d)


def test_c_counts_only_real_slugs_in_a_mixed_ledger(tmp_path):
    book(tmp_path, lambda i: 2.0, events=99)
    write(tmp_path, "index20", [pos(i, 2.0, event=f"c{i}", settled_t=T0 + 100) for i in range(500, 530)])
    d = build(tmp_path)
    assert d["final"] and (d["events"], d["fallback"]) == (99, 30) and not d["passed"]["c"]
    assert d["arms"]["index20"]["events"] == 99


def test_header_has_code_and_ledger_hashes(tmp_path):
    write(tmp_path, "index20", [pos(1, 1.0), pos(1, 2.0)])
    text = cr.render(build(tmp_path))
    header = text.split("Concentration")[0]
    code = hashlib.sha256(Path(cr.__file__).read_bytes()).hexdigest()[:12]
    ledger = hashlib.sha256((tmp_path / "ledger_index20.jsonl").read_bytes()).hexdigest()[:12]
    assert f"xv_copyreport.py sha256 {code}" in header
    assert f"ledger_index20.jsonl: sha256 {ledger}, rows 1, lines 2" in header
    assert "ledger_coinflip.jsonl: sha256 missing, rows 0" in header
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ledger_index20.jsonl"]


def test_b_fails_when_coinflip_does_as_well(tmp_path):
    passing(tmp_path, coin=2.0)
    d = build(tmp_path)
    assert not d["passed"]["b"] and d["verdict"] == "NO EDGE SHOWN"


def test_adverse_selection_turns_pass_into_warn(tmp_path):
    passing(tmp_path)
    write(tmp_path, "index20", [miss(1000 + i, 0.6, event=f"e{i}", settled_t=T0 + 100) for i in range(120)])
    d = build(tmp_path)
    assert d["adverse"]["main"]["hi"] < 0 and d["verdict"] == "WARN"


def test_adverse_selection_weights_by_shares():
    rows = [pos(1, filled=10, price=0.2), pos(2, filled=30, price=0.5), miss(3, 0.2)]
    assert abs(cr.adverse(rows, NOW)["main"]["filled"] - (10 * 0.5 + 30 * 0.2) / 40) < 1e-9


def test_pass_depends_on_one_wallet(tmp_path):
    book(tmp_path, lambda i: 30.0 if i % 3 == 0 else -0.01)
    d = build(tmp_path)
    assert d["verdict"] == "PASS" and d["one_wallet"] and d["top_removed"]["a"]["lo"] <= 0
    assert cr.render(d).splitlines()[0] == "Verdict (D14.9): PASS. PASS depends on one wallet"


def summary(tmp_path, items):
    e = cp.Engine(data=tmp_path / "d", state=tmp_path / "s", fetch=None, clock=lambda: NOW, send=None,
                  arms={"index20": {A}, "coinflip": {A}})
    write(e.paper, "index20", items)
    return e.summary_text(), e.errors


def test_no_summary_line_with_zero_positions(tmp_path):
    text, errors = summary(tmp_path, [miss(1, 0.1), pos(2, counted=False)])
    assert "concentration" not in text and errors == 0


def test_summary_line_comes_from_deduped_ledger_rows(tmp_path):
    text, errors = summary(tmp_path, [pos(1, 9.0), pos(1, 2.0)])
    assert errors == 0 and "PRELIMINARY concentration index20: top wallet naa, stake share 100.00%" in text
    assert "ROI +10.00% with, n/a without" in text and "concentration coinflip" not in text


def settled_engine(tmp_path, items):
    e = cp.Engine(data=tmp_path / "d", state=tmp_path / "s", fetch=None, clock=lambda: NOW, send=None,
                  arms={"index20": {A}})
    write(e.paper, "index20", items)
    e.stat("index20", False)["settled"] = 400
    return e


def test_summary_count_is_the_gate_count_not_the_state_counter(tmp_path):
    e = settled_engine(tmp_path, [pos(1), pos(1), pos(2), pos(3, truncated=True), pos(4, counted=False), miss(5, 0.1)])
    text = e.summary_text()
    assert "settled 2 of 375 needed" in text and "PRELIMINARY index20:" in text and "(PRELIMINARY)" in text


def test_summary_count_is_na_when_ledger_read_fails(tmp_path):
    e = settled_engine(tmp_path, [])
    (e.paper / "ledger_index20.jsonl").unlink()
    (e.paper / "ledger_index20.jsonl").mkdir()
    text = e.summary_text()
    assert "settled n/a of 375 needed" in text and "PRELIMINARY index20:" in text and e.errors == 1


def test_summary_survives_a_failed_report_import(tmp_path, monkeypatch):
    e = settled_engine(tmp_path, [pos(1)])
    monkeypatch.setitem(sys.modules, "xv_copyreport", None)
    text = e.summary_text()
    assert "• PRELIMINARY index20: signals 0" in text and "settled n/a of 375 needed" in text
    assert "concentration" not in text and e.errors == 1
    assert "xv_copyreport" not in vars(cp)


def test_gate_size_matches_engine():
    assert cr.N_GATE == cp.TARGET_N
