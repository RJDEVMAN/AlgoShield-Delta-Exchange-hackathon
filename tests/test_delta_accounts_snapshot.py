
import os
import time
import json
import hmac
import hashlib
import getpass
from pathlib import Path
from urllib.parse import urlencode
from dotenv import load_dotenv
import requests
load_dotenv()

# Demo / Testnet only
BASE_URL = os.getenv("DELTA_BASE_URL")

API_KEY = os.getenv("DELTA_API_KEY") 
API_SECRET = os.getenv("DELTA_SECRET_KEY") 

if not API_KEY or not API_SECRET:
    raise ValueError("API credentials cannot be empty.")

def authenticated_get(path, params=None):
    """Send a signed, read-only GET request to Delta."""

    params = params or {}

    # Build the exact query string that will be sent.
    query_string = urlencode(params)
    request_path = path + (f"?{query_string}" if query_string else "")

    method = "GET"
    timestamp = str(int(time.time()))
    body = ""

    signature_payload = method + timestamp + request_path + body

    signature = hmac.new(
        API_SECRET.encode("utf-8"),
        signature_payload.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    headers = {
        "api-key": API_KEY,
        "signature": signature,
        "timestamp": timestamp,
        "User-Agent": "python-algoshield",
        "Accept": "application/json",
        "Content-Type": "application/json"
    }

    response = requests.get(
        BASE_URL + path,
        params=params,
        headers=headers,
        timeout=20
    )

    response.raise_for_status()
    data = response.json()

    if not data.get("success"):
        raise RuntimeError(
            f"Delta API returned an unsuccessful response: {data.get('error')}"
        )

    return data


def main():
    print("\n=== ALGOSHIELD: STEP 5 ACCOUNT SNAPSHOT ===")

    # 1. Wallet balances
    print("\n[1/3] Fetching wallet balances...")
    wallet_data = authenticated_get("/v2/wallet/balances")

    # 2. Open positions with margin information
    print("[2/3] Fetching open positions...")
    positions_data = authenticated_get("/v2/positions/margined")

    # 3. Active and pending orders
    print("[3/3] Fetching active orders...")
    orders_data = authenticated_get("/v2/orders")

    print("Orders endpoint response:")
    print(json.dumps(orders_data, indent=2))

    wallets = wallet_data.get("result", [])
    positions = positions_data.get("result", [])
    orders = orders_data.get("result", [])

    print("\n=== ACCOUNT SNAPSHOT SUMMARY ===")

    print(f"\nWallet entries: {len(wallets)}")
    for wallet in wallets:
        print(
            f"Asset: {wallet.get('asset_symbol')} | "
            f"Balance: {wallet.get('balance')} | "
            f"Available: {wallet.get('available_balance')} | "
            f"Blocked margin: {wallet.get('blocked_margin')}"
        )

    print(f"\nOpen positions: {len(positions)}")
    for position in positions:
        print(
            f"Product: {position.get('product_symbol')} | "
            f"Size: {position.get('size')} | "
            f"Entry: {position.get('entry_price')} | "
            f"Margin: {position.get('margin')}"
        )

    print(f"\nActive/pending orders returned: {len(orders)}")
    for order in orders:
        print(
            f"Product: {order.get('product_symbol')} | "
            f"Side: {order.get('side')} | "
            f"Size: {order.get('size')} | "
            f"Unfilled: {order.get('unfilled_size')} | "
            f"State: {order.get('state')}"
        )

    # Save the raw response locally for later analysis.
    snapshot = {
        "captured_at_utc": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
        ),
        "wallet": wallet_data,
        "positions": positions_data,
        "orders": orders_data
    }

    output_path = Path("account_snapshot.json")
    output_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")

    print("\nSUCCESS: Account snapshot retrieved.")
    print(f"Local snapshot saved to: {output_path.resolve()}")
    print("No orders were placed, modified or cancelled.")


if __name__ == "__main__":
    main()
