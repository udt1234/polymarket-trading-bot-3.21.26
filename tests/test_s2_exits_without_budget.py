import asyncio
from unittest.mock import MagicMock

import api.dependencies
from api.modules.s2_basket_hold import decision
from api.modules.s2_basket_hold import module as s2
from api.modules.shared import config_store
from api.services import position_manager


def test_salvage_exits_survive_missing_budget(monkeypatch):
    auction = {"slug": "s1", "count": 40, "brackets": [{"condition_id": "cond1"}]}
    monkeypatch.setattr(s2, "live_auction_snapshot", lambda duration: auction)
    monkeypatch.setattr(position_manager, "open_positions",
                        lambda module_id: [{"market_id": "cond1", "id": "p1"}])
    monkeypatch.setattr(api.dependencies, "get_supabase", lambda: MagicMock())

    def no_budget(module_id):
        raise RuntimeError("no budget set for module m1")
    monkeypatch.setattr(config_store, "module_bankroll", no_budget)
    monkeypatch.setattr(decision, "build_salvage_exits", lambda *a: ["exit"])

    def entries(*a):
        raise AssertionError("entries must not be built without a budget")
    monkeypatch.setattr(decision, "build_entry_signals", entries)
    mod = s2.S2BasketHoldModule()
    monkeypatch.setattr(mod, "get_config", lambda module_id: {"auction_duration": "2-day"})
    assert asyncio.run(mod._evaluate_async("m1")) == ["exit"]
