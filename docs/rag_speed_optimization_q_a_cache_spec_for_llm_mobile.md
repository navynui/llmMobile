# Spec: RAG Speed Optimization & Q&A Cache for `llm-mobile`

## 1. Objective
Optimize the existing Hybrid Agentic RAG pipeline in **`llm-mobile`** (Python/FastAPI + Lit frontend + local `llama.cpp` / Strata) to drastically reduce retrieval and LLM generation latency by:
1. Indexing the **OKF bundle (`~/okf-knowledge`)** into **SQLite FTS5** (with optional `sqlite-vec` for semantic search) and eliminating raw disk crawling.
2. Pre-filtering via indexed OKF YAML metadata (`type`, `tags`, `resource`) and deterministic `index.md` / `okf.yaml` routing.
3. Applying SQLite WAL & RAM caching `PRAGMA` tuning with separate read-only and background write connections.
4. Adding a **Frequent Q&A Cache** table in SQLite so repeated or near-identical questions return instantly—**preserving the cached OpenUI/Markdown payload**—without invoking the local LLM.

---

## 2. Phase 1: Agent Inspection (Read-Only First)
Before modifying files, inspect the existing `llm-mobile` repo and report:
* Current OKF retrieval implementation (disk crawling vs. existing index).
* Current SQLite connection setup and file path(s) (confirming WAL mode and read/write mounts).
* Whether `sqlite-vec` is available in the Python environment or if FTS5-only + normalized text hashing is preferred for phase 1.
* Current chat request flow in the FastAPI router (where the LLM call happens and where OpenUI/Markdown responses are assembled).

---

## 3. SQLite Performance Tuning (`db_config.py`)
Apply these `PRAGMA` settings on **every** database connection for the index and Q&A cache database (`rag_index.sqlite`):

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA temp_store = MEMORY;
PRAGMA cache_size = -64000;   -- 64MB page cache in RAM
PRAGMA mmap_size = 268435456; -- 256MB memory-mapped I/O (adjust to available RAM)
PRAGMA busy_timeout = 5000;
```

* **Connection Separation:**
  * **Read path (`/api/chat`):** Open `rag_index.sqlite` using a dedicated read-only URI (`file:rag_index.sqlite?mode=ro`) so concurrent chat requests never block.
  * **Write path (Indexer / Q&A Cache updater):** Use a serialized background writer (or single async queue / `threading.Lock`) to update the index when `.md` files change and to write/increment Q&A cache entries.

---

## 4. OKF Indexing & Retrieval (`rag_okf_index.py`)
Replace per-query filesystem traversal with an incremental SQLite index:

### Schema
```sql
-- Standard indexed table for YAML metadata pre-filtering
CREATE TABLE IF NOT EXISTS okf_docs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    rel_path    TEXT UNIQUE NOT NULL,
    file_hash   TEXT NOT NULL,          -- SHA-256 to skip unchanged files
    doc_type    TEXT,                   -- YAML frontmatter: type
    title       TEXT,                   -- YAML frontmatter: title
    tags        TEXT,                   -- JSON array or comma-separated
    resource    TEXT,                   -- YAML frontmatter: resource
    body        TEXT NOT NULL,          -- Whole file or ## section chunk
    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_okf_type ON okf_docs(doc_type);
CREATE INDEX IF NOT EXISTS idx_okf_resource ON okf_docs(resource);

-- FTS5 Virtual Table for instant BM25 keyword search
CREATE VIRTUAL TABLE IF NOT EXISTS okf_fts USING fts5(
    title, tags, body,
    content='okf_docs',
    content_rowid='id',
    tokenize='porter unicode61'
);
```
*(Optional)* If `sqlite-vec` is installed, add a `vec0` virtual table storing compact **int8/binary** or **384/768-dim** embeddings keyed by `okf_docs.id`.

### Optimization Rules
* **Concept-level chunking:** Treat each OKF `.md` file (or top-level `##` section) as one self-contained chunk. Do **not** run arbitrary fixed-token splitting.
* **Incremental sync:** Compute `sha256` per `.md` file on startup or via a lightweight background watcher / Git post-merge hook. Only re-index modified files.
* **Pre-filtering & deterministic routing:**
  * Check `index.md` / `okf.yaml` metadata first for direct concept lookups.
  * When searching, apply `WHERE doc_type = ?` (or `resource = ?`) **before** scoring with FTS5 BM25 or `sqlite-vec`.

---

## 5. Frequent Q&A Cache (`qa_cache.py`)
Save verified, frequently asked questions and their rendered answers (Markdown **or** OpenUI JSON) in the same `rag_index.sqlite` file for sub-50ms retrieval.

### Schema
```sql
CREATE TABLE IF NOT EXISTS qa_cache (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    query_raw       TEXT NOT NULL,
    query_norm      TEXT UNIQUE NOT NULL, -- lowercased, trimmed, punctuation-stripped
    format          TEXT NOT NULL,        -- 'markdown' | 'openui'
    response_body   TEXT NOT NULL,        -- Markdown string or validated OpenUI JSON
    tool_calls_json TEXT,                 -- Saved tool pills for UI transparency
    source_paths    TEXT,                 -- JSON array of OKF rel_paths / DB tables used
    okf_snapshot    TEXT,                 -- Combined hash of source files (for invalidation)
    hit_count       INTEGER DEFAULT 1,
    last_hit_at     TEXT DEFAULT CURRENT_TIMESTAMP,
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP
);

-- FTS5 index for fuzzy/near-match Q&A lookup
CREATE VIRTUAL TABLE IF NOT EXISTS qa_cache_fts USING fts5(
    query_norm,
    content='qa_cache',
    content_rowid='id'
);
```

### Lookup & Invalidation Flow
1. **Normalize query:** Lowercase, collapse whitespace, strip trailing punctuation (`"What is X?"` → `"what is x"`).
2. **Tier 1 — Exact Match:** `SELECT ... FROM qa_cache WHERE query_norm = ?`.
3. **Tier 2 — Near Match (FTS5 or `sqlite-vec`):** If no exact match, run BM25/vector match against `qa_cache_fts` (require a high confidence threshold, e.g., cosine similarity ≥ `0.92` if using embeddings, or exact key-term overlap).
4. **Freshness / Invalidation Check:**
   * If `okf_snapshot` no longer matches the current `file_hash` of any referenced OKF file in `okf_docs`, **invalidate** the cached row and re-run RAG.
   * For live SQLite DB queries that change frequently, either bypass the cache via a short TTL (e.g., `10–60 min`) or let the user click a **"Refresh"** button in the UI.
5. **Cache Write Policy:** Only store responses when:
   * OpenUI validation succeeded (never cache broken/fallback responses).
   * The tool call returned non-empty data without errors.
   * No sensitive/user-specific transient query flags are set.

---

## 6. FastAPI & Lit Frontend Integration
* **Request Pipeline (`/api/chat`):**
  1. Check `qa_cache` (unless `bypass_cache: true` is sent).
  2. On **Cache Hit:** Increment `hit_count` asynchronously, return saved `format`, `response_body`, `tool_calls_json`, and metadata `"cached": true, "latency_ms": <ms>`.
  3. On **Cache Miss:** Run FTS5/pre-filtered OKF lookup + SQLite query → call local `llama.cpp` → validate OpenUI/Markdown → return response → write to `qa_cache` in a background task.
* **Lit UI Indicator:**
  * Show a subtle badge (e.g., `Cached • 12ms`) next to the `OpenUI` / `Markdown` badge on cache hits.
  * Add a tiny **"Regenerate / Bypass Cache"** icon button on the message bubble that re-sends the prompt with `bypass_cache: true` to force a fresh LLM + RAG lookup and overwrite the cached entry.

---

## 7. Verification Checklist
1. **Indexer:** Run the incremental indexer on `~/okf-knowledge`; verify unchanged files are skipped on the second run via `file_hash`.
2. **PRAGMAs:** Confirm `PRAGMA journal_mode;` returns `wal` and concurrent read requests do not trigger `database is locked`.
3. **Cache Hit:** Ask `"Can you show me components in llm-mobile?"` twice:
   * 1st run: misses cache, runs RAG + LLM, saves OpenUI JSON to `qa_cache`.
   * 2nd run: hits cache, renders identical OpenUI UI in `< 50ms`, increments `hit_count`, shows `Cached` badge.
4. **Invalidation:** Edit one referenced `.md` file in `~/okf-knowledge` and re-index; confirm the next identical question invalidates the stale cache entry and regenerates.
5. **Bypass:** Click the **Regenerate** button and verify `bypass_cache: true` forces a fresh LLM call and updates the cache.