"""Hybrid Agentic RAG — OKF bundle retrieval (Phase 2).

Maintains a lightweight SQLite FTS5 index over the OKF knowledge bundle
(`OKF_BUNDLE_PATH/**/*.md`: YAML frontmatter + Markdown chunks). The index is
rebuilt lazily on first use and only when the bundle fingerprint changes
(newest file mtime + file count), so container restarts keep it fresh without
costing anything on steady state.

Public surface:
  ensure_okf_index()              -> build/refresh the FTS5 index (idempotent)
  search_okf_bundle(query, ...)   -> tool used by the agentic loop
"""
import os
import re
import sqlite3
import threading
import time

import yaml

from utils.common import OKF_BUNDLE_PATH

INDEX_PATH = os.environ.get("RAG_OKF_INDEX_PATH", "/tmp/rag_okf_index.db")
CHUNK_CHARS = 1500

_lock = threading.Lock()
_built_for: str | None = None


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


def _chunks(body: str) -> list[tuple[str, str]]:
    """Split markdown body into (heading, chunk) pieces of <= CHUNK_CHARS."""
    out: list[tuple[str, str]] = []
    heading = ""
    buf: list[str] = []
    size = 0
    for line in body.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m:
            if buf and size > CHUNK_CHARS * 0.4:
                out.append((heading, "\n".join(buf).strip()))
                buf, size = [], 0
            heading = m.group(2).strip()
        buf.append(line)
        size += len(line) + 1
    if buf:
        text = "\n".join(buf).strip()
        if text:
            out.append((heading, text))
    return [(h, c[:CHUNK_CHARS]) for h, c in out if c.strip()]


def _fingerprint() -> str:
    newest = 0.0
    count = 0
    for root, _dirs, files in os.walk(OKF_BUNDLE_PATH):
        for f in files:
            if f.endswith(".md"):
                count += 1
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, f)))
                except OSError:
                    pass
    return f"{count}:{newest:.0f}"


def _build() -> None:
    tmp = INDEX_PATH + ".building"
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    conn.execute("CREATE VIRTUAL TABLE okf USING fts5(path, title, type, heading, chunk, tokenize='porter unicode61')")
    rows = []
    for root, _dirs, files in os.walk(OKF_BUNDLE_PATH):
        for f in sorted(files):
            if not f.endswith(".md"):
                continue
            full = os.path.join(root, f)
            rel = os.path.relpath(full, OKF_BUNDLE_PATH)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    raw = fh.read()
            except OSError:
                continue
            meta, body = _frontmatter(raw)
            title = str(meta.get("title") or f[:-3])
            doc_type = str(meta.get("type") or "")
            for heading, chunk in _chunks(body):
                rows.append((rel, title, doc_type, heading, chunk))
    conn.executemany("INSERT INTO okf VALUES (?,?,?,?,?)", rows)
    conn.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
    conn.execute("INSERT INTO meta VALUES ('fingerprint', ?)", (_fingerprint(),))
    conn.commit()
    conn.close()
    os.replace(tmp, INDEX_PATH)


def ensure_okf_index() -> None:
    global _built_for
    with _lock:
        fp = _fingerprint()
        if _built_for == fp and os.path.exists(INDEX_PATH):
            return
        if not os.path.exists(INDEX_PATH):
            _build()
        else:
            conn = sqlite3.connect(INDEX_PATH)
            try:
                stored = conn.execute("SELECT v FROM meta WHERE k='fingerprint'").fetchone()[0]
            except sqlite3.Error:
                stored = None
            conn.close()
            if stored != fp:
                _build()
        _built_for = fp


_SAFE_WORD = re.compile(r"[A-Za-z0-9_]+")


def _fts_query(query: str) -> str:
    words = _SAFE_WORD.findall(query or "")
    return " OR ".join(words) if words else ""


def search_okf_bundle(query: str, doc_type: str | None = None, limit: int = 5) -> dict:
    """Search the OKF bundle. Returns {results: [{path, title, type, heading, snippet}]}.

    Snippets are FTS5-highlighted excerpts; `path` is relative to the bundle root and is used for
    citations like `[OKF: benchmarks/foo.md]`.
    """
    ensure_okf_index()
    expr = _fts_query(query)
    if not expr:
        return {"results": [], "note": "empty query"}
    limit = max(1, min(int(limit or 5), 20))
    conn = sqlite3.connect(INDEX_PATH)
    try:
        sql = ("SELECT path, title, type, heading, "
               "snippet(okf, 1, '[', ']', '…', 24) AS snip, bm25(okf) "
               "FROM okf WHERE okf MATCH ?")
        params: list = [expr]
        if doc_type:
            sql += " AND lower(type) LIKE ?"
            params.append(f"%{doc_type.strip().lower()}%")
        sql += " ORDER BY bm25(okf) LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    results = [
        {"path": r[0], "title": r[1], "type": r[2], "heading": r[3], "snippet": r[4]}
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
    print(f"index built/verified in {time.time()-t0:.2f}s -> {INDEX_PATH}")
    for q in ["benchmark Qwen", "vram strata", "idle watchdog"]:
        res = search_okf_bundle(q, limit=3)
        print(f"\nQ: {q}")
        for r in res["results"]:
            print(f"  - {r['path']} [{r['type']}] {r['title']} :: {r['heading']}")