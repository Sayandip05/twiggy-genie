# AI Usage Log

Tracks AI-assisted work on Twiggy Genie across tasks. Updated after each task per [AGENTS.md](../AGENTS.md).

## Log

| Date (IST) | Task | AI Assistance | Key Files |
| --- | --- | --- | --- |
| 2026-12-21 | Update project stack rules | Edited `AGENTS.md` to switch web stack from Next.js to React and note PostgreSQL (Supabase SQL). | `AGENTS.md` |
| 2026-12-21 | Organize dataset folder | Renamed `twiggy_genie_v1/` to `data/` and reviewed `data/README.md` constraints (fixed IDs, ETA formula, closed restaurants, prompt injections in descriptions). | `data/` |
| 2026-12-21 | Add problem brief | Created structured problem statement in `docs/PROBLEM.md` from the Round 2 prompt, stripping site chrome and keeping contracts, rubric, and checklist intact. | `docs/PROBLEM.md` |
| 2026-12-21 | Start AI usage log | Created `docs/AI_USAGE.md` and recorded initial setup tasks. | `docs/AI_USAGE.md` |
| 2026-12-21 | Add initial README | Created root `README.md` with project overview, stack, repo layout, fixed contract, feature status checklist, and placeholder sections for setup, test token, and eval results. | `README.md` |
| 2026-12-21 | Initialize git repository | Ran `git init`, committed `README.md`, set branch to `main`, added `origin` remote, and pushed initial commit `37a95d6`. | `.git/` |
| 2026-12-21 | Add repo setup & requirements | Created `.gitignore`, `.env.example`, `.editorconfig`, `backend/requirements.txt`, `backend/requirements-dev.txt`, and `backend/pyproject.toml` (verified `mcp` 2.x, `langgraph` 1.x, `psycopg` 3.x availability). | `.gitignore`, `.env.example`, `.editorconfig`, `backend/requirements*.txt`, `backend/pyproject.toml` |
| 2026-12-21 | Backend foundation, schema, Alembic & seed | Locked stack (Supabase Postgres + SQLAlchemy 2 + Alembic, React + Vite, Groq); inspected dataset (discovered `spice_level` 0..5 and 8 injected descriptions); built `app/core/*`, ORM models for auth/catalog/cart/orders, `0001_initial_schema` migration, idempotent `scripts/seed.py`, and foundation pytest suite. | `backend/app/`, `backend/alembic/`, `backend/scripts/seed.py`, `backend/tests/test_foundation.py`, `AGENTS.md`, `.env.example`, `backend/requirements.txt` |
| 2026-12-21 | Switch database target to NeonDB | Replaced active Supabase references with NeonDB across rules, README, `.env.example`, requirements comment, and config (no schema or driver changes needed thanks to SQLAlchemy 2 + psycopg3). | `AGENTS.md`, `README.md`, `.env.example`, `backend/requirements.txt`, `backend/app/core/config.py` |
| 2026-12-21 | Configure local `.env` | Created gitignored `.env` with the NeonDB `DATABASE_URL` (normalized to `postgresql+psycopg://`); verified `.env` is ignored by git. | `.env` (ignored) |
| 2026-12-21 | Connect NeonDB & verify Groq key | After DNS switch (`8.8.8.8`/`1.1.1.1`), connected to NeonDB PostgreSQL 18.7, ran `alembic upgrade head`, kicked off seed script, added `GROQ_API_KEY` to `.env`, and verified live Groq model list (updated default `LLM_MODEL` from `llama-3.3-70b-versatile` to `openai/gpt-oss-120b`). | `.env` (ignored), `.env.example`, `backend/app/core/config.py` |
| 2026-12-21 | Speed up seed with bulk upsert | Replaced row-by-row `session.merge()` in `scripts/seed.py` with batched `ON CONFLICT DO UPDATE` upserts (Postgres & SQLite); seeded NeonDB with 120 restaurants and 3,000 dishes (9 closed) in seconds. | `backend/scripts/seed.py` |
| 2026-12-21 | Phase 2: safety, auth, rate limiting & profile | Built pure fail-closed `safety` rules (diets, allergens with aliases, closed restaurants, >₹2,000 threshold, text sanitizer), `auth` module (Argon2 + random SHA-256-hashed expiring/revocable bearer tokens, no OAuth, DB-backed sliding-window rate limits, exact `POST /api/eval/token` contract), `profile` module (`GET`/`PATCH /api/profile` forbidding `user_id`), and 27 new tests. | `backend/app/modules/safety/`, `backend/app/modules/auth/`, `backend/app/modules/profile/`, `backend/app/main.py`, `backend/app/core/config.py`, `backend/tests/test_safety.py`, `backend/tests/test_auth_profile.py` |
