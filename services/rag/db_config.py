"""Shared SQLite performance config for the RAG layer.

Every RAG connection (OKF index, Q&A cache, read-only bench/CMMS) gets these
PRAGMAs so concurrent chat requests never block and page cache stays in RAM.
Write paths serialize through `writer_lock`; read paths use read-only URIs
when the database file already exists.
"""
import os
import sqlite3
import threading

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA temp_store=MEMORY",
    "PRAGMA cache_size=-64000",     # 64MB page cache in RAM
    "PRAGMA mmap_size=268435456",   # 256MB memory-mapped I/O
    "PRAGMA busy_timeout=5000",
)

writer_lock = threading.Lock()


def apply_pragmas(conn: sqlite3.Connection) -> None:
    for p in PRAGMAS:
        try:
            conn.execute(p)
        except sqlite3.Error:
            pass  # e.g. read-only connection cannot change journal_mode


def open_write(path: str) -> sqlite3.Connection:
    """Tuned writable connection (indexer / Q&A cache writer)."""
    conn = sqlite3.connect(path, timeout=5)
    apply_pragmas(conn)
    return conn


def open_read(path: str) -> sqlite3.Connection:
    """Tuned connection; read-only URI once the file exists."""
    uri = f"file:{path}?mode=ro" if os.path.exists(path) else path
    conn = sqlite3.connect(uri, uri=os.path.exists(path), timeout=5)
    apply_pragmas(conn)
    return conn