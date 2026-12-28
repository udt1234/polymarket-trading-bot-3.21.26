"""Executors (BUILD_SPEC G3, E5, J2).

LiveExecutor: post-only limit orders via the CLOB wrapper. Requires the
DUAL live guard - module status 'active' (checked by the engine router)
AND the env backstop (environment=production, paper_mode=false,
allow_live_trading=true) - and refuses to construct without credentials.
A POST ack only records 'submitted'; fills arrive via fills.py.

PaperExecutor: simulates a MAKER. A paper BUY rests and fills only when
best_ask <= our limit (J2); it never touches the CLOB. Fills write the
same positions/trades rows live fills would.
"""
import logging
import uuid
from datetime import datetime, timezone

from api.config import get_settings
from api.dependencies import get_supabase
from api.services import position_manager
from api.services.risk_manager import Signal

_seen_leader_fills: set[tuple[str, int]] = set()

log = logging.getLogger(__name__)


def _record_signal(sb, signal: Signal, approved: bool, reason: str) -> None:
    try:
        sb.table("signals").insert({
            "module_id": signal.module_id, "market_id": signal.market_id,
            "bracket": signal.bracket, "side": signal.side,
            "edge": signal.edge, "model_prob": signal.fair_value,
            "market_price": signal.price, "approved": approved,
            "rejection_reason": None if approved else reason,
        }).execute()
    except Exception:
        log.exception("signal row write failed")


class LiveExecutor:
    name = "live"

    def __init__(self):
        s = get_settings()
        if not (s.environment == "production" and not s.paper_mode and s.allow_live_trading):
            raise RuntimeError(
                "LiveExecutor refused: dual live guard not satisfied "
                f"(environment={s.environment}, paper_mode={s.paper_mode}, "
                f"allow_live_trading={s.allow_live_trading})")
        from api.services import clob
        clob.get_clob_client()  # raises when credentials or wallet are missing
        clob.verify_wallet_funded()  # raises on $0 collateral (wrong wallet)

    def execute(self, signal: Signal) -> dict:
        from api.services import clob, order_state
        from api.services.heartbeat import heartbeat_daemon
        # armed on the first real order, so building a LiveExecutor (guard
        # checks, acceptance scripts) never arms the key's cancel-all
        heartbeat_daemon.start()
        if not heartbeat_daemon.healthy():
            # exchange cancels everything ~10s after the last accepted beat
            return {"status": "rejected", "reason": "order heartbeat unhealthy"}
        leader_tx = signal.metadata.get("leader_tx_hash")
        key = None
        if leader_tx is not None:
            log_index = signal.metadata.get("log_index")
            if log_index is None:
                return {"status": "rejected", "reason": "leader log index missing"}
            key = (str(leader_tx), int(log_index))
            if key in _seen_leader_fills:
                return {"status": "rejected", "reason": "duplicate leader fill"}
        is_exit = signal.side == "SELL" or signal.is_exit
        try:
            fee_bps = clob.get_fee_rate_bps(signal.token_id)
        except Exception as e:
            if not is_exit:
                return {"status": "rejected", "reason": f"fee rate unreadable: {e}"}
            fee_bps = None  # an exit must never be blocked by a fee lookup
        if key is not None:
            _seen_leader_fills.add(key)
        try:
            resp = clob.place_post_only(signal.token_id, signal.side, signal.price,
                                        signal.size,
                                        expires_in_s=get_settings().default_interval)
        except Exception as e:
            log.exception("order POST failed for %s", signal.token_id)
            return {"status": "rejected", "reason": f"post failed: {e}"}
        oid = (resp or {}).get("orderID")
        if not oid:
            return {"status": "rejected", "reason": str(resp)}
        order_state.record_submitted(
            module_id=signal.module_id, market_id=signal.market_id,
            bracket=signal.bracket, side=signal.side, price=signal.price,
            size=signal.size, token_id=signal.token_id, clob_order_id=oid,
            executor=self.name, order_type="GTD",
            metadata={**signal.metadata, "fee_rate_bps": fee_bps,
                      "auction_slug": signal.auction_slug,
                      "expires_at": resp.get("expiration")})
        # Submitted != filled (B1). fills.py moves it forward.
        return {"status": "submitted", "clob_order_id": oid}


class PaperExecutor:
    name = "paper"

    def execute(self, signal: Signal) -> dict:
        sb = get_supabase()
        row = {
            "module_id": signal.module_id, "market_id": signal.market_id,
            "bracket": signal.bracket, "side": signal.side,
            "size": signal.size, "price": signal.price, "status": "open",
            "executor": "paper", "token_id": signal.token_id,
            "post_only": True, "order_type": "GTC",
            "clob_order_id": f"paper-{uuid.uuid4()}",
            "metadata": {**signal.metadata, "auction_slug": signal.auction_slug},
        }
        sb.table("orders").insert(row).execute()
        log.info("PAPER rest %s %s %.4f x %.0f (%s)", signal.side, signal.bracket,
                 signal.price, signal.size, signal.auction_slug)
        return {"status": "open", "clob_order_id": row["clob_order_id"]}

    # A resting maker rarely wins 100% of the crossing flow in one shot (queue
    # position + limited depth), so ENTRIES fill PARTIALLY per cycle instead of
    # an instant full-size lift. Makes paper P&L accrue like a real resting
    # order. True fill realism (real prints, depth, adverse selection) is
    # measured in the recorder-backed backtest, not this 5-min snapshot loop.
    QUEUE_FILL_FRAC = 0.5

    def check_fills(self, book_prices: dict[str, dict]) -> int:
        """Fill resting paper orders against live top-of-book. book_prices:
        token_id -> {best_bid, best_ask}. A maker BUY fills when best_ask <=
        limit (partially, over cycles); a maker SELL/EXIT fills fully when
        best_bid >= limit. Returns fill events."""
        sb = get_supabase()
        rows = (sb.table("orders").select("*").eq("executor", "paper")
                .in_("status", ["open", "partially_filled"]).execute().data) or []
        fills = 0
        for o in rows:
            quote = book_prices.get(o.get("token_id") or "")
            if not quote:
                continue
            price = float(o["price"]); size = float(o["size"]); side = o["side"]
            already = float(o.get("size_filled") or 0)
            remaining = size - already
            if remaining <= 0:
                continue
            crossed = (side == "BUY" and quote.get("best_ask") is not None
                       and quote["best_ask"] <= price) or \
                      (side == "SELL" and quote.get("best_bid") is not None
                       and quote["best_bid"] >= price)
            if not crossed:
                continue
            # entries fill partially (queue/depth); exits complete in one pass
            chunk = (min(remaining, max(1.0, int(size * self.QUEUE_FILL_FRAC)))
                     if side == "BUY" else remaining)
            new_filled = already + chunk
            done = new_filled >= size - 1e-9
            patch = {"size_filled": new_filled,
                     "status": "filled" if done else "partially_filled"}
            if done:
                patch["filled_at"] = datetime.now(timezone.utc).isoformat()
            sb.table("orders").update(patch).eq("id", o["id"]).execute()
            sb.table("trades").insert({
                "module_id": o.get("module_id"), "market_id": o.get("market_id"),
                "bracket": o.get("bracket"), "side": side, "size": chunk,
                "price": price,
            }).execute()
            if side == "BUY":
                position_manager.apply_buy_fill(
                    module_id=o.get("module_id"), market_id=o.get("market_id") or "",
                    bracket=o.get("bracket") or "", token_id=o.get("token_id") or "",
                    price=price, size=chunk,
                    auction_slug=(o.get("metadata") or {}).get("auction_slug") or "")
            else:
                pos_id = (o.get("metadata") or {}).get("position_id")
                if pos_id:
                    position_manager.apply_sell_fill(pos_id, price, chunk)
            fills += 1
            log.info("PAPER %s %s %.4f x %.0f/%.0f", "FILL" if done else "PARTIAL",
                     o.get("bracket"), price, chunk, size)
        return fills


def executor_for(module_status: str):
    """Route per-module: only status 'active' AND the env backstop reaches
    LiveExecutor; everything else is paper (G3)."""
    if module_status == "active":
        return LiveExecutor()
    return PaperExecutor()
