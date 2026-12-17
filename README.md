# AlgoShield
### Delta Exchange × IIT Bombay Techfest — Algo Trading Challenge

AlgoShield is a proposed trader-aware governance layer between automated trading signals (for example, TradingView/Delta AlgoHub bot signals) and exchange execution. It combines exchange context, deterministic policy checks, an explicit approval workflow, execution preparation, and order reconciliation.

> **Safety status:** The current demo is configured for dry-run operation. `ENABLE_ORDER_SUBMISSION=false` must remain in place for the hackathon demo. A `STEP_UP` result is not an order authorization; it means implemented checks passed and a separate explicit approval is required.

## 1. What the system does

1. Receives a structured trading signal from the dashboard, an internal caller, or an authenticated webhook.
2. Fetches Delta Exchange market and account context.
3. Evaluates the signal against a deterministic mandate.
4. Routes the result:
   - `HOLD` — critical market/snapshot data is missing, invalid, or stale.
   - `BLOCK` — an implemented hard mandate check failed.
   - `STEP_UP` — implemented checks passed; explicit human approval is still required.
5. Prepares an order without submitting it.
6. Stores an approval proposal, requires explicit confirmation, and rechecks governance using fresh exchange data before any execution attempt.
7. Supports reconciliation against exchange order state.

The LLM/LangGraph component can help interpret and explain signals, but it is not the authority for risk decisions and must never bypass deterministic governance.

## 2. Architecture

```text
Streamlit Dashboard
       |
       v
FastAPI Gateway  <---- TradingView / external signal ingress
       |
       +---- Delta Exchange API client
       |       +-- Ticker
       |       +-- Level-2 order book
       |       +-- Wallet balances
       |       +-- Positions
       |       +-- Orders
       |
       +---- Deterministic Governance (governance.py)
       |       +-- HOLD / BLOCK / STEP_UP
       |
       +---- Approval Store
       |       +-- Request proposal
       |       +-- Explicit confirmation
       |       +-- One-time execution claim
       |
       +---- Execution preparation / dry-run
       |
       +---- Reconciliation
       |
       +---- LangGraph analysis and explanation
```

## 3. Repository layout

```text
AlgoShield-Delta_exchange_hackathon/
├── backend/
│   ├── gateway.py
│   ├── governance.py
│   ├── execution.py
│   ├── approval_store.py
│   ├── reconciliation.py
│   └── agent_graph.py
├── frontend/
│   └── app.py
├── database/
├── tests/
├── .env                  # local secrets; never commit
├── .gitignore
├── requirements.txt
└── README.md
```

If your local project uses a different module filename or folder arrangement, keep the import paths in `gateway.py` and `frontend/app.py` consistent with that structure.

## 4. Requirements

- Windows 10/11, macOS, or Linux
- Python 3.10+ (Python 3.13 may require compatible wheels for optional dependencies)
- Delta Exchange API credentials for private account endpoints
- Groq API key only if the configured LLM explanation path uses Groq
- Postman for endpoint testing (optional)

Install dependencies from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, use:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 5. Environment configuration

Create `.env` in the repository root. Use the exact variable names consumed by your current `gateway.py` and execution module.

```dotenv
# Choose the Delta environment/base URL that matches your API account.
DELTA_BASE_URL=https://api.delta.exchange
DELTA_ENV=testnet

DELTA_API_KEY=replace_with_your_key
DELTA_SECRET_KEY=replace_with_your_secret

# Random high-entropy secret used by authenticated webhook/approval routes.
WEBHOOK_SECRET=replace_with_a_long_random_secret

# Optional, only if agent_graph.py uses Groq.
GROQ_API_KEY=replace_with_your_groq_key
GROQ_MODEL=openai/gpt-oss-20b

# Keep order submission disabled for the demo.
ENABLE_ORDER_SUBMISSION=false

# Optional Streamlit -> FastAPI URL.
ALGOSHIELD_API_URL=http://127.0.0.1:8000
```

**Important:** `DELTA_BASE_URL` must match the environment for which the API key was created. Do not assume that a variable called `testnet` automatically routes requests to a testnet host; verify the actual Delta API base URL for your account and region.

Add `.env`, `.venv/`, `__pycache__/`, `.pytest_cache/`, and generated database/log files to `.gitignore`. Never paste API secrets into source code, screenshots, commits, or public submissions. If a key has been exposed, revoke and rotate it.

## 6. Run the application

### Recommended: one-terminal dashboard

If `frontend/app.py` includes the backend auto-start routine, run only:

```powershell
streamlit run frontend/app.py
```

Open the local Streamlit URL printed in the terminal (usually `http://localhost:8501`). The dashboard should start/check FastAPI on `http://127.0.0.1:8000`.

### Alternative: two-terminal development mode

Terminal 1:

```powershell
uvicorn gateway:app --app-dir backend --host 127.0.0.1 --port 8000 --reload
```

Terminal 2:

```powershell
streamlit run frontend/app.py
```

Do not start a second copy of FastAPI if the Streamlit auto-start feature is already running it. If port 8000 is occupied, identify the process before stopping it; do not terminate unrelated processes.

## 7. API endpoints

Interactive API documentation: `http://127.0.0.1:8000/docs`

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Gateway health |
| GET | `/exchange/snapshot/{symbol}` | Fetch market/account snapshot |
| POST | `/webhook/signal` | Authenticated signal ingress |
| POST | `/governance/evaluate` | Deterministic governance evaluation |
| POST | `/execution/prepare` | Validate and prepare a dry-run order |
| POST | `/execution/approval/request` | Create an approval proposal |
| POST | `/execution/approval/confirm` | Record explicit user confirmation |
| POST | `/execution/approval/execute` | Recheck and process an approved proposal |
| GET | `/execution/reconcile/{order_id}?product_id={id}` | Reconcile an exchange order |
| POST | `/agent/analyze` | Analysis and explanation workflow |

Routes requiring webhook authentication expect the `x-webhook-token` header to equal `WEBHOOK_SECRET`. `/agent/analyze` is an analysis endpoint and does not itself submit orders.

### Example signal payload

```json
{
  "source": "Internal",
  "symbol": "BTCUSD",
  "side": "buy",
  "quantity": 1,
  "order_type": "market",
  "stop_loss": 45000
}
```

Use a stop-loss that is on the correct side of the live market price. The example price is illustrative only; it may be invalid against current market data.

## 8. Governance behavior

The deterministic gate in `backend/governance.py` checks:

- permitted instrument and direction;
- positive, finite quantity and mandate quantity cap;
- mandatory stop-loss and directional stop-loss placement;
- valid order-book spread and spread ceiling;
- ticker and order-book timestamps, including seconds/milliseconds/microseconds normalization.

Decision semantics:

| Decision | Meaning | Can approval override it? |
|---|---|---|
| `HOLD` | Critical exchange data is unavailable, invalid, or stale | No |
| `BLOCK` | An implemented hard mandate check failed | No |
| `STEP_UP` | Implemented checks passed; separate explicit approval required | Approval workflow may proceed after fresh revalidation |

### Financial-limit transparency

The demo mandate also declares maximum leverage, per-trade risk, daily loss, account exposure, and capital utilisation. Those values must **not** be described as fully enforced unless the exchange snapshot and account calculations have been normalized and tested for those fields. The current governance module reports these as `unverified_financial_controls` rather than pretending they passed. Before production, implement and test:
- contract multiplier and stop-loss P&L conversion;
- effective leverage and margin calculation;
- realized plus unrealized daily P&L;
- aggregate open-position exposure;
- available equity and capital utilisation.

Missing critical market data results in `HOLD`; known mandate violations result in `BLOCK`. Do not weaken these checks merely to obtain a green dashboard.

## 9. Approval and execution safety

The intended sequence is:

```text
Signal
  -> Fresh snapshot
  -> Governance
  -> STEP_UP
  -> Create time-limited proposal
  -> Explicit user confirmation
  -> Fresh snapshot + governance re-evaluation
  -> Execution preparation
  -> Dry-run response (submission disabled)
```

- `STEP_UP` is not synonymous with `ALLOW`.
- Approval must not override `HOLD` or `BLOCK`.
- The mandate version is checked again at confirmation/execution.
- Execution must be revalidated against fresh exchange data.
- Reconciliation is required when an exchange submission outcome is uncertain.
- Never retry an order blindly after a timeout; reconcile with Delta first.

**Do not enable live order submission for a presentation.** Live trading requires a separate security review, tested idempotency, persistent storage, robust account isolation, exchange-specific error handling, monitoring, and controlled test-environment validation.

## 10. Testing checklist

Run from the project root:

```powershell
python -m compileall backend frontend
pytest -q
```

If tests are not yet written, `pytest` may report that no tests were collected; that is not proof that the application works. Add unit tests for at least:

1. permitted signal with fresh ticker and order book -> `STEP_UP`;
2. disallowed symbol -> `BLOCK`;
3. quantity above cap -> `BLOCK`;
4. missing mandatory stop-loss -> `BLOCK`;
5. invalid stop-loss direction -> `BLOCK`;
6. missing ticker timestamp -> `HOLD`;
7. stale ticker or order-book timestamp -> `HOLD`;
8. future timestamp beyond tolerance -> `HOLD`;
9. missing/invalid spread -> `HOLD`;
10. approval cannot override `HOLD`/`BLOCK`;
11. stale or changed mandate version prevents execution;
12. `ENABLE_ORDER_SUBMISSION=false` results in dry-run only.

Use mocked exchange responses for automated tests. Do not use real account funds for testing.

## 11. Troubleshooting

**`ModuleNotFoundError` for backend modules**
- Run commands from the repository root.
- In two-terminal mode, use `--app-dir backend`.
- In Streamlit mode, ensure `frontend/app.py` adds the `backend` directory to `sys.path` before importing `gateway`.

**Port 8000 already in use**
- Check whether FastAPI is already running.
- Do not launch a duplicate server.
- If necessary, inspect the process bound to port 8000 before stopping it.

**Delta API authentication or 4xx errors**
- Confirm the API key/secret pair and environment match.
- Confirm system clock is synchronized.
- Verify the signing format and request path/query encoding against the current Delta API documentation.
- Never print secrets in logs.

**Snapshot returns 502**
- Check `/health` first.
- Inspect the FastAPI terminal traceback.
- Check public ticker/order-book access separately from private wallet/position/order access.
- Confirm the symbol is a valid Delta product symbol.

**Governance returns `HOLD`**
- Inspect `reasons` and `market_data_validation`.
- Check ticker timestamp and `orderbook.last_updated_at` units and freshness.
- Do not bypass stale-data checks.

**Dashboard RL section is empty**
- The UI may expect an `rl` object while `/agent/analyze` does not return one. Either add a real, explicitly evaluated RL result to the API response or label the section unavailable. Do not fabricate training metrics or imply that an untrained policy is active.

## 12. Current limitations and honest claims

- The mandate in this demo is a static example, not a complete per-user policy database.
- The five financial controls listed above are declared but not yet fully enforced by normalized account calculations.
- An authenticated webhook route is not proof of a live TradingView integration. Public ingress, HTTPS, authentication, and TradingView alert configuration are still required.
- `/agent/analyze` performs analysis/explanation; it is not an order-placement route.
- Do not claim offline RL is trained unless a historical transition dataset, training run, evaluation, and reproducible artifact exist. PPO is on-policy; it is not offline RL.
- The exchange is the source of truth for orders, fills, and positions. Local state must be reconciled.
- This software is a hackathon prototype and is not financial advice or a production-ready trading system.

## 13. Demo run order

1. Verify `.env` values and keep `ENABLE_ORDER_SUBMISSION=false`.
2. Start Streamlit (or FastAPI and Streamlit separately).
3. Confirm `/health`.
4. Load a live snapshot for the chosen symbol.
5. Submit a valid signal and inspect the governance result.
6. Demonstrate `BLOCK` with a deliberately invalid signal.
7. Demonstrate `HOLD` using a mocked stale/missing-data test, not by tampering with live exchange data.
8. Demonstrate the approval request/confirmation flow in dry-run mode.
9. Show the reconciliation endpoint and explain how uncertain outcomes are handled.

---

**AlgoShield — from automated signals to trader-aware governance.**
