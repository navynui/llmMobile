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

_FTS_RESERVED = {"and", "or", "not", "near"}
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")

_EN_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "of", "to", "in", "on", "at", "for", "with", "from", "by", "as", "about",
    "and", "or", "but", "if", "so", "do", "does", "did", "can", "could",
    "will", "would", "shall", "should", "may", "might", "me", "my", "you",
    "your", "we", "our", "i", "please", "pls",
}

_GREETING_EXACT = {
    "hi", "hello", "hey", "yo", "sup", "bye", "goodbye", "thanks",
    "thank you", "thx", "ty",
    "สวัสดี", "สวัสดีครับ", "สวัสดีค่ะ", "หวัดดี", "ขอบคุณ",
    "ขอบคุณครับ", "ขอบคุณค่ะ", "บาย",
}

_AFFIRMATIVE_EXACT = {
    "ok", "okay", "k", "yes", "yep", "yeah", "yup", "sure",
    "go ahead", "do it", "proceed", "continue", "next", "please do",
    "yes please", "confirm", "approve", "approved", "same", "again",
    "more", "tell me more", "expand", "details", "elaborate",
    "why", "how", "no", "skip", "nope", "cancel",
    "sounds good", "great", "cool", "nice", "alright", "fine", "got it",
    "โอเค", "เค", "ครับ", "ค่ะ", "คะ", "จ้า", "จ้ะ", "ได้", "ได้เลย",
    "ตกลง", "ต่อเลย", "เอาเลย", "จัดไป", "ทำต่อ", "ใช่", "ใช่ครับ", "ใช่ค่ะ",
    "ไม่", "ไม่ใช่", "ไม่ต้อง", "ขอรายละเอียดเพิ่ม", "รายละเอียดเพิ่ม", "เพิ่มเติม",
    "เล่าต่อ", "อธิบายเพิ่ม", "เหมือนกัน", "แบบเดิม", "อันเดิม",
    "ข้อแรก", "ข้อสอง", "อันแรก", "อันที่สอง", "ทำไม", "ยังไง", "แล้วยังไง",
    "เอาแบบนั้น", "ตามนั้น", "ขออันนั้น", "พล็อตให้หน่อย", "ทำกราฟให้หน่อย",
    "สร้างกราฟเลย",
}

_EN_LEADING_CONT_RE = re.compile(
    r"^(?:yes|yeah|yep|yup|ok|okay|sure|alright|go ahead|please do|"
    r"tell me more|more about|dig into|same for|show the same|"
    r"make it|do that|try again|elaborate|expand on|continue with|"
    r"what about|how about)\b"
)

_TH_LEADING_CONT_RE = re.compile(
    r"^(?:โอเค|ตกลง|ได้เลย|ได้ครับ|ได้ค่ะ|ใช่ครับ|ใช่ค่ะ|ใช่|"
    r"ต่อเลย|เอาเลย|จัดไป|ทำต่อ|เล่าต่อ|ขอรายละเอียดเพิ่ม|อธิบายเพิ่ม|"
    r"เพิ่มเติม|เหมือนเดิม|แบบเดิม|อันเดิม|แล้วถ้า|งั้น)"
)

_EN_ANAPHORA_RE = re.compile(
    r"\b(?:those|these|above|previous|former|latter|same|earlier|aforementioned|"
    r"option\s*\d+|(?:first|second|third|last)\s+one|(?:that|this)\s+one|"
    r"more\s+about|tell\s+me\s+more|dig\s+into|"
    r"same\s+(?:plot|chart|table|comparison|query|thing))\b"
)

_EN_VERB_PRONOUN_RE = re.compile(
    r"\b(?:make|plot|show|do|fix|change|convert|turn|graph|chart|draw|render|"
    r"export|summarize|explain|describe|expand|check|try|use|compare|filter|"
    r"sort|list|save|run)\s+(?:it|that|this|them)\b"
)

_TH_ANAPHORA_RE = re.compile(
    r"(?:อันนี้|อันนั้น|อันเดิม|แบบนั้น|แบบนี้|แบบเดิม|ด้านบน|ข้างบน|"
    r"ก่อนหน้า|ที่แล้ว|ตัวนั้น|ตัวนี้|ตัวเลือกที่\s*\d+|ข้อที่\s*\d+|"
    r"อันแรก|อันที่สอง|อันสุดท้าย|เรื่องนี้|เรื่องนั้น|เหมือนกัน|ของอันนั้น|"
    r"ต่อจากเมื่อกี้|เมื่อกี้|ข้อมูลนั้น|ข้อมูลข้างบน|ที่เพิ่งบอก|อันที่พูดถึง)"
)

_OFFER_PHRASES_RE = re.compile(
    r"(?:would you like|shall i|want me to|do you want|should i|i can also|"
    r"if you'd like|if you want|let me know if|prefer to|which one|which would|"
    r"ต้องการให้|อยากให้|ไหมครับ|ไหมค่ะ|ไหมคะ|มั้ย|หรือเปล่า|ดีไหม|ดีมั้ย|"
    r"ได้เลยไหม|ให้ผม|ให้ช่วย)",
    re.I,
)

_NUMBERED_CHOICE_RE = re.compile(r"(?:^|\n)\s*[1-9][.)]\s+\S")


def _has_thai(text: str) -> bool:
    return bool(_THAI_RE.search(text or ""))


def _assistant_ended_with_offer(prior_messages: list | None) -> bool:
    if not prior_messages:
        return False
    last_assistant = None
    for m in reversed(prior_messages):
        if m.get("role") == "assistant" and isinstance(m.get("content"), str) and m["content"].strip():
            last_assistant = m["content"].strip()
            break
    if not last_assistant:
        return False
    tail = last_assistant[-400:]
    if "?" in tail:
        return True
    if _OFFER_PHRASES_RE.search(tail):
        return True
    if len(_NUMBERED_CHOICE_RE.findall(tail)) >= 2:
        return True
    return False


def is_context_dependent(query: str, prior_messages: list | None = None) -> tuple[bool, str | None]:
    """Return (True, reason) when a query should bypass Q&A cache lookup & store."""
    norm = normalize_query(query)
    if not norm:
        return True, "empty"

    if norm in _GREETING_EXACT:
        return True, "greeting"

    if norm in _AFFIRMATIVE_EXACT:
        return True, "affirmative"

    has_thai = _has_thai(norm)
    words = norm.split()

    # Offer-reply check: short reply immediately following an assistant offer/question
    is_short_reply = (len(norm) <= 30) if has_thai else (len(words) <= 6)
    if is_short_reply and _assistant_ended_with_offer(prior_messages):
        return True, "offer_reply"

    # Leading affirmative/continuation phrasing on short/medium utterances
    if (has_thai and len(norm) <= 50 and _TH_LEADING_CONT_RE.search(norm)) or \
       (not has_thai and len(words) <= 12 and _EN_LEADING_CONT_RE.search(norm)):
        return True, "continuation"

    # Anaphoric / deictic references back to prior turns
    if _EN_ANAPHORA_RE.search(norm) or _EN_VERB_PRONOUN_RE.search(norm) or _TH_ANAPHORA_RE.search(norm):
        return True, "anaphora"

    # Ultra-short / low-information utterances (e.g. "demo", "ok", "tell more")
    if len(norm) < 12:
        return True, "too_short"

    if not has_thai:
        meaningful = [w for w in words if w not in _EN_STOPWORDS]
        if len(meaningful) < 2 and len(words) < 3:
            return True, "low_info"

    return False, None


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
    # Preserve Thai block (\u0e00-\u0e7f) so combining vowels/tone marks are not stripped.
    q = re.sub(r"[^\w\s\u0e00-\u0e7f]", " ", q)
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


def lookup(query: str, bypass: bool = False, prior_messages: list | None = None) -> dict | None:
    """Tier 1 exact, Tier 2 near-match. Returns the cached row dict or None."""
    if bypass:
        return None
    norm = normalize_query(query)
    if not norm:
        return None
    dep, _reason = is_context_dependent(query, prior_messages)
    if dep:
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
                try:
                    near = conn.execute(
                        f"SELECT {', '.join('c.' + col for col in cols)} FROM qa_cache_fts f "
                        "JOIN qa_cache c ON c.id = f.rowid "
                        "WHERE qa_cache_fts MATCH ? ORDER BY bm25(qa_cache_fts) LIMIT 1", (expr,)).fetchone()
                except sqlite3.Error:
                    near = None
                if near is not None:
                    cached_terms = set(near[1].split())  # near[0] is c.id, near[1] is c.query_norm
                    new_terms = set(norm.split())
                    shared = cached_terms & new_terms
                    union = cached_terms | new_terms
                    if len(shared) >= NEAR_MATCH_MIN_SHARED and len(shared) / max(1, len(union)) >= NEAR_MATCH_MIN_JACCARD:
                        row = near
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
        # Compute age once for both DB TTL and UI freshness pill
        age = _age_seconds(conn, row["id"])
        if row["tool_calls_json"] and "run_readonly_sql" in row["tool_calls_json"]:
            if age is not None and age > QA_DB_TTL_SECONDS:
                return None
        conn.execute("UPDATE qa_cache SET hit_count = hit_count + 1, last_hit_at = CURRENT_TIMESTAMP WHERE id = ?",
                     (row["id"],))
        conn.commit()
        row["hit_count"] += 1
        row["age_s"] = age
        return row
    finally:
        conn.close()


def _fts_terms(norm: str) -> list[str]:
    words = [w for w in norm.split() if len(w) > 2 and w not in _FTS_RESERVED]
    return words[:8]


def _age_seconds(conn: sqlite3.Connection, row_id: int):
    row = conn.execute("SELECT (julianday('now') - julianday(created_at)) * 86400 FROM qa_cache WHERE id = ?",
                       (row_id,)).fetchone()
    return row[0] if row else None


def purge_poisoned_entries(db_path: str | None = None) -> int:
    """Delete short, greeting, affirmative, or context-dependent rows from qa_cache."""
    target = db_path or INDEX_PATH
    with db_config.writer_lock:
        conn = db_config.open_write(target)
        try:
            try:
                rows = conn.execute("SELECT id, query_norm FROM qa_cache").fetchall()
            except sqlite3.Error:
                return 0
            bad_ids = [rid for rid, qn in rows if is_context_dependent(qn)[0]]
            if not bad_ids:
                return 0
            placeholders = ",".join("?" for _ in bad_ids)
            conn.execute(f"DELETE FROM qa_cache WHERE id IN ({placeholders})", bad_ids)
            conn.commit()
            return len(bad_ids)
        finally:
            conn.close()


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