# Twiggy Genie

Order food from any AI assistant over MCP — built for **India AI Open, Round 2 (AI Engineer · Build)**.

Twiggy Genie consists of three pieces:
1. **Twiggy Commerce API** — restaurants, menus, carts, orders, auth/profile, and an order-status simulator seeded from the provided dataset.
2. **Twiggy MCP Server** (`/mcp`) — remote Streamable HTTP MCP server authenticated per user with bearer tokens.
3. **Genie Web App** — React chat agent using the same MCP tools with streaming replies, visible tool calls, and a live cart panel.

> **Status:** Early setup (docs & dataset ready; backend, MCP server, agent, and frontend not yet implemented).

---

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL (Supabase SQL)
- **MCP:** Official Python SDK 2.x (`mcp>=2,<3`, `MCPServer`, Streamable HTTP at `/mcp`)
- **Agent:** LangGraph + tool-calling LLM
- **Web:** React, TypeScript, Tailwind CSS
- **Tests:** `pytest`

---

## Repository Layout

Currently in repo:
```
twiggy-genie/
├── data/               # 120 restaurants, 3,000 dishes, 40 sample intents (see data/README.md)
├── docs/
│   ├── PROBLEM.md      # Full Round 2 problem statement and rubric
│   └── AI_USAGE.md     # Log of AI-assisted work
├── AGENTS.md           # Project rules, security invariants, and fixed contract
└── README.md
```

Planned layout:
```
backend/app/
  core/       config, database, security, errors, logging
  modules/    auth, profile, catalog, cart, orders, safety
  mcp/        MCP tool definitions (thin layer over services)
  agent/      Genie LangGraph agent (calls MCP tools)
frontend/     React + TypeScript + Tailwind web app
ARCHITECTURE.md
.env.example
```

---

## Required Contract

- **Eval token endpoint:** `POST /api/eval/token`
  - Body: `{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}`
  - Returns: `{"token": "..."}` for a **freshly created user** (usable as the MCP bearer token).
- **MCP endpoint:** `/mcp` (Streamable HTTP with `Authorization: Bearer <token>`)
- **MCP tools:**
  `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
- **Diets:** `veg`, `jain`, `eggetarian`, `nonveg`
- **Order states:** `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (plus `CANCELLED`)

---

## Feature Status

### Mandatory
- [ ] **M1** Auth and profile (signup/login, address, diet, allergens, default budget, per-user isolation)
- [ ] **M2** Commerce API (filters, distance-based ETA, menus, carts, order simulator, closed-restaurant blocking)
- [ ] **M3** Remote MCP server (`/mcp`, typed schemas, per-user auth, DB-backed single-use confirmation ID)
- [ ] **M4** Genie agent (multi-turn edits, clarifying questions, preview + explicit "yes" before ordering)
- [ ] **M5** Guardrails in code (allergen & diet checks at add/preview/place, >₹2,000 re-confirmation, prompt-injection defense)
- [ ] **M6** Evals (≥25 sample intents end-to-end with metrics)

### Good to Have
- [ ] **G1** Streaming replies with readable tool-call trace
- [ ] **G2** Preference memory from past orders
- [ ] **G3** Live order tracking pushed into chat (SSE / WebSocket)

### Bonus
- [ ] TBD (voice, Hinglish, group orders, or time/weather suggestions)

---

## Setup

> To be filled in once the backend and frontend are scaffolded.

- **Environment variables:** `.env.example` will be added in the initial scaffold step.
- **Database:** Seeded from `data/restaurants.json` and `data/dishes.json` preserving exact IDs (`R001`–`R120`, `D0001`–`D3000`).

---

## Getting a Test Token & Test Logins

> Live URL and demo credentials will be added after deployment.

Automated tests can create an isolated user and get a bearer token via:
```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

---

## Eval Results (M6)

> Pending implementation. Results from running `data/intents.json` (≥25 intents end-to-end) will be recorded here with task success, constraint violations, average tool calls, latency, and cost.

---

## Documentation

- [Problem Statement](docs/PROBLEM.md)
- [Dataset README](data/README.md)
- [Project Rules](AGENTS.md)
- [AI Usage Log](docs/AI_USAGE.md)
