
import json
import requests
from pathlib import Path
from datetime import datetime, timezone
import os
from dotenv import load_dotenv
load_dotenv()

BASE_URL = os.getenv("DELTA_BASE_URL")

# Start with BTCUSD, which we have already tested.
SYMBOLS = ["BTCUSD"]


def public_get(endpoint):
    url = BASE_URL + endpoint

    response = requests.get(
        url,
        headers={"Accept": "application/json"},
        timeout=20
    )

    response.raise_for_status()

    data = response.json()

    if not data.get("success"):
        raise RuntimeError(f"Delta API error: {data}")

    return data.get("result")


def main():
    print("\n=== ALGOSHIELD: STEP 6 MARKET SNAPSHOT ===")

    snapshot = {
        "captured_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "markets": {}
    }

    for symbol in SYMBOLS:
        print(f"\nFetching market data for {symbol}...")

        # 1. Live ticker
        ticker = public_get(f"/v2/tickers/{symbol}")

        # 2. Level 2 order book
        orderbook = public_get(
            f"/v2/l2orderbook/{symbol}?depth=5"
        )

        snapshot["markets"][symbol] = {
            "ticker": ticker,
            "orderbook": orderbook
        }

        print("\n--- TICKER ---")

        if isinstance(ticker, dict):
            for field in [
                "symbol",
                "close",
                "mark_price",
                "spot_price",
                "high",
                "low",
                "volume",
                "open_interest"
            ]:
                if field in ticker:
                    print(f"{field}: {ticker[field]}")

        print("\n--- ORDER BOOK ---")

        bids = orderbook.get("buy", [])
        asks = orderbook.get("sell", [])

        print(f"Bid levels: {len(bids)}")
        print(f"Ask levels: {len(asks)}")

        if bids:
            print("Best bid:", bids[0])

        if asks:
            print("Best ask:", asks[0])

        # Calculate spread when both sides are available.
        if bids and asks:
            best_bid = float(bids[0]["price"])
            best_ask = float(asks[0]["price"])

            spread = best_ask - best_bid

            print(f"Bid-ask spread: {spread}")

        print(
            "Order book timestamp:",
            orderbook.get("last_updated_at")
        )

    output = Path("market_snapshot.json")
    output.write_text(
        json.dumps(snapshot, indent=2),
        encoding="utf-8"
    )

    print("\nSUCCESS: Market snapshot retrieved.")
    print(f"Saved locally: {output.resolve()}")


if __name__ == "__main__":
    main()
