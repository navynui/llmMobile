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

## Phase 3 — OKF Indexing & Retrieval ✅ (in `services/rag/okf.py`, new `/tmp/rag_index.sqlite`)
- [x] Schema per spec: `okf_docs` (+doc_type/resource indexes) + content-synced FTS5 with delete/update triggers.
- [x] Concept-level chunking: whole file as one chunk (rel_path UNIQUE); no fixed-token split.
- [x] Incremental sync via sha256: first run 0.88s, second run 0.02s with 0 re-indexes; removals handled.
- [x] Pre-filter `doc_type` before BM25 (resource column indexed for future use).

## Phase 4 — Frequent Q&A Cache (`qa_cache.py`) ⬜
- [ ] Schema per spec: query_norm UNIQUE, format, response_body, tool_calls_json, source_paths, okf_snapshot, hit_count/last_hit_at + `qa_cache_fts`.
- [ ] Normalization: lowercase, collapse whitespace, strip trailing punctuation.
- [ ] Lookup tiers: exact → near-match (BM25 / vec ≥ 0.92 or key-term overlap).
- [ ] Invalidation: okf_snapshot vs current file_hash; TTL bypass for live DB queries.
- [ ] Write policy: only cache validated OpenUI / non-empty tool results / non-sensitive queries.

## Phase 5 — FastAPI & Lit Integration ⬜
- [ ] Pipeline: cache check before LLM (respect `bypass_cache`); hit → increment hit_count async, return saved payload + `cached:true, latency_ms`; miss → RAG → validate → background cache write.
- [ ] Frontend: `Cached • 12ms` badge next to format badge; per-bubble Regenerate/Bypass button re-sends with `bypass_cache: true` and overwrites entry.

## Phase 6 — Verification ⬜
- [ ] Indexer: second run skips unchanged files (file_hash).
- [ ] PRAGMAs: `journal_mode` = wal; no `database is locked` under concurrency.
- [ ] Cache hit: same question twice → 2nd < 50ms, identical render, hit_count++, Cached badge.
- [ ] Invalidation: edit referenced .md → stale entry invalidated, regenerated.
- [ ] Bypass: Regenerate forces fresh LLM call + cache overwrite.