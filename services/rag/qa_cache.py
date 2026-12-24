"""Frequent Q&A Cache — sub-50ms replies for repeated/near-identical RAG questions.

Lives in the same SQLite file as the OKF index (/tmp/rag_index.sqlite). Lookup
tiers: exact query_norm match, then FTS5 near-match (key-term overlap threshold).
Invalidation: okf_snapshot hashes of referenced source files must still match.
Write policy: only validated, non-empty, error-free answers are cached; DB-backed
answers expire via TTL (RAG_QA_DB_TTL_SECONDS, default 600).
"""
import hashlib
import json
import os
import re
import sqlite3
import time

from services.rag import db_config
from services.rag.okf import INDEX_PATH, OKF_BUNDLE_PATH

QA_DB_TTL_SECONDS = int(os.environ.get("RAG_QA_DB_TTL_SECONDS", "600"))
NEAR_MATCH_MIN_SHARED = 3   # key terms shared for tier-2 fuzzy hits
NEAR_MATCH_MIN_JACCARD = 0.70


def _ensure(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS qa_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query_raw TEXT NOT NULL,
            query_norm TEXT UNIQUE NOT NULL,
            format TEXT NOT NULL,
            response_body TEXT NOT NULL,
            tool_calls_json TEXT,
            source_paths TEXT,
            okf_snapshot TEXT,
            hit_count INTEGER DEFAULT 1,
            last_hit_at TEXT DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS qa_cache_fts USING fts5(
            query_norm, content='qa_cache', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS qa_ai AFTER INSERT ON qa_cache BEGIN
            INSERT INTO qa_cache_fts(rowid, query_norm) VALUES (new.id, new.query_norm);
        END;
        CREATE TRIGGER IF NOT EXISTS qa_ad AFTER DELETE ON qa_cache BEGIN
            INSERT INTO qa_cache_fts(qa_cache_fts, rowid, query_norm)
            VALUES ('delete', old.id, old.query_norm);
        END;
        CREATE TRIGGER IF NOT EXISTS qa_au AFTER UPDATE OF response_body ON qa_cache BEGIN
            INSERT INTO qa_cache_fts(qa_cache_fts, rowid, query_norm)
            VALUES ('delete', old.id, old.query_norm);
            INSERT INTO qa_cache_fts(rowid, query_norm) VALUES (new.id, new.query_norm);
        END;
    """)
    conn.commit()


def normalize_query(q: str) -> str:
    q = (q or "").lower().strip()
    q = re.sub(r"[^\w\s]", " ", q)
    return re.sub(r"\s+", " ", q).strip()


def _file_snapshot(paths: list[str]) -> str:
    h = hashlib.sha256()
    for p in sorted(set(paths)):
        try:
            with open(os.path.join(OKF_BUNDLE_PATH, p), "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
        except OSError:
            h.update(b"missing:" + p.encode())
    return h.hexdigest()


def lookup(query: str, bypass: bool = False) -> dict | None:
    """Tier 1 exact, Tier 2 near-match. Returns the cached row dict or None."""
    if bypass:
        return None
    norm = normalize_query(query)
    if not norm:
        return None
    conn = db_config.open_write(INDEX_PATH)  # hit_count increment is a write
    try:
        cols = ("id", "query_norm", "response_body", "format", "tool_calls_json",
                "source_paths", "okf_snapshot", "hit_count")
        try:
            row = conn.execute(
                f"SELECT {', '.join(cols)} FROM qa_cache WHERE query_norm = ?", (norm,)).fetchone()
        except sqlite3.Error:
            return None  # schema not created yet → miss
        if row is None:
            terms = _fts_terms(norm)
            if len(terms) >= NEAR_MATCH_MIN_SHARED:
                expr = " OR ".join(terms)
                near = conn.execute(
                    f"SELECT c.{', c.'.join(cols[1:])} FROM qa_cache_fts f "
                    "JOIN qa_cache c ON c.id = f.rowid "
                    "WHERE qa_cache_fts MATCH ? ORDER BY bm25(qa_cache_fts) LIMIT 1", (expr,)).fetchone()
                if near is not None:
                    cached_terms = set(near[0].split())
                    new_terms = set(norm.split())
                    shared = cached_terms & new_terms
                    union = cached_terms | new_terms
                    if len(shared) >= NEAR_MATCH_MIN_SHARED and len(shared) / max(1, len(union)) >= NEAR_MATCH_MIN_JACCARD:
                        row = (near[0],) + tuple(near[1:])
        if row is None:
            return None
        row = dict(zip(cols, row))
        # invalidation: referenced OKF files changed?
        try:
            paths = json.loads(row["source_paths"] or "[]")
        except (json.JSONDecodeError, TypeError):
            paths = []
        if row["okf_snapshot"] and isinstance(paths, list) \
                and row["okf_snapshot"] != _file_snapshot([str(p) for p in paths]):
            return None
        # TTL for DB-backed answers
        if row["tool_calls_json"] and "run_readonly_sql" in row["tool_calls_json"]:
            age = _age_seconds(conn, row["id"])
            if age is not None and age > QA_DB_TTL_SECONDS:
                return None
        conn.execute("UPDATE qa_cache SET hit_count = hit_count + 1, last_hit_at = CURRENT_TIMESTAMP WHERE id = ?",
                     (row["id"],))
        conn.commit()
        row["hit_count"] += 1
        return row
    finally:
        conn.close()


def _fts_terms(norm: str) -> list[str]:
    words = [w for w in norm.split() if len(w) > 2]
    return words[:8]


def _age_seconds(conn: sqlite3.Connection, row_id: int):
    row = conn.execute("SELECT (julianday('now') - julianday(created_at)) * 86400 FROM qa_cache WHERE id = ?",
                       (row_id,)).fetchone()
    return row[0] if row else None


def store(query: str, format_: str, response_body: str, tool_calls_json: str | None,
          source_paths: list[str]) -> None:
    """Write/overwrite a cache entry under the writer lock. Only call for valid answers."""
    norm = normalize_query(query)
    if not norm or not response_body.strip():
        return
    with db_config.writer_lock:
        conn = db_config.open_write(INDEX_PATH)
        try:
            _ensure(conn)
            conn.execute(
                "INSERT OR REPLACE INTO qa_cache (query_raw, query_norm, format, response_body, "
                "tool_calls_json, source_paths, okf_snapshot) VALUES (?,?,?,?,?,?,?)",
                (query[:500], norm, format_, response_body, tool_calls_json,
                 json.dumps(source_paths), _file_snapshot(source_paths)))
            conn.commit()
        finally:
            conn.close()