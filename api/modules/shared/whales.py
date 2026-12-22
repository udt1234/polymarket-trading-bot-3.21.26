"""Shared whale-tracking data (data-api). Used by mirror_trader; kept in shared/
so no strategy module imports another (module-architecture rule)."""
import logging
import time

import httpx

log = logging.getLogger(__name__)

DATA_API = "https://data-api.polymarket.com/v2"


def data_api_rows(path: str, **params) -> list[dict]:
    r = httpx.get(f"{DATA_API}/{path}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()["data"]


def whale_roi(wallet: str) -> float | None:
    """Capital-weighted return across the whale's CURRENT book (realized +
    unrealized) over deployed capital. None when the whale holds nothing.
    Same method the copytrader uses to gate on live-book health - a whale
    riding losers (negative live ROI) is benched even if lifetime-profitable."""
    try:
        rows = data_api_rows("positions", user=wallet, limit=200,
                             sort_by="TOKENS", filter_amount=1)
        positions = [p for p in rows if float(p.get("entry_cost_usdc") or 0) > 0]
        if not positions:
            return None
        cost = sum(float(p["entry_cost_usdc"]) for p in positions)
        pnl = sum(float(p.get("realized_pnl") or 0)
                  + float(p.get("current_value") or 0)
                  - float(p["entry_cost_usdc"]) for p in positions)
        return pnl / cost if cost > 0 else None
    except Exception:
        log.exception("whale ROI fetch failed for %s", wallet[:10])
        return None


def whale_buys(wallet: str, lookback_hours: float, limit: int = 1000) -> list[dict]:
    """The whale's recent BUY fills, maker and taker (condition_id, token_id, price, size).
    BUYS only - we mirror what they're accumulating, not their exits."""
    try:
        cutoff = int(time.time() - lookback_hours * 3600)
        rows = data_api_rows("trades", user=wallet, side="BUY", taker_only="false",
                             start=cutoff, limit=limit)
        return [t for t in rows if t["side"] == "BUY" and int(t["timestamp"]) >= cutoff]
    except Exception:
        log.exception("whale trades fetch failed for %s", wallet[:10])
        return []
