
import os
import time
import hmac
import hashlib
import json
import requests
from agent_graph import analyze_signal
from urllib.parse import urlencode
from uuid import uuid4
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

load_dotenv()

# ============================================================
# INTERNAL MODULES
# ============================================================

from governance import evaluate_signal, MANDATE_VERSION

from approval_store import (
    create_approval,
    get_approval,
    approve_execution,
    claim_execution,
    record_execution_result
)

from execution import (
    prepare_execution,
    submit_order,
    ExecutionError,
    ENABLE_ORDER_SUBMISSION
)

from reconciliation import (
    reconcile_order,
    ReconciliationError
)


# ============================================================
# APPLICATION CONFIGURATION
# ============================================================

app = FastAPI(
    title="AlgoShield Exchange Gateway",
    description="AI-powered trading governance and execution gateway",
    version="1.0.0"
)

BASE_URL = os.getenv("DELTA_BASE_URL")
API_KEY = os.getenv("DELTA_API_KEY")

API_SECRET = (
    os.getenv("DELTA_SECRET_KEY")
    or os.getenv("DELTA_API_SECRET")
)

WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")


# ============================================================
# AUTHENTICATION
# ============================================================

def verify_approval_auth(token: str):
    if not WEBHOOK_SECRET:
        raise HTTPException(
            status_code=500,
            detail="Webhook authentication is not configured."
        )

    if not token or not hmac.compare_digest(
        token,
        WEBHOOK_SECRET
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook authentication."
        )


# ============================================================
# PYDANTIC MODELS
# ============================================================

class TradingSignal(BaseModel):
    signal_id: str = Field(
        default_factory=lambda: str(uuid4())
    )

    source: Literal[
        "Postman",
        "TradingView",
        "Internal"
    ]

    symbol: str

    side: Literal[
        "buy",
        "sell"
    ]

    quantity: float = Field(gt=0)

    order_type: Literal[
        "market",
        "limit"
    ] = "market"

    limit_price: float | None = None
    stop_loss: float | None = None


class ApprovalRequest(BaseModel):
    signal: TradingSignal


class ApprovalConfirmRequest(BaseModel):
    approval_id: str
    confirm: bool


class ApprovalExecuteRequest(BaseModel):
    approval_id: str


# ============================================================
# SERIALIZATION HELPER
# ============================================================

def signal_to_dict(signal):
    if hasattr(signal, "model_dump"):
        return signal.model_dump()

    return signal.dict()


# ============================================================
# DELTA EXCHANGE API CLIENT
# ============================================================

def delta_get(path, params=None, private=False):

    if not BASE_URL:
        raise RuntimeError(
            "DELTA_BASE_URL is not configured."
        )

    params = params or {}
    query = urlencode(params)

    headers = {
        "Accept": "application/json"
    }

    if private:

        if not API_KEY or not API_SECRET:
            raise RuntimeError(
                "Delta credentials are not configured."
            )

        timestamp = str(int(time.time()))

        request_path = path + (
            f"?{query}" if query else ""
        )

        payload = (
            "GET"
            + timestamp
            + request_path
        )

        signature = hmac.new(
            API_SECRET.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()

        headers.update({
            "api-key": API_KEY,
            "signature": signature,
            "timestamp": timestamp,
            "User-Agent": "AlgoShield"
        })

    response = requests.get(
        BASE_URL + path,
        params=params,
        headers=headers,
        timeout=15
    )

    response.raise_for_status()

    data = response.json()

    if not data.get("success"):
        raise RuntimeError(
            f"Delta API error: {data}"
        )

    return data.get("result")


# ============================================================
# UNIFIED EXCHANGE SNAPSHOT
# ============================================================

def get_exchange_snapshot(symbol):

    symbol = symbol.upper()

    ticker = delta_get(
        f"/v2/tickers/{symbol}"
    )

    orderbook = delta_get(
        f"/v2/l2orderbook/{symbol}",
        {"depth": 5}
    )

    wallet = delta_get(
        "/v2/wallet/balances",
        private=True
    )

    positions = delta_get(
        "/v2/positions/margined",
        private=True
    )

    orders = delta_get(
        "/v2/orders",
        private=True
    )

    bids = orderbook.get("buy", [])
    asks = orderbook.get("sell", [])

    best_bid = (
        float(bids[0]["price"])
        if bids else None
    )

    best_ask = (
        float(asks[0]["price"])
        if asks else None
    )

    spread = (
        best_ask - best_bid
        if best_bid is not None and best_ask is not None
        else None
    )

    return {

        "symbol": symbol,

        "ticker": ticker,
        "orderbook": orderbook,

        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": spread,

        "wallet": wallet,
        "positions": positions,
        "orders": orders,

        "instrument_spec": {

            "product_id": ticker.get("product_id"),

            "contract_type": ticker.get(
                "contract_type"
            ),

            "contract_value": ticker.get(
                "contract_value"
            ),

            "tick_size": ticker.get(
                "tick_size"
            ),

            "leverage": ticker.get(
                "leverage"
            ),

            "trading_status": ticker.get(
                "product_trading_status"
            )
        },

        "captured_at": time.time()
    }


# ============================================================
# HEALTH CHECK
# ============================================================

@app.get("/health")
def health():

    return {
        "status": "online",
        "service": "AlgoShield Gateway",
        "environment": os.getenv(
            "DELTA_ENV",
            "testnet"
        )
    }


# ============================================================
# EXCHANGE SNAPSHOT
# ============================================================

@app.get("/exchange/snapshot/{symbol}")
def exchange_snapshot(symbol: str):

    try:
        return get_exchange_snapshot(
            symbol.upper()
        )

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )


# ============================================================
# WEBHOOK SIGNAL INGRESS
# ============================================================

@app.post("/webhook/signal")
def receive_signal(
    signal: TradingSignal,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    try:

        snapshot = get_exchange_snapshot(
            signal.symbol
        )

        return {

            "received": True,

            "execution_enabled": False,

            "decision": "RECEIVED_PENDING_GOVERNANCE",

            "signal": signal_to_dict(signal),

            "exchange_context": snapshot,

            "message": (
                "Signal enriched with Delta data. "
                "No order submitted."
            )
        }

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )


# ============================================================
# DETERMINISTIC GOVERNANCE EVALUATION
# ============================================================

@app.post("/governance/evaluate")
def evaluate_trading_signal(
    signal: TradingSignal,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    try:

        snapshot = get_exchange_snapshot(
            signal.symbol
        )

        result = evaluate_signal(
            signal_to_dict(signal),
            snapshot
        )

        return {

            "signal": signal_to_dict(signal),

            "exchange_context": snapshot,

            "governance": result
        }

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )


# ============================================================
# EXECUTION PREPARATION - DRY RUN
# ============================================================

@app.post("/execution/prepare")
def execution_prepare(
    signal: TradingSignal,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    try:

        signal_data = signal_to_dict(signal)

        snapshot = get_exchange_snapshot(
            signal.symbol
        )

        governance = evaluate_signal(
            signal_data,
            snapshot
        )

        if governance["decision"] != "STEP_UP":

            return {

                "prepared": False,

                "governance": governance,

                "message": (
                    "Signal did not pass governance."
                )
            }

        result = prepare_execution(
            signal_data,
            snapshot
        )

        return {

            "prepared": True,

            "governance": governance,

            "execution": result,

            "execution_enabled": False
        }

    except ExecutionError as e:

        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )


# ============================================================
# DISABLE INSECURE DIRECT EXECUTION
# ============================================================

@app.post("/execution/submit")
def disabled_direct_execution():

    raise HTTPException(
        status_code=410,

        detail=(
            "Direct execution is disabled. "
            "Use the persistent approval workflow."
        )
    )


# ============================================================
# APPROVAL WORKFLOW - 1. REQUEST
# ============================================================

@app.post("/execution/approval/request")
def request_execution_approval(
    request: ApprovalRequest,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    try:

        signal = signal_to_dict(
            request.signal
        )

        snapshot = get_exchange_snapshot(
            signal["symbol"]
        )

        governance = evaluate_signal(
            signal,
            snapshot
        )

        decision = governance.get(
            "decision"
        )

        if decision != "STEP_UP":

            return {

                "approval_created": False,

                "decision": decision,

                "reasons": governance.get(
                    "reasons",
                    []
                ),

                "message": (
                    "Approval cannot override "
                    "HOLD or BLOCK decisions."
                )
            }

        approval = create_approval(
            signal=signal,
            mandate_version=MANDATE_VERSION,
            ttl_seconds=120
        )

        return {

            "approval_created": True,

            "approval_id": approval[
                "approval_id"
            ],

            "signal_id": signal[
                "signal_id"
            ],

            "status": "PENDING",

            "decision": "STEP_UP",

            "mandate_version": MANDATE_VERSION,

            "expires_at": approval[
                "expires_at"
            ],

            "execution_enabled": ENABLE_ORDER_SUBMISSION,

            "message": (
                "Proposal stored. "
                "Explicit confirmation required."
            )
        }

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=str(e)
        )


# ============================================================
# APPROVAL WORKFLOW - 2. EXPLICIT CONFIRMATION
# ============================================================

@app.post("/execution/approval/confirm")
def confirm_execution_approval(
    request: ApprovalConfirmRequest,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    if request.confirm is not True:

        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation must be true."
        )

    approval = get_approval(
        request.approval_id
    )

    if not approval:

        raise HTTPException(
            status_code=404,
            detail="Approval not found."
        )

    if approval["status"] != "PENDING":

        raise HTTPException(
            status_code=409,
            detail=(
                f"Approval is {approval['status']}, "
                "not PENDING."
            )
        )

    try:

        result = approve_execution(
            approval_id=request.approval_id,
            current_mandate_version=MANDATE_VERSION
        )

        return {

            "approved": True,

            "approval_id": request.approval_id,

            "status": "APPROVED",

            "mandate_version": MANDATE_VERSION,

            "message": (
                "Explicit approval recorded."
            )
        }

    except Exception as e:

        raise HTTPException(
            status_code=409,
            detail=str(e)
        )


# ============================================================
# APPROVAL WORKFLOW - 3. EXECUTION
# ============================================================

@app.post("/execution/approval/execute")
def execute_approved_trade(
    request: ApprovalExecuteRequest,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    approval = get_approval(
        request.approval_id
    )

    if not approval:

        raise HTTPException(
            status_code=404,
            detail="Approval not found."
        )

    if approval["status"] != "APPROVED":

        raise HTTPException(
            status_code=409,
            detail=(
                "Only APPROVED proposals "
                "can proceed."
            )
        )

    if approval["mandate_version"] != MANDATE_VERSION:

        raise HTTPException(
            status_code=409,
            detail=(
                "Mandate version changed. "
                "New approval required."
            )
        )

    try:

        # Retrieve original immutable signal.
        signal = json.loads(
            approval["signal_json"]
        )

        # Fresh exchange data.
        snapshot = get_exchange_snapshot(
            signal["symbol"]
        )

        # Re-evaluate governance.
        governance = evaluate_signal(
            signal,
            snapshot
        )

        if governance.get("decision") != "STEP_UP":

            return {

                "executed": False,

                "approval_id": request.approval_id,

                "decision": governance.get(
                    "decision"
                ),

                "reasons": governance.get(
                    "reasons",
                    []
                ),

                "message": (
                    "Fresh governance evaluation "
                    "does not permit execution."
                )
            }

        # Validate exact order again.
        prepared = prepare_execution(
            signal,
            snapshot
        )

        if not prepared.get("prepared"):

            return {

                "executed": False,

                "approval_id": request.approval_id,

                "preparation": prepared,

                "message": (
                    "Execution preparation failed."
                )
            }

        # Keep the approval intact in dry-run mode.
        if not ENABLE_ORDER_SUBMISSION:

            return {

                "executed": False,

                "dry_run": True,

                "approval_id": request.approval_id,

                "status": "APPROVED",

                "decision": governance["decision"],

                "preparation": prepared,

                "message": (
                    "Approval verified. "
                    "Delta order submission is disabled."
                )
            }

        # Atomic one-time claim.
        claimed = claim_execution(
            approval_id=request.approval_id,
            current_mandate_version=MANDATE_VERSION
        )

        if not claimed:

            raise HTTPException(
                status_code=409,
                detail=(
                    "Approval already consumed "
                    "or could not be claimed."
                )
            )

        # Submit only after successful claim.
        result = submit_order(
            signal=signal,
            snapshot=snapshot,
            governance=governance,
            explicit_approval=True
        )

        record_execution_result(
            approval_id=request.approval_id,
            status="SUBMITTED",
            details=result
        )

        return {

            "executed": True,

            "approval_id": request.approval_id,

            "status": "SUBMITTED",

            "exchange_result": result
        }

    except HTTPException:
        raise

    except Exception as e:

        error_message = str(e)

        result_status = (
            "OUTCOME_UNKNOWN"
            if (
                "UNKNOWN" in error_message.upper()
                or "TIMEOUT" in error_message.upper()
            )
            else "FAILED"
        )

        try:

            if approval.get("status") == "EXECUTING":

                record_execution_result(
                    approval_id=request.approval_id,
                    status=result_status,
                    details={
                        "error": error_message
                    }
                )

        except Exception:
            pass

        raise HTTPException(
            status_code=502,

            detail={

                "status": result_status,

                "message": error_message,

                "instruction": (
                    "Reconcile with Delta before "
                    "taking any further action."
                )
            }
        )


# ============================================================
# EXECUTION RECONCILIATION
# ============================================================

@app.get("/execution/reconcile/{order_id}")
def execution_reconcile(
    order_id: str,
    product_id: int,
    x_webhook_token: str = Header(default="")
):

    verify_approval_auth(x_webhook_token)

    try:

        result = reconcile_order(
            order_id=order_id,
            product_id=product_id,
            delta_get=delta_get
        )

        return {

            "success": True,

            "reconciliation": result
        }

    except ReconciliationError as e:

        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

    except Exception as e:

        raise HTTPException(
            status_code=502,
            detail=(
                f"Reconciliation failed: {str(e)}"
            )
        )


@app.post("/agent/analyze")
def agent_analyze(signal: TradingSignal):
    try:
        result = analyze_signal(
            signal.model_dump(),
            get_exchange_snapshot
        )

        return {
            "success": not bool(result.get("error")),
            "signal": result.get("signal"),
            "decision": result.get("decision"),
            "governance": result.get("governance"),
            "approval": result.get("approval"),
            "explanation": result.get("explanation"),
            "explanation_source": result.get("explanation_source"),
            "llm_status": result.get("llm_status"),
            "error": result.get("error"),
            "pipeline": [
                "SIGNAL_RECEIVED",
                "EXCHANGE_SNAPSHOT_FETCHED",
                "DETERMINISTIC_GOVERNANCE",
                "LLM_EXPLANATION",
                "DECISION_ROUTING",
                "EXPLANATION_OR_APPROVAL_REQUEST"
            ]
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Agent analysis failed: {exc}"
        )
