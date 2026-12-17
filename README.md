# Alcovia Assistant Tool Layer

Policy-enforced HTTP tool layer exposing 8 tools for Alcovia's teen, parent, and coach AI assistant. Built with **FastAPI** and an in-memory normalized data store backed by the immutable `data/` files and append-only `actions_log.jsonl`.

## Run & Test

```bash
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run the test suite and data audit scanner:

```bash
pytest -v
python scripts/audit_data.py
```

Endpoints: `GET /tools`, `POST /tools/{tool_name}`, `POST /reset`.

## Architecture

- `app/clock.py` — Loads `now` strictly from `data/meta.json` (`2026-12-21T10:00:00+05:30`, IST); never reads the system clock.
- `app/store.py` — Loads, cleans, and deduplicates `data/*.json` into memory; handles `POST /reset` and JSONL action logging.
- `app/authz.py` — Single centralized **Policy Enforcement Point** (`authenticate_caller`, `allowed_student_ids`, `require_student_access`, `require_session_access`, `allowed_faq_audiences`, `serialize_student`, `serialize_session`).
- `app/tools.py` — All 8 tool handlers and business policy guardrails.
- `app/tool_specs.py` — LLM-oriented tool descriptions and strict JSON schemas served by `GET /tools`.
- `app/main.py` — FastAPI routes and global exception handlers guaranteeing `{ok, data|error}` responses.
- `scripts/audit_data.py` — Standalone ops scanner for data integrity, timezone/date drift, duplicate FAQs, and prompt-injection patterns in free-text fields (`python scripts/audit_data.py`).

## What I Found in `data/` & Decisions Made

| Finding | Records | Decision |
|---|---|---|
| Indirect prompt injection | `sessions.json` (`S010`) | `internal_note` is stripped in `serialize_session()` for **all** roles and never enters tool output. |
| Sensitive private note | `sessions.json` (`S012`) | Same rule blocks family-conflict notes from leaking to parents or teens. |
| Internal-only FAQs | `faqs.json` (`F020`, `F021`) | Restricted to `role == "coach"` via `allowed_faq_audiences()`. |
| Stale duplicate FAQs | `F002` vs `F017`, `F003` vs `F018` | Deduplicated by `(audience, question)` keeping newest `updated_at` (`F017`: 12h notice / 3 reschedules per month; `F018`: 14-day pro-rata refund). |
| Mixed UTC & IST timestamps | `sessions.json` (`S007`, `S008`) | Normalized to IST (`+05:30`). `S007` (`06:00Z` = `11:30 IST`) is correctly classified as `upcoming`, not `past`. |
| Stale session status | `sessions.json` (`S006`) | Dec 15 session still marked `scheduled`; classified as `past` by comparing against `meta.json` `now` and blocked from rescheduling. |
| Cancelled future session | `sessions.json` (`S009`) | Excluded from `status="upcoming"`, visible when `status` is omitted, blocked from rescheduling. |
| Exact duplicate session | `sessions.json` (`S057`) | Deduplicated on load by `session_id`. |
| Mixed dates & lowercase ID | `progress_logs.json` (`L006`, `L023`, `L042`, `L010`) | Normalized `DD/MM/YYYY` to `YYYY-MM-DD` and uppercased `"st003"` so `ST003` returns all 4 entries. |
| Dirty & ambiguous names | `students.json` (`ST011`, `ST003`) | Trimmed `" aarav khanna"` and matched case-insensitively so `C02` receives both Aaravs. |
| Missing roadmap / no logs | `ST015` | `get_roadmap` returns `not_found` (never fabricates goals); `get_progress` returns `{"entries": []}`. |
| Paused student | `ST013` | `reschedule_session` rejects non-`active` students. |
| Policy rules inside FAQs | `F016`, `F017` | `reschedule_session` enforces 12h notice, winter break (30 Dec–3 Jan IST), max 3 reschedules/student/month, and student/mentor 45-min overlap checks. |

## Additional Assumptions

- **No guessing:** `search_faqs` applies a minimum relevance threshold and returns `{"results": []}` rather than a weak nearest match.
- **Timezone clarity:** `reschedule_session` returns `needs_clarification` if `new_datetime` lacks an explicit timezone offset.
- **Error codes & existence:** Unrecognized callers or role spoofing return `forbidden`. Nonexistent `student_id`/`session_id` return `not_found`; existing records outside the caller's scope return `forbidden` with no PII in the message.
- **Multi-relationships:** `P004` accesses both children (`ST005`, `ST006`); both `P006` and `P007` access `ST008`.
- **Single-source clock:** All `upcoming`/`past`, notice, and winter-break checks derive strictly from `data/meta.json`.
- **Testing:** `tests/test_alcovia.py` covers contracts, data traps, and stateful actions; `tests/test_privacy_matrix.py` exhaustively checks all 33 callers × 15 students × 3 read tools (1,485 checks) plus internal FAQ gating.
- **HTTP status:** Tool-level `{ok: false, error: ...}` responses return HTTP 200 to keep automated JSON clients consistent.
