"""Redeem winning positions (BUILD_SPEC Part N) via polymarket-client 0.21.0.

Lists the wallet's REDEEMABLE positions from the SDK and keeps only
winners (current price >= 0.999, size > 0). Losers are never redeemed:
that only spends a transaction for $0.

Dry run by default. --execute redeems each winning condition through the
SDK's gasless relayer path, which needs POLYMARKET_RELAYER_API_KEY and
POLYMARKET_RELAYER_API_KEY_ADDRESS plus the dual live guard
(environment=production, paper_mode=false, allow_live_trading=true).

    python scripts/redeem_winnings.py            # list only
    python scripts/redeem_winnings.py --execute  # redeem
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.config import get_settings  # noqa: E402
from api.services.clob import get_clob_client  # noqa: E402


def winning_conditions(client) -> dict[str, list]:
    by_cid: dict[str, list] = defaultdict(list)
    for p in client.list_positions(status="REDEEMABLE").iter_items():
        if float(p.current_price or 0) >= 0.999 and float(p.current_size or 0) > 0:
            by_cid[p.condition_id].append(p)
    return by_cid


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="redeem (default: dry run)")
    args = ap.parse_args()

    s = get_settings()
    if args.execute:
        if not (s.polymarket_relayer_api_key and s.polymarket_relayer_api_key_address):
            sys.exit("--execute needs POLYMARKET_RELAYER_API_KEY and _ADDRESS")
        if not (s.environment == "production" and not s.paper_mode and s.allow_live_trading):
            sys.exit("--execute refused: dual live guard not satisfied")

    client = get_clob_client()
    wins = winning_conditions(client)
    if not wins:
        print("no winning redeemable positions")
        return
    total = 0.0
    for cid, ps in wins.items():
        value = sum(float(p.current_value or 0) for p in ps)
        total += value
        print(f"  {cid[:14]}...  ${value:,.2f}  {ps[0].title} [{ps[0].outcome}]")
    print(f"{len(wins)} condition(s), ${total:,.2f} redeemable")

    if not args.execute:
        print("DRY RUN: pass --execute to redeem")
        return
    for cid in wins:
        try:
            tx = client.redeem_positions(condition_id=cid).wait().transaction_hash
            print(f"  redeemed {cid[:14]}... tx {tx}")
        except Exception as e:
            print(f"  FAILED {cid[:14]}...: {e}")


if __name__ == "__main__":
    main()
