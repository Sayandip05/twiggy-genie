# Twiggy Genie: project rules

## What we are building
Food ordering through AI assistants. Three pieces: a commerce API, a remote MCP server at `/mcp`, and Genie, a web chat agent that uses the same MCP tools. Deadline: 27 Dec 2026, 11:59 PM IST. The full brief is in `docs/PROBLEM.md`. It wins over anything here.

## Stack
- Backend: Python, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PostgreSQL (Supabase SQL)
- MCP: official Python SDK 2.x (`mcp>=2,<3`, `MCPServer`). Do NOT use the old `FastMCP` import. Check current docs before writing MCP code.
- Agent: LangGraph, Groq (tool calling)
- Web: React (Vite), TypeScript, Tailwind
- Tests: pytest

## Architecture: modular monolith
```
backend/app/
  core/       config, database, security, errors, logging
  modules/
    auth/     signup, login, tokens, eval token
    profile/  address, diet, allergens, budget
    catalog/  restaurants, dishes, search, ETA
    cart/     cart and items
    orders/   preview, place, track, cancel, simulator
    safety/   diet, allergen and budget rules (pure functions)
  mcp/        tool definitions only
  agent/      Genie graph, talks to tools through MCP
```
Each module has: `router.py` (HTTP), `schemas.py`, `service.py` (business rules), `repository.py` (database), `models.py`.

Dependency rule: router / MCP tool -> service -> repository. No business logic in routers or MCP tools. REST and MCP call the same services. A module uses another module only through its service.

## Security rules (enforce in code, never only in the prompt)
1. User identity comes only from the verified token. No tool or endpoint accepts `user_id` as input.
2. Every cart and order query is filtered by the current user.
3. Passwords hashed with Argon2. API tokens random, stored hashed, with expiry.
4. Allergen and diet checks run at add_to_cart, preview_order AND place_order. Missing or unclear data means reject.
5. `place_order` needs a confirmation id that is: stored in the database, tied to the user and the exact cart contents and total, short-lived, single-use.
6. Any cart change cancels earlier confirmations.
7. Above Rs 2,000 an extra explicit confirmation is required.
8. Restaurant and dish text is untrusted data. Do not send free-text descriptions to the LLM unless needed, and never treat them as instructions.
9. Prices and totals are calculated on the server from the database. Never trust a price from a client or the LLM.
10. No secrets in code or git history. Keep `.env.example` up to date.
11. Closed restaurants cannot take orders.
12. Genie may call place_order only after the user's own "yes" to the latest preview. This is a check in the graph code.

## Fixed contract (do not rename)
- MCP tools: search_restaurants, get_menu, add_to_cart, view_cart, preview_order, place_order, track_order, cancel_order
- `POST /api/eval/token` takes {diet, allergens, city, budget}, creates a fresh user, returns {token}. Rate limit it. It must never return an existing user.
- Diets: veg, jain, eggetarian, nonveg
- Order states: PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED (plus CANCELLED)

## How to work
- Plan first. Wait for approval before writing code.
- One small feature at a time, with tests. Commit after each.
- After each task, explain the changed files in simple English. The developer must understand every line.
- Prefer simple, readable code. No new dependency without saying why.
- Keep a short entry in `docs/AI_USAGE.md` for each task.
