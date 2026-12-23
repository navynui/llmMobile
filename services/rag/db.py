"""Hybrid Agentic RAG — structured DB lookup (Phase 3).

Two SQLite databases exposed to the agentic loop, both strictly read-only
(`file:...?mode=ro` URI):
  bench  -> llm_bench.db (models/test_runs/round_scores aggregates)
  cmms   -> fleet_prototype.db (ships/components/glin_factory_*/ilsit_* fleet data)

Public surface:
  list_db_tables(db)     -> concise schema summary per database
  run_readonly_sql(sql)  -> single-SELECT validator + executor (timeout, row cap)
"""
import json
import re
import sqlite3

from utils.common import CMMS_DB_PATH, RAG_DB_QUERY_TIMEOUT_SECONDS, RAG_DB_ROW_LIMIT
from utils.db_utils import DB_PATH

DB_REGISTRY = {
    "bench": {"path": DB_PATH, "desc": "Benchmark DB: models, test_runs, round_scores, model_hallucinations"},
    "cmms": {"path": CMMS_DB_PATH, "desc": "CMMS fleet DB: ships, components, glin_factory_*, ilsit_*"},
}

_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|REPLACE|VACUUM|TRIGGER|REINDEX)\b",
    re.IGNORECASE,
)


def _ro_conn(db: str) -> sqlite3.Connection:
    entry = DB_REGISTRY.get(db)
    if not entry:
        raise ValueError(f"unknown db '{db}' — choose one of {sorted(DB_REGISTRY)}")
    conn = sqlite3.connect(f"file:{entry['path']}?mode=ro", uri=True, timeout=RAG_DB_QUERY_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    return conn


def _validate_single_select(sql: str) -> str:
    cleaned = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.DOTALL).strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("empty SQL")
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise ValueError("only a single SELECT/WITH statement is allowed")
    if ";" in cleaned:
        raise ValueError("multiple statements are not allowed")
    if _FORBIDDEN.search(cleaned):
        raise ValueError("statement contains a forbidden keyword (write/DDL/admin only)")
    return cleaned


def list_db_tables(db: str) -> dict:
    """Table names + row counts for the named database."""
    conn = _ro_conn(db)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        out = {}
        for t in tables[:50]:
            try:
                n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            except sqlite3.Error:
                n = -1
            out[t] = n
        return {"db": db, "desc": DB_REGISTRY[db]["desc"], "tables": out}
    finally:
        conn.close()


def run_readonly_sql(db: str, sql: str) -> dict:
    """Execute a validated single SELECT; returns columns + rows (capped)."""
    safe = _validate_single_select(sql)
    conn = _ro_conn(db)
    try:
        cur = conn.execute(f"SELECT * FROM ({safe}) LIMIT {RAG_DB_ROW_LIMIT}")
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(r) for r in cur.fetchall()]
        return {"db": db, "columns": cols, "rows": rows, "row_count": len(rows),
                "truncated": len(rows) >= RAG_DB_ROW_LIMIT}
    except sqlite3.Error as e:
        return {"db": db, "error": str(e)}
    finally:
        conn.close()


if __name__ == "__main__":  # quick manual check
    for db in DB_REGISTRY:
        info = list_db_tables(db)
        print(f"{db}: {len(info['tables'])} tables")
    print(json.dumps(run_readonly_sql("cmms", "SELECT name FROM ships LIMIT 3"), indent=1)[:400])
    print(json.dumps(run_readonly_sql("bench", "SELECT model_id, avg_total_score FROM models LIMIT 3"))[:300])
    for bad in ["DELETE FROM ships", "SELECT 1; DROP TABLE ships", "PRAGMA journal_mode", "UPDATE models SET x=1"]:
        try:
            run_readonly_sql("cmms", bad)
            print(f"NOT BLOCKED: {bad}")
        except ValueError as e:
            print(f"blocked ok: {bad} -> {e}")