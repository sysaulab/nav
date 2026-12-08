```
help nagivator            .
                          A       ;
                |   ,--,-/ \---,-/|  ,
               _|\,'. /|      /|   `/|-.
           \`.'    /|      ,            `;.
          ,'\   A     A         A   A _ /| `.;
        ,/  _              A       _  / _   /|  ;
       /\  / \   ,  ,           A  /    /     `/|
      /_| | _ \         ,     ,             ,/  \
     // | |/ `.\  ,-      ,       ,   ,/ ,/      \/
     / @| |@  / /'   \  \      ,              >  /|    ,--.
    |\_/   \_/ /      |  |           ,  ,/        \  ./' __:..
    |  __ __  |       |  | .--.  ,         >  >   |-'   /     `
  ,/| /  '  \ |       |  |     \      ,           |    /
 /  |<--.__,->|       |  | .    `.        >  >    /   (
/_,' \\  ^  /  \     /  /   `.    >--            /^\   |
      \\___/    \   /  /      \__'     \   \   \/   \  |
       `.   |/          ,  ,                  /`\    \  )
         \  '  |/    ,       V    \          /        `-\
          `|/  '  V      V           \    \.'            \_
           '`-.       V       V        \./'\
               `|/-.      \ /   \ /,---`\         kat
                /   `._____V_____V'
                           '     '
```

# Local Resource Navigator

## Overview

### What It Is
- **Two services** to help a caseworker connect a client to local services:
  - **The Sanitizer:** Turns documents into canonical JSON (Stateless).
  - **The Navigator:** Runs the interview, keeps per-visitor state, and orchestrates the LLM (Stateful).

- **Two React front ends:**
  - The public UI for caseworkers.
  - The Admin UI for managing the directory and model registry.

### The Architecture
- A fully containerized stack orchestrated by Docker Compose.
- **Single durable store:** Postgres handles the directory, sessions, document metadata, and model registry.

```text
browser ──▶ nav-ui (nginx :80) ──▶ nav (FastAPI :8001) ──▶ Postgres (postgres:5432)
                                        │
                                        ├──▶ sanitizer (FastAPI :8000)  ← document uploads
                                        ├──▶ photon (:2322)             ← address → lat/lng
                                        └──▶ Ollama                     ← chat + finalize

operator ──▶ nav-admin (nginx :8008) ──▶ nav /admin-api/* (bearer token)
```

## Installation

### Prerequisites
- **Docker Engine + Compose v2.**
- **Ollama** running on the host (reachable at `host.docker.internal:11434`).
- **Photon** geocoder (included in the compose stack with a Canada index).
- **~4 GB RAM** on first ingest for OCR + docling model caches.
- *No host Python, no host Node, no host pandoc required.*

### Quick Start
- Clone the repo and bring it up:
  ```bash
  docker compose up --build -d
  ```
- **First build takes several minutes** (downloading OCR models, building Vite apps).
- Open `http://localhost` for the public UI.
- Open `http://localhost:8008` for the Admin UI (sign in with `NAVIGATOR_ADMIN_TOKEN`).

### The Smoke Test
1. **Welcome page:** Five green status pills (`nav`, `doc`, `geo`, `llm`, `sql`).
2. **`/interview`:** Type a postal code to test the location gate and autocomplete.
3. **Upload:** Drop a small PDF; watch the context budget bar move.
4. **Chat:** Send a message; ensure the assistant responds.
5. **Finish:** Generate the plan; download it as Markdown or `.docx`.
6. **Persistence:** Close the tab and reopen; the session resumes via cookie.
7. **Admin UI:** Check the Models and Directory tabs, and download a backup snapshot.

## Under the Hood

### The Navigator is Multi-Session by Design
- Every visitor gets an `InterviewSession` row, identified by an httpOnly `nav_session` cookie.
- The UUID acts as a bearer token; endpoints re-check that the cookie matches the row.
- **Strict Isolation:** No cross-session reads or writes. Documents die with their session (enforced by Postgres `ondelete="CASCADE"`).
- The only shared state is the service directory itself and the model registry.

### Session Lifecycle
- **Create or Resume:** Looks for the cookie; slides the deadline forward if active.
- **Location Gate:** Chat and finalize refuse to run until a postal code is resolved to lat/lng.
- **Sliding TTL:** Every authenticated request extends the 15-minute deadline.
- **Background Purge:** A startup task sweeps expired sessions every 30s (uses Postgres advisory lock `920111` so replicas don't step on each other).

### Concurrency Model
- Handled in **one event loop, one process** (Uvicorn defaults to 1 worker).
- Async Python keeps the event loop responsive; blocking tasks happen off-process (Postgres, Photon, Ollama).
- **Intentional Serialization Points:**
  - **Postgres:** Max 10 connections per process.
  - **Sanitizer Ingest:** `threading.Lock()` bounds peak memory to one ingest's working set.
  - **Ollama Inference:** Ollama serves one generation at a time per model; the navigator doesn't fight it.

## The Model Registry

### How Models Are Chosen
- Chat and finalize models are **not** chosen by env vars anymore.
- Resolution order:
  1. **Hardcoded** defaults.
  2. **Env seed** (`NAVIGATOR_MODELS_JSON`).
  3. **Database** (`AppSetting` rows).
- Admin writes to the registry trigger `reload_registry`, so the next chat turn uses the new state without a restart.

### Prompt Budgeting
- The model spec carries the two critical numbers:
  - `context_window`
  - `max_output_tokens`
- `budget_tokens = context_window - max_output_tokens`
- The UI's "context budget" bar uses this to show how much room is left for the actual prompt (documents + session context + services).

## Dev Mode

### Running Without Docker
- **Note the Python versions differ:**
  - Navigator runs on **3.11+**.
  - Sanitizer requires **3.12** (for `officemd` wheels).
- **Postgres:** Easiest to run as a lightweight Docker container.
- **Sanitizer:** Needs `libmagic`, `libgl1`, and LibreOffice.
- **Navigator:** Needs `pandoc` for DOCX export. Requires `NAVIGATOR_DATABASE_URL` (raises loudly if missing; no SQLite fallback).
- **UI & Admin UI:** Run `npm run dev` in `nav-ui` (port 5173) and `nav-admin` (port 5174).

## Known Limits

### What to Watch Out For
- **Single Process:** Currently deployed as one Uvicorn process. Horizontal scaling is possible but hasn't been load-tested.
- **Uploads Serialize:** Two concurrent uploads queue at the sanitizer. This is the main user-facing cost of the current architecture.
- **No Auth on Sanitizer:** It's meant to be reachable only by the navigator. Do not expose it publicly.
- **Sessions Die Hard:** No "recover an ended session." The cascade is real.
- **The Plugin System is Unfinished:** The code exists, but the C211 connector skeleton is not wired in yet.

## Repository Map

### Where Things Live
- `compose.yaml` — Service wiring (source of truth for container config).
- `sanitizer/` — Document pipeline, stateless, CLI + HTTP.
- `nav/` — Navigator FastAPI backend (sessions, registry, admin API).
- `nav-ui/` — Public React front end (Vite + Tailwind, nginx :80).
- `nav-admin/` — Admin React front end (Vite + Tailwind, nginx :8008).

### Persistence
- **Postgres** (`pgdata` volume): The directory, sessions, and model registry.
- **`photon-data` volume:** Photon's index.
- **`sanitizer-model-cache` volume:** OCR and docling weights.
- *Losing Postgres means losing everything except the images.* Back up `pgdata` or use the `/admin-api/database/export` endpoint.