
import os
import sys
import time
import threading
from pathlib import Path
from datetime import datetime, timezone

import requests
import streamlit as st
import uvicorn


# ============================================================
# 1. PROJECT PATHS AND IMPORT CONFIGURATION
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"

# Add both paths to Python's import search path.
for path in (PROJECT_ROOT, BACKEND_DIR):
    path_string = str(path)
    if path_string not in sys.path:
        sys.path.insert(0, path_string)

# Import backend using the package-qualified path.
from backend.gateway import app as fastapi_app


# ============================================================
# 2. STREAMLIT CONFIGURATION
# ============================================================

st.set_page_config(
    page_title="AlgoShield | Delta Exchange",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

API_BASE = os.getenv(
    "ALGOSHIELD_API_URL",
    "http://127.0.0.1:8000"
).rstrip("/")

REQUEST_TIMEOUT = 15

# Order submission remains disabled.
ORDER_SUBMISSION_ENABLED = (
    os.getenv("ENABLE_ORDER_SUBMISSION", "false").lower() == "true"
)


# ============================================================
# 3. BACKEND AUTO-START
# ============================================================

@st.cache_resource
def start_backend():
    """
    Start FastAPI in a background thread if it is not already running.
    """

    try:
        response = requests.get(
            f"{API_BASE}/health",
            timeout=2
        )

        if response.ok:
            return "Backend already running"

    except requests.RequestException:
        pass

    if API_BASE not in (
        "http://127.0.0.1:8000",
        "http://localhost:8000"
    ):
        return "External backend URL configured; auto-start skipped"

    def run_server():
        config = uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=8000,
            log_level="warning",
        )

        server = uvicorn.Server(config)
        server.run()

    thread = threading.Thread(
        target=run_server,
        daemon=True,
        name="AlgoShield-FastAPI"
    )

    thread.start()

    # Wait briefly for FastAPI to become available.
    for _ in range(20):
        time.sleep(0.5)

        try:
            response = requests.get(
                f"{API_BASE}/health",
                timeout=2
            )

            if response.ok:
                return "Backend started successfully"

        except requests.RequestException:
            continue

    return "Backend startup attempted; health check not confirmed"


# ============================================================
# 4. API HELPERS
# ============================================================

def api_get(endpoint, params=None):
    try:
        response = requests.get(
            f"{API_BASE}{endpoint}",
            params=params,
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()
        return response.json(), None

    except requests.RequestException as exc:
        return None, str(exc)

    except ValueError:
        return None, "Backend returned invalid JSON"


def api_post(endpoint, payload):
    try:
        response = requests.post(
            f"{API_BASE}{endpoint}",
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )

        response.raise_for_status()
        return response.json(), None

    except requests.RequestException as exc:
        error_text = str(exc)

        if getattr(exc, "response", None) is not None:
            error_text += f"\nResponse: {exc.response.text[:1500]}"

        return None, error_text

    except ValueError:
        return None, "Backend returned invalid JSON"


def display_json(data):
    if data is None:
        st.info("No data available.")
    else:
        st.json(data)


def format_timestamp(value):
    try:
        timestamp = float(value)

        # Normalize common millisecond and microsecond timestamps.
        if timestamp > 1e14:
            timestamp /= 1e6
        elif timestamp > 1e11:
            timestamp /= 1e3

        return datetime.fromtimestamp(
            timestamp,
            tz=timezone.utc
        ).strftime("%d %b %Y, %H:%M:%S UTC")

    except (ValueError, TypeError, OSError):
        return "Unavailable"


def extract_number(data, *keys):
    current = data

    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)

    return current


# ============================================================
# 5. BACKEND INITIALIZATION
# ============================================================

with st.spinner("Initializing AlgoShield backend..."):
    backend_status = start_backend()

health, health_error = api_get("/health")


# ============================================================
# 6. CUSTOM STYLING
# ============================================================

st.markdown(
    """
    <style>
    .stApp {
        background-color: #0b1020;
        color: #e5e7eb;
    }

    section[data-testid="stSidebar"] {
        background-color: #111827;
    }

    div[data-testid="stMetric"] {
        background-color: #151e32;
        border: 1px solid #26344f;
        padding: 16px;
        border-radius: 12px;
    }

    .hero {
        background: linear-gradient(120deg, #172554, #111827);
        border: 1px solid #26344f;
        border-radius: 16px;
        padding: 24px;
        margin-bottom: 20px;
    }

    .hero h1 {
        color: #f8fafc;
        margin-bottom: 4px;
    }

    .muted {
        color: #94a3b8;
    }

    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================
# 7. SIDEBAR
# ============================================================

with st.sidebar:
    st.title("🛡️ AlgoShield")

    st.caption("AI-Powered Algorithmic Trading Governance")

    st.divider()

    selected_symbol = st.selectbox(
        "Trading Instrument",
        ["BTCUSD", "ETHUSD", "SOLUSD"],
        index=0,
    )

    if st.button("🔄 Refresh Dashboard", use_container_width=True):
        st.rerun()

    st.divider()

    st.subheader("System Status")

    if health_error:
        st.error("Backend Offline")
        st.caption(health_error)
    else:
        st.success("Backend Online")

    st.caption(backend_status)

    st.divider()

    st.subheader("Execution Safety")

    if ORDER_SUBMISSION_ENABLED:
        st.error("Order submission flag is enabled")
    else:
        st.success("Order submission disabled")

    st.caption(f"API: {API_BASE}")


# ============================================================
# 8. MAIN HEADER
# ============================================================

st.markdown(
    """
    <div class="hero">
        <h1>AlgoShield Command Centre</h1>
        <p class="muted">
            Intelligent market analysis • Deterministic governance
            • Human-in-the-loop execution
        </p>
    </div>
    """,
    unsafe_allow_html=True,
)

st.caption(
    f"Last dashboard refresh: "
    f"{datetime.now().strftime('%d %b %Y, %H:%M:%S')}"
)


# ============================================================
# 9. MARKET SNAPSHOT
# ============================================================

st.header("📊 Live Market Snapshot")

snapshot, snapshot_error = api_get(
    f"/exchange/snapshot/{selected_symbol}"
)

if snapshot_error:
    st.error(f"Market data unavailable: {snapshot_error}")
else:
    ticker = snapshot.get("ticker", {})
    orderbook = snapshot.get("orderbook", {})

    best_bid = (
        orderbook.get("best_bid")
        or orderbook.get("bid")
        or snapshot.get("best_bid")
    )

    best_ask = (
        orderbook.get("best_ask")
        or orderbook.get("ask")
        or snapshot.get("best_ask")
    )

    spread = (
        orderbook.get("spread")
        or snapshot.get("spread")
    )

    close_price = (
        ticker.get("close")
        or ticker.get("mark_price")
        or ticker.get("last_price")
        or ticker.get("spot_price")
    )

    col1, col2, col3, col4 = st.columns(4)

    col1.metric(
        "Instrument",
        selected_symbol
    )

    col2.metric(
        "Last / Close Price",
        str(close_price) if close_price is not None else "N/A"
    )

    col3.metric(
        "Best Bid",
        str(best_bid) if best_bid is not None else "N/A"
    )

    col4.metric(
        "Best Ask",
        str(best_ask) if best_ask is not None else "N/A"
    )

    st.caption(
        f"Spread: {spread if spread is not None else 'N/A'}"
        f"  |  Captured: {format_timestamp(snapshot.get('captured_at'))}"
    )

    with st.expander("Full Exchange Snapshot"):
        display_json(snapshot)


# ============================================================
# 10. ACCOUNT INFORMATION
# ============================================================

st.header("💼 Account Overview")

if snapshot and not snapshot_error:
    wallet = snapshot.get("wallet", {})
    positions = snapshot.get("positions", [])
    orders = snapshot.get("orders", [])

    col1, col2, col3 = st.columns(3)

    col1.metric(
        "Wallet Data",
        "Available" if wallet else "Unavailable"
    )

    col2.metric(
        "Open Positions",
        len(positions) if isinstance(positions, list) else "N/A"
    )

    col3.metric(
        "Open Orders",
        len(orders) if isinstance(orders, list) else "N/A"
    )

    with st.expander("Wallet Details"):
        display_json(wallet)

    with st.expander("Positions"):
        display_json(positions)

    with st.expander("Orders"):
        display_json(orders)

else:
    st.info("Account information will appear when the exchange snapshot is available.")


# ============================================================
# 11. SIGNAL ANALYSIS
# ============================================================

st.divider()
st.header("🤖 AI Trading Signal Analysis")

with st.form("signal_analysis_form"):

    col1, col2 = st.columns(2)

    with col1:
        signal_source = st.selectbox(
            "Signal Source",
            ["Internal", "Postman", "TradingView"]
        )

        signal_symbol = st.selectbox(
            "Symbol",
            ["BTCUSD", "ETHUSD", "SOLUSD"],
            index=["BTCUSD", "ETHUSD", "SOLUSD"].index(selected_symbol),
        )

        signal_side = st.selectbox(
            "Side",
            ["buy", "sell"]
        )

    with col2:
        quantity = st.number_input(
            "Quantity",
            min_value=0.001,
            value=1.0,
            step=0.1,
        )

        order_type = st.selectbox(
            "Order Type",
            ["market", "limit"]
        )

        limit_price = st.number_input(
            "Limit Price (if applicable)",
            min_value=0.0,
            value=0.0,
            step=100.0,
        )

    stop_loss = st.number_input(
        "Stop Loss Price",
        min_value=0.0,
        value=0.0,
        step=100.0,
    )

    submitted = st.form_submit_button(
        "🚀 Analyze Trading Signal",
        use_container_width=True,
    )


if submitted:

    signal_payload = {
        "source": signal_source,
        "symbol": signal_symbol,
        "side": signal_side,
        "quantity": quantity,
        "order_type": order_type,
        "limit_price": (
            limit_price if order_type == "limit" and limit_price > 0
            else None
        ),
        "stop_loss": stop_loss if stop_loss > 0 else None,
    }

    st.subheader("Submitted Signal")
    display_json(signal_payload)

    with st.spinner("Running AI analysis and deterministic governance..."):

        result, analysis_error = api_post(
            "/agent/analyze",
            signal_payload,
        )

    if analysis_error:
        st.error(f"Analysis failed: {analysis_error}")

    elif result:

        decision = result.get("decision", "UNKNOWN")

        st.subheader("Governance Decision")

        if decision == "STEP_UP":
            st.warning(
                "STEP_UP — Explicit human approval is still required."
            )
        elif decision == "HOLD":
            st.warning("HOLD — Market data or validation is insufficient.")
        elif decision == "BLOCK":
            st.error("BLOCK — Governance checks identified a violation.")
        else:
            st.info(f"Decision: {decision}")

        col1, col2 = st.columns(2)

        col1.metric(
            "Decision",
            decision
        )

        col2.metric(
            "Execution Enabled",
            str(
                result.get("governance", {}).get(
                    "execution_enabled",
                    False
                )
            )
        )

        st.subheader("Governance Details")
        display_json(result.get("governance"))

        st.subheader("AI Explanation")

        explanation = result.get("explanation")

        if explanation:
            st.write(explanation)
        else:
            st.info("No AI explanation was returned.")

        st.caption(
            f"Explanation source: "
            f"{result.get('explanation_source', 'Not specified')}"
        )

        if result.get("error"):
            st.warning(str(result["error"]))

        st.subheader("Analysis Pipeline")
        display_json(result.get("pipeline"))

        with st.expander("Complete Analysis Response"):
            display_json(result)


# ============================================================
# 12. EXECUTION SAFETY
# ============================================================

st.divider()
st.header("🔐 Execution Safety")

st.warning(
    """
    AlgoShield's analysis endpoint is not an order-placement endpoint.
    STEP_UP does not mean a trade has been approved.

    A human approval workflow and independent execution safeguards
    must be completed before any order can be submitted.
    """
)

st.write(
    "**Order submission configuration:**",
    "Enabled" if ORDER_SUBMISSION_ENABLED else "Disabled"
)

st.write(
    "**Current dashboard mode:** Analysis and governance only"
)

st.write(
    "**Live order placement from this dashboard:** Not implemented here"
)


# ============================================================
# 13. RAW BACKEND HEALTH
# ============================================================

with st.expander("Backend Health Details"):

    if health_error:
        st.error(health_error)
    else:
        display_json(health)


# ============================================================
# 14. FOOTER
# ============================================================

st.divider()

st.markdown(
    """
    <div style="text-align:center; color:#64748b; padding:12px;">
        AlgoShield | Delta Exchange Hackathon
        <br>
        AI Analysis • Risk Governance • Human Approval
    </div>
    """,
    unsafe_allow_html=True,
)
