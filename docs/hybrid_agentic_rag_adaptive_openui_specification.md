# Specification: Hybrid Agentic RAG + Adaptive OpenUI Integration

## 1. Objective & Context
Extend the existing **FastAPI web service** (running alongside `llama.cpp` / Strata in Router Mode on `cachyos-server`) into a **Hybrid Agentic RAG** chat assistant. The assistant will:
1. Search the local **Open Knowledge Format (`~/okf-knowledge`)** Git-backed Markdown bundle (unstructured knowledge, YAML frontmatter, `index.md`, link edges).
2. Query the local **SQLite database** (WAL mode, structured ship/component/procurement/GLIN/ILS-IT data).
3. **Adaptively choose the output format:** render plain **Markdown** for simple Q&A and narrative answers, or invoke the **OpenUI skill** (Generative UI) when presenting structured records, comparisons, KPI cards, timelines, or sortable tables.
4. Safely validate all OpenUI payloads and **gracefully fall back to Markdown** if the local LLM produces malformed syntax.

---

## 2. Phase 1: Agent Environment Inspection (Read-Only First)
Before modifying any files or Docker Compose configurations, the AI agent **must inspect the existing setup** and report back with the discovered paths, ports, and versions:

* **Docker & Services:** Check running containers (`docker ps`), Docker Compose files, and Nginx reverse proxy configs to locate the FastAPI app and the local LLM inference endpoint (`llama-server` / Strata Router Mode).
* **Existing FastAPI App:** Locate the project root, Python environment (`uv` / venv), existing routes (Jinja2/HTMX/Tailwind templates), and installed packages (`httpx`, `pydantic`, `sqlite3`, etc.).
* **OKF Bundle:** Verify the exact host path to the OKF bundle (expected around `~/okf-knowledge`), check its directory structure, `index.md`, and YAML frontmatter format. Confirm whether it is currently mounted into the FastAPI container.
* **Database:** Locate the `.db` / `.sqlite` file path (and its directory for WAL mode `-wal` / `-shm` files), confirm read-only vs. read-write mount needs, and inspect the schema (`sqlite3 <db> ".schema"` or list tables/row counts).
* **Local LLM Capabilities:** Verify the exact OpenAI-compatible API endpoint URL, currently loaded model(s), context window size, and whether `llama.cpp` supports JSON schema / GBNF grammar constraints (`response_format` or `json_schema`).

---

## 3. Proposed Architecture (Built on Top of Existing Stack)

No new heavy infrastructure (like external vector DB servers) is required initially. Keep everything lightweight and self-contained on `cachyos-server`:

```text
[ Browser (Jinja2 + HTMX + Tailwind) ]
                 │  POST /api/chat
                 ▼
[ FastAPI Orchestrator (Existing Service) ]
   ├── Tool 1: search_okf_bundle(query)  ──► OKF Markdown Index (SQLite FTS5 / Ripgrep + YAML)
   ├── Tool 2: query_database(sql/intent) ─► Existing SQLite DB (Read-Only URI, WAL mode)
   ├── Router: Local LLM (Tool Calling)  ──► Strata / llama.cpp Server (Tesla P100 / GTX 1060)
   └── Output Adapter:
         ├── mode="markdown" ──► Stream clean Markdown + OKF citation chips
         └── mode="openui"   ──► Validate schema ──► Render OpenUI component (or fallback to Markdown)
```

### Key Additions to Existing FastAPI Service
1. **Configuration Layer (`.env` & `config.py`):**
   * `OKF_BUNDLE_PATH`: Path inside the container to the mounted OKF bundle (read-only `:ro`).
   * `SQLITE_DB_PATH`: Path inside the container to the SQLite database directory (opened in read-only mode `file:...?mode=ro` to prevent locking/corruption).
   * `LLM_API_BASE`: URL of the local `llama.cpp` / Strata Router Mode endpoint.
   * `LLM_MODEL_NAME`: Active model alias for tool calling & generation.
   * `ENABLE_OPENUI`: Boolean feature flag (`true` by default).
   * `MAX_TOOL_ITERATIONS`: Cap agentic tool loops (e.g., `3`) to prevent runaway latency on local hardware.

2. **Knowledge Retrieval Module (`rag_okf.py`):**
   * Maintain a lightweight **SQLite FTS5** (Full-Text Search) index or in-memory BM25 index built from `~/okf-knowledge/**/*.md`, storing file path, title, YAML `type` frontmatter, headings, and content chunks.
   * Expose a single clean tool: `search_okf_bundle(query: str, doc_type: str | None = None, limit: int = 5)` returning snippets + relative file paths for citations.

3. **Structured Data Lookup Module (`rag_db.py`):**
   * Open the SQLite database strictly in **read-only mode** with a query timeout (e.g., 5s) and row limit (e.g., `LIMIT 100`).
   * Expose two safe tools to the LLM:
     * `list_db_tables()`: Returns table names and column descriptions (or a concise pre-baked schema summary).
     * `run_readonly_sql(sql: str)`: Validates that the query is strictly a single `SELECT` statement (blocks `INSERT/UPDATE/DELETE/DROP/ALTER/ATTACH/PRAGMA`), executes it, and returns JSON rows + column headers.

4. **Adaptive Output Decision Policy (Markdown vs. OpenUI):**
   Instruct the Agentic RAG system prompt with explicit selection rules so the LLM decides *per turn* which format serves the user best:

   | Use **Markdown** (`format: "markdown"`) | Use **OpenUI Skill** (`format: "openui"`) |
   |---|---|
   | Simple factual Q&A ("What does doc X say?") | Multi-row database query results (more than 3 rows) |
   | Single-paragraph explanations or policy summaries | Side-by-side comparisons of ships, specs, or items |
   | Quick status checks or single-number answers | Executive dashboards, KPI cards, or progress summaries |
   | Conversational follow-ups or clarifications | Timelines, procurement milestones, or structured breakdowns |

5. **Validation & Graceful Fallback (`openui_adapter.py`):**
   * Wrap LLM responses expecting OpenUI markup in a Pydantic schema or parser check.
   * If validation fails, the JSON/UI tag is truncated, or the local model breaks schema: **log the error, strip broken tags, and transparently render the answer as clean Markdown** so the user never sees raw broken JSON or an error screen.

6. **Frontend Chat UI Integration (Existing Jinja2 + HTMX + Tailwind):**
   * Add a lightweight `/chat` route (or slide-over chat drawer on the existing dashboard).
   * Render Markdown responses cleanly with clickable source badges (e.g., `[OKF: index.md]`, `[DB: ships]`).
   * When `format == "openui"`, render the validated OpenUI component payload directly inside the chat message bubble.
   * Include a subtle mode badge (`Markdown` / `OpenUI`) and collapsible "Sources Used" accordion showing which tool calls ran and how long they took.

---

## 4. Docker Compose Updates (To Be Applied After Inspection)
* Mount the OKF bundle directory into the FastAPI container as read-only:
  ```yaml
  volumes:
    - ${HOST_OKF_PATH}:/data/okf:ro
    - ${HOST_DB_DIR}:/data/db:ro  # directory mount preserves WAL files
  ```
* Add the new environment variables (`OKF_BUNDLE_PATH=/data/okf`, `SQLITE_DB_PATH=/data/db/<name>.db`, `LLM_API_BASE=...`) to the FastAPI service block.

---

## 5. Step-by-Step Execution Instructions for the AI Agent
1. **Inspect:** Run read-only checks on `cachyos-server` to map the existing FastAPI app, Docker Compose, Nginx config, `~/okf-knowledge`, SQLite DB schema, and `llama.cpp`/Strata API. Present a brief summary of findings.
2. **Propose Config:** Confirm the exact `.env` values and volume mounts needed before editing.
3. **Implement:**
   * Add `config.py`, `rag_okf.py`, `rag_db.py`, `openui_adapter.py`, and the `/api/chat` FastAPI router.
   * Wire the system prompt with the **Markdown vs. OpenUI** decision policy and tool definitions.
   * Add the minimal HTMX/Tailwind chat interface reusing the existing layout base template.
4. **Verify:**
   * Test 1 (OKF only): Ask a question answered by the OKF bundle → confirm citation chip + **Markdown** output.
   * Test 2 (DB structured): Ask for a list/comparison of records from SQLite → confirm tool call + **OpenUI** output.
   * Test 3 (Hybrid): Ask a question combining an OKF document and a DB count/list → confirm both tools fire and render cleanly.
   * Test 4 (Fallback): Simulate malformed OpenUI output → confirm graceful fallback to Markdown.