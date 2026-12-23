# TODO: Hybrid Agentic RAG + Adaptive OpenUI (Chat Tab)

Spec: `hybrid_agentic_rag_adaptive_openui_specification.md`. All decisions resolved — ready to implement.

**Decisions:**
- Target: llmMobile Chat tab, gated by an enable toggle next to the existing 🛠️ Tools toggle.
- Databases (both mounted read-only): `llm_bench.db` (`/home/nui/llmaCPP/`) + CMMS fleet DB (`/home/nui/dev/cmms/fleet_prototype.db`, tables: ships/components/glin_factory_*/ilsit_*).
- Compose edit + rebuild of `llm-mobile` approved.

---

## Phase 1 — Config Layer ✅
- [x] Env vars + fallbacks in `utils/common.py`: `OKF_BUNDLE_PATH`, `CMMS_DB_PATH`, `ENABLE_RAG=1`, `RAG_MAX_TOOL_ITERATIONS=3`, `RAG_DB_QUERY_TIMEOUT_SECONDS=5`, `RAG_DB_ROW_LIMIT=100`.

## Phase 2 — OKF Retrieval (`services/rag/okf.py`) ✅
- [x] SQLite FTS5 index over `**/*.md` (path, title, frontmatter `type`, heading, 1.5K-char chunks); lazy rebuild gated by fingerprint (mtime+count). 1274 files indexed in 0.8s.
- [x] Tool: `search_okf_bundle(query, doc_type=None, limit=5)` → bm25-ranked snippets + relative paths for citations.

## Phase 3 — DB Lookup (`services/rag/db.py`) ✅
- [x] Both DBs registered read-only (`file:...?mode=ro`, 5s timeout, LIMIT 100 cap): `bench` (llm_bench.db) + `cmms` (fleet_prototype.db, 21 tables).
- [x] Tools: `list_db_tables(db)` (tables + row counts) and `run_readonly_sql(db, sql)` — single SELECT/WITH only; write/DDL/admin keywords blocked (verified).

## Phase 4 — Agentic RAG Loop ✅
- [x] `RAG_TOOL_DEFINITIONS` + `RAG_SYSTEM_PROMPT` (format policy) in registry.py; dispatch for all 3 tools in executor.py.
- [x] `chat_with_tools()`: strips RAG tools when `ENABLE_RAG=0`, injects policy system prompt when RAG active, caps iterations at `RAG_MAX_TOOL_ITERATIONS=3` for RAG turns. All 51 tests pass.

## Phase 5 — Output Adapter (`services/rag/openui.py`) ✅
- [x] Recursive node validator (type/props/children, depth-capped); broken JSON, bad schema, unterminated fence → log + strip + Markdown fallback. Covered by `tests/test_rag.py` (57 tests total).

## Phase 6 — Frontend (Lit) ✅
- [x] 📚 RAG toggle next to 🛠️ Tools (same pattern, default OFF); `ragEnabled` reactive prop; tool defs mirrored in `_tools.js`; union attached per-toggle in `_api.js`; new tool icons in the tool-calls bar.
- [x] `_formatting.js`: ```ui blocks validated/rendered as component cards (tables + kv props), broken ones stripped silently; `[OKF: …]` / `[DB: …]` citation chips. `npm run build` passes.

## Phase 7 — Compose & Deploy ✅
- [x] Mounts added (`/data/okf:ro`, `/data/cmms:ro`), cache bumped v15→v16, image rebuilt, container redeployed. Verified: mounts resolve in-container, served bundle hash matches build.

## Phase 8 — Verification (spec §5.4) ✅
- [x] T1 OKF-only → Markdown + bundle citations (Strata e2e). T2 CMMS list → SQL tools fire, converged answer. T3 Hybrid → both sources cited `[DB: models, test_runs]`. T4 Malformed OpenUI → Markdown fallback (unit tests).
- Tuning done during verification: `RAG_MAX_TOOL_ITERATIONS` 3→5; iteration exhaustion now streams a final answer from gathered tool results (with "tools finished" hint) instead of erroring.

## Phase 9 (post-deploy addendum) ✅
- [x] `read_okf_file(path)` tool: full-document reads (60K-char cap, traversal-safe), exempt from the 4096 truncation; iteration cap 7; exhaustion streams a plain-text digest so no tool syntax leaks. E2E: model summarized readme.md from body text.
- [x] Template renders only user/assistant messages (raw tool JSON no longer leaks into chat).

---
*Previous TODO (Strata benchmark support) completed and wiped — see git history.*