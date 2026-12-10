# Night Watch — BYTE CITY AI Hackathon Backend

A deterministic, concurrency-safe, real-time fraud detection and banking ledger engine built with **Python 3.12+**, **FastAPI**, and **Pydantic v2** for **RUET CSE Fest 2K27 — BYTE CITY AI Hackathon (Mission 01: Online Preliminary)**.

---

## 1. Overview

Night Watch processes simulated banking nights sent over HTTP. For every incoming event, the service:

1. Validates the event strictly against the official Night Watch request schema.
2. Enforces per-session isolation (`session_id`) so concurrent nights never interfere.
3. Reconstructs strict sequence order (`seq = 1..N`) using out-of-order buffering and configurable gap timeouts (`config.gap_timeout_ms`).
4. Guarantees strict idempotency on `(session_id, seq)` and detects conflicting payload deliveries (`409 PAYLOAD_MISMATCH`) and late arrivals (`409 STALE_SEQ`).
5. Deterministically compiles spoken-English risk desk rules (`Night_Watch_Rule_Language.pdf`) into executable ASTs without runtime LLM nondeterminism.
6. Computes built-in facts and all 49 historical window/latest features using Asia/Dhaka (`UTC+06:00`) event timestamps (`ts`, never `received_at`).
7. Executes exact integer-arithmetic banking mechanics: money-in credits, account freezes, insufficient-funds checks, rule evaluation, Dhaka-hour analyst hold capacity, `INTERNAL` transfer deferred settlement, analyst verdicts (`FRAUD` / `LEGIT`), and fraudulent payee propagation.

---

## 2. Technology Stack

| Component | Choice |
|---|---|
| Language | Python 3.12+ (tested on Python 3.13) |
| Web Framework | FastAPI |
| ASGI Server | Uvicorn (single worker for in-process atomic session locks) |
| Validation | Pydantic v2 + custom strict-type validators |
| Timezone | `zoneinfo.ZoneInfo("Asia/Dhaka")` + `tzdata` |
| Testing | Pytest, `pytest-asyncio`, HTTPX |
| Linting & Typing | Ruff, MyPy (`strict = true`) |

---

## 3. System Architecture

```text
app/
├── main.py                  # FastAPI app, lifespan, centralized error handlers
├── config.py                # Environment configuration
├── api/
│   ├── health.py            # GET /health
│   └── decide.py            # POST /decide
├── core/
│   ├── constants.py         # All 15 event types, enums, 94 keyword table entries
│   ├── exceptions.py        # 400, 409, 422 domain exceptions
│   └── logging.py           # Structured JSON logger
├── models/
│   ├── events.py            # Pydantic v2 event & config schemas
│   ├── rules.py             # Ruleset & compiled AST models
│   ├── responses.py         # Exact HTTP response builders
│   └── session.py           # Isolated SessionState, AccountState, HoldRecord, HistoryEntry
├── validators/
│   └── event_validator.py   # Strict request validation (400 errors before state mutation)
├── services/
│   ├── session_service.py   # Session registry & account membership checks
│   ├── sequence_manager.py  # Per-session asyncio.Lock, OOO buffering, gap timeout
│   ├── idempotency_manager.py # Canonical payload duplicate & mismatch handling
│   ├── event_processor.py   # Official §10.2 7-step decision pipeline
│   ├── rule_tokenizer.py    # Quote-safe outcome/stop/condition splitter
│   ├── rule_parser.py       # Recursive-descent spoken-English AST compiler
│   ├── rule_compiler.py     # Ruleset compilation, (priority, id) sorting
│   ├── rule_engine.py       # Priority evaluation, stop/continue, freeze aggregation
│   ├── feature_engine.py    # Indexed history, 8 built-in facts, all 49 f.* features
│   ├── ledger_service.py    # Exact integer balance & freeze state operations
│   ├── hold_service.py      # Dhaka-hour analyst capacity & hold reservation tracking
│   └── analyst_service.py   # Verdict settlement & confirmed fraud payee propagation
└── utils/
    ├── timestamp.py         # Strict YYYY-MM-DDTHH:MM:SS+06:00 parsing & Dhaka calendar math
    ├── comparison.py        # Strict JSON-typed operators (no bool==int, Unicode NFC)
    └── serialization.py     # Canonical JSON serialization for idempotency
```

---

## 4. Installation & Local Development

### Setup

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

### Environment Variables (`.env`)

Copy `.env.example` to `.env`:

| Variable | Default | Description |
|---|---|---|
| `HOST` | `0.0.0.0` | Bind host |
| `PORT` | `8000` | Bind port |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `REQUEST_TIMEOUT_S` | `7.8` | Internal safety timeout under 8s HTTP limit |
| `DEFAULT_GAP_TIMEOUT_MS` | `1500` | Default fallback gap timeout |

### Run Locally

Development:
```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Production:
```bash
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
```

> **Important Concurrency Note:** Session state and per-session `asyncio.Lock` / pending queues reside in process memory. Always deploy with `--workers 1` so all concurrent requests for a `session_id` coordinate on the same session object.

---

## 5. API Contract

### `GET /health`
Returns `200 OK`:
```json
{"status": "ok"}
```

### `POST /decide`
Accepts one JSON event envelope + type-specific fields.

Example money-out response (`200 OK`):
```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": true,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ..."
}
```

Non-money acknowledgment (`200 OK`):
```json
{
  "decision": "ACK",
  "reason_codes": ["NONE"],
  "matched_rules": [],
  "actions": []
}
```

### Error Responses
- `400 MALFORMED_JSON` — invalid JSON or non-object body
- `400 MISSING_FIELD` — required field missing or `null`
- `400 INVALID_FIELD` — invalid type, non-positive amount, invalid enum, malformed timestamp
- `400 UNKNOWN_TYPE` — unsupported `type`
- `400 UNKNOWN_SESSION` — no prior `SESSION_START`
- `400 UNKNOWN_ACCOUNT` — account (or `INTERNAL` receiver) not in `config.accounts`
- `409 PAYLOAD_MISMATCH` — existing `seq` received with different payload
- `409 STALE_SEQ` — `seq` arrived after its gap slot was skipped
- `422 COMPILATION_FAILED` — ruleset English text cannot be compiled (consumes `seq` turn and caches 422)

---

## 6. Key Architectural Decisions

1. **Non-blocking Per-Session Sequencing (`sequence_manager.py`)**:
   - Each session has an independent `asyncio.Lock`.
   - The lock is held only during fast in-memory checks and synchronous state transitions—**never** while sleeping or awaiting missing out-of-order events.
   - Out-of-order requests await per-`seq` `asyncio.Future`s; when the missing `seq` arrives or `gap_timeout_ms` elapses, contiguous buffered events drain atomically in exact `seq` order.
2. **Deterministic Rule Compiler (`rule_tokenizer.py` + `rule_parser.py`)**:
   - Masks double-quoted string literals first to preserve case, whitespace, and Bangla text.
   - Collapses parenthetical explanations, list literals, and compound boundary operators (`X or more`, `X or less`, `is missing or null`) before recursive boolean parsing (`not`, `both...and`, `either...or`, `all of these:`, `any one of these:`, spoken counts).
   - Maps all 94 official keyword table entries; unknown facts/unsupported windows resolve cleanly to missing (`null`) per Rule Language §1.5–1.6.
3. **Exact Integer Financial Ledger**:
   - All balances, reservations, captures, releases, and `txn.amount_pct_of_monthly_avg` use arbitrary-precision Python integers (`//`), completely avoiding floating-point drift.
   - `bool` is explicitly rejected wherever `int` is expected (`type(x) is int`).

---

## 7. Testing & Quality Checks

Run the full test suite (including official Night 0 replay, all 49 historical features, all 8 built-in facts, concurrency bursts, OOO waves, gap timeouts, and ledger mechanics):
```bash
pytest -v
```

Run linter and strict type checker:
```bash
ruff check app tests
mypy app
```

---

## 8. Deployment

A production-ready `Dockerfile` is included:
```bash
docker build -t night-watch .
docker run -p 8000:8000 -e PORT=8000 night-watch
```
Configure your hosting platform's health check path to `/health` (HTTP 200) and run a single worker instance (`--workers 1`) to preserve in-memory session synchronization across concurrent bursts.
