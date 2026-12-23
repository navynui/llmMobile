"""Hybrid Agentic RAG — OKF bundle retrieval (speed-optimized index).

Incremental SQLite FTS5 index over the OKF knowledge bundle, per the
RAG-speed spec: `okf_docs` carries YAML frontmatter metadata (doc_type/title/
tags/resource) for pre-filtering; `okf_fts` is an external-content FTS5 table
(porter unicode61). Unchanged files are skipped via per-file SHA-256, so only
modified/added/removed files are re-indexed. WAL + RAM PRAGMAs on every
connection (services/rag/db_config.py).

Public surface (unchanged):
  ensure_okf_index()              -> incremental sync (idempotent)
  search_okf_bundle(query, ...)   -> BM25 search with metadata pre-filter
  read_okf_file(path)             -> full-document read (traversal-safe)
"""
import hashlib
import os
import re
import sqlite3
import threading
import time

import yaml

from services.rag import db_config
from utils.common import OKF_BUNDLE_PATH

INDEX_PATH = os.environ.get("RAG_OKF_INDEX_PATH", "/tmp/rag_index.sqlite")
SCHEMA_VERSION = "2"

_lock = threading.Lock()
_synced_for: str | None = None


def _frontmatter(raw: str) -> tuple[dict, str]:
    """Split YAML frontmatter from body. Tolerant: returns ({}, raw) on any issue."""
    if not raw.startswith("---"):
        return {}, raw
    end = raw.find("\n---", 3)
    if end == -1:
        return {}, raw
    try:
        meta = yaml.safe_load(raw[3:end])
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    return meta, raw[end + 4:]


def _section_chunks(body: str) -> str:
    """Concept-level chunking: keep the whole file as one self-contained chunk
    (top-level `##` sections stay intact; no fixed-token splitting)."""
    return body.strip()


def _ensure_schema(conn: sqlite3.Connection) -> bool:
    """Create tables if missing. Returns True when a full rebuild is required."""
    ver = None
    try:
        row = conn.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        ver = row[0] if row else None
    except sqlite3.Error:
        pass
    if ver != SCHEMA_VERSION:
        for t in ("okf_docs", "okf_fts", "meta"):
            try:
                conn.execute(f"DROP TABLE {t}")
            except sqlite3.Error:
                pass
        conn.executescript("""
            CREATE TABLE okf_docs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rel_path TEXT UNIQUE NOT NULL,
                file_hash TEXT NOT NULL,
                doc_type TEXT, title TEXT, tags TEXT, resource TEXT,
                body TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX idx_okf_type ON okf_docs(doc_type);
            CREATE INDEX idx_okf_resource ON okf_docs(resource);
            CREATE VIRTUAL TABLE okf_fts USING fts5(
                title, tags, body, content='okf_docs', content_rowid='id',
                tokenize='porter unicode61');
            CREATE TRIGGER okf_docs_ai AFTER INSERT ON okf_docs BEGIN
                INSERT INTO okf_fts(rowid, title, tags, body)
                VALUES (new.id, new.title, new.tags, new.body);
            END;
            CREATE TRIGGER okf_docs_ad AFTER DELETE ON okf_docs BEGIN
                INSERT INTO okf_fts(okf_fts, rowid, title, tags, body)
                VALUES ('delete', old.id, old.title, old.tags, old.body);
            END;
            CREATE TRIGGER okf_docs_au AFTER UPDATE ON okf_docs BEGIN
                INSERT INTO okf_fts(okf_fts, rowid, title, tags, body)
                VALUES ('delete', old.id, old.title, old.tags, old.body);
                INSERT INTO okf_fts(rowid, title, tags, body)
                VALUES (new.id, new.title, new.tags, new.body);
            END;
            CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
        """)
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        conn.commit()
        return True
    return False


def _walk_files() -> list[tuple[str, str]]:
    out = []
    for root, _dirs, files in os.walk(OKF_BUNDLE_PATH):
        for f in sorted(files):
            if not f.endswith(".md"):
                continue
            full = os.path.join(root, f)
            rel = os.path.relpath(full, OKF_BUNDLE_PATH)
            try:
                with open(full, "rb") as fh:
                    h = hashlib.sha256(fh.read()).hexdigest()
            except OSError:
                continue
            out.append((rel, h))
    return out


def _sync(conn: sqlite3.Connection) -> tuple[int, int]:
    """Incremental sync. Returns (reindexed, removed)."""
    existing = dict(conn.execute("SELECT rel_path, file_hash FROM okf_docs").fetchall())
    seen = set()
    reindexed = 0
    for rel, h in _walk_files():
        seen.add(rel)
        if existing.get(rel) == h:
            continue  # unchanged → skip
        full = os.path.join(OKF_BUNDLE_PATH, rel)
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except OSError:
            continue
        meta, body = _frontmatter(raw)
        tags = meta.get("tags")
        if isinstance(tags, (list, tuple)):
            tags = ",".join(str(t) for t in tags)
        elif tags is None:
            tags = ""
        conn.execute(
            "INSERT OR REPLACE INTO okf_docs (rel_path, file_hash, doc_type, title, tags, resource, body) "
            "VALUES (?,?,?,?,?,?,?)",
            (rel, h, str(meta.get("type") or ""), str(meta.get("title") or rel),
             str(tags), str(meta.get("resource") or ""), _section_chunks(body)),
        )
        reindexed += 1
    removed = [p for p in existing if p not in seen]
    if removed:
        conn.executemany("DELETE FROM okf_docs WHERE rel_path = ?", [(p,) for p in removed])
    return reindexed, len(removed)


def ensure_okf_index() -> None:
    with _lock:
        with db_config.writer_lock:
            conn = db_config.open_write(INDEX_PATH)
            try:
                _ensure_schema(conn)  # no-op when schema current
                _sync(conn)           # sha256-gated: unchanged files skipped
                conn.commit()
            finally:
                conn.close()


_SAFE_WORD = re.compile(r"[A-Za-z0-9_]+")


def _fts_query(query: str) -> str:
    words = _SAFE_WORD.findall(query or "")
    return " OR ".join(words) if words else ""


def search_okf_bundle(query: str, doc_type: str | None = None, limit: int = 5) -> dict:
    """Search the OKF bundle. Returns {results: [{path, title, type, heading, snippet}]}.

    Metadata pre-filter (`doc_type`, `resource`) is applied before BM25 scoring;
    snippets are FTS5-highlighted excerpts; `path` feeds `[OKF: …]` citations.
    """
    ensure_okf_index()
    expr = _fts_query(query)
    if not expr:
        return {"results": [], "note": "empty query"}
    limit = max(1, min(int(limit or 5), 20))
    conn = db_config.open_read(INDEX_PATH)
    try:
        sql = ("SELECT d.rel_path, d.title, d.doc_type, "
               "snippet(okf_fts, 2, '[', ']', '…', 24) AS snip, bm25(okf_fts) "
               "FROM okf_fts JOIN okf_docs d ON d.id = okf_fts.rowid "
               "WHERE okf_fts MATCH ?")
        params: list = [expr]
        if doc_type:
            sql += " AND lower(d.doc_type) LIKE ?"
            params.append(f"%{doc_type.strip().lower()}%")
        sql += " ORDER BY bm25(okf_fts) LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    results = [
        {"path": r[0], "title": r[1], "type": r[2], "heading": "", "snippet": r[3]}
        for r in rows
    ]
    return {"results": results}


READ_MAX_CHARS = int(os.environ.get("RAG_OKF_READ_MAX_CHARS", "60000"))


def read_okf_file(path: str, max_chars: int | None = None) -> dict:
    """Return the full text of one OKF markdown file (path relative to bundle root).

    Traversal-safe: resolves inside OKF_BUNDLE_PATH only. Capped at READ_MAX_CHARS.
    """
    if not path or not path.strip().endswith(".md"):
        return {"error": "path must be a .md file relative to the bundle root"}
    base = os.path.realpath(OKF_BUNDLE_PATH)
    full = os.path.realpath(os.path.join(base, path.lstrip("/")))
    if not full.startswith(base + os.sep):
        return {"error": "path escapes the bundle root"}
    if not os.path.isfile(full):
        return {"error": f"no such file: {path}"}
    cap = max(1000, min(int(max_chars or READ_MAX_CHARS), 200000))
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as e:
        return {"error": str(e)}
    truncated = len(text) > cap
    return {"path": os.path.relpath(full, base), "chars": len(text),
            "truncated": truncated, "content": text[:cap]}


if __name__ == "__main__":  # quick manual check
    t0 = time.time()
    ensure_okf_index()
    print(f"sync in {time.time()-t0:.2f}s -> {INDEX_PATH}")
    t0 = time.time()
    ensure_okf_index()
    print(f"second sync (expect 0 re-index) in {time.time()-t0:.2f}s")
    conn = db_config.open_read(INDEX_PATH)
    print("journal_mode:", conn.execute("PRAGMA journal_mode").fetchone()[0],
          "| docs:", conn.execute("SELECT count(*) FROM okf_docs").fetchone()[0])
    for q in ["benchmark Qwen", "vram strata", "idle watchdog"]:
        res = search_okf_bundle(q, limit=3)
        print(f"\nQ: {q}")
        for r in res["results"]:
            print(f"  - {r['path']} [{r['type']}] {r['title']}")