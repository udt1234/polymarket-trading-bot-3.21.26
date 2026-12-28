import time
from unittest.mock import MagicMock

import pytest

import api.dependencies
from api.services import clob, fills, order_state


@pytest.fixture
def recon(monkeypatch):
    def setup(rows, orders):
        sb = MagicMock()
        (sb.table.return_value.select.return_value.eq.return_value.neq.return_value
         .in_.return_value.not_.is_.return_value.execute.return_value.data) = rows
        monkeypatch.setattr(api.dependencies, "get_supabase", lambda: sb)
        monkeypatch.setattr(clob, "get_open_orders", lambda: [])

        def get_order(oid):
            o = orders[oid]
            if isinstance(o, Exception):
                raise o
            return o
        monkeypatch.setattr(clob, "get_order", get_order)
        moves = []
        monkeypatch.setattr(order_state, "advance",
                            lambda oid, st, **kw: moves.append((oid, st, kw)) or True)
        return moves
    return setup


def row(oid, status="submitted", size=10, expires_at=None):
    return {"clob_order_id": oid, "status": status, "size": size,
            "metadata": {} if expires_at is None else {"expires_at": expires_at}}


def test_expired_unfilled_gtd_order_is_cancelled(recon):
    moves = recon([row("a", expires_at=time.time() - 120)],
                  {"a": {"status": "EXPIRED", "size_matched": "0"}})
    fills.reconcile_open_orders()
    assert moves == [("a", "cancelled", {})]


def test_expired_partial_order_is_filled_at_matched_size(recon):
    moves = recon([row("b", status="partially_filled", expires_at=time.time() - 120)],
                  {"b": {"status": "EXPIRED", "size_matched": "4"}})
    fills.reconcile_open_orders()
    assert moves == [("b", "filled", {"size_filled": 4.0})]


def test_lookup_failure_past_expiry_cancels(recon):
    moves = recon([row("c", expires_at=time.time() - 120)],
                  {"c": RuntimeError("404 order not found")})
    fills.reconcile_open_orders()
    assert moves == [("c", "cancelled", {})]


def test_lookup_failure_before_expiry_leaves_order(recon):
    moves = recon([row("d", expires_at=time.time() + 600)],
                  {"d": RuntimeError("503")})
    fills.reconcile_open_orders()
    assert moves == []


def test_live_partial_stays_partial(recon):
    moves = recon([row("e", status="open", expires_at=time.time() + 600)],
                  {"e": {"status": "LIVE", "size_matched": "4"}})
    fills.reconcile_open_orders()
    assert moves == [("e", "partially_filled", {"size_filled": 4.0})]
