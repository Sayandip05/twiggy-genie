# Twiggy Genie — Architecture

## High-Level System Diagram

```mermaid
flowchart LR
    U["User / Browser"] -->|"HTTPS + Bearer token<br/>Chat & Order SSE"| FE["React 19 + Vite Web App<br/>(Render Static Site)"]
    Ext["External MCP Client<br/>(Claude / Cursor / Inspector)"] -->|"Streamable HTTP /mcp<br/>Bearer token"| API

    subgraph API["FastAPI Modular Monolith (Render Free Web Service)"]
        REST["REST Routers<br/>/api/auth, /api/profile,<br/>/api/restaurants, /api/cart,<br/>/api/orders (+ /events SSE),<br/>/api/voice, /api/chat"]
        MCP["MCP Server (/mcp)<br/>SDK v2 MCPServer<br/>Exact 8 tools + User snapshot"]
        AGENT["Genie Agent (LangGraph)<br/>guard.py + parallel read-only tools<br/>turn-scoped replies"]
        POOL["MCPSessionPool<br/>1 lazy session per turn<br/>dedicated owner asyncio.Task"]
        ROUTER["LLM Router (llm_router.py)<br/>max_retries=0, cooldowns,<br/>reasoning stripping"]
        SVC["Domain Services<br/>auth, profile, catalog,<br/>cart, orders, safety, voice"]
        REPO["Repositories<br/>SQLAlchemy 2 + history_repository"]

        AGENT --> ROUTER
        AGENT --> POOL
        POOL -->|"Streamable HTTP /mcp<br/>user Bearer token"| MCP
        REST --> SVC
        MCP --> SVC
        SVC --> REPO
    end

    ROUTER -->|"1. Primary"| GROQ1["Groq<br/>openai/gpt-oss-120b"]
    ROUTER -->|"2. Fallback"| GEM["Gemini<br/>gemini-3.1-flash-lite<br/>(thought_signature preserved)"]
    ROUTER -->|"3. Fallback"| CF["Cloudflare Workers AI<br/>@cf/zai-org/glm-4.7-flash"]
    ROUTER -->|"4. Fallback"| GROQ2["Groq<br/>openai/gpt-oss-20b"]

    REPO --> DB["PostgreSQL (NeonDB)<br/>Alembic 0001 + 0002"]
    REST -.->|"Optional STT/TTS"| SARVAM["Sarvam AI<br/>saaras:v4 / bulbul:v4-flash"]
    AGENT -.->|"Optional tracing"| LS["LangSmith"]
```

## Modular Monolith Layering

Every backend module under `backend/app/modules/` follows a strict dependency chain:

```
REST router / MCP tool  ──►  service  ──►  repository  ──►  SQLAlchemy models  ──►  NeonDB (PostgreSQL)
```

- **Zero business logic** in routers or MCP tools.
- **REST and MCP share the exact same domain services**, so safety, pricing, and confirmation rules can never diverge between web chat and external AI assistants.
- **Pure safety rules** (`app/modules/safety/service.py`) have zero DB or HTTP imports, normalize Hinglish allergen aliases, and **fail closed** on missing or ambiguous data.
- **Untrusted data isolation:** restaurant `description` fields contain prompt injections in the dataset. They are served (sanitized) only to human REST clients and are **completely omitted** from MCP tool responses and LLM prompts.

## Genie Turn & Multi-Model Flow

```mermaid
sequenceDiagram
    participant U as User (Browser)
    participant API as /api/chat/stream (SSE)
    participant G as LangGraph + guard.py
    participant LLM as llm_router (4 models)
    participant P as MCPSessionPool (owner task)
    participant M as /mcp (8 tools)
    participant DB as NeonDB

    U->>API: POST message (+ optional session_id)
    API->>DB: Verify token & load user facts (0 LLM wait)
    API->>G: run_genie_turn (register_user_turn on preview)
    G->>LLM: Compact static prompt (~1,189 tok) + history
    LLM-->>G: AIMessage (tool_calls or final text)
    opt Tool calls present
        G->>P: Read-only tools via asyncio.gather()
        P->>M: Authenticated Streamable HTTP calls
        M->>DB: Auth verify (1 User snapshot) + domain query
        M-->>P: Typed JSON (no descriptions, top 3 matching_dishes)
        G->>G: Mutating tools run sequentially (guard.py gates place_order)
    end
    G-->>API: Turn-scoped reply (never replays prior turns)
    API->>DB: Save display-only text (chat_sessions/chat_messages)
    API-->>U: SSE tool_start / tool_end / preview / order / token / done
```

### Multi-Model LLM Routing (`app/agent/llm_router.py`)
Every provider client uses `max_retries=0` so all retry, backoff, and cooldown rules are deterministic and explicit:
1. **Chain order:** `Groq gpt-oss-120b` → `Gemini gemini-3.1-flash-lite` → `Cloudflare glm-4.7-flash` → `Groq gpt-oss-20b`.
2. **`429` / quota:** mark model cooling down for `min(retry-after, 60s)` and switch immediately with zero sleep.
3. **`5xx` / timeout / connection error:** one `0.5s` retry on the same model, then next model.
4. **Empty reply / malformed tool call:** one retry on the same model, then next model.
5. **`400` / `401` / `403`:** zero retries; log `ERROR` with model name and HTTP status only (never secrets), then skip to next model.
6. **All models `429`:** wait once for `min(retry-after, 4s)`, run the chain one more time, then emit `"Genie is busy, please try again in a moment."` (total retry wait capped at `10s`/turn).
7. **Cross-provider safety:** strips `reasoning_content` / `<think>...</think>` blocks and preserves Gemini `extra_content` (`thought_signature`) strictly when calling Gemini.

### Performance & Reliability Architecture
- **Compact static prompt (`~1,189 tokens`, down from `~2,292`):** split into `prompts/{core_rules,style,user_context}.py`, shortened tool descriptions, stripped redundant Pydantic `title`/nullable `anyOf` JSON boilerplate, and capped `get_menu` payloads to `8` dishes.
- **Fewer tool rounds:** `search_restaurants` returns up to **3 already-filtered safe `matching_dishes`** (`id`, `name`, `price`, `spice_level`, `veg_type`) so Genie skips `get_menu` unless full menu browsing is needed.
- **Typo-tolerant Indian search:** normalizes common spelling variants (`biriyani`/`briyani` → `biryani`, `panir` → `paneer`, `dosai` → `dosa`, etc.), falls back to `difflib` fuzzy matching only when exact/alias search returns 0 hits, and ranks restaurants & dishes with direct dish-name matches first.
- **Single MCP session per turn:** `MCPSessionPool` initializes lazily on the first tool call inside **one dedicated owner `asyncio.Task`** so `anyio` cancel scopes always enter and exit in the same task, even when the first calls run inside `asyncio.gather(...)`.
- **Single user lookup per `/mcp` request:** `MCPBearerAuthMiddleware` still verifies the bearer token fresh against the DB on every HTTP request, then passes a detached scalar `User` snapshot via `ContextVar` so `_with_user()` skips the duplicate `SELECT` on `users`.
- **Parallel read-only tools:** `search_restaurants`, `get_menu`, `view_cart`, and `track_order` from a single LLM turn execute concurrently via `asyncio.gather` while preserving exact `ToolMessage` order. `add_to_cart`, `preview_order`, `place_order`, and `cancel_order` execute strictly sequentially.
- **Instant home recommendations:** `GET /api/profile/recommendations` uses a 2-query bulk catalog loader (`~1.3s` on NeonDB, replacing an earlier `24s` N+1 loop) with zero LLM wait.

## Data Model

```mermaid
erDiagram
    users ||--o{ api_tokens : owns
    users ||--|| carts : has
    users ||--o{ order_confirmations : creates
    users ||--o{ orders : places
    users ||--o{ chat_sessions : owns
    chat_sessions ||--o{ chat_messages : stores
    restaurants ||--o{ dishes : serves
    carts ||--o{ cart_items : contains
    dishes ||--o{ cart_items : references
    order_confirmations ||--o| orders : authorizes
    orders ||--o{ order_items : snapshots
    orders ||--o{ order_events : logs

    users {
        string id PK
        string email UK
        string password_hash "Argon2id"
        boolean is_eval_user
        string full_name
        text address
        string city
        string diet "veg|jain|eggetarian|nonveg"
        json allergens
        int default_budget
    }
    api_tokens {
        string id PK
        string user_id FK
        string token_hash UK "SHA-256"
        datetime expires_at
        datetime revoked_at
    }
    restaurants {
        string id PK "R001..R120"
        string name
        string city
        string cuisine
        text description "Untrusted"
        boolean is_open
        float lat
        float lng
        float rating
    }
    dishes {
        string id PK "D0001..D3000"
        string restaurant_id FK
        string veg_type "veg|egg|nonveg"
        boolean jain_friendly
        int spice_level "0..5"
        json allergens
        int price "INR, authoritative"
        int prep_minutes
    }
    carts {
        string id PK
        string user_id FK, UK
        string restaurant_id FK
        int version "bumped on every change"
    }
    cart_items {
        string id PK
        string cart_id FK
        string dish_id FK
        int quantity "1..20, no price stored"
    }
    order_confirmations {
        string id PK "confirmation_id"
        string user_id FK
        string cart_id FK
        int cart_version
        string cart_hash "SHA-256 snapshot"
        int total_inr
        boolean requires_extra_confirmation
        datetime expires_at
        datetime used_at
        datetime invalidated_at
    }
    orders {
        string id PK
        string user_id FK
        string confirmation_id FK, UK
        string status "PLACED..DELIVERED|CANCELLED"
        int total_inr
        int eta_minutes
    }
    chat_sessions {
        string id PK
        string user_id FK
        string title
        boolean order_placed
        boolean read_only
    }
    chat_messages {
        int id PK
        string session_id FK
        string role "user|assistant"
        text content "display-only, no tool/conf IDs"
    }
```

## Security & Safety Invariants (Enforced in Code)

1. **Identity from token only:** No endpoint or MCP tool accepts `user_id` (`extra="forbid"` on request schemas; MCP binds verified user identity in a per-request `ContextVar`).
2. **Passwords & tokens:** Argon2id passwords; random opaque tokens stored SHA-256 hashed with expiry and instant logout revocation.
3. **Rate limiting:** Sliding-window DB-backed rate limits (`eval_rate_limits`) protect `/api/eval/token`, `/api/auth/signup`, `/api/auth/login`, `/api/chat/stream`, `/api/orders/{id}/events`, and `/api/voice/*`.
4. **3-gate safety check:** Diet, allergen (with Hinglish alias normalization + `veg_type="egg"` defense-in-depth), and closed-restaurant rules execute at `add_to_cart`, `preview_order`, **and** `place_order`.
5. **Single-use `confirmation_id` in DB:** Issued only by `preview_order` with live server-computed prices, bound to `user_id`, `cart_version`, and SHA-256 `cart_hash`, short-lived, single-use (`used_at IS NULL` + `UNIQUE confirmation_id` on `orders`), and invalidated on any cart edit.
6. **Above ₹2,000 extra confirmation:** Orders strictly above ₹2,000 require `extra_confirmation=true` on the backend/MCP **and** two separate explicit `"yes"` user turns in `agent/guard.py` (ignoring whatever boolean the LLM passes).
7. **Genie graph gate:** Inside `tools_node` (`app/agent/guard.py`), `place_order` is blocked unless a preview existed **before** the current user turn and the user's latest reply passes `is_explicit_yes()` (preventing same-turn `preview_order → place_order`).
8. **Chat history isolation:** `chat_sessions` / `chat_messages` store display-only plain text (`user`/`assistant`), never tool calls or confirmation IDs, and are never fed back into the LLM. Deleting a chat from history never deletes any order.
9. **Safe error & log hygiene:** `llm_router` logs only model key, HTTP status, elapsed time, and outcome — never API keys, tokens, or Authorization headers.

## Key Trade-offs

| Decision | Chosen | Why |
| --- | --- | --- |
| **Database access** | SQLAlchemy 2 + Alembic on NeonDB (not raw SQL) | Atomic confirmation consumption, versioned migrations, fast local SQLite pytest suite. |
| **Auth tokens** | Opaque DB-hashed bearer tokens (not stateless JWT) | Instant logout revocation, zero JWT secret-leak blast radius, per-request revocation check on `/mcp`. |
| **Order status simulator** | Deterministic elapsed-time progression on read | Survives restarts/cold starts with zero background threads or dropped timers; pushed live via per-tick SSE (`GET /api/orders/{id}/events`). |
| **Chat history persistence** | Active state in RAM + display-only records in PostgreSQL (`0002`) | Survives refreshes and deploys as read-only history while guaranteeing old transcripts or stale prices can never trigger orders or inject prompts. |
| **Rate limiter** | Postgres/SQLite table (`eval_rate_limits`) | Zero Redis infrastructure cost while working across restarts. |
| **LLM resilience** | Explicit 4-model HTTP/SDK router (`max_retries=0`) | Eliminates hidden SDK retry waits (`65%+` of earlier latency) and keeps tool calling working cleanly across Groq, Gemini, and Cloudflare. |
| **MCP cart editing** | `action` (`add` / `set` / `remove`) on `add_to_cart` | Keeps the exact 8-tool fixed MCP contract while supporting quantity updates, removals, and swaps. |
| **Deployment** | Render Free Web Service + Render Static Site + NeonDB Free | Zero hosting cost for evaluation; `/health` is DB-free so cold-start wakeups don't waste NeonDB compute. |
