# TODO: RAG Speed Optimization & Q&A Cache

Spec: `rag_speed_optimization_q_a_cache_spec_for_llm_mobile.md`. Previous TODO (Hybrid Agentic RAG + OpenUI) completed and wiped — see git history.

---

## Phase 1 — Agent Inspection (read-only first) ✅
- [x] Existing FTS5 index in `services/rag/okf.py` (char-chunking + mtime fingerprint) — upgraded, not from scratch.
- [x] Read-only URIs for bench/CMMS confirmed; no WAL tuning yet (added).
- [x] `sqlite-vec` NOT installed → FTS5-only + normalized-text hashing for phase 1.
- [x] Cache points: check before tool loop, write after final text in `chat_with_tools`.

## Phase 2 — SQLite Tuning (`db_config.py`) ✅
- [x] `services/rag/db_config.py`: all PRAGMAs on every connection; verified `journal_mode=wal`.
- [x] Separation: `open_read()` (ro URI when file exists) / `open_write()` under `writer_lock`.

## Phase 3 — OKF Indexing & Retrieval ✅ (in `services/rag/okf.py`; persistent `/data/rag/rag_index.sqlite` volume)
- [x] Schema per spec: `okf_docs` (+doc_type/resource indexes) + content-synced FTS5 with delete/update triggers.
- [x] Concept-level chunking: whole file as one chunk (rel_path UNIQUE); no fixed-token split.
- [x] Incremental sync via sha256: first run 0.88s, second run 0.02s with 0 re-indexes; removals handled.
- [x] Pre-filter `doc_type` before BM25 (resource column indexed for future use).

## Phase 4 — Frequent Q&A Cache (`qa_cache.py`) ✅
- [x] Schema per spec in the same SQLite file (+ FTS with delete/update triggers).
- [x] Normalization + Tier 1 exact / Tier 2 near-match (Jaccard ≥ 0.70, ≥ 3 shared terms).
- [x] Invalidation: sha256 snapshot of referenced files (unit-tested); TTL (600s) for DB-backed answers.
- [x] Write policy: valid non-empty answers only; format from `parse_ui_response`; sources tracked from tool results.

## Phase 5 — FastAPI & Lit Integration ✅
- [x] `chat_with_tools`: lookup before tool loop (RAG turns only); hit replays saved text as deltas + `{"cached": true}` marker; miss tees streamed text → `qa_cache.store`.
- [x] Frontend: ⚡ Cached pill + ↻ Regenerate button (sets `bypass_cache: true`, overwrites entry). Cache v24.

## Phase 6 — Verification ✅
- [x] Indexer: second sync 0.02s, 0 re-indexes (sha256-gated).
- [x] PRAGMAs: `journal_mode=wal` confirmed; writer lock serializes updates.
- [x] Cache hit: same question twice → 2nd in **16ms** with cached marker + identical payload.
- [x] Invalidation: unit test edits source file → stale entry misses.
- [x] Bypass: `bypass_cache: true` → fresh 75s LLM run, no cache marker.