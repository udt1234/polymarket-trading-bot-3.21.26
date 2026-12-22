"""Copytrader data fetchers (BUILD_SPEC C6). data-api has no stream for a
third-party wallet - the slow path polls /trades."""
import logging
import time

from api.modules.shared.whales import data_api_rows

log = logging.getLogger(__name__)


def whale_trades(wallet: str, lookback_hours: float, limit: int = 1000) -> list[dict]:
    cutoff = int(time.time() - lookback_hours * 3600)
    rows = data_api_rows("trades", user=wallet, taker_only="false", start=cutoff, limit=limit)
    return [t for t in rows if int(t["timestamp"]) >= cutoff]


def whale_recent_roi(wallet: str, last_n: int = 10) -> float | None:
    """Whale-performance gate input (F3): capital-weighted return across the
    whale's CURRENT book.

    Fix 2026-07-08: the old version filtered /positions for size==0 (closed
    trades), but that endpoint only ever returns OPEN holdings (size>0), so
    it found nothing and returned None every cycle -> the gate benched the
    whale forever. /positions carries per-position realized_pnl, current_value
    and entry_cost_usdc, so we score the whale's live book instead: total P&L
    (realized + unrealized) over deployed capital. None only when the whale
    genuinely holds nothing (gate then benches, fail-closed)."""
    try:
        rows = data_api_rows("positions", user=wallet, limit=100,
                             sort_by="TOKENS", filter_amount=1)
        positions = [p for p in rows if float(p.get("entry_cost_usdc") or 0) > 0]
        if not positions:
            return None
        cost = sum(float(p["entry_cost_usdc"]) for p in positions)
        pnl = sum(
            float(p.get("realized_pnl") or 0)
            + float(p.get("current_value") or 0)
            - float(p["entry_cost_usdc"])
            for p in positions
        )
        return pnl / cost if cost > 0 else None
    except Exception:
        log.exception("whale ROI fetch failed")
        return None
