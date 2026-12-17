
import time
import hmac
import hashlib
import json
import urllib.request
import urllib.error
from getpass import getpass
from dotenv import load_dotenv
import os
load_dotenv()
# Delta Demo / Testnet configuration
BASE_URL = os.getenv("DELTA_BASE_URL")
METHOD = "GET"
REQUEST_PATH = "/v2/wallet/balances"

print("=== AlgoShield | Delta API Authentication Test ===")

# Enter credentials at runtime; never hardcode them.
api_key = os.getenv("DELTA_API_KEY")
api_secret = os.getenv("DELTA_SECRET_KEY")

if not api_key or not api_secret:
    raise SystemExit("API key and secret cannot be empty.")

# Generate a fresh timestamp for this request.
timestamp = str(int(time.time()))

# GET request has no query parameters and no body.
query_string = ""
body = ""

# Delta HMAC-SHA256 signature.
prehash = METHOD + timestamp + REQUEST_PATH + query_string + body

signature = hmac.new(
    api_secret.encode("utf-8"),
    prehash.encode("utf-8"),
    hashlib.sha256
).hexdigest()

url = BASE_URL + REQUEST_PATH

headers = {
    "Accept": "application/json",
    "api-key": api_key,
    "signature": signature,
    "timestamp": timestamp,
    "User-Agent": "AlgoShield-Python-Test"
}

request = urllib.request.Request(
    url,
    headers=headers,
    method=METHOD
)

try:
    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.loads(response.read().decode("utf-8"))

    print("\nHTTP Status:", response.status)
    print("API Success:", result.get("success"))

    if result.get("success"):
        print("\nAUTHENTICATION SUCCESSFUL!")
        print("Wallet response:")
        print(json.dumps(result.get("result"), indent=2))
    else:
        print("\nAPI returned an unsuccessful response:")
        print(json.dumps(result, indent=2))

except urllib.error.HTTPError as error:
    print("\nHTTP Error:", error.code)
    print(error.read().decode("utf-8", errors="replace"))

except urllib.error.URLError as error:
    print("\nConnection Error:", error.reason)

except Exception as error:
    print("\nUnexpected Error:", str(error))
