# AI Usage Log

This document records where AI assistance was used while building **Twiggy Genie**, along with the engineering verification performed on each milestone.

## Overview

- **Tools used:** Antigravity (AI coding assistant) for scaffolding, iterative implementation, test generation, documentation drafting, and code review support.
- **Human ownership:** Architecture choices, stack decisions, API/MCP contracts, security invariants, manual QA in Swagger UI / browser, deployment planning, and final approval of every change.
- **Verification standard:** Every module was validated locally with automated tests (`pytest`), static linting (`ruff`), TypeScript/Vite production builds, and end-to-end checks against the live NeonDB instance and official MCP SDK client.

## Milestone Log

| Date (IST) | Area | Summary of AI Assistance | Verification |
| --- | --- | --- | --- |
| 2026-12-21 | Project setup & dataset analysis | Organized brief (`docs/PROBLEM.md`), repository hygiene (`.gitignore`, `.env.example`, `.editorconfig`, `pyproject.toml`), and inspected `data/` schemas (`120` restaurants, `3,000` dishes, `40` intents). | Verified dataset counts, null checks, allergen taxonomy, `spice_level` range (`0`–`5`), and prompt-injected descriptions. |
| 2026-12-21 | Backend foundation & schema | Scaffolded FastAPI core (`config`, `database`, `security`, `errors`, `logging`), SQLAlchemy 2 ORM models, initial Alembic migration (`0001_initial_schema`), and bulk-upsert seeder (`ON CONFLICT DO UPDATE`) targeting NeonDB PostgreSQL. | `alembic upgrade/downgrade`, idempotent seed verified on SQLite and NeonDB (`120` restaurants, `3,000` dishes, `9` closed), `pytest` foundation suite. |
| 2026-12-21 | Safety, auth & profile | Implemented fail-closed pure safety rules (`safety/service.py`), Argon2id password hashing, SHA-256-hashed opaque bearer tokens with expiry/revocation, DB-backed sliding-window rate limits, `POST /api/eval/token`, and `GET`/`PATCH /api/profile`. | `27` unit and integration tests covering diet/allergen aliases, closed kitchens, fresh eval users, `user_id` injection rejection, and `429` rate limits. |
| 2026-12-21 | Commerce API (`catalog`, `cart`, `orders`) | Built filtered restaurant/menu search with Haversine ETA, user-scoped cart with single-restaurant rule and server-side pricing, 3-gate safety checks, DB-backed single-use `OrderConfirmation` with cart-hash invalidation, `> ₹2,000` extra confirmation, deterministic lifecycle simulator, and cancellation rules. | Integration tests covering all 3 safety gates, confirmation expiry/invalidation/replay, `> ₹2,000` enforcement, cross-user isolation, and simulator progression. |
| 2026-12-21 | Remote MCP server (`/mcp`) | Built stateless Streamable HTTP MCP server using official `mcp` 2.4.0 (`MCPServer`), per-request ASGI Bearer auth middleware (`ContextVar` user binding), and the 8 required tools delegating directly to domain services (untrusted descriptions excluded). | End-to-end tests using the official `streamable_http_client` and `ClientSession` verifying `401` auth enforcement, tool schemas, injection exclusion, and order lifecycle. |
| 2026-12-21 | Genie agent & web client | Built LangGraph agent with Groq (`openai/gpt-oss-120b`), code-enforced `place_order` confirmation gate (`agent/guard.py`), optional LangSmith env hooks, rate-limited SSE endpoint (`/api/chat/stream`), responsive React + Vite + Tailwind UI, live Cart drawer, and inline Preview/Order cards. | `19` guard/graph tests (`59/59` total pytest passing), `ruff` clean, `tsc --noEmit` and Vite production build passing. |
| 2026-12-21 | Evals & architecture docs | Created reproducible M6 eval harness (`scripts/eval_genie.py`) validating ground-truth DB rows, wrote `ARCHITECTURE.md` and `render.yaml`, and updated `README.md` with honest benchmark results (`23/25 = 92.0%`, `0` safety violations). | Live 25-intent run recorded in `backend/eval_results.json`; verified exact metrics and failure modes. |
| 2026-12-22 | UX & API usability polish | Refined consumer-facing copy, relocated cart drawer toggle for right-hand ergonomics, replaced placeholder icon with Web Speech (`en-IN`) voice input button, and enabled FastAPI `HTTPBearer(auto_error=False)` for Swagger `/docs` Authorize support. | `59/59` `pytest` passing, `ruff` clean, `tsc --noEmit` and Vite build passing; manual endpoint testing verified in `/docs`. |
| 2026-12-23 | Preference memory, Sarvam voice & Groq fallback | Implemented G2 preference memory (`GET /api/profile/favorites`, safety-filtered non-cancelled aggregation, prompt injection + `"Your usual"` chip), Sarvam AI STT/TTS module (`/api/voice/transcribe`, `/api/voice/speak` with Bearer auth, MIME/5 MB/500-char limits, rate limiting), Hinglish guidance, and Groq `120b → 20b` `429` fallback; wired React `MediaRecorder` mic and per-message `Listen` playback. | `62/62` `pytest` passing, `ruff` clean, `tsc --noEmit` and Vite build passing; live Sarvam TTS key verified (`HTTP 200`). |
| 2026-12-23 | Confirmation & profile validation fixes | Added bare `ok`, `okay`, `done`, and `theek hai` to `agent/guard.py` `_AFFIRMATIVE_RE`; added `mode="before"` validator in `ProfileUpdateRequest` rejecting explicit `null` for non-nullable DB columns (`city`, `diet`, `allergens`, `default_budget`) with `422` while preserving `null` clearing for `full_name` and `address`. | `76/76` `pytest` passing, `ruff` clean. |
| 2026-12-23 | Cart quantity cap & budget warning | Enforced `MAX_ITEM_QUANTITY = 20` inside `cart/service.py` (including cumulative `existing + quantity > 20`, keeping `0` as remove in `update_item_quantity`) and MCP `add_to_cart` schema; added pure `evaluate_budget()` returning non-blocking `default_budget_inr`, `exceeds_budget`, and `budget_warning` on `CartOut`/`PreviewOrderResponse`, Genie prompt rule, and React cart/preview banners (leaving `requires_extra_confirmation` strictly `total > ₹2,000`). | `78/78` `pytest` passing, `ruff` clean, `tsc --noEmit` and Vite build passing. |
| 2026-12-23 | MCP cart editing & docs | Added optional `action` (`"add" \| "set" \| "remove"`, `quantity` `0..20`) to MCP `add_to_cart` keeping exactly 8 tools, delegating directly to existing cart service methods; updated `NotFoundError` message for `"set"` on missing items; updated Genie schema/prompt for swaps and single post-edit preview; added inline AI usage table to `README.md` and trade-off entry to `ARCHITECTURE.md`. | `79/79` `pytest` passing, `ruff` clean. |

## Issues Caught & Resolved During Review

1. **Schema range mismatch:** Dataset inspection revealed `spice_level = 0` on 430 dishes (despite README documenting `1`–`5`), preventing a failing `CHECK` constraint before migration.
2. **Remote seeding latency:** Replaced row-by-row `session.merge()` with batched `ON CONFLICT DO UPDATE` upserts (`500` rows/batch) to eliminate thousands of round-trips to NeonDB.
3. **Causal event ordering:** Updated `Order.events` relationship ordering from `created_at` to autoincrement `id` after simulator tests surfaced out-of-order timestamps under clock shifts.
4. **Confirmation regex edge case:** Fixed `confirmed?` to `confirm(?:ed)?` in `agent/guard.py` after unit tests rejected plain `"confirm"`.
5. **Budget total vs. delivery fee:** Eval run `id=01` caught a `₹272` dish exceeding a `"under ₹300"` request once the `₹29` delivery fee applied (`₹301`). Updated the agent prompt to include delivery-fee math and compacted MCP JSON payloads to ease Groq TPM throttling.

## Security & Data Hygiene

- No API keys, database credentials, or `.env` files are stored in git history.
- Automated evaluations run against isolated temporary SQLite databases rather than production NeonDB data.
- Manual test accounts and tokens created during QA were purged from NeonDB while preserving seeded catalog rows (`120` restaurants, `3,000` dishes).
