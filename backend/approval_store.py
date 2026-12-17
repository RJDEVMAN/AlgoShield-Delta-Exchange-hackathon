
import sqlite3
import json
import uuid
import time
from pathlib import Path
DB_PATH = (
    Path(__file__).resolve().parent.parent
    / "database"
    / "algoshield.db"
)

DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def get_connection():
    connection = sqlite3.connect(
        DB_PATH,
        timeout=10
    )
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():

    with get_connection() as conn:

        conn.execute("""
            CREATE TABLE IF NOT EXISTS execution_approvals (
                approval_id TEXT PRIMARY KEY,
                signal_id TEXT NOT NULL,
                signal_json TEXT NOT NULL,
                mandate_version INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                approved_at REAL,
                consumed_at REAL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS execution_audit (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                approval_id TEXT NOT NULL,
                signal_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                details_json TEXT NOT NULL,
                created_at REAL NOT NULL
            )
        """)


def write_audit(
    conn,
    approval_id,
    signal_id,
    event_type,
    details=None
):

    conn.execute("""
        INSERT INTO execution_audit (
            approval_id,
            signal_id,
            event_type,
            details_json,
            created_at
        )
        VALUES (?, ?, ?, ?, ?)
    """, (
        approval_id,
        signal_id,
        event_type,
        json.dumps(details or {}),
        time.time()
    ))


def create_approval(
    signal: dict,
    mandate_version: int,
    ttl_seconds: int = 120
):

    if mandate_version < 1:
        raise ValueError("Invalid mandate version.")

    approval_id = str(uuid.uuid4())
    now = time.time()

    with get_connection() as conn:

        conn.execute("""
            INSERT INTO execution_approvals (
                approval_id,
                signal_id,
                signal_json,
                mandate_version,
                status,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            approval_id,
            signal["signal_id"],
            json.dumps(signal, sort_keys=True),
            mandate_version,
            "PENDING",
            now,
            now + ttl_seconds
        ))

        write_audit(
            conn,
            approval_id,
            signal["signal_id"],
            "APPROVAL_REQUESTED",
            {
                "mandate_version": mandate_version,
                "expires_at": now + ttl_seconds
            }
        )

    return {
        "approval_id": approval_id,
        "signal_id": signal["signal_id"],
        "mandate_version": mandate_version,
        "status": "PENDING",
        "expires_at": now + ttl_seconds
    }


def get_approval(approval_id: str):

    with get_connection() as conn:

        row = conn.execute("""
            SELECT * FROM execution_approvals
            WHERE approval_id = ?
        """, (approval_id,)).fetchone()

    if row is None:
        return None

    result = dict(row)
    result["signal"] = json.loads(result.pop("signal_json"))

    return result


def approve_execution(
    approval_id: str,
    current_mandate_version: int
):

    now = time.time()

    with get_connection() as conn:

        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT * FROM execution_approvals
            WHERE approval_id = ?
        """, (approval_id,)).fetchone()

        if row is None:
            raise ValueError("Approval not found.")

        if row["status"] != "PENDING":
            raise ValueError("Approval is no longer pending.")

        if now > row["expires_at"]:
            conn.execute("""
                UPDATE execution_approvals
                SET status = 'EXPIRED'
                WHERE approval_id = ?
            """, (approval_id,))

            write_audit(
                conn,
                approval_id,
                row["signal_id"],
                "APPROVAL_EXPIRED"
            )

            raise ValueError("Approval has expired.")

        if row["mandate_version"] != current_mandate_version:
            raise ValueError(
                "Mandate changed. A fresh governance evaluation is required."
            )

        conn.execute("""
            UPDATE execution_approvals
            SET status = 'APPROVED',
                approved_at = ?
            WHERE approval_id = ?
              AND status = 'PENDING'
        """, (now, approval_id))

        write_audit(
            conn,
            approval_id,
            row["signal_id"],
            "USER_APPROVED",
            {
                "mandate_version": current_mandate_version
            }
        )

    return {
        "approval_id": approval_id,
        "status": "APPROVED",
        "message": "Approval recorded. Governance must be revalidated before execution."
    }


def claim_execution(
    approval_id: str,
    current_mandate_version: int
):

    now = time.time()

    with get_connection() as conn:

        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT * FROM execution_approvals
            WHERE approval_id = ?
        """, (approval_id,)).fetchone()

        if row is None:
            raise ValueError("Approval not found.")

        if row["status"] != "APPROVED":
            raise ValueError("Approval is not executable.")

        if row["mandate_version"] != current_mandate_version:
            raise ValueError("Mandate version mismatch.")

        if now > row["expires_at"]:
            raise ValueError("Approval has expired.")

        cursor = conn.execute("""
            UPDATE execution_approvals
            SET status = 'EXECUTING',
                consumed_at = ?
            WHERE approval_id = ?
              AND status = 'APPROVED'
        """, (now, approval_id))

        if cursor.rowcount != 1:
            raise ValueError("Approval already claimed.")

        write_audit(
            conn,
            approval_id,
            row["signal_id"],
            "EXECUTION_CLAIMED"
        )

        return json.loads(row["signal_json"])


def record_execution_result(
    approval_id: str,
    status: str,
    details: dict | None = None
):

    allowed_statuses = {
        "SUBMITTED",
        "FAILED",
        "OUTCOME_UNKNOWN"
    }

    if status not in allowed_statuses:
        raise ValueError("Invalid execution result status.")

    with get_connection() as conn:

        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT * FROM execution_approvals
            WHERE approval_id = ?
        """, (approval_id,)).fetchone()

        if row is None:
            raise ValueError("Approval not found.")

        if row["status"] != "EXECUTING":
            raise ValueError("Approval is not currently executing.")

        conn.execute("""
            UPDATE execution_approvals
            SET status = ?
            WHERE approval_id = ?
        """, (status, approval_id))

        write_audit(
            conn,
            approval_id,
            row["signal_id"],
            status,
            details
        )


initialize_database()
