# Twiggy Genie — Architecture

## High-Level System Diagram

```mermaid
flowchart LR
    U[User / Browser] -->|HTTPS + Bearer token| FE["React + Vite Web App<br/>(Render Static Site)"]
    Ext["External MCP Client<br/>(Claude / Cursor / Inspector)"] -->|Streamable HTTP /mcp<br/>Bearer token| API

    subgraph API["FastAPI Modular Monolith (Render Starter, $7/mo always-on)"]
        REST["REST Routers<br/>/api/auth, /api/profile,<br/>/api/restaurants, /api/cart,<br/>/api/orders, /api/chat/stream"]
        MCP["MCP Server (/mcp)<br/>SDK v2 MCPServer<br/>Exact 8 tools"]
        AGENT["Genie Agent (LangGraph)<br/>Groq openai/gpt-oss-120b<br/>Code confirmation gate"]
        SVC["Domain Services<br/>auth, profile, catalog,<br/>cart, orders, safety"]
        REPO["Repositories<br/>SQLAlchemy 2"]
        AGENT -->|Streamable HTTP /mcp<br/>user Bearer token| MCP
        REST --> SVC
        MCP --> SVC
        SVC --> REPO
    end

    REPO --> DB["PostgreSQL (NeonDB)<br/>Alembic migrations"]
    AGENT -.->|Optional tracing| LS["LangSmith"]
```

## Modular Monolith Layering

Every backend module under `backend/app/modules/` follows a strict dependency chain:

```
REST router / MCP tool  ──►  service  ──►  repository  ──►  SQLAlchemy models  ──►  NeonDB (PostgreSQL)
```

- **Zero business logic** in routers or MCP tools.
- **REST and MCP call the exact same services**, so rules can never diverge between web chat and external AI assistants.
- **Pure safety rules** (`app/modules/safety/service.py`) have zero DB or HTTP imports and **fail closed** on missing or ambiguous data.
- **Untrusted data isolation:** restaurant `description` fields contain prompt injections in the dataset. They are stored in Postgres for human REST browsing (sanitized), and **completely omitted** from MCP tool responses sent to the LLM.

## Data Model

```mermaid
erDiagram
    users ||--o{ api_tokens : owns
    users ||--|| carts : has
    users ||--o{ order_confirmations : creates
    users ||--o{ orders : places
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
        string user_id FK UK
        string restaurant_id FK
        int version "bumped on every change"
    }
    cart_items {
        string id PK
        string cart_id FK
        string dish_id FK
        int quantity "no price column stored"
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
        string confirmation_id FK UK
        string status "PLACED..DELIVERED|CANCELLED"
        int total_inr
        int eta_minutes
    }
```

## Security & Safety Invariants (Enforced in Code)

1. **Identity from token only:** No endpoint or MCP tool accepts `user_id` (`extra="forbid"` on request schemas; MCP binds verified `user_id` in a per-request `ContextVar`).
2. **Passwords & tokens:** Argon2id passwords; random opaque tokens stored SHA-256 hashed with expiry and instant logout revocation.
3. **Rate limiting:** Sliding-window DB-backed rate limits (`eval_rate_limits`) protect `/api/eval/token`, `/api/auth/signup`, `/api/auth/login`, and `/api/chat/stream`.
4. **3-gate safety check:** Diet, allergen (with alias normalization + `veg_type="egg"` defense-in-depth), and closed-restaurant rules execute at `add_to_cart`, `preview_order`, **and** `place_order`.
5. **Why `confirmation_id` lives in code/DB:** Prompts can be bypassed or poisoned by menu injections. A DB-backed `OrderConfirmation` guarantees:
   - Issued only by `preview_order` with live server-computed prices.
   - Bound to `user_id`, `cart_version`, and SHA-256 `cart_hash`.
   - Short-lived (`CONFIRMATION_TTL_MINUTES`), **single-use** (`used_at IS NULL` + `UNIQUE confirmation_id` on `orders`).
   - **Any cart edit cancels earlier confirmations** (`invalidated_at`).
6. **Above ₹2,000 extra confirmation:** Orders strictly over ₹2,000 require a second explicit approval in code (`extra_confirmation=true` AND two separate `"yes"` user turns in Genie).
7. **Genie graph gate:** Inside the LangGraph `tools` node (`app/agent/guard.py`), `place_order` is blocked unless a preview existed **before** the current user turn and the user's latest reply passes `is_explicit_yes()` (preventing same-turn `preview_order → place_order`).

## Key Trade-offs

| Decision | Chosen | Why |
|---|---|---|
| **Database access** | SQLAlchemy 2 + Alembic on NeonDB (not PostgREST/raw SQL) | Atomic transactions for confirmation consumption, versioned migrations, fast local SQLite pytest suite. |
| **Auth tokens** | Opaque DB-hashed bearer tokens (not stateless JWT, no OAuth) | Instant revocation on logout, no JWT secret-leak blast radius, matches project rules. |
| **Order status simulator** | Deterministic elapsed-time progression on read | Survives restarts/cold starts with zero background threads or dropped timers. |
| **Rate limiter** | Postgres/SQLite table (`eval_rate_limits`) | Zero Redis infrastructure cost for a solo 5-day build while working across restarts. |
| **Chat sessions** | In-memory per-user TTL store (`(user_id, session_id)`) | Simple and fast on a single always-on Render Starter instance; trades multi-replica scaling for simplicity. |
| **Eval harness** | Isolated seeded SQLite DB + real `/mcp` + real Groq LLM | Reproducible without polluting NeonDB; verifies actual DB rows rather than trusting LLM text. |
| **MCP cart editing** | `action` (`add` / `set` / `remove`) on `add_to_cart` instead of new tools | Preserves the exact 8-tool fixed MCP contract while supporting quantity updates, removals, and swaps (`remove` + `add`) through existing cart service logic. |
| **Deployment** | Render Starter (\$7/mo) + Render Static Site (\$0) + NeonDB (\$0) | Always-on backend prevents cold-start timeouts during automated grading. |
