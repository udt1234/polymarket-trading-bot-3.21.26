from types import SimpleNamespace

import pytest

from api.modules.shared import config_store
from api.services import risk_manager
from api.services.risk_manager import Signal


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.count = None

    def select(self, *a, **kw):
        return self

    def eq(self, col, val):
        self.rows = [r for r in self.rows if r.get(col) == val]
        return self

    def in_(self, col, vals):
        self.rows = [r for r in self.rows if r.get(col) in vals]
        return self

    def gte(self, *a):
        return self

    def limit(self, *a):
        return self

    def upsert(self, *a):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows, count=len(self.rows))


class FakeDB:
    def __init__(self, tables=None):
        self.tables = tables or {}

    def table(self, name):
        return FakeQuery(list(self.tables.get(name, [])))


SETTINGS = SimpleNamespace(
    bankroll=1000.0, min_edge_threshold=0.02, slippage_tolerance=0.05,
    max_single_market_exposure=0.5, max_correlated_exposure=0.30,
    max_portfolio_exposure=0.5, daily_loss_limit=0.05, weekly_loss_limit=0.10,
    max_drawdown=0.15, max_book_depth_fraction=0.30)


@pytest.fixture
def gate(monkeypatch):
    def setup(tables=None, budget=500.0):
        db = FakeDB({"modules": [{"id": "m1", "budget": budget}], **(tables or {})})
        monkeypatch.setattr(risk_manager, "get_settings", lambda: SETTINGS)
        monkeypatch.setattr(risk_manager, "get_supabase", lambda: db)
        monkeypatch.setattr(config_store, "get_supabase", lambda: db)
        monkeypatch.setattr(risk_manager, "_book_depth_shares", lambda token: 10_000.0)
        return db
    return setup


def signal(**kw):
    base = dict(module_id="m1", market_id="cond1", bracket="50-54", side="BUY",
                price=0.5, size=300, token_id="tok", fair_value=0.6, edge=0.1,
                auction_slug="s1", spread=0.01, best_bid=0.49, best_ask=0.5)
    base.update(kw)
    return Signal(**base)


def test_correlated_cap_counts_held_position_in_same_auction(gate):
    gate({"positions": [{"market_id": "cond1", "status": "open", "size": 200, "avg_price": 1.0,
                          "module_id": "m1"}]}, budget=10_000)
    v = risk_manager.check(signal(price=0.5, size=300, auction_slug="s1"))
    assert (v.approved, v.reason) == (False, "correlated_cap")


def test_correlated_cap_counts_resting_order_tagged_with_auction_slug(gate):
    gate({"orders": [{"market_id": "condX", "side": "BUY", "status": "open", "size": 200,
                      "price": 1.0, "module_id": "m2", "metadata": {"auction_slug": "s1"}}]},
         budget=10_000)
    v = risk_manager.check(signal(price=0.5, size=300, auction_slug="s1"))
    assert (v.approved, v.reason) == (False, "correlated_cap")


def test_correlated_cap_counts_sibling_bracket_position_by_slug(gate):
    # sibling bracket of the same auction: own condition_id, same slug
    gate({"positions": [{"market_id": "cond2", "auction_slug": "s1", "status": "open",
                          "size": 200, "avg_price": 1.0, "module_id": "m2"}]}, budget=10_000)
    v = risk_manager.check(signal(price=0.5, size=300, auction_slug="s1"))
    assert (v.approved, v.reason) == (False, "correlated_cap")


def test_correlated_cap_ignores_position_in_other_auction(gate):
    gate({"positions": [{"market_id": "cond2", "auction_slug": "s2", "status": "open",
                          "size": 200, "avg_price": 1.0, "module_id": "m2"}]}, budget=10_000)
    v = risk_manager.check(signal(price=0.5, size=300, auction_slug="s1"))
    assert v.reason != "correlated_cap"


def test_missing_market_id_rejected(gate):
    gate()
    v = risk_manager.check(signal(market_id=""))
    assert (v.approved, v.reason) == (False, "missing_market_id")


def test_module_bankroll_raises_when_budget_row_missing(gate):
    db = gate()
    db.tables["modules"] = []
    with pytest.raises(RuntimeError, match="no budget"):
        config_store.module_bankroll("m1")


def test_module_bankroll_raises_when_budget_null(gate):
    gate(budget=None)
    with pytest.raises(RuntimeError, match="no budget"):
        config_store.module_bankroll("m1")


def test_module_bankroll_returns_budget(gate):
    gate(budget=250)
    assert config_store.module_bankroll("m1") == 250.0


def test_missing_budget_fails_closed_in_check(gate):
    db = gate()
    db.tables["modules"] = []
    v = risk_manager.check(signal(size=10, price=0.5))
    assert v.approved is False
    assert v.reason.startswith("db_error")


def test_exit_bypasses_gates(gate):
    gate()
    assert risk_manager.check(signal(side="SELL", market_id="")).approved is True
