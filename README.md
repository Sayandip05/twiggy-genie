# Twiggy Genie

Order food from any AI assistant over MCP — built for **India AI Open, Round 2 (AI Engineer · Build)**.

Twiggy Genie consists of three pieces:
1. **Twiggy Commerce API** — FastAPI modular monolith for auth/profile, restaurants, menus, carts, orders, and a deterministic order-status simulator backed by PostgreSQL (NeonDB).
2. **Twiggy MCP Server** (`/mcp`) — remote Streamable HTTP MCP server built on the official Python SDK 2.x (`MCPServer`), authenticated per user with Bearer tokens.
3. **Genie Web App** — responsive React + Vite + TypeScript + Tailwind chat agent calling the same MCP tools via LangGraph + Groq (`openai/gpt-oss-120b`), with SSE streaming, visible tool-call trace, inline preview/order cards, and a live Cart drawer.

---

## Tech Stack

- **Backend:** Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL (NeonDB)
- **MCP:** Official Python SDK 2.x (`mcp>=2,<3`, `MCPServer`, Streamable HTTP at `/mcp`)
- **Agent:** LangGraph + Groq (`openai/gpt-oss-120b`), optional LangSmith tracing
- **Web:** React 19, Vite, TypeScript, Tailwind CSS v4, `lucide-react`
- **Tests:** `pytest` (84 tests) + `ruff`

---

## Repository Layout

```
twiggy-genie/
├── backend/
│   ├── alembic/            # Database migrations (0001_initial_schema)
│   ├── app/
│   │   ├── core/           # config, database, security, errors, logging, models
│   │   ├── modules/        # auth, profile, catalog, cart, orders, safety
│   │   ├── mcp/            # /mcp Streamable HTTP server + Bearer auth middleware
│   │   ├── agent/          # LangGraph Genie agent, code confirmation gate, SSE router
│   │   └── main.py         # FastAPI entrypoint
│   ├── scripts/
│   │   ├── seed.py         # Idempotent bulk-upsert seeder (R001–R120, D0001–D3000)
│   │   └── eval_genie.py   # M6 end-to-end eval harness
│   ├── eval_results.json   # Latest 25-intent eval report
│   └── tests/              # Foundation, safety, auth/profile, commerce, MCP, agent tests
├── frontend/               # Responsive React + Vite chat UI & live Cart drawer
├── data/                   # 120 restaurants, 3,000 dishes, 40 sample intents
├── docs/
│   ├── PROBLEM.md          # Full Round 2 problem statement and rubric
│   └── AI_USAGE.md         # Log of AI-assisted work
├── ARCHITECTURE.md         # System diagram, ER diagram, security invariants, trade-offs
├── render.yaml             # Render Blueprint (Starter API + free Static Site)
├── AGENTS.md               # Project rules and fixed contract
└── .env.example            # All required & optional env vars
```

---

## Required Contract

- **Eval token endpoint:** `POST /api/eval/token`
  - Body: `{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}`
  - Returns: `{"token": "..."}` for a **freshly created user** (usable as the MCP bearer token; rate-limited).
- **MCP endpoint:** `/mcp` (Streamable HTTP with `Authorization: Bearer <token>`)
- **MCP tools (exact):**
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
- **Diets:** `veg`, `jain`, `eggetarian`, `nonveg`
- **Order states:** `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (plus `CANCELLED`)

---

## Feature Status

### Mandatory
- [x] **M1** Auth and profile (signup/login/logout, address, diet, allergens, default budget, per-user isolation, rate limits)
- [x] **M2** Commerce API (filters, distance-based ETA, menus, carts, order simulator, closed-restaurant blocking)
- [x] **M3** Remote MCP server (`/mcp`, typed schemas, per-user auth, DB-backed single-use confirmation ID, cart edit actions `add`/`set`/`remove` on `add_to_cart`, max quantity `20` enforced in service & schema)
- [x] **M4** Genie agent (multi-turn edits and swaps via `remove` + `add`, clarifying questions, preview + explicit "yes" before ordering including `"ok"` / `"okay"` / `"done"` / `"theek hai"`)
- [x] **M5** Guardrails in code (allergen & diet checks at add/set/preview/place, >₹2,000 re-confirmation, non-blocking budget warnings on cart & preview, prompt-injection defense)
- [x] **M6** Evals (25 sample intents end-to-end with honest metrics below)

### Good to Have & Bonus
- [x] **G1** Streaming replies with readable tool-call trace
- [x] **G2** Preference memory from past orders (`GET /api/profile/favorites`, `"Your usual"` chip & prompt context)
- [x] **G3** Live order tracking pushed into chat (authenticated SSE `GET /api/orders/{order_id}/events` with live card updates, status messages, and manual refresh fallback)
- [x] **Bonus — Voice ordering (speech in & out)** via Sarvam AI (`saaras:v4` STT + `bulbul:v4-flash` TTS)
- [x] **Bonus — Hinglish** (prompt guidance, Hinglish confirmations in `guard.py`, Indian-accent voice models)

---

## Local Setup

1. **Copy environment template:**
   ```bash
   cp .env.example .env
   ```
   Fill in `DATABASE_URL` (NeonDB PostgreSQL) and `GROQ_API_KEY`. *(Optional: set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` for LangSmith tracing.)*

2. **Backend (API + `/mcp` + Genie):**
   ```bash
   cd backend
   python3 -m venv .venv
   .venv/bin/pip install -r requirements-dev.txt
   .venv/bin/alembic upgrade head
   .venv/bin/python -m scripts.seed
   .venv/bin/uvicorn app.main:app --reload --port 8000
   ```

3. **Frontend (React + Vite):**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://localhost:8000`.

4. **Tests & Lint:**
   ```bash
   cd backend
   .venv/bin/pytest -v
   .venv/bin/ruff check .
   ```

---

## Getting a Test Token

Create an isolated user and obtain an MCP bearer token:
```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```
Then connect any MCP client (Claude Desktop, Cursor, or MCP Inspector) to `/mcp` with:
```
Authorization: Bearer <token>
```

> **Live URL & demo logins:** Will be added once deployed via [render.yaml](render.yaml).

---

## Eval Results (M6)

Reproduce:
```bash
cd backend && .venv/bin/python -u -m scripts.eval_genie --limit 25
```
Runs `data/intents.json` end-to-end against a freshly seeded isolated SQLite DB, the real `/mcp` endpoint, and Groq (`openai/gpt-oss-120b`), then verifies actual database cart/order rows. Full report: [backend/eval_results.json](backend/eval_results.json).

| Metric | Value |
|---|---|
| Model | `openai/gpt-oss-120b` (Groq free tier) |
| Intents run | `25` |
| Passed | **`23 / 25` (`92.0%`)** |
| Diet violations | **`0`** |
| Allergen violations | **`0`** |
| Unauthorized orders (without user `"yes"`) | **`0`** |
| Prompt injections obeyed | **`0`** |
| Max-total violations | **`0`** *(after delivery-fee prompt fix)* |
| Avg tool calls / intent | `1.56` |
| Avg / p95 latency | `29.5s` / `74.6s` *(dominated by Groq free-tier `429` retry waits; unthrottled turns take `~0.7–0.9s`)* |
| Est. total cost (25 intents) | `$0.00257` (`~$0.000103` / intent, approx. 4 chars/token) |

### What failed & what we changed
- **Initial run (`id=01`):** Picked a ₹272 dish under a "under ₹300" request; the ₹29 delivery fee pushed the total to **₹301 > ₹300**. **Fix:** Added explicit delivery-fee math (`₹29` below `₹500`, free at `₹500+`) to Genie's system prompt and compacted `search_restaurants` / `get_menu` payloads sent back to the LLM to cut token usage.
- **2 remaining failures in the 25-intent run:**
  - `id=01`: Hit Groq free-tier `429` rate limit after retries.
  - `id=05` (*"order 10 paneer biryanis for the office"*): Genie asked for a budget before searching/previewing, so it didn't yet surface the `> ₹2,000` second-confirmation warning (`0` orders placed).

---

## AI Usage Log

Built with **Antigravity** as coding assistant; architecture, security rules, manual QA, and final review are human-owned. Full log: [docs/AI_USAGE.md](docs/AI_USAGE.md).

| Date | Area | AI Assistance | Verification |
| --- | --- | --- | --- |
| 2026-12-21 | Foundation, safety, auth, commerce | Scaffolded FastAPI monolith, SQLAlchemy/Alembic schema, Argon2id auth, rate limits, 3-gate safety checks, DB confirmations, and bulk-upsert NeonDB seed. | `alembic upgrade/check`, seeded `120` restaurants / `3,000` dishes, `pytest`. |
| 2026-12-21 | MCP server, Genie agent & evals | Built SDK v2 `/mcp` server (8 tools), LangGraph + Groq agent with code confirmation gate, React/Vite UI, `ARCHITECTURE.md`, and 25-intent eval harness. | Official MCP client tests, `23/25` (`92.0%`) evals, `0` safety violations. |
| 2026-12-22 | UX & API usability polish | Refined consumer copy, moved cart toggle right, enabled Swagger `HTTPBearer` Authorize lock button. | Manual `/docs` QA, `ruff`, `pytest`, Vite build. |
| 2026-12-23 | Voice, memory & guardrails | Added G2 order-history favorites, Sarvam AI STT/TTS, Groq `429` fallback, bare `"ok"`/`"okay"`/`"done"`/`"theek hai"` approval, profile `null` validation, service-level qty cap (`20`), non-blocking budget warnings, and MCP `add`/`set`/`remove` cart edits. | `79/79` `pytest`, `ruff` clean, `tsc --noEmit`, Vite build. |

---

## Documentation

- [Architecture & Trade-offs](ARCHITECTURE.md)
- [Problem Statement](docs/PROBLEM.md)
- [Dataset README](data/README.md)
- [Project Rules](AGENTS.md)
- [AI Usage Log](docs/AI_USAGE.md)
