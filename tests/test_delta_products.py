
import json
import urllib.request
from datetime import datetime, timezone
import os
from dotenv import load_dotenv
load_dotenv()
BASE_URL = os.getenv("DELTA_BASE_URL")
ENDPOINT = "/v2/products?states=live&page_size=100"

url = BASE_URL + ENDPOINT

request = urllib.request.Request(
    url,
    headers={
        "Accept": "application/json",
        "User-Agent": "AlgoShield-Instrument-Discovery"
    }
)

print("=== AlgoShield | Delta Instrument Discovery ===")

try:
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data.get("success"):
        raise RuntimeError(f"Delta API returned: {data}")

    products = data.get("result", [])

    # Save the raw API response for future integration.
    with open("products_snapshot.json", "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)

    print(f"\nTotal products retrieved: {len(products)}")
    print("Snapshot saved: products_snapshot.json")

    # Display relevant instrument specifications.
    fields = [
        "id",
        "symbol",
        "contract_type",
        "underlying_asset",
        "contract_value",
        "contract_unit_currency",
        "tick_size",
        "min_order_size",
        "max_order_size",
        "default_leverage",
        "state",
        "trading_status"
    ]

    print("\n--- Instrument Catalogue ---")

    for product in products[:20]:
        print("\n-----------------------------")

        for field in fields:
            if field in product:
                print(f"{field}: {product[field]}")

    # Highlight BTC-related instruments.
    btc_products = [
        p for p in products
        if "BTC" in str(p.get("symbol", "")).upper()
        or "BTC" in str(p.get("underlying_asset", "")).upper()
    ]

    print("\n=== BTC INSTRUMENTS ===")

    for product in btc_products:
        print(
            f"ID: {product.get('id')} | "
            f"Symbol: {product.get('symbol')} | "
            f"Type: {product.get('contract_type')} | "
            f"Tick: {product.get('tick_size')}"
        )

    print("\nDiscovery completed successfully.")

except Exception as error:
    print("\nInstrument discovery failed:", str(error))
