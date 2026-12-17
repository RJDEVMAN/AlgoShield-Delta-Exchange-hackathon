
import csv
import json
import os
from pathlib import Path
from typing import TypedDict
import numpy as np
from langgraph.graph import END, StateGraph
from governance import evaluate_signal
# CONFIGURATION
BASE_DIR = Path(__file__).resolve().parent.parent
RL_DATASET = Path(
    os.getenv(
        "ALGOSHIELD_RL_DATASET",
        str(BASE_DIR / "data" / "offline_rl_transitions.csv")
    )
)

RL_ACTIONS = ["WAIT", "PASSIVE_LIMIT", "AGGRESSIVE_LIMIT"]
RL_MIN_ROWS = 30
RL_GAMMA = 0.95
RL_ITERATIONS = 25

FEATURES = [
    "spread",
    "ticker_age",
    "orderbook_age",
    "quantity",
    "stop_loss_distance_pct",
]

# Fixed bins make training and inference use the same state encoding.
BIN_EDGES = [
    [0.1, 0.5, 1, 2, 5, 10],
    [1, 3, 5, 10, 20],
    [1, 3, 5, 10, 20],
    [0.25, 0.5, 1, 2, 5],
    [0.1, 0.25, 0.5, 1, 2, 5],
]

class AgentState(TypedDict, total=False):
    signal: dict
    snapshot: dict
    governance: dict
    decision: str
    rl: dict
    explanation: str
    explanation_source: str
    llm_status: str
    error: str


# ============================================================
# HELPERS
# ============================================================

def safe_signal(signal):
    allowed = (
        "signal_id", "source", "symbol", "side",
        "quantity", "order_type", "limit_price", "stop_loss"
    )
    return {k: signal[k] for k in allowed if k in signal}


def _number(value, default=0.0):
    try:
        result = float(value)
        return result if np.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _state_features(signal, snapshot):
    ticker = snapshot.get("ticker") or {}
    validation = {}

    # Prefer governance's measured ages where available.
    # The snapshot's captured_at is not a market-data timestamp.
    spread = snapshot.get("spread")
    ticker_age = None
    book_age = None

    governance = snapshot.get("_governance_validation") or {}
    ticker_age = governance.get("ticker_age_seconds")
    book_age = governance.get("orderbook_age_seconds")

    if spread is None:
        spread = 0

    stop_loss = _number(signal.get("stop_loss"))
    price = _number(ticker.get("mark_price") or ticker.get("close"))

    stop_distance = (
        abs(price - stop_loss) / price * 100
        if price > 0 and stop_loss > 0
        else 0
    )

    return [
        _number(spread),
        _number(ticker_age),
        _number(book_age),
        _number(signal.get("quantity")),
        stop_distance,
    ]


def _encode_state(values):
    return tuple(
        int(np.digitize(value, edges))
        for value, edges in zip(values, BIN_EDGES)
    )


# ============================================================
# OFFLINE RL: TABULAR FITTED Q-ITERATION
# ============================================================

def _load_transitions():
    if not RL_DATASET.exists():
        return [], "dataset_not_found"

    required = {
        "spread", "ticker_age", "orderbook_age",
        "quantity", "stop_loss_distance_pct",
        "action", "reward",
        "next_spread", "next_ticker_age",
        "next_orderbook_age", "next_quantity",
        "next_stop_loss_distance_pct", "done",
    }

    with RL_DATASET.open("r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)

        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            return [], "invalid_dataset_schema"

        rows = []
        for row in reader:
            action = str(row["action"]).strip().upper()
            if action not in RL_ACTIONS:
                continue

            try:
                state = [float(row[f]) for f in FEATURES]
                next_state = [
                    float(row["next_" + f]) for f in FEATURES
                ]
                reward = float(row["reward"])
                done = str(row["done"]).strip().lower() in (
                    "1", "true", "yes"
                )

                if not all(np.isfinite(x) for x in state + next_state):
                    continue
                if not np.isfinite(reward):
                    continue

                rows.append({
                    "state": _encode_state(state),
                    "action": action,
                    "reward": reward,
                    "next_state": _encode_state(next_state),
                    "done": done,
                })
            except (TypeError, ValueError, KeyError):
                continue

    return rows, "loaded"


def train_offline_policy():
    rows, status = _load_transitions()

    if status != "loaded":
        return None, {
            "status": status,
            "trained": False,
            "dataset_rows": 0,
            "message": (
                "Offline policy unavailable. No valid transition "
                "dataset was found. No learned recommendation will "
                "be claimed."
            ),
        }

    if len(rows) < RL_MIN_ROWS:
        return None, {
            "status": "insufficient_data",
            "trained": False,
            "dataset_rows": len(rows),
            "message": (
                f"Need at least {RL_MIN_ROWS} valid historical "
                "transitions before training."
            ),
        }

    # Fitted Q Iteration: repeatedly regress logged rewards plus
    # discounted best next-state Q value over the fixed dataset.
    q_values = {}
    counts = {}

    for _ in range(RL_ITERATIONS):
        targets = {}
        target_counts = {}

        for item in rows:
            key = (item["state"], item["action"])

            future = 0.0
            if not item["done"]:
                future = max(
                    q_values.get((item["next_state"], action), 0.0)
                    for action in RL_ACTIONS
                )

            target = item["reward"] + RL_GAMMA * future
            targets[key] = targets.get(key, 0.0) + target
            target_counts[key] = target_counts.get(key, 0) + 1

        for key, total in targets.items():
            q_values[key] = total / target_counts[key]
            counts[key] = target_counts[key]

    metadata = {
        "status": "trained",
        "trained": True,
        "dataset_rows": len(rows),
        "iterations": RL_ITERATIONS,
        "gamma": RL_GAMMA,
        "algorithm": "Tabular Fitted Q Iteration",
        "actions": RL_ACTIONS,
        "message": "Policy fitted from logged historical transitions.",
    }

    return q_values, metadata


def offline_rl_node(state):
    signal = state.get("signal", {})
    snapshot = state.get("snapshot", {})
    governance = state.get("governance", {})
    decision = state.get("decision", "HOLD")

    # Governance has absolute authority.
    if decision != "STEP_UP":
        return {
            "rl": {
                "status": "not_considered",
                "recommendation": "WAIT",
                "reason": (
                    "Governance did not return STEP_UP. "
                    "RL cannot override HOLD or BLOCK."
                ),
                "execution_authorized": False,
            }
        }

    try:
        q_values, metadata = train_offline_policy()

        if q_values is None:
            return {
                "rl": {
                    **metadata,
                    "recommendation": "WAIT",
                    "reason": "No trained offline policy is available.",
                    "execution_authorized": False,
                }
            }

        features = _state_features(signal, snapshot)
        encoded = _encode_state(features)

        scores = {
            action: q_values.get((encoded, action), 0.0)
            for action in RL_ACTIONS
        }

        # Only choose among actions observed for this state.
        observed = [
            action for action in RL_ACTIONS
            if (encoded, action) in q_values
        ]

        if not observed:
            recommendation = "WAIT"
            reason = "No logged action exists for this state."
        else:
            recommendation = max(observed, key=lambda a: scores[a])
            reason = (
                "Advisory action selected from the offline policy. "
                "It does not authorize or submit an order."
            )

        return {
            "rl": {
                **metadata,
                "recommendation": recommendation,
                "q_values": scores,
                "state_features": dict(zip(FEATURES, features)),
                "reason": reason,
                "execution_authorized": False,
            }
        }

    except Exception as exc:
        return {
            "rl": {
                "status": "error",
                "trained": False,
                "recommendation": "WAIT",
                "message": str(exc),
                "execution_authorized": False,
            }
        }


# ============================================================
# SNAPSHOT + GOVERNANCE
# ============================================================

def fetch_snapshot_node(state, snapshot_provider):
    try:
        signal = state.get("signal")
        if not isinstance(signal, dict) or not signal.get("symbol"):
            raise ValueError("A valid signal and symbol are required.")

        snapshot = snapshot_provider(str(signal["symbol"]))
        if not isinstance(snapshot, dict):
            raise ValueError("Exchange snapshot is invalid.")

        return {"snapshot": snapshot}

    except Exception as exc:
        return {
            "snapshot": {},
            "error": f"Exchange snapshot failed: {exc}",
        }


def governance_node(state):
    if state.get("error"):
        return {
            "governance": {
                "decision": "HOLD",
                "reasons": ["Reliable exchange snapshot unavailable."],
                "execution_enabled": False,
            },
            "decision": "HOLD",
        }

    try:
        result = evaluate_signal(
            state["signal"],
            state["snapshot"]
        )

        # Do not imply that configured-but-unenforced controls passed.
        reasons = list(result.get("reasons") or [])
        if not reasons and result.get("decision") == "STEP_UP":
            reasons.append(
                "No hard violations were reported by the currently "
                "implemented checks. This does not establish that "
                "all configured financial limits are enforced."
            )
            reasons.append(
                "Explicit human approval remains required; "
                "execution is disabled."
            )

        result["reasons"] = reasons

        return {
            "governance": result,
            "decision": result.get("decision", "HOLD"),
        }

    except Exception as exc:
        return {
            "governance": {
                "decision": "HOLD",
                "reasons": [f"Governance evaluation failed: {exc}"],
                "execution_enabled": False,
            },
            "decision": "HOLD",
            "error": f"Governance evaluation failed: {exc}",
        }


# ============================================================
# GROQ EXPLANATION
# ============================================================

def _load_llm():
    if os.getenv("ALGOSHIELD_LLM_ENABLED", "true").lower() not in (
        "true", "1", "yes", "on"
    ):
        return None, "disabled_by_configuration"

    if not os.getenv("GROQ_API_KEY") or not os.getenv("GROQ_MODEL"):
        return None, "missing_groq_configuration"

    try:
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=os.getenv("GROQ_MODEL"),
            api_key=os.getenv("GROQ_API_KEY"),
            temperature=0.1,
            max_retries=1,
        ), "ready"

    except Exception as exc:
        return None, f"initialization_failed: {exc}"


def _deterministic_explanation(state):
    governance = state.get("governance", {})
    rl = state.get("rl", {})
    decision = state.get("decision", "HOLD")
    reasons = governance.get("reasons") or ["No reasons supplied."]

    return (
        f"Governance decision: {decision}. "
        f"Reasons: {' '.join(map(str, reasons))} "
        f"Offline RL status: {rl.get('status', 'unavailable')}. "
        f"RL recommendation: {rl.get('recommendation', 'WAIT')}. "
        "RL is advisory only. No order was submitted."
    )


def explanation_node(state, llm, llm_status):
    fallback = _deterministic_explanation(state)

    if llm is None:
        return {
            "explanation": fallback,
            "explanation_source": "deterministic",
            "llm_status": llm_status,
        }

    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        evidence = {
            "signal": safe_signal(state.get("signal", {})),
            "governance": state.get("governance", {}),
            "decision": state.get("decision"),
            "offline_rl": state.get("rl", {}),
            "execution_enabled": False,
        }

        system = """
You explain AlgoShield results. Governance is authoritative.
Never change its decision. RL is advisory and cannot authorize
execution. Never invent market data, training, performance, fills,
or financial-control enforcement. If RL is not trained, say so.
If decision is STEP_UP, explicit human approval is still required.
If HOLD, execution is paused. If BLOCK, do not execute.
Return concise plain text only.
"""

        response = llm.invoke([
            SystemMessage(content=system),
            HumanMessage(content=json.dumps(evidence, default=str)),
        ])

        content = response.content
        if isinstance(content, list):
            content = " ".join(
                str(x.get("text", "")) if isinstance(x, dict) else str(x)
                for x in content
            )

        explanation = str(content).strip()
        if not explanation:
            raise ValueError("Groq returned an empty explanation.")

        return {
            "explanation": explanation[:4000],
            "explanation_source": "groq_llm",
            "llm_status": "success",
        }

    except Exception as exc:
        return {
            "explanation": fallback,
            "explanation_source": "deterministic_fallback",
            "llm_status": f"request_failed: {exc}",
        }


# ============================================================
# LANGGRAPH PIPELINE
# ============================================================

def build_graph(snapshot_provider, llm_enabled=None):
    if llm_enabled is False:
        llm, status = None, "disabled_by_argument"
    else:
        llm, status = _load_llm()

    graph = StateGraph(AgentState)

    graph.add_node(
        "fetch_snapshot",
        lambda state: fetch_snapshot_node(state, snapshot_provider)
    )
    graph.add_node("governance", governance_node)
    graph.add_node("offline_rl", offline_rl_node)
    graph.add_node(
        "llm_explanation",
        lambda state: explanation_node(state, llm, status)
    )

    graph.set_entry_point("fetch_snapshot")
    graph.add_edge("fetch_snapshot", "governance")
    graph.add_edge("governance", "offline_rl")
    graph.add_edge("offline_rl", "llm_explanation")
    graph.add_edge("llm_explanation", END)

    return graph.compile()


def analyze_signal(signal, snapshot_provider, llm_enabled=None):
    app = build_graph(snapshot_provider, llm_enabled)
    return app.invoke({"signal": signal})
