from datetime import datetime, timezone
from typing import Any
class ReconciliationError(Exception):
    pass
def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []
def reconcile_order(
    order_id: str,
    product_id: int,
    delta_get
) -> dict[str, Any]:
    """
    Read-only reconciliation against Delta.

    delta_get must be the authenticated GET function
    already implemented in backend/gateway.py.
    """

    if not order_id or not str(order_id).strip():
        raise ReconciliationError("Order ID is required.")

    if not isinstance(product_id, int) or product_id <= 0:
        raise ReconciliationError("Valid product ID is required.")

    # 1. Fetch authoritative order state.
    order = delta_get(
        f"/v2/orders/{order_id}",
        private=True
    )

    if not isinstance(order, dict) or not order.get("id"):
        raise ReconciliationError(
            "Delta did not return a valid order record."
        )

    if int(order.get("product_id", -1)) != product_id:
        raise ReconciliationError(
            "Returned order product ID does not match the request."
        )

    # 2. Fetch fills for this product.
    fills_response = delta_get(
        "/v2/fills",
        params={
            "product_ids": str(product_id),
            "page_size": 50
        },
        private=True
    )

    fills = [
        fill for fill in _as_list(fills_response)
        if str(fill.get("order_id")) == str(order_id)
    ]

    # 3. Fetch the latest real-time position.
    position_response = delta_get(
        "/v2/positions",
        params={"product_id": product_id},
        private=True
    )

    position = (
        position_response
        if isinstance(position_response, dict)
        else {}
    )

    # 4. Fetch active orders to inspect protective orders.
    active_response = delta_get(
        "/v2/orders",
        params={"product_id": product_id},
        private=True
    )

    active_orders = _as_list(active_response)

    protective_orders = [
        item for item in active_orders
        if item.get("stop_order_type") == "stop_loss_order"
    ]

    # 5. Determine order lifecycle.
    state = str(order.get("state", "unknown")).lower()

    size = int(order.get("size") or 0)
    unfilled_size = int(order.get("unfilled_size") or 0)
    filled_size = max(size - unfilled_size, 0)

    if state == "closed":
        lifecycle = "FILLED"
    elif state == "open" and filled_size > 0:
        lifecycle = "PARTIALLY_FILLED"
    elif state == "open":
        lifecycle = "OPEN"
    elif state == "pending":
        lifecycle = "PENDING"
    elif state == "cancelled":
        lifecycle = "CANCELLED"
    else:
        lifecycle = "UNKNOWN"

    average_fill_price = order.get("average_fill_price")

    # 6. Verify bracket information conservatively.
    bracket_stop_price = order.get("bracket_stop_loss_price")

    stop_loss_configured = (
        bracket_stop_price is not None
        and str(bracket_stop_price) not in ("", "0", "0.0")
    )

    stop_loss_order_found = len(protective_orders) > 0

    if stop_loss_configured or stop_loss_order_found:
        protective_status = "EXCHANGE_PROTECTION_REPORTED"
    else:
        protective_status = "NOT_VERIFIED"

    # Do not infer a fill from order acceptance.
    return {
        "reconciled_at": datetime.now(timezone.utc).isoformat(),
        "exchange": "Delta Testnet",
        "order": {
            "id": order.get("id"),
            "client_order_id": order.get("client_order_id"),
            "product_id": order.get("product_id"),
            "product_symbol": order.get("product_symbol"),
            "side": order.get("side"),
            "order_type": order.get("order_type"),
            "state": state,
            "lifecycle": lifecycle,
            "size": size,
            "filled_size": filled_size,
            "unfilled_size": unfilled_size,
            "average_fill_price": average_fill_price,
            "created_at": order.get("created_at"),
            "updated_at": order.get("updated_at")
        },
        "fills": {
            "count": len(fills),
            "records": fills,
            "total_filled_contracts": sum(
                int(fill.get("size") or 0)
                for fill in fills
            ),
            "total_commission": sum(
                float(fill.get("commission") or 0)
                for fill in fills
            )
        },
        "position": {
            "size": position.get("size"),
            "entry_price": position.get("entry_price"),
            "liquidation_price": position.get("liquidation_price")
        },
        "protection": {
            "bracket_stop_loss_price": bracket_stop_price,
            "stop_loss_configured_on_order": stop_loss_configured,
            "active_stop_orders_found": len(protective_orders),
            "protective_status": protective_status,
            "active_stop_orders": protective_orders
        },
        "reconciliation_status": (
            "ORDER_AND_EXCHANGE_STATE_RETRIEVED"
        )
    }
