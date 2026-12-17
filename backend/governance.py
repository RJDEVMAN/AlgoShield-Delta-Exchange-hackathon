"""
AlgoShield deterministic governance gate.

Authority boundary:
- This module evaluates signals; it never submits orders.
- STEP_UP means basic implemented checks passed and explicit human approval
  is still required. It is not an execution authorization.
- Missing/invalid critical market data fails closed with HOLD.
- Financial limits that cannot be verified from the supplied snapshot are
  reported as unverified; they are never silently treated as passed.
"""
from __future__ import annotations

import math
import time
from typing import Any

MANDATE_VERSION = "1.1.0"

# Demo mandate. Replace with a validated, per-user persisted mandate before
# multi-user or production use.
MANDATE: dict[str, Any] = {
    "allowed_symbols": ["BTCUSD"],
    "allowed_sides": ["buy", "sell"],
    "max_quantity": 1.0,
    "max_spread": 2.0,
    "max_market_age_seconds": 10.0,
    "require_stop_loss": True,

    # These financial limits are declared policy targets. They are NOT
    # represented as enforced unless the snapshot provides validated inputs.
    "max_leverage": 5.0,
    "max_trade_risk_usd": 5.0,
    "max_daily_loss_usd": 10.0,
    "max_account_exposure_usd": 50.0,
    "max_capital_utilisation": 0.50,
}

HOLD_KEYWORDS = (
    "timestamp",
    "stale",
    "market data",
    "order-book",
    "snapshot",
    "unavailable",
    "invalid market",
)


def _finite_float(value: Any) -> float | None:
    """Convert a value to a finite float; return None for invalid values."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _timestamp_seconds(value: Any) -> float | None:
    """
    Delta timestamps may be epoch seconds, milliseconds, or microseconds.
    Normalize by magnitude rather than assuming one unit.
    """
    raw = _finite_float(value)
    if raw is None or raw <= 0:
        return None
    if raw > 1e14:       # microseconds
        return raw / 1_000_000
    if raw > 1e11:       # milliseconds
        return raw / 1_000
    return raw           # seconds


def _market_age(value: Any, now: float) -> tuple[float | None, str | None]:
    timestamp = _timestamp_seconds(value)
    if timestamp is None:
        return None, "timestamp unavailable or invalid"
    age = now - timestamp
    if age < -2:
        return age, "timestamp is in the future"
    if age > float(MANDATE["max_market_age_seconds"]):
        return age, "market data is stale"
    return age, None


def evaluate_signal(signal: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """
    Return HOLD, BLOCK, or STEP_UP.

    HOLD: critical exchange/snapshot data is missing, invalid, or stale.
    BLOCK: a known hard mandate violation exists.
    STEP_UP: implemented checks passed; explicit human approval is required.
    """
    reasons: list[str] = []
    hard_violations: list[str] = []
    data_issues: list[str] = []
    unverified_checks: list[str] = []

    signal_id = signal.get("signal_id")
    symbol = str(signal.get("symbol", "")).strip().upper()
    side = str(signal.get("side", "")).strip().lower()
    quantity = _finite_float(signal.get("quantity"))

    ticker = snapshot.get("ticker") if isinstance(snapshot, dict) else None
    orderbook = snapshot.get("orderbook") if isinstance(snapshot, dict) else None

    if not isinstance(ticker, dict):
        ticker = {}
        data_issues.append("Ticker snapshot unavailable or malformed")
    if not isinstance(orderbook, dict):
        orderbook = {}
        data_issues.append("Order-book snapshot unavailable or malformed")

    # 1. Signal schema / static mandate checks.
    if not symbol:
        hard_violations.append("Instrument symbol is missing")
    elif symbol not in MANDATE["allowed_symbols"]:
        hard_violations.append("Instrument not permitted by mandate")

    if side not in MANDATE["allowed_sides"]:
        hard_violations.append("Trading direction not permitted by mandate")

    if quantity is None or quantity <= 0:
        hard_violations.append("Quantity must be a finite positive number")
    elif quantity > float(MANDATE["max_quantity"]):
        hard_violations.append("Quantity exceeds mandate limit")

    # 2. Current price and stop-loss validation.
    current_price = _finite_float(ticker.get("close"))
    if current_price is None or current_price <= 0:
        data_issues.append("Valid ticker close price unavailable")

    stop_loss = _finite_float(signal.get("stop_loss"))
    if MANDATE["require_stop_loss"] and signal.get("stop_loss") is None:
        hard_violations.append("Stop-loss is mandatory")
    elif signal.get("stop_loss") is not None and stop_loss is None:
        hard_violations.append("Stop-loss must be a finite number")
    elif stop_loss is not None and current_price is not None:
        if side == "buy" and stop_loss >= current_price:
            hard_violations.append("BUY stop-loss must be below market price")
        elif side == "sell" and stop_loss <= current_price:
            hard_violations.append("SELL stop-loss must be above market price")

    # 3. Order-book spread: recompute from top of book where possible.
    bids = orderbook.get("buy") or []
    asks = orderbook.get("sell") or []
    try:
        best_bid = _finite_float(bids[0].get("price")) if bids else None
        best_ask = _finite_float(asks[0].get("price")) if asks else None
    except (AttributeError, TypeError, IndexError):
        best_bid, best_ask = None, None

    supplied_spread = _finite_float(snapshot.get("spread"))
    spread = (
        best_ask - best_bid
        if best_bid is not None and best_ask is not None
        else supplied_spread
    )
    if spread is None or spread < 0:
        data_issues.append("Valid order-book spread unavailable")
    elif spread > float(MANDATE["max_spread"]):
        hard_violations.append("Market spread exceeds permitted limit")

    # 4. Freshness checks. Fail closed if either timestamp is absent/invalid.
    now = time.time()
    ticker_age, ticker_issue = _market_age(ticker.get("timestamp"), now)
    book_age, book_issue = _market_age(orderbook.get("last_updated_at"), now)

    if ticker_issue:
        data_issues.append(f"Ticker {ticker_issue}")
    if book_issue:
        data_issues.append(f"Order-book {book_issue}")

    # 5. Financial controls: report honestly when data is not sufficient.
    # The current snapshot contract does not normalize daily P&L, account
    # equity, total exposure, or effective leverage across account responses.
    # Do not infer these values from incomplete wallet/position payloads.
    unverified_checks.extend([
        "max_leverage: effective account/order leverage not independently validated",
        "max_trade_risk_usd: contract multiplier and stop-loss P&L conversion not validated",
        "max_daily_loss_usd: realized plus unrealized daily P&L not supplied in normalized form",
        "max_account_exposure_usd: aggregate position exposure not normalized",
        "max_capital_utilisation: available equity and required margin not normalized",
    ])

    reasons.extend(data_issues)
    reasons.extend(hard_violations)

    if data_issues:
        decision = "HOLD"
        message = "Execution paused: critical market/snapshot data is missing, invalid, or stale."
    elif hard_violations:
        decision = "BLOCK"
        message = "Signal rejected: one or more implemented hard mandate checks failed."
    else:
        decision = "STEP_UP"
        message = (
            "Implemented checks passed. Explicit human approval is required; "
            "STEP_UP is not execution authorization."
        )

    return {
        "decision": decision,
        "reasons": reasons,
        "signal_id": signal_id,
        "mandate_version": MANDATE_VERSION,
        "mandate": MANDATE.copy(),
        "execution_enabled": False,
        "approval_required": decision == "STEP_UP",
        "message": message,
        "market_data_validation": {
            "ticker_age_seconds": round(ticker_age, 3) if ticker_age is not None else None,
            "orderbook_age_seconds": round(book_age, 3) if book_age is not None else None,
            "ticker_timestamp": ticker.get("timestamp"),
            "orderbook_timestamp": orderbook.get("last_updated_at"),
            "spread": spread,
        },
        "unverified_financial_controls": unverified_checks,
    }
