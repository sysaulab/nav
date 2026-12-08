# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

Local Resource Navigator — two services helping a caseworker connect a client to local services:

- `sanitizer/` — stateless FastAPI document pipeline (OCR + docling → canonical JSON). No sessions/LLM.
- `nav/` — FastAPI navigator: session state, service directory DB, LLM interview flow, model registry, admin API.
- `nav-ui/` — public React front end (Vite + Tailwind).
- `nav-admin/` — admin React front end (Vite + Tailwind).

Durable state is Postgres. The navigator owns the directory, sessions, uploaded document metadata, and model registry.

## Running & building

Preferred: `docker compose up --build -d` (see `compose.yaml`). Dev mode (no Docker) uses separate venvs because Python versions differ: navigator needs ≥3.11, sanitizer's `officemd` needs 3.12.

```bash
# navigator (port 8001) — requires NAVIGATOR_DATABASE_URL
cd nav
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e .                # add [dev] and [tokenizer] as needed
NAVIGATOR_DATABASE_URL=postgresql+asyncpg://navigator:pw@127.0.0.1:5432/navigator \
NAVIGATOR_SANITIZER_ENDPOINT=http://127.0.0.1:8000/ingest \
NAVIGATOR_PHOTON_ENDPOINT=http://127.0.0.1:2322 \
NAVIGATOR_OLLAMA_ENDPOINT=http://127.0.0.1:11434 \
python -m navigator --host 127.0.0.1 --port 8001
```

```bash
# sanitizer (port 8000) — Python 3.12
cd sanitizer
python3.12 -m venv .venv && . .venv/bin/activate
sudo apt-get install -y libmagic1 libgl1 libglib2.0-0 libgomp1 libreoffice-nogui fonts-liberation
pip install -r requirements.txt
python -m app.main --host 127.0.0.1 --port 8000
```

```bash
# UIs (Vite, proxy /api and /admin-api to nav)
cd nav-ui && npm ci && npm run dev          # :5173
cd nav-admin && npm install && npm run dev   # :5174
```

`NAVIGATOR_DATABASE_URL` is required; `Settings()` raises at construction if unset (no SQLite fallback).

## Tests

Navigator only, under `nav/tests/`:

```bash
cd nav
pip install -e .[dev]            # pytest + pytest-asyncio
pytest                           # runs testpaths=tests, asyncio_mode=auto
pytest tests/test_ai_client_contract.py
pytest -k "contract"             # single filter
```

There are no lint or formatting tools configured. UI type-checking is via the build script:

```bash
cd nav-ui   && npm run build    # tsc --noEmit && vite build
cd nav-admin && npm run build   # tsc --noEmit && vite build
```

## Architecture (big picture)

- **One navigator process, one event loop** (`uvicorn` default 1 worker; no `workers` arg). Almost everything blocking lives off-process (Postgres via asyncpg, sanitizer/Photon/Ollama via httpx, pandoc via `asyncio.create_subprocess_exec`). Intentional serialization points: Postgres pool (`pool_size=5`, `max_overflow=5`), sanitizer ingest (`_ingest_lock`), Ollama inference.
- **Per-visitor sessions** identified by httpOnly cookie `nav_session`. Each `InterviewSession` row owns origin, distance-ordered `nearby_service_ids`, `revealed_service_indices`, uploaded docs (FK `ondelete="CASCADE"`), sliding `expires_at`. Only the directory and model registry are shared.
- **Isolation**: every `{sid}` endpoint compares the cookie against the row before loading; docs scoped by session; prompt context (`_build_chat_context`) re-queried per turn. Admin routes under `/admin-api/*` are bearer-gated by `NAVIGATOR_ADMIN_TOKEN` (unset = 503, not open).
- **Session lifecycle**: create/resume on `POST /interviews`; location gate rebuilds the nearby index; sliding TTL (default 15 min); background purge every 30s using Postgres advisory lock `920111`; `DELETE /interviews/{sid}` ends immediately.
- **Model registry** (`nav/navigator/ai/registry.py`): chat vs finalize models resolved per id through hardcoded → env seed (`NAVIGATOR_MODELS_JSON`) → DB (`AppSetting` rows `model.<id>`); defaults similarly; admin writes call `reload_registry` so the next request sees changes without restart. `NAVIGATOR_OLLAMA_MODEL`/`NAVIGATOR_FINAL_MODEL` are legacy/informational only. Model spec carries `context_window`/`max_output_tokens`; `budget_tokens = context_window - max_output_tokens`.
- **LLM interview**: `POST /interviews/{sid}/chat` streams NDJSON from the registry's default chat model with a `get_service_details(index)` tool; expanded services promote into subsequent system prompts. Finalize reuses the context assembly against a different base prompt and the finalize model.
- **Advisory locks across replicas**: `920110` schema creation (`main.py`), `920111` purge, `920112` directory import (`routers/exports.py`, `routers/admin.py`).
- **Provider plugin system** (`nav/navigator/providers/`) exists and is importable but is deliberately *not* wired into `create_app`; chat resolves services directly against the local DB. See `TODO-211-plugin.md`.

Key files: `nav/navigator/main.py` (app creation, startup purge), `nav/navigator/config.py` (`Settings`), `nav/navigator/db.py`, `nav/navigator/models.py`, `nav/navigator/ai/registry.py`, `nav/navigator/routers/interviews.py`, `nav/navigator/sanitize.py`. README.md contains full config table, smoke test, and architecture detail.
