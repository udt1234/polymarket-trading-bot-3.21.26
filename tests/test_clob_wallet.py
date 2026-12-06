from types import SimpleNamespace

import pytest

from api.services import clob, heartbeat


@pytest.fixture(autouse=True)
def reset_clob(monkeypatch):
    monkeypatch.setattr(clob, "_client", None)
    monkeypatch.setattr(clob, "_wallet_funded", False)


def test_missing_wallet_raises(monkeypatch):
    s = SimpleNamespace(polymarket_private_key="0x" + "1" * 64, polymarket_wallet_address="",
                        polymarket_relayer_api_key="", polymarket_relayer_api_key_address="")
    monkeypatch.setattr(clob, "get_settings", lambda: s)
    with pytest.raises(RuntimeError, match="POLYMARKET_WALLET_ADDRESS"):
        clob.get_clob_client()


def _positions(items):
    return SimpleNamespace(list_positions=lambda **kw: SimpleNamespace(iter_items=lambda: iter(items)))


def test_zero_collateral_no_positions_raises(monkeypatch):
    monkeypatch.setattr(clob, "get_collateral_balance", lambda: {"balance": "0"})
    monkeypatch.setattr(clob, "get_clob_client", lambda: _positions([]))
    with pytest.raises(RuntimeError, match="collateral"):
        clob.verify_wallet_funded()
    assert clob._wallet_funded is False


def test_zero_collateral_with_open_position_passes(monkeypatch):
    monkeypatch.setattr(clob, "get_collateral_balance", lambda: {"balance": 0})
    monkeypatch.setattr(clob, "get_clob_client", lambda: _positions([object()]))
    clob.verify_wallet_funded()
    assert clob._wallet_funded is True


def test_funded_wallet_passes_and_caches(monkeypatch):
    calls = []
    monkeypatch.setattr(clob, "get_collateral_balance",
                        lambda: calls.append(1) or {"balance": 1_180_000})
    clob.verify_wallet_funded()
    clob.verify_wallet_funded()
    assert clob._wallet_funded is True
    assert len(calls) == 1


def test_open_orders_flattens_pages(monkeypatch):
    orders = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    paginator = SimpleNamespace(iter_items=lambda: iter(orders))
    fake = SimpleNamespace(list_open_orders=lambda **kw: paginator)
    monkeypatch.setattr(clob, "get_clob_client", lambda: fake)
    assert [o["id"] for o in clob.get_open_orders()] == ["a", "b", "c"]


def test_heartbeat_stores_new_id(monkeypatch):
    fake = SimpleNamespace(send_order_heartbeat=lambda heartbeat_id: SimpleNamespace(heartbeat_id="hb2"))
    monkeypatch.setattr(clob, "get_clob_client", lambda: fake)
    d = heartbeat.HeartbeatDaemon()
    d._heartbeat_id = "hb1"
    d.consecutive_failures = 3
    d._beat()
    assert d._heartbeat_id == "hb2"
    assert d.consecutive_failures == 0
    assert d.last_ok_ts is not None


def test_heartbeat_adopts_server_id_on_mismatch(monkeypatch):
    from polymarket.errors import OrderHeartbeatMismatchError

    def send(heartbeat_id):
        raise OrderHeartbeatMismatchError("server-id")

    monkeypatch.setattr(clob, "get_clob_client", lambda: SimpleNamespace(send_order_heartbeat=send))
    d = heartbeat.HeartbeatDaemon()
    d._beat()
    assert d._heartbeat_id == "server-id"
    assert d.last_ok_ts is None


def test_heartbeat_mismatch_retries_immediately(monkeypatch):
    from polymarket.errors import OrderHeartbeatMismatchError
    sent = []

    def send(heartbeat_id):
        sent.append(heartbeat_id)
        if heartbeat_id != "server-id":
            raise OrderHeartbeatMismatchError("server-id")
        return SimpleNamespace(heartbeat_id="hb-next")

    monkeypatch.setattr(clob, "get_clob_client", lambda: SimpleNamespace(send_order_heartbeat=send))
    d = heartbeat.HeartbeatDaemon()
    d._beat()
    assert sent == ["", "server-id"]
    assert d._heartbeat_id == "hb-next"
    assert d.healthy()


def test_heartbeat_unhealthy_when_stale():
    d = heartbeat.HeartbeatDaemon()
    assert not d.healthy()
    d.last_ok_ts = 0.0
    assert not d.healthy()


def test_live_executor_construction_does_not_arm_heartbeat(monkeypatch):
    from api.services import executor
    s = SimpleNamespace(environment="production", paper_mode=False, allow_live_trading=True)
    monkeypatch.setattr(executor, "get_settings", lambda: s)
    monkeypatch.setattr(clob, "get_clob_client", lambda: object())
    monkeypatch.setattr(clob, "verify_wallet_funded", lambda: None)
    started = []
    monkeypatch.setattr(heartbeat.heartbeat_daemon, "start", lambda: started.append(1))
    monkeypatch.setattr(heartbeat.heartbeat_daemon, "healthy", lambda: False)
    ex = executor.executor_for("active")
    assert started == []
    sig = SimpleNamespace(token_id="t", side="BUY", price=0.5, size=1)
    assert ex.execute(sig)["reason"] == "order heartbeat unhealthy"
    assert started == [1]
