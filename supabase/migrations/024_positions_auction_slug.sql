-- Correlated-bucket cap (risk_manager._correlated_exposure): each bracket of a
-- negRisk auction has its own condition_id, so positions need the auction slug
-- to sum sibling brackets. Apply BEFORE deploying the code that writes it.
ALTER TABLE positions ADD COLUMN IF NOT EXISTS auction_slug TEXT;
CREATE INDEX IF NOT EXISTS idx_positions_auction_slug_open
    ON positions (auction_slug) WHERE status IN ('open', 'closing');
