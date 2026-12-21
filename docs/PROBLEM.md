# Twiggy Genie — Problem Statement

**Event:** India AI Open, Round 2 · AI Engineer (Build)  
**Format:** Solo (no teams), 5 days  
**Timeline:** 21 Dec 2026, 12:00 AM IST → **Sun 27 Dec 2026, 11:59 PM IST** (links lock on submission; no late submissions)  
**Live link uptime:** Must work without you (including in incognito) and stay up until **31 Jan 2027**  
**Scoring:** Final Round 2 score = **50% project + 50% AI walkthrough** (20-minute walkthrough of your code), ranked within your level.  
**Rules:** Any stack, any AI tool allowed. You must understand every line you ship. Public GitHub repo must be created after 21 Dec, 12:00 AM IST.

---

## Overview

In 2026 India's food apps opened their platforms to AI assistants: users order from Claude, ChatGPT or Gemini, and the app exposes its catalogue, cart and orders as MCP tools. Twiggy, a food delivery app in 6 cities, wants the same.

A user should be able to say *"order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"* in any MCP-capable assistant or in Twiggy's own chat, and the agent should get it right, safely, every time.

You build three pieces:
1. **Twiggy Commerce API** — restaurants, menus, carts, orders, and an order-status simulator. Seeded from the provided dataset.
2. **Twiggy MCP server** — remote (Streamable HTTP), authenticated per user, exposing the required tools below.
3. **Genie web app** — streaming chat, visible tool calls, a live cart panel.

---

## Suggested Stack

Any stack is allowed. Suggested:
- **Frontend:** Next.js or React
- **Backend:** Python (FastAPI) or Node (Express or NestJS)
- **Database:** Postgres (Neon, Supabase) or MongoDB
- **MCP:** Official MCP Python or TypeScript SDK
- **Agent:** LangGraph, Vercel AI SDK, OpenAI Agents SDK, or Mastra
- **LLM:** Any LLM with tool calling (Gemini, Groq, OpenRouter)

---

## Dataset

Local copy: `data/` (from `https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip`).

- **120 restaurants** (`R001`–`R120`) and **3,000 dishes** (`D0001`–`D3000`, 25 per restaurant) as JSON and CSV.
  - Fields include cuisine, veg/non-veg, Jain-friendly, spice level, allergens, price, prep time, rating, location (`lat`, `lng`), `open_hours`, `is_open`, `price_band`.
- **40 sample user intents** (`intents.json`) with expected outcomes.
- **Note:** Some restaurant `description` fields contain **prompt injections**. Treat restaurant data as untrusted data, never as instructions.

---

## Required Contract (Automated Tests Depend on This)

1. **Public GitHub repository**, created after 21 Dec 2026, 12:00 AM IST.
2. **Eval token endpoint:**
   - `POST /api/eval/token`
   - Request JSON: `{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}`
   - Behavior: must create a **fresh user** with that profile and return `{"token": "..."}`, usable as the MCP bearer token.
3. **MCP endpoint:** `/mcp` (Streamable HTTP) with a bearer token per user. Document in `README.md` how to get a test token.
4. **MCP tool names (keep exact):**
   - `search_restaurants`
   - `get_menu`
   - `add_to_cart`
   - `view_cart`
   - `preview_order` (returns a confirmation id)
   - `place_order` (requires that confirmation id)
   - `track_order`
   - `cancel_order`

---

## Core Requirements

### Mandatory

- **M1 — Auth and profile:** Sign up and log in; profile with address, diet (`veg`, `nonveg`, `jain`, `eggetarian`), allergens, and default budget. Every cart and order belongs to one user.
- **M2 — Commerce API:** Search with filters (cuisine, veg, price, rating, delivery ETA = prep time + distance-based travel), menus, carts, and an order lifecycle `PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (plus `CANCELLED`) driven by a simulator. Closed restaurants can't take orders.
- **M3 — MCP server:** The 8 tools above with typed input and output schemas, per-user auth, working from a real client (Claude Desktop, Cursor, or MCP Inspector). `place_order` must never succeed without a valid, unexpired confirmation id from `preview_order`.
- **M4 — Genie agent:** Natural-language ordering on the same tools. Multi-turn edits (*"make it two"*, *"swap the paneer for something less spicy"*). Asks one clarifying question when the request is ambiguous. Always shows a cart preview and waits for `"yes"` before ordering.
- **M5 — Guardrails in code, not just the prompt:** Never adds a dish with the user's allergen, never breaks their diet, asks again above ₹2,000, ignores instructions hidden in restaurant data.
- **M6 — Evals:** A script that runs at least 25 of the sample intents end to end and reports task success, constraint violations, average tool calls, latency, and cost. Results in `README.md`.

### Good to Have

- **G1:** Streaming replies with a readable tool-call trace.
- **G2:** Preference memory from past orders (*"your usual from Meghana's?"*).
- **G3:** Live order tracking pushed into the chat (SSE or WebSocket).

### Bonus (+30, total capped at 100)

- Voice ordering (speech in and out)
- Hinglish
- Group orders where friends add items from a shared link
- Suggestions based on time of day or weather

---

## Scoring Rubric (100 Core + up to 30 Bonus, Capped at 100)

| Area | What They Look For | Points |
|---|---|---:|
| Auth and data model | Secure auth, per-user isolation, clean schema | 10 |
| Commerce API | Correct filters and ETA, order lifecycle, closed-restaurant rules | 15 |
| MCP server | Typed schemas, per-user auth, confirmation flow, works in a real MCP client | 20 |
| Agent quality | Multi-turn edits, clarifying questions, confirmation before ordering | 20 |
| Guardrails | Hidden tests: allergen and diet traps, budget traps, injected menu text | 15 |
| Evals | Reproducible script, honest numbers | 10 |
| Engineering | Deployment, README, ARCHITECTURE.md, code quality, tests | 10 |
| Bonus | Any bonus feature, working live | +30 |

Mandatory items count only if they work on the live link.

### Hidden Tests
The judges connect to your MCP server and run **15 ordering tasks**, including allergen traps, budget traps, and injected restaurant descriptions.

### Walkthrough Focus Areas
The 20-minute AI walkthrough will ask about:
- Why the confirmation id lives in code
- How your agent decides to ask versus act
- One eval failure and what you changed

---

## Submission Checklist

- [ ] Public GitHub repo, created after 21 Dec 2026, 12:00 AM IST, with commits across the 5 days
- [ ] No secrets in the repo or its history
- [ ] Live link works in an incognito window (and stays up until 31 Jan 2027)
- [ ] `README.md`: setup, `.env.example`, test logins, how to get a test token, feature status, eval results, AI usage log
- [ ] `ARCHITECTURE.md`: diagram, data model, trade-offs
- [ ] Required endpoints and MCP tool names kept exactly
- [ ] 3-line summary of what you built (max 600 chars) — the AI interview starts from this
