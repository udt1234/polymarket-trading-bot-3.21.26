import csv
import hashlib
import json
import urllib.error
from concurrent.futures import Future
from pathlib import Path

import pytest

import xv_copypaper as cp
from xv_watch import WALLETS

W = WALLETS["ethanaz"].lower()
T0 = 1_800_000_000.0


class Now:
    def submit(self, fn, *a):
        f = Future()
        try:
            f.set_result(fn(*a))
        except Exception as e:
            f.set_exception(e)
        return f


class World:
    def __init__(self):
        self.t = T0
        self.bid, self.ask = 0.40, 0.43
        self.trades = []
        self.positions = {}
        self.market = {"conditionId": "c1", "acceptingOrders": True, "closed": False, "feesEnabled": True,
                       "feeSchedule": {"takerOnly": True, "rate": 0.05, "rebateRate": 0.15},
                       "endDate": "2030-01-01T00:00:00Z", "clobTokenIds": '["yes", "no"]'}
        self.book_404 = False
        self.sent = []
        self.send_ok = True

    def clock(self):
        return self.t

    def fetch(self, url, **kw):
        if "/book?" in url:
            if self.book_404:
                raise urllib.error.HTTPError(url, 404, "gone", {}, None)
            return {"tick_size": "0.01", "min_order_size": "5", "hash": "h", "timestamp": "1",
                    "bids": [{"price": str(self.bid), "size": "100"}], "asks": [{"price": str(self.ask), "size": "100"}]}
        if "gamma" in url:
            return [] if self.market["closed"] and "closed=true" not in url else [self.market]
        if "/positions?" in url:
            got = self.positions[url.split("user=")[1].split("&")[0]]
            if isinstance(got, Exception):
                raise got
            return {"data": got, "pagination": {}}
        return {"data": self.trades, "pagination": {}}


def engine(tmp_path, w, arms=None):
    e = cp.Engine(data=tmp_path / "d", state=tmp_path / "s", fetch=w.fetch, clock=w.clock,
                  send=lambda text: w.sent.append(text) or w.send_ok, arms=arms or {"a": {W}}, pool=Now(), hot=Now())
    e.offsets = {}
    return e


def fill(w, key="k1", side="BUY", price=0.40, age=8, wallet=W, token="yes", cid="c1", event="e1"):
    return {"key": key, "wallet_name": "x", "proxy_wallet": wallet, "side": side, "price": price, "size": 100,
            "timestamp": int(w.t - age), "recv_ms": int(w.t * 1000), "token_id": token, "condition_id": cid,
            "slug": "s", "event_slug": event, "outcome": "Yes"}


def trade(w, price, size, side="SELL", token="yes", tx="t1", dt=0):
    return {"transaction_hash": tx, "token_id": token, "side": side, "size": size, "price": price, "proxy_wallet": "z",
            "timestamp": int(w.t + dt)}


def only(e, kind="entry"):
    [q] = [q for q in e.q.values() if q["kind"] == kind]
    return q


def run(e, w, seconds, every=10):
    for _ in range(int(seconds / every)):
        w.t += every
        e.step()


def rows(e, name):
    p = e.paper / name
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def write_fills(e, items, day="20270115", tail=""):
    p = e.data / "fills" / f"{day}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="") as f:
        f.write("".join(json.dumps(x) + "\n" for x in items) + tail)


def test_control_flips_a_coin_and_exits_what_it_holds(tmp_path):
    w = World()
    e = engine(tmp_path, w, arms={cp.CONTROL: {W}})
    for i in range(8):
        e.signals([fill(w, f"k{i}", cid="c1")])
        [q] = e.q.values()
        flipped = hashlib.sha256(f"k{i}".encode()).digest()[0] & 1
        assert q["token"] == ("no" if flipped else "yes")
        if flipped:
            break
        e.q.clear()
    assert q["token"] == "no" and q["price"] == 0.42 and q["leader"]["key"].endswith("|flip")
    w.trades = [trade(w, 0.30, 1000, token="no", dt=6)]
    run(e, w, 20)
    assert only(e)["status"] == "held"
    e.signals([fill(w, "s1", side="SELL")])
    assert only(e, "exit")["token"] == "no"


def test_bid_price_and_cross():
    assert cp.bid_price(0.40, 0.43, 0.01) == 0.41
    assert cp.bid_price(0.40, 0.41, 0.01) == 0.40
    assert cp.bid_price(0.40, None, 0.01) == 0.41
    assert cp.bid_price(0.0163, 0.90, 0.001) == 0.031
    assert cp.bid_price(0.40, 0.01, 0.01) is None
    assert cp.bid_price(0.41, 0.50, 0.01) == 0.42


def test_ask_price():
    assert cp.ask_price(0.60, 0.55, 0.01) == 0.59
    assert cp.ask_price(0.60, 0.70, 0.01) == 0.71
    assert cp.ask_price(0.99, 0.99, 0.01) is None


def test_parse_ts_formats():
    assert cp.parse_ts("2027-01-15T08:00:00Z") == cp.parse_ts("2027-01-15 08:00:00+00")
    assert cp.parse_ts("2027-01-15 08:00:00.008+00") == cp.parse_ts("2027-01-15T08:00:00+00:00")
    assert cp.parse_ts(None) is None


def test_skips(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w, "a", age=16), fill(w, "b", price=0.97)])
    e.signals([fill(w, "d")])
    e.inv.clear()
    w.market["endDate"] = cp.dt.datetime.fromtimestamp(w.t + 300, cp.UTC).isoformat()
    e.signals([fill(w, "c")])
    assert [r["reason"] for r in rows(e, "skips.jsonl")] == ["stale", "price_band", "leader_add", "resolves_within_10m"]
    assert not e.q and e.stat("a", False)["signals"] == 4


def test_post_and_game_start_cuts_expiry(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    w.market["gameStartTime"] = cp.dt.datetime.fromtimestamp(w.t + 100, cp.UTC).isoformat()
    e.signals([fill(w)])
    q = only(e)
    assert q["price"] == 0.41 and q["size"] == 60.97 and q["exp_t"] == w.t + 100
    assert q["price"] * q["size"] <= cp.USD


@pytest.mark.parametrize("field,n,ids", [
    ("wallet", 20, lambda i: dict(token=f"t{i}", cid=f"c{i}", event=f"e{i}")),
    ("event", 6, lambda i: dict(token=f"t{i}", cid=f"c{i}", event="e1")),
])
def test_caps(tmp_path, field, n, ids):
    w = World()
    e = engine(tmp_path, w)
    e.market = lambda cid, closed=False: {**w.market, "conditionId": cid}
    e.signals([fill(w, f"k{i}", **ids(i)) for i in range(n + 1)])
    assert len(e.q) == n
    assert [r["reason"] for r in rows(e, "skips.jsonl")] == [f"cap_{field}"]


def test_cid_cap_counts_held_copies_on_one_token(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    for i in range(4):
        e.signals([fill(w, f"k{i}", event=f"e{i}")])
        e.inv.clear()
        for q in e.q.values():
            q.update(status="held", filled=q["size"])
    assert len(e.q) == 3 and [r["reason"] for r in rows(e, "skips.jsonl")] == ["cap_cid"]


def test_one_resting_order_per_token(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w, "a")])
    e.inv.clear()
    e.signals([fill(w, "b")])
    assert len(e.q) == 1 and rows(e, "skips.jsonl")[0]["reason"] == "duplicate_resting"


def test_no_fill(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    w.trades = [trade(w, 0.41, 1000, dt=20), trade(w, 0.45, 1000, dt=20, tx="t2"),
                trade(w, 0.39, 1000, dt=2, tx="t3"), trade(w, 0.39, 1000, side="BUY", dt=20, tx="t4"),
                trade(w, 0.39, 1000, dt=301, tx="t5")]
    run(e, w, 420)
    q = only(e)
    assert q["status"] == "unfilled" and not rows(e, "ledger_a.jsonl")
    assert q["pmarks"]["m1m"]["bid"] == 0.40 and q["pmarks"]["m5m"]["markout"] == pytest.approx(-0.01)
    assert not q["marks"] and e.stat("a", False)["fills"] == 0
    w.market.update(closed=True, outcomePrices='["1", "0"]',
                    closedTime=cp.dt.datetime.fromtimestamp(w.t, cp.UTC).isoformat())
    run(e, w, 700)
    [r] = rows(e, "ledger_a.jsonl")
    assert r["status"] == "settled_unfilled" and r["filled"] == 0 and r["pnl_gross"] == 0
    assert r["mark_settlement"] == pytest.approx(0.59) and r["pmarks"]["m1h"]["src"] == "settlement"
    s = e.stat("a", False)
    assert s["unfilled_settled"] == 1 and s["settled"] == 0 and not e.wstat


def test_partial_then_full_fill_and_dedupe_of_prints(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    w.trades = [trade(w, 0.40, 40, dt=20)]
    run(e, w, 60)
    q = only(e)
    assert q["filled"] == 10 and q["fill_t"] == int(T0 + 20) and e.stat("a", False)["fills"] == 1
    w.trades.append(trade(w, 0.61, 1000, side="BUY", token="no", tx="t2", dt=0))
    run(e, w, 10)
    assert only(e)["filled"] == 60.97


def test_book_evidence_uses_max_not_sum():
    q = {"side": "bid", "price": 0.41, "size": 60, "filled": 0, "fills": [], "print_sh": 0, "book_sh": 0,
         "evidence": [], "post_t": 0, "exp_t": 300}
    book = {"asks": [{"price": "0.40", "size": "40"}, {"price": "0.41", "size": "500"}]}
    assert cp.add_book(q, book, 2) == 0
    assert cp.add_book(q, book, 10) == 10
    assert cp.add_book(q, book, 20) == 0
    assert q["filled"] == 10


def test_exit_then_settlement(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    w.trades = [trade(w, 0.40, 1000, dt=6)]
    run(e, w, 20)
    assert only(e)["status"] == "held"
    w.bid, w.ask = 0.60, 0.62
    e.signals([fill(w, "s1", side="SELL", price=0.62)])
    x = only(e, "exit")
    assert x["price"] == 0.61 and x["size"] == 60.97
    w.trades = [trade(w, 0.61, 1000, side="BUY", tx="a", dt=20), trade(w, 0.63, 100, side="BUY", tx="b", dt=20)]
    run(e, w, 420)
    assert only(e)["exited"] == 25
    w.market.update(closed=True, outcomePrices='["0", "1"]',
                    closedTime=cp.dt.datetime.fromtimestamp(w.t + 4000, cp.UTC).isoformat())
    w.t += 4000
    e.step()
    e.step()
    assert not e.q and e.stat("a", False)["settled"] == 1
    [ex, en] = rows(e, "ledger_a.jsonl")
    assert ex["kind"] == "exit" and en["status"] == "settled"
    assert en["pnl_net"] == pytest.approx(25 * 0.61 - 60.97 * 0.41, abs=1e-4)
    assert en["mark_settlement"] == -0.41


def test_leader_sell_cancels_resting_buy(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w), fill(w, "s1", side="SELL")])
    w.trades = [trade(w, 0.30, 1000, dt=20)]
    assert only(e)["exp_t"] == T0 + cp.CANCEL_S
    run(e, w, 200)
    q = only(e)
    assert q["cancel"] == "leader_sold" and q["filled"] == 0 and q["status"] == "unfilled"
    assert not rows(e, "ledger_a.jsonl") and not [x for x in e.q.values() if x["kind"] == "exit"]


def filled_order(tmp_path, w):
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    w.trades = [trade(w, 0.40, 1000, dt=6)]
    return e


def test_markout_is_touch_not_mid(tmp_path):
    w = World()
    e = filled_order(tmp_path, w)
    w.bid, w.ask = 0.30, 0.60
    run(e, w, 3700)
    q = only(e)
    assert [q["marks"][h]["bid"] for h in ("m1m", "m5m", "m1h")] == [0.30] * 3
    assert q["marks"]["m1h"]["markout"] == pytest.approx(-0.11)
    assert e.stat("a", False)["m1h_n"] == 1


def test_missed_markout_is_not_backfilled(tmp_path):
    w = World()
    e = filled_order(tmp_path, w)
    run(e, w, 20)
    w.t += 7200
    run(e, w, 20)
    assert only(e)["marks"]["m1h"] == {"src": "missed", "t": only(e)["marks"]["m1h"]["t"], "bid": None}
    assert e.stat("a", False)["m1h_n"] == 0


def test_resolved_before_horizon_marks_at_payout(tmp_path):
    w = World()
    e = filled_order(tmp_path, w)
    run(e, w, 20)
    w.book_404 = True
    w.market.update(closed=True, outcomePrices='["1", "0"]',
                    closedTime=cp.dt.datetime.fromtimestamp(w.t, cp.UTC).isoformat())
    run(e, w, 700)
    [r] = rows(e, "ledger_a.jsonl")
    assert r["marks"]["m1h"]["src"] == "settlement" and r["marks"]["m1h"]["bid"] == 1.0


def test_unresolved_prices_do_not_settle():
    m = {"closed": True, "clobTokenIds": '["a","b"]', "outcomePrices": '["0.99","0.01"]'}
    assert cp.payouts(m) is None
    assert cp.payouts({**m, "outcomePrices": '["0","0"]'}) is None
    assert cp.payouts({**m, "outcomePrices": '["0.5","0.5"]'}) == {"a": 0.5, "b": 0.5}


def test_fee_unknown_is_not_zero():
    assert cp.maker_fee({"feesEnabled": False})[0] == 0.0
    assert cp.maker_fee({"feesEnabled": True, "feeSchedule": {"takerOnly": True}})[0] == 0.0
    assert cp.maker_fee({"feesEnabled": True})[0] is None
    assert cp.maker_fee({}) == (None, "unknown")


def test_bench_rule(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    q = {"arm": "a", "wallet": W, "shadow": False, "filled": 10, "marks": {"m1h": {"markout": -0.01}}}
    for _ in range(cp.BENCH_N - 1):
        e.bench_check(q)
    assert not e.bench
    e.bench_check(q)
    assert f"a|{W}" in e.bench
    e.signals([fill(w)])
    assert only(e)["shadow"] and e.stat("a", False)["orders"] == 0 and e.stat("a", True)["orders"] == 1


def test_bench_is_share_weighted(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    small = {"arm": "a", "wallet": W, "shadow": False, "filled": 1, "marks": {"m1h": {"markout": 0.01}}}
    for _ in range(cp.BENCH_N - 1):
        e.bench_check(small)
    e.bench_check({**small, "filled": 100, "marks": {"m1h": {"markout": -0.01}}})
    assert f"a|{W}" in e.bench and e.bench[f"a|{W}"]["mean_m1h"] == pytest.approx(-0.71 / 129)


def held(tmp_path, w, trades=None):
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    w.trades = trades or [trade(w, 0.40, 1000, dt=6)]
    run(e, w, 20)
    w.trades = []
    return e


def test_exit_mirrors_leader_fraction(tmp_path):
    w = World()
    e = held(tmp_path, w)
    assert only(e)["filled"] == 60.97
    s1 = {**fill(w, "s1", side="SELL"), "size": 25}
    e.signals([s1])
    x = only(e, "exit")
    assert x["size"] == round(0.25 * 60.97, 4) and x["leader"]["frac"] == 0.25 and x["leader"]["leader_inv"] == 100
    e.signals([{**fill(w, "s2", side="SELL"), "size": 25}])
    x2 = e.q[f"exit|a|s2"]
    assert x2["leader"]["leader_inv"] == 75 and x2["size"] == round((60.97 - x["size"]) / 3, 4)


def test_same_batch_sells_merge(tmp_path):
    w = World()
    e = held(tmp_path, w)
    e.signals([{**fill(w, "s1", side="SELL"), "size": 50}, {**fill(w, "s2", side="SELL"), "size": 25}])
    x = only(e, "exit")
    assert x["leader"]["merged"] == 2 and x["leader"]["frac"] == pytest.approx(0.75)
    assert x["size"] == round(0.75 * 60.97, 4)


def test_small_exit_rounds_up_to_min_and_tiny_holding_skips(tmp_path):
    w = World()
    e = held(tmp_path, w)
    e.signals([{**fill(w, "s1", side="SELL"), "size": 1}])
    assert only(e, "exit")["size"] == 5
    w2 = World()
    e2 = engine(tmp_path / "b", w2)
    e2.signals([fill(w2)])
    w2.trades = [trade(w2, 0.40, 12, dt=6)]
    run(e2, w2, 10)
    assert only(e2)["filled"] == 3
    e2.signals([fill(w2, "s1", side="SELL")])
    assert not [x for x in e2.q.values() if x["kind"] == "exit"]
    assert rows(e2, "skips.jsonl")[-1]["reason"] == "exit_below_min_size"


def test_dust_fill_is_not_counted(tmp_path):
    w = World()
    e = held(tmp_path, w, [trade(w, 0.40, 8, dt=6)])
    run(e, w, 3700)
    q = only(e)
    assert q["filled"] == 2 and not q["counted"] and q["status"] == "held"
    s = e.stat("a", False)
    assert s["fills"] == 0 and s["dust"] == 1 and s["m1h_n"] == 0 and s["p1h_n"] == 1
    w.market.update(closed=True, outcomePrices='["1", "0"]',
                    closedTime=cp.dt.datetime.fromtimestamp(w.t, cp.UTC).isoformat())
    run(e, w, 700)
    assert rows(e, "ledger_a.jsonl")[-1]["status"] == "settled" and s["settled"] == 0 and not e.wstat


def test_seed_reads_open_positions_of_every_arm_wallet(tmp_path):
    w = World()
    r = "0x" + "ab" * 20
    w.positions = {W: [{"token_id": "yes", "current_size": 1000, "status": "OPEN"},
                       {"token_id": "no", "current_size": 50, "status": "REDEEMABLE"}],
                   r: [{"token_id": "yes", "current_size": 0.5, "status": "OPEN"}]}
    e = engine(tmp_path, w, arms={"a": {W}, "b": {r}})
    e.offsets = None
    assert e.tail() == [] and e.inv == {f"{W}|yes": [1000.0, T0], f"{r}|yes": [0.5, T0]}
    assert rows(e, "run_meta.jsonl")[-1]["positions"] == 2
    e.signals([fill(w), fill(w, "k2", wallet=r)])
    assert [x["reason"] for x in rows(e, "skips.jsonl")] == ["leader_add"] and only(e)["arm"] == "b"


def test_seed_failure_retries_and_never_starts_unseeded(tmp_path):
    w = World()
    w.positions = {W: RuntimeError("down")}
    e = engine(tmp_path, w)
    e.offsets = None
    with pytest.raises(RuntimeError):
        e.tail()
    assert e.offsets is None and e.seed_t == 0
    w.positions = {W: []}
    assert e.tail() == [] and e.offsets == {} and e.seed_t == T0


def test_rows_older_than_seed_never_signal_or_count(tmp_path):
    w = World()
    w.positions = {W: []}
    e = engine(tmp_path, w)
    e.offsets = None
    assert e.tail() == []
    write_fills(e, [fill(w, "pre", age=3)])
    w.t += 10
    write_fills(e, [fill(w, "post", age=3)])
    assert [x["key"] for x in e.tail()] == ["post"] and "pre" in e.seen
    e.save()
    assert cp.read_json(e.state / "copypaper_state.json")["seed_t"] == T0


def test_netting_skips_buy_of_opposite_token(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w, "k1", token="yes")])
    e.signals([fill(w, "k2", token="no")])
    assert only(e)["token"] == "yes" and rows(e, "skips.jsonl")[-1]["reason"] == "netting"


def test_netting_ignores_fully_exited_opposite_token(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w, "k1", token="yes")])
    e.inv.clear()
    only(e).update(status="held", filled=only(e)["size"], exited=only(e)["size"])
    e.signals([fill(w, "k2", token="no")])
    assert {q["token"] for q in e.q.values()} == {"yes", "no"}


def test_old_state_without_seed_t_reseeds(tmp_path):
    w = World()
    w.positions = {W: []}
    (tmp_path / "s").mkdir()
    cp.write_json(tmp_path / "s" / "copypaper_state.json", {"offsets": {"x": 5}, "inv": {"k": [9, 1]}})
    e = cp.Engine(data=tmp_path / "d", state=tmp_path / "s", fetch=w.fetch, clock=w.clock,
                  send=lambda text: True, arms={"a": {W}}, pool=Now(), hot=Now())
    assert e.offsets is None
    assert e.tail() == [] and e.seed_t == T0 and e.inv == {}


def test_summary_states_random_overlap(tmp_path):
    w = World()
    other = "0x" + "cd" * 20
    e = engine(tmp_path, w, arms={"index20": {W}, "random20": {W, other}})
    assert "shares 1 wallets with index20" in e.summary_text()


def test_dedupe_and_offset_resume(tmp_path):
    w = World()
    w.positions = {W: []}
    e = engine(tmp_path, w)
    e.offsets = None
    write_fills(e, [fill(w, "old")])
    assert e.tail() == []
    w.t += 10
    write_fills(e, [fill(w, "a"), fill(w, "a")], tail='{"key": "half')
    assert [x["key"] for x in e.tail()] == ["a"]
    e.save()
    e2 = engine(tmp_path, w)
    e2.offsets = cp.read_json(e2.state / "copypaper_state.json")["offsets"]
    write_fills(e2, [], tail='"}\n')
    write_fills(e2, [fill(w, "a"), fill(w, "b")])
    write_fills(e2, [fill(w, "c")], day="20270116")
    assert [x["key"] for x in e2.tail()] == ["b", "c"]
    assert e2.tail() == []


def test_open_orders_survive_restart(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    e.signals([fill(w)])
    e.save()
    assert engine(tmp_path, w).q.keys() == e.q.keys()


def test_one_failing_market_does_not_stop_others(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    good = w.fetch

    def bad(url, **kw):
        if "token_id=bad" in url:
            raise urllib.error.HTTPError(url, 500, "x", {}, None)
        return good(url, **kw)

    e.fetch = bad
    e.signals([fill(w, "a", token="bad"), fill(w, "b")])
    assert len(e.q) == 1 and e.errors == 1


def test_summary_once_a_day_and_records_failure(tmp_path):
    w = World()
    e = engine(tmp_path, w)
    w.t = cp.parse_ts("2027-01-15T12:59:00Z")
    e.summary()
    assert not w.sent
    w.send_ok = False
    w.t += 120
    e.summary()
    assert e.slack_log["fail_streak"] == 1 and e.summary_day is None
    w.send_ok = True
    w.t += 601
    e.summary()
    w.t += 3600
    e.summary()
    assert len(w.sent) == 2 and "PRELIMINARY" in w.sent[-1]
    w.t = cp.parse_ts("2027-01-16T13:00:00Z")
    e.summary()
    assert len(w.sent) == 3


def test_rosters_match_study_files():
    r = cp.rosters()
    assert [len(r[a]) for a in ("index20", "strict3", "random20")] == [20, 3, 20]
    here = Path(cp.__file__).resolve()
    name = "_DataMetricPulls/pacing_backtest/copy_index/results/paper_roster_a/starter_list_v2.csv"
    src = next((p / name for p in here.parents if (p / name).exists()), None)
    if src is None:
        pytest.skip("study files not on this machine")
    with open(src, encoding="utf-8") as f:
        assert r["index20"] == {x["wallet"].lower() for x in csv.DictReader(f) if x["role_v2"] == "index"}
    pool = json.loads((src.parent / "random_arm.json").read_text())["pool"]
    assert r["random20"] <= set(pool)
