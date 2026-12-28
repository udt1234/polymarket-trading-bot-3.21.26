from types import SimpleNamespace

import httpx
import pytest

from api.services import clob


class Client:
    def __init__(self, exc=None):
        self.exc = exc
        self.calls = []

    def place_limit_order(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return {"orderID": "0xabc", "success": True}

    def list_open_orders(self, **kw):
        self.calls.append(kw)
        if len(self.calls) == 1:
            raise Http503()
        return SimpleNamespace(iter_items=lambda: iter([]))


class Http503(Exception):
    status_code = 503


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(clob.time, "sleep", lambda s: None)


def test_order_post_is_not_retried(monkeypatch, no_sleep):
    client = Client(exc=Http503())
    monkeypatch.setattr(clob, "get_clob_client", lambda: client)
    with pytest.raises(Http503):
        clob.place_post_only("tok", "BUY", 0.5, 10)
    assert len(client.calls) == 1


def test_reads_still_retry(monkeypatch, no_sleep):
    client = Client()
    monkeypatch.setattr(clob, "get_clob_client", lambda: client)
    assert clob.get_open_orders() == []
    assert len(client.calls) == 2


def test_orders_are_gtd_with_min_horizon(monkeypatch):
    client = Client()
    monkeypatch.setattr(clob, "get_clob_client", lambda: client)
    before = clob.time.time()
    clob.place_post_only("tok", "BUY", 0.5, 10, expires_in_s=300)
    kw = client.calls[0]
    assert kw["post_only"] is True
    assert kw["expiration"] >= before + clob.GTD_MIN_HORIZON_S + 300
    assert kw["expiration"] <= clob.time.time() + clob.GTD_MIN_HORIZON_S + clob.GTD_BUFFER_S + 300 + 1


def test_fee_rate_parsed(monkeypatch):
    seen = {}

    def fake_get(url, params, headers, timeout):
        seen["url"], seen["params"] = url, params
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"base_fee": 30})
    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr("api.services.polymarket_proxy.clob_base", lambda: "https://clob.example")
    assert clob.get_fee_rate_bps("tok") == 30
    assert seen["url"] == "https://clob.example/fee-rate"
    assert seen["params"] == {"token_id": "tok"}


def test_fee_rate_raises_on_http_error(monkeypatch):
    def boom(*a, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(httpx, "get", boom)
    monkeypatch.setattr("api.services.polymarket_proxy.clob_base", lambda: "https://clob.example")
    with pytest.raises(httpx.ConnectError):
        clob.get_fee_rate_bps("tok")
