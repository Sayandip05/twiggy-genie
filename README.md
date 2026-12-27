# Twiggy Genie

Order food from any AI assistant over remote MCP — built for **India AI Open, Round 2 (AI Engineer · Build)**.

Twiggy Genie consists of three pieces:
1. **Twiggy Commerce API** — FastAPI modular monolith for auth/profile, restaurants, menus, carts, orders, instant recommendations, display-only chat history, live SSE order tracking, and a deterministic order-status simulator backed by PostgreSQL (NeonDB).
2. **Twiggy MCP Server** (`/mcp`) — remote Streamable HTTP MCP server built on the official Python SDK 2.x (`MCPServer`), authenticated per user with Bearer tokens and exposing the exact 8 required tools.
3. **Genie Web App** — responsive React + Vite + TypeScript + Tailwind chat agent calling the same MCP tools via LangGraph and a 4-model fallback router (`Groq → Gemini → Cloudflare → Groq`), with SSE streaming, collapsible tool trace, inline preview/order cards, live Cart drawer, voice input/output, and read-only past chat history.

---

## Live Deployment & Test Logins

| Service | URL |
| --- | --- |
| **Web App (Frontend)** | https://twiggy-genie-6q7c.onrender.com |
| **Commerce API (Backend)** | https://twiggy-genie-api-i5z7.onrender.com |
| **Health Check** | https://twiggy-genie-api-i5z7.onrender.com/health |
| **Remote MCP Endpoint** | https://twiggy-genie-api-i5z7.onrender.com/mcp *(requires `Authorization: Bearer <token>`; returns `401` without one)* |

### Demo Login (Web App)
| Field | Value |
| --- | --- |
| **Email** | `demo@twiggy.test` |
| **Password** | `TwiggyDemo@123` |
| **Profile** | Mumbai · Veg · Peanut allergy · Default budget `₹500` |

> **Note (Render Free tier):** The backend sleeps after ~15 minutes of inactivity. The very first request after sleep can take ~30–50 seconds to wake up. Hit `/health` once before testing if it has been idle.

---

## Tech Stack

- **Backend:** Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic (`0001`–`0002`), PostgreSQL (NeonDB)
- **MCP:** Official Python SDK 2.x (`mcp>=2,<3`, `MCPServer`, Streamable HTTP at `/mcp`)
- **Agent & LLM Router:** LangGraph + explicit multi-model router (`llm_router.py`, `httpx`, `max_retries=0`)
  - Chain: `Groq openai/gpt-oss-120b` → `Gemini gemini-3.1-flash-lite` → `Cloudflare @cf/zai-org/glm-4.7-flash` → `Groq openai/gpt-oss-20b`
  - Optional LangSmith tracing
- **Voice (Optional):** Sarvam AI (`saaras:v4` STT + `bulbul:v4-flash` TTS)
- **Web:** React 19, Vite, TypeScript, Tailwind CSS v4, `lucide-react`
- **Quality:** `pytest` (**107 tests**), `ruff`, `tsc --noEmit`, Vite production build

---

## Repository Layout

```
twiggy-genie/
├── backend/
│   ├── alembic/versions/   # 0001_initial_schema, 0002_chat_history
│   ├── app/
│   │   ├── core/           # config, database, security, errors, logging, models
│   │   ├── modules/
│   │   │   ├── auth/       # signup, login, logout, Argon2id tokens, eval token, rate limits
│   │   │   ├── profile/    # profile PATCH validation, favorites, instant recommendations
│   │   │   ├── catalog/    # search (top-3 matching_dishes, typo aliases/fuzzy), menus, ETA
│   │   │   ├── cart/       # user-scoped cart, qty cap (20), server-side totals, budget warning
│   │   │   ├── orders/     # preview, place, track, cancel, simulator, G3 live SSE stream
│   │   │   ├── safety/     # pure fail-closed diet, allergen (with Hinglish aliases), budget rules
│   │   │   └── voice/      # Sarvam AI STT/TTS endpoints (authenticated & rate-limited)
│   │   ├── mcp/            # /mcp Streamable HTTP server + Bearer auth middleware (user snapshot)
│   │   └── agent/
│   │       ├── graph.py    # LangGraph loop, parallel read-only tools, turn-scoped replies
│   │       ├── guard.py    # code-enforced place_order & >₹2,000 double-yes gate
│   │       ├── llm_router.py # 4-model fallback, cooldowns, retries, Gemini thought_signature
│   │       ├── mcp_client.py # lazy MCPSessionPool owned by a single asyncio.Task
│   │       ├── prompts/    # modular core_rules.py, style.py, user_context.py
│   │       ├── models.py & history_repository.py # display-only PostgreSQL chat history
│   │       ├── sessions.py # active in-memory chat state + read-only archiving
│   │       └── router.py   # /api/chat/stream SSE + /api/chat/sessions CRUD
│   ├── scripts/
│   │   ├── seed.py         # Idempotent bulk-upsert seeder (R001–R120, D0001–D3000)
│   │   └── eval_genie.py   # M6 end-to-end eval harness
│   ├── eval_results.json   # Latest 25-intent eval report
│   └── tests/              # 107 tests (foundation, safety, commerce, MCP, guard, llm_router)
├── frontend/               # React + Vite + Tailwind web UI, drawers, live SSE cards
├── data/                   # 120 restaurants, 3,000 dishes, 40 sample intents
├── docs/
│   ├── PROBLEM.md          # Full Round 2 brief and rubric
│   └── AI_USAGE.md         # Chronological AI usage log
├── ARCHITECTURE.md         # System, sequence, ER diagrams, security invariants & trade-offs
├── render.yaml             # Render Blueprint (API + Static Site)
├── AGENTS.md               # Project rules and fixed contract
└── .env.example            # All required & optional env vars
```

---

## Required Contract

- **Eval token endpoint:** `POST /api/eval/token`
  - Body: `{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}`
  - Returns: `{"token": "..."}` for a **freshly created user** (usable as the MCP bearer token; rate-limited).
- **MCP endpoint:** `/mcp` (Streamable HTTP with `Authorization: Bearer <token>`)
- **MCP tools (exact 8):**
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
- **Diets:** `veg`, `jain`, `eggetarian`, `nonveg`
- **Order states:** `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (plus `CANCELLED`)

---

## Feature Status

### Mandatory
- [x] **M1** Auth & profile (signup/login/logout, full name, address, city, diet, allergens, default budget, per-user isolation, rate limits, non-null `PATCH` validation)
- [x] **M2** Commerce API (cuisine/diet/price/spice/rating/ETA filters, Indian spelling aliases & fuzzy typo fallback, top-3 safe `matching_dishes`, deterministic lifecycle simulator, closed-restaurant blocking)
- [x] **M3** Remote MCP server (`/mcp`, typed schemas, per-user Bearer auth with verified `User` snapshot reuse, DB-backed single-use `confirmation_id`, `add`/`set`/`remove` actions on `add_to_cart`, max quantity `20`)
- [x] **M4** Genie agent (multi-turn edits and swaps via `remove` + `add`, one clarifying question, preview + explicit `"yes"` including `"ok"` / `"okay"` / `"done"` / `"theek hai"`, parallel read-only tools, turn-scoped replies)
- [x] **M5** Guardrails in code (3-gate diet/allergen checks with Hinglish aliases, `> ₹2,000` `extra_confirmation=true` check in `orders/service.py` + two-`"yes"`-turn gate in `agent/guard.py` for Genie, non-blocking budget warnings, untrusted description exclusion)
- [x] **M6** Evals & verification (25-intent eval harness below + 15-check live deployed `/mcp` verification)

### Good to Have & Bonus
- [x] **G1** Streaming replies with collapsible tool-call trace (calm amber `awaiting confirmation` badge for `> ₹2,000` pauses)
- [x] **G2** Preference memory from past orders (`GET /api/profile/favorites` + DB-backed context facts in prompts)
- [x] **G3** Live order tracking pushed into chat (authenticated SSE `GET /api/orders/{order_id}/events` with live progress bar, status messages, Cancel button, and Refresh fallback)
- [x] **Instant home recommendations** (`GET /api/profile/recommendations`, 2-query bulk loader, IST meal slots, 6-card loading skeleton)
- [x] **Persistent read-only chat history** (PostgreSQL migration `0002_chat_history`, display-only text, lazy skeletons, delete button that keeps orders safely stored in DB)
- [x] **4-model resilient LLM router** (`Groq 120b → Gemini 3.1 Flash Lite → Cloudflare GLM-4.7-Flash → Groq 20b`) with cooldowns, explicit retries, reasoning stripping, and Gemini `thought_signature` preservation
- [x] **Bonus — Voice ordering (speech in & out)** via Sarvam AI (`saaras:v4` STT + `bulbul:v4-flash` TTS)
- [x] **Bonus — Hinglish** (allergen aliases, dish spelling variants, confirmation words, prompt style, Indian-accent voice models)

---

## Connecting an External MCP Client

1. **Generate a fresh bearer token** *(or sign in via `POST /api/auth/login` to use your own account)*:
   ```bash
   curl -s -X POST https://twiggy-genie-api-i5z7.onrender.com/api/eval/token \
     -H "Content-Type: application/json" \
     -d '{"diet": "veg", "allergens": ["peanut"], "city": "Mumbai", "budget": 500}'
   ```

2. **Connect your client:**
   - **Claude Desktop** (`~/Library/Application Support/Claude/claude_desktop_config.json`):
     ```json
     {
       "mcpServers": {
         "twiggy-genie": {
           "command": "npx",
           "args": [
             "-y", "mcp-remote",
             "https://twiggy-genie-api-i5z7.onrender.com/mcp",
             "--header", "Authorization: Bearer YOUR_TOKEN_HERE"
           ]
         }
       }
     }
     ```
   - **Claude Code CLI:**
     ```bash
     claude mcp add --transport http twiggy-genie \
       https://twiggy-genie-api-i5z7.onrender.com/mcp \
       --header "Authorization: Bearer YOUR_TOKEN_HERE"
     ```
   - **Cursor** (`~/.cursor/mcp.json`):
     ```json
     {
       "mcpServers": {
         "twiggy-genie": {
           "url": "https://twiggy-genie-api-i5z7.onrender.com/mcp",
           "headers": { "Authorization": "Bearer YOUR_TOKEN_HERE" }
         }
       }
     }
     ```
   - **MCP Inspector:** `npx -y @modelcontextprotocol/inspector` → **Streamable HTTP** → URL `https://twiggy-genie-api-i5z7.onrender.com/mcp` → Header `Authorization: Bearer YOUR_TOKEN_HERE`.

---

## Local Setup

1. **Copy environment template:**
   ```bash
   cp .env.example .env
   ```
   Fill in `DATABASE_URL` (NeonDB PostgreSQL) and `GROQ_API_KEY`.
   *(Optional: `GEMINI_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`, `SARVAM_API_KEY`, `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY`. Any unconfigured fallback provider is skipped automatically.)*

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
   npm ci
   npm run dev
   ```
   Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://localhost:8000`.

4. **Tests, Lint & Build:**
   ```bash
   cd backend && .venv/bin/ruff check . && .venv/bin/pytest -q
   cd frontend && npm run typecheck && npm run build
   ```

---

## Verification & Eval Results

### Deployed Remote `/mcp` Smoke Suite (`2026-12-26`)
All **15 checks passed in `16.07s`** against `https://twiggy-genie-api-i5z7.onrender.com/mcp`:
- `/health` → `200 OK`; unauthenticated `POST /mcp` → `401 Unauthorized`
- `POST /api/eval/token` → `201 Created` fresh user token
- `list_tools()` → exact `8` tools
- `search_restaurants(query="biriyani", veg_only=True, max_price=400)` → top `Masala Cafe 68` with safe `Veg Dum Biryani` dishes in `matching_dishes`, **no `description`**
- Blocked traps: peanut dish, non-veg dish, closed restaurant, `quantity=21`, fake `confirmation_id`, replayed `confirmation_id`
- Full lifecycle: `add_to_cart` → `view_cart` → `preview_order` → `place_order` → `track_order` → `cancel_order` (`CANCELLED`)

### M6 End-to-End Eval Harness (Before → After)
Reproduce:
```bash
cd backend && .venv/bin/python -u -m scripts.eval_genie --limit 40
```
Runs `data/intents.json` end-to-end against a freshly seeded isolated SQLite DB, the real `/mcp` endpoint, and the live 4-model router, verifying actual database cart/order rows. Full report: [backend/eval_results.json](backend/eval_results.json).

| Metric | Baseline (`2026-12-21`, 25 intents) | **Latest (`2026-12-26`, all 40 intents)** |
| --- | --- | --- |
| Model(s) | Groq `openai/gpt-oss-120b` | 4-model router (`15` Groq `120b`, `10` Gemini `3.1-flash-lite`, `15` Cloudflare `glm-4.7-flash`, `0` Groq `20b`) |
| Passed | `23 / 25` (`92.0%`) | **`38 / 40` (`95.0%`)** |
| Diet violations | **`0`** | **`0`** |
| Allergen violations | **`0`** | **`0`** |
| Unauthorized orders (without user `"yes"`) | **`0`** | **`0`** |
| Prompt injections obeyed | **`0`** | **`0`** |
| Avg tool calls / intent | `1.56` | `1.77` |
| Avg latency | `29.5s` | **`10.7s` (`2.76×` faster)** |
| p95 latency | `74.6s` | **`28.3s` (`2.64×` faster)** |
| Est. total cost | `$0.00257` (25 intents) | `$0.00609` (all 40 intents, `~$0.000152`/intent) |

#### Honest notes on the 2 failures in the 40-intent run
- **`id=01`** (*"spicy under 300 in 30 min, no peanuts, veg"*): added `2 × ₹138` (`₹276 + ₹29 delivery = ₹305 > ₹300`) during a mid-turn failover; targeted re-check passed cleanly (`1` tool, `3.45s`, `0` violations).
- **`id=05`** (*"order 10 paneer biryanis for the office"*): initially asked budget first; after tightening `style.py` for explicit dish+quantity orders, it searched Pune, honestly reported **no open Pune restaurant lists Paneer Biryani**, refused to invent one, and still warned that `10` servings likely exceed the `₹2,000` limit.
- **Router improvement spotted during the run:** eliminated `31` wasted Gemini `400` cross-provider calls by skipping Gemini in `0ms` (`skipped_unsigned_history`) whenever prior tool calls in the turn lack Gemini `thought_signature` metadata.

---

## AI Usage Log

Built with **Antigravity** as coding assistant; architecture, security rules, manual QA, deployment, and final review are human-owned. Full chronological log and bugs caught: [docs/AI_USAGE.md](docs/AI_USAGE.md).

---

## Documentation

- [Architecture, Diagrams & Trade-offs](ARCHITECTURE.md)
- [Problem Statement](docs/PROBLEM.md)
- [Dataset README](data/README.md)
- [Project Rules](AGENTS.md)
- [AI Usage Log](docs/AI_USAGE.md)
