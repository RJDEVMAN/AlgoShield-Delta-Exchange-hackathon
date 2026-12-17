
import os
import time
import hmac
import json
import hashlib
import requests
from decimal import Decimal
from dotenv import load_dotenv
load_dotenv()

# CONFIGURATION
BASE_URL = os.getenv("DELTA_BASE_URL", "").rstrip("/")
API_KEY = os.getenv("DELTA_API_KEY")
API_SECRET = (
    os.getenv("DELTA_SECRET_KEY")
)

ENABLE_ORDER_SUBMISSION = (
    os.getenv("ENABLE_ORDER_SUBMISSION", "false").lower() == "true"
)

REQUEST_TIMEOUT = 15
class ExecutionError(Exception):
    pass

# DELTA AUTHENTICATED REQUEST
def delta_post(path: str, payload: dict):

    if not BASE_URL or not API_KEY or not API_SECRET:
        raise ExecutionError("Delta API configuration is incomplete.")

    timestamp = str(int(time.time()))

    # Serialize once. Sign and transmit exactly these bytes.
    body = json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False
    )

    signature_payload = (
        "POST"
        + timestamp
        + path
        + body
    )

    signature = hmac.new(
        API_SECRET.encode(),
        signature_payload.encode(),
        hashlib.sha256
    ).hexdigest()

    headers = {
        "api-key": API_KEY,
        "signature": signature,
        "timestamp": timestamp,
        "User-Agent": "AlgoShield",
        "Accept": "application/json",
        "Content-Type": "application/json"
    }

    try:
        response = requests.post(
            BASE_URL + path,
            data=body.encode("utf-8"),
            headers=headers,
            timeout=REQUEST_TIMEOUT
        )

        response.raise_for_status()
        result = response.json()

    except requests.Timeout as exc:
        raise ExecutionError(
            "ORDER_OUTCOME_UNKNOWN: Delta request timed out. "
            "Check exchange orders before attempting another submission."
        ) from exc

    except requests.RequestException as exc:
        raise ExecutionError(
            f"Delta HTTP request failed: {exc}"
        ) from exc

    except ValueError as exc:
        raise ExecutionError(
            "Delta returned an invalid JSON response."
        ) from exc

    if not result.get("success"):
        raise ExecutionError(f"Delta rejected the order: {result}")

    return result.get("result")

# ORDER VALIDATION
def validate_order(signal: dict, snapshot: dict):

    symbol = signal["symbol"].upper()
    side = signal["side"].lower()

    quantity = Decimal(str(signal["quantity"]))

    if not quantity.is_finite() or quantity <= 0:
        raise ExecutionError("Quantity must be positive and finite.")

    if quantity != quantity.to_integral_value():
        raise ExecutionError(
            "Delta requires an integer contract quantity."
        )

    if side not in ("buy", "sell"):
        raise ExecutionError("Invalid order side.")

    if signal["order_type"] not in ("market", "limit"):
        raise ExecutionError("Unsupported order type.")

    instrument = snapshot.get("instrument_spec", {})

    product_id = instrument.get("product_id")
    trading_status = instrument.get("trading_status")

    if not product_id:
        raise ExecutionError("Exchange product ID unavailable.")

    if trading_status != "operational":
        raise ExecutionError(
            f"Instrument is not operational: {trading_status}"
        )

    if snapshot.get("symbol", "").upper() != symbol:
        raise ExecutionError("Snapshot symbol does not match signal.")

    ticker = snapshot.get("ticker", {})
    current_price = Decimal(str(ticker.get("close")))

    if not current_price.is_finite() or current_price <= 0:
        raise ExecutionError("Invalid market reference price.")

    tick_size = Decimal(str(instrument.get("tick_size")))

    if not tick_size.is_finite() or tick_size <= 0:
        raise ExecutionError("Invalid instrument tick size.")

    stop_loss = signal.get("stop_loss")

    if stop_loss is not None:
        stop_loss = Decimal(str(stop_loss))

        if not stop_loss.is_finite() or stop_loss <= 0:
            raise ExecutionError("Invalid stop-loss price.")

        if stop_loss % tick_size != 0:
            raise ExecutionError(
                f"Stop-loss must follow tick size {tick_size}."
            )

        if side == "buy" and stop_loss >= current_price:
            raise ExecutionError(
                "BUY stop-loss must be below market price."
            )

        if side == "sell" and stop_loss <= current_price:
            raise ExecutionError(
                "SELL stop-loss must be above market price."
            )

    if signal["order_type"] == "limit":

        limit_price = signal.get("limit_price")

        if limit_price is None:
            raise ExecutionError("Limit price is required.")

        limit_price = Decimal(str(limit_price))

        if not limit_price.is_finite() or limit_price <= 0:
            raise ExecutionError("Invalid limit price.")

        if limit_price % tick_size != 0:
            raise ExecutionError(
                f"Limit price must follow tick size {tick_size}."
            )

    return {
        "product_id": int(product_id),
        "size": int(quantity),
        "side": side,
        "current_price": current_price,
        "stop_loss": stop_loss,
        "tick_size": tick_size
    }

# BUILD DELTA ORDER

def build_order_payload(signal: dict, snapshot: dict):

    validated = validate_order(signal, snapshot)

    order_type = (
        "market_order"
        if signal["order_type"] == "market"
        else "limit_order"
    )

    payload = {
        "product_id": validated["product_id"],
        "size": validated["size"],
        "side": validated["side"],
        "order_type": order_type,
        "time_in_force": "gtc",
        "client_order_id": (
            "AS-" + str(signal["signal_id"])[:27]
        )
    }

    if order_type == "limit_order":
        payload["limit_price"] = str(
            Decimal(str(signal["limit_price"]))
        )

    # Attach protective stop-loss to the entry order.
    if validated["stop_loss"] is not None:

        payload["bracket_stop_loss_price"] = str(
            validated["stop_loss"]
        )

        payload["bracket_stop_trigger_method"] = (
            "last_traded_price"
        )

    return payload

# EXECUTION DRY RUN
def prepare_execution(signal: dict, snapshot: dict):

    payload = build_order_payload(signal, snapshot)

    return {
        "status": "DRY_RUN",
        "execution_enabled": ENABLE_ORDER_SUBMISSION,
        "signal_id": signal["signal_id"],
        "symbol": signal["symbol"].upper(),
        "order_payload": payload,
        "message": (
            "Order validated and ready for execution."
            if ENABLE_ORDER_SUBMISSION
            else "Order validated. Submission is disabled."
        )
    }

# SUBMIT ORDER
def submit_order(
    signal: dict,
    snapshot: dict,
    governance: dict,
    explicit_approval: bool = False
):

    # 1. Hard execution kill switch
    if not ENABLE_ORDER_SUBMISSION:
        raise ExecutionError(
            "Order submission disabled by configuration."
        )

    # 2. Explicit user approval
    if explicit_approval is not True:
        raise ExecutionError(
            "Explicit execution approval is required."
        )

    # 3. Governance must have passed
    if governance.get("decision") != "STEP_UP":
        raise ExecutionError(
            "Governance did not authorize this signal."
        )

    if governance.get("execution_enabled") is not False:
        raise ExecutionError(
            "Unexpected governance execution state."
        )

    # 4. Build and validate exchange payload
    payload = build_order_payload(signal, snapshot)

    # 5. Submit exactly once
    exchange_result = delta_post(
        "/v2/orders",
        payload
    )

    return {
        "status": "SUBMITTED",
        "signal_id": signal["signal_id"],
        "client_order_id": payload["client_order_id"],
        "exchange_order": exchange_result,
        "message": (
            "Delta accepted the order request. "
            "Order fill and position reconciliation are pending."
        )
    }
