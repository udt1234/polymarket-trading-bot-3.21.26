from dataclasses import replace
from types import SimpleNamespace

import pytest

from api.services import clob, executor, order_state
from api.services.heartbeat import heartbeat_daemon
from api.services.risk_manager import Signal


def make_signal(**meta):
    return Signal(module_id="copytrader", market_id="cond1", bracket="50-54", side="BUY",
                  price=0.5, size=10, token_id="tok", fair_value=0.6, edge=0.1,
                  auction_slug="s1", spread=0.01, best_bid=0.49, best_ask=0.5,
                  metadata=meta)


@pytest.fixture
def live(monkeypatch):
    calls = {"place": [], "recorded": []}
    monkeypatch.setattr(executor, "_seen_leader_fills", set())
    monkeypatch.setattr(executor, "get_settings",
                        lambda: SimpleNamespace(default_interval=300))
    monkeypatch.setattr(heartbeat_daemon, "start", lambda: None)
    monkeypatch.setattr(heartbeat_daemon, "healthy", lambda: True)
    monkeypatch.setattr(clob, "get_fee_rate_bps", lambda token: 25)

    def place(token_id, side, price, size, **kw):
        calls["place"].append(kw)
        return {"orderID": "0x1", "expiration": 1_900_000_000}
    monkeypatch.setattr(clob, "place_post_only", place)
    monkeypatch.setattr(order_state, "record_submitted",
                        lambda **kw: calls["recorded"].append(kw))
    return executor.LiveExecutor.__new__(executor.LiveExecutor), calls


def test_duplicate_leader_fill_placed_once(live):
    ex, calls = live
    s = make_signal(leader_tx_hash="0xaa", log_index=3)
    assert ex.execute(s)["status"] == "submitted"
    assert ex.execute(s)["reason"] == "duplicate leader fill"
    assert len(calls["place"]) == 1


def test_missing_log_index_rejected(live):
    ex, calls = live
    assert ex.execute(make_signal(leader_tx_hash="0xaa"))["status"] == "rejected"
    assert calls["place"] == []


def test_unreadable_fee_rate_fails_closed(live, monkeypatch):
    ex, calls = live

    def no_fee(token):
        raise RuntimeError("404 fee rate not found")
    monkeypatch.setattr(clob, "get_fee_rate_bps", no_fee)
    out = ex.execute(make_signal())
    assert out["status"] == "rejected" and "fee rate unreadable" in out["reason"]
    assert calls["place"] == []


def test_fee_rate_recorded_and_order_is_gtd(live):
    ex, calls = live
    ex.execute(make_signal())
    assert calls["place"][0]["expires_in_s"] == 300
    assert calls["recorded"][0]["metadata"]["fee_rate_bps"] == 25


def test_fee_read_failure_does_not_block_exit(live, monkeypatch):
    ex, calls = live

    def no_fee(token):
        raise RuntimeError("404 fee rate not found")
    monkeypatch.setattr(clob, "get_fee_rate_bps", no_fee)
    out = ex.execute(replace(make_signal(), side="SELL", is_exit=True))
    assert out["status"] == "submitted"
    assert calls["recorded"][0]["metadata"]["fee_rate_bps"] is None


def test_post_exception_returns_rejected(live, monkeypatch):
    ex, calls = live

    def boom(*a, **kw):
        raise RuntimeError("503 matching engine")
    monkeypatch.setattr(clob, "place_post_only", boom)
    out = ex.execute(make_signal())
    assert out["status"] == "rejected" and "post failed" in out["reason"]
    assert calls["recorded"] == []


def test_live_row_recorded_as_gtd_with_slug_and_expiry(live):
    ex, calls = live
    ex.execute(make_signal())
    rec = calls["recorded"][0]
    assert rec["order_type"] == "GTD"
    assert rec["metadata"]["auction_slug"] == "s1"
    assert rec["metadata"]["expires_at"] == 1_900_000_000
