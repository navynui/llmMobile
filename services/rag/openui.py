"""Hybrid Agentic RAG — OpenUI validation & graceful fallback (Phase 5).

The agentic loop may emit a fenced ```ui block containing an OpenUI component
tree or a ``{"type": "blocks", "blocks": [...]}`` payload. This module validates
and normalizes it; anything malformed is stripped and the answer falls back to
clean Markdown, so broken JSON never reaches the user.

Also exposes ``detect_chart_intent`` and ``has_valid_chart_block`` so the chat
orchestrator shares strict chart-intent detection and validation rules.
"""
import json
import logging
import math
import re

log = logging.getLogger("rag.openui")

MAX_DEPTH = 6

CHART_BLOCK_TYPES = frozenset(
    ("bar_chart", "pie_chart", "vertical_bar_chart", "line_chart", "gantt_chart")
)

_GANTT_INTENT_RE = re.compile(
    r"\b(?:gantt|timeline|schedule\s+chart|roadmap)\b"
    r"|(?:ไทม์ไลน์|แกนต์|แผนงานแบบกราฟ)",
    re.IGNORECASE,
)
_PIE_INTENT_RE = re.compile(
    r"\b(?:pie|donut|doughnut)\s+(?:chart|graph|plot|diagram)\b"
    r"|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:pie|donut|doughnut)\b",
    re.IGNORECASE,
)
_LINE_INTENT_RE = re.compile(
    r"\b(?:line|area|trend)\s+(?:chart|graph|plot|diagram)\b"
    r"|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:line|area|trend)\b"
    r"|\bplot\b.{0,40}\btrend\b",
    re.IGNORECASE,
)
_BAR_INTENT_RE = re.compile(
    r"\b(?:vertical\s+|horizontal\s+)?(?:bar|column)\s+(?:chart|graph|plot|diagram)\b"
    r"|\b(?:as|into|with|make|draw|show|plot)\s+(?:a\s+)?(?:vertical\s+|horizontal\s+)?(?:bar|column)\b"
    r"|\b(?:charts?|graphs?|visuali[sz]e)\b"
    r"|\bplot\s+(?:the|a|my|all|top|each|their|these|those|this|it|score|scores|speed|latency|tok|tokens|trend|comparison)\b",
    re.IGNORECASE,
)


def detect_chart_intent(query: str) -> str | None:
    """Return 'gantt', 'pie', 'line', 'bar', or None for a user message.

    Uses word boundaries and chart phrasing to avoid false positives on words
    like 'piece', 'pipeline', 'online', 'baseline', 'toolbar', 'sidebar', etc.
    """
    q = (query or "").strip()
    if not q:
        return None
    if _GANTT_INTENT_RE.search(q):
        return "gantt"
    if _PIE_INTENT_RE.search(q):
        return "pie"
    if _LINE_INTENT_RE.search(q):
        return "line"
    if _BAR_INTENT_RE.search(q):
        return "bar"
    return None


def _to_float(v) -> float | None:
    """Parse finite float from numbers or lightly formatted strings ('1,200', '85%')."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        s = re.sub(r"^\*\*|\*\*$", "", s).strip()
        s = re.sub(r"%$", "", s).strip()
        if not s:
            return None
        try:
            f = float(s)
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def _is_loose_chart_obj(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    ct = str(obj.get("chart_type") or "").lower()
    comp = str(obj.get("component") or obj.get("type") or "").lower()
    data = obj.get("data")
    return (
        comp == "chart"
        and ct in ("pie", "donut", "doughnut", "line", "bar", "horizontal", "column", "vertical")
        and isinstance(data, list)
        and bool(data)
    )


def _is_ui_json_obj(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("type") == "blocks" or isinstance(obj.get("blocks"), list):
        return True
    if obj.get("type") in _BLOCK_CHECKS:
        return True
    if _is_loose_chart_obj(obj):
        return True
    if isinstance(obj.get("type"), str) and ("props" in obj or "children" in obj):
        return True
    return False


def _extract_ui_fence(text: str) -> tuple[str, str | None]:
    """Return (text_without_first_ui_block, raw_block_or_None).

    Recognizes, in priority order:
    1. ```` ```ui ```` fences (always UI).
    2. ```` ```json ```` and bare ```` ``` ```` fences whose body parses to a
       recognized UI payload (blocks, known block type, loose Chart, or
       component tree with ``type`` + ``props``/``children``).
    3. ```` ```json ```` fences carrying a legacy ``ui`` key (stripped only).
    """
    start = text.find("```ui")
    if start != -1:
        end = text.find("```", start + 5)
        if end == -1:
            return text[:start].rstrip(), text[start + 5:]
        inner = text[start + 5:end]
        rest = text[end + 3:]
        return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), inner

    pos = 0
    while True:
        start = text.find("```", pos)
        if start == -1:
            return text, None
        # Skip the optional language tag line (e.g., ```json\n)
        end = text.find("```", start + 3)
        raw_section = text[start + 3:end] if end != -1 else text[start + 3:]
        pos = (end + 3) if end != -1 else len(text)
        nl = raw_section.find("\n")
        lang = raw_section[:nl].strip().lower() if nl != -1 else ""
        if lang not in ("", "json", "openui"):
            continue
        inner = raw_section[nl + 1:] if nl != -1 else raw_section
        try:
            obj = json.loads(inner)
        except (json.JSONDecodeError, ValueError):
            continue
        if _is_ui_json_obj(obj):
            rest = text[end + 3:] if end != -1 else ""
            return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), inner
        if lang == "json" and isinstance(obj, dict) and "ui" in obj:
            rest = text[end + 3:] if end != -1 else ""
            return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), None


def _validate_node(node, depth: int = 0):
    if depth > MAX_DEPTH:
        raise ValueError("component tree too deep")
    if not isinstance(node, dict):
        raise ValueError("node must be an object")
    ctype = node.get("type")
    if not isinstance(ctype, str) or not ctype.strip():
        raise ValueError("node missing 'type'")
    props = node.get("props", {})
    if not isinstance(props, dict):
        raise ValueError("'props' must be an object")
    children = node.get("children", [])
    if not isinstance(children, list):
        raise ValueError("'children' must be a list")
    out = {"type": ctype.strip(), "props": props}
    if children:
        out["children"] = [_validate_node(c, depth + 1) for c in children]
    return out


def _chart_shape_ok(b) -> bool:
    """line_chart / vertical_bar_chart: labels non-empty; every series' values
    length matches labels and contains finite numbers (flat-array contract)."""
    labels = b.get("labels")
    series = b.get("series")
    if not isinstance(labels, list) or not labels:
        return False
    if not isinstance(series, list) or not series:
        return False
    for s in series:
        if not isinstance(s, dict) or not isinstance(s.get("values"), list):
            return False
        if len(s["values"]) != len(labels):
            return False
        if not all(_to_float(v) is not None for v in s["values"]):
            return False
    return True


def _pie_ok(b) -> bool:
    items = b.get("items")
    if not isinstance(items, list) or not items:
        return False
    total = 0.0
    valid = 0
    for i in items:
        if not isinstance(i, dict):
            continue
        val = _to_float(i.get("value"))
        if val is None or val <= 0:
            continue
        total += val
        valid += 1
    return valid > 0 and total > 0


def _bar_ok(b) -> bool:
    items = b.get("items")
    if not isinstance(items, list) or not items:
        return False
    valid = 0
    for i in items:
        if not isinstance(i, dict):
            continue
        if _to_float(i.get("value")) is not None:
            valid += 1
    return valid > 0


_GANTT_DATE_RE = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}:\d{2}(?::\d{2})?)$"
)


def _gantt_time_key(v) -> str | None:
    if v is None or isinstance(v, bool):
        return None
    s = str(v).strip()
    if not s:
        return None
    # Strip trailing Z / timezone offset for simple validation/ordering
    s_core = re.sub(r"(?:Z|[+-]\d{2}:?\d{2})$", "", s).strip()
    if _GANTT_DATE_RE.match(s_core):
        return s_core.replace("/", "-")
    return None


def _normalize_gantt(b):
    """Normalize gantt_chart aliases and drop invalid rows safely."""
    if not isinstance(b, dict) or b.get("type") != "gantt_chart":
        return b
    raw_items = b.get("items") or b.get("tasks") or b.get("events") or b.get("activities") or b.get("schedule")
    if not isinstance(raw_items, list):
        return dict(b, items=[])
    clean_items = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        label = raw.get("label") or raw.get("name") or raw.get("task") or raw.get("title") or raw.get("activity") or raw.get("event")
        start_raw = raw.get("start") or raw.get("start_date") or raw.get("from") or raw.get("begin") or raw.get("date")
        end_raw = raw.get("end") or raw.get("end_date") or raw.get("to") or raw.get("finish") or raw.get("due")
        start = _gantt_time_key(start_raw)
        if not label or not start:
            continue
        end = _gantt_time_key(end_raw) if end_raw else None
        milestone = bool(raw.get("milestone")) or (end is None)
        if end is None:
            end = start
        elif len(start) == len(end) and end < start:
            start, end = end, start
        item = {"label": str(label).strip(), "start": start, "end": end}
        if milestone:
            item["milestone"] = True
        group = raw.get("group") or raw.get("category") or raw.get("ship") or raw.get("phase") or raw.get("section")
        if group:
            item["group"] = str(group).strip()
        status = raw.get("status")
        if isinstance(status, str) and status.strip():
            item["status"] = status.strip().lower()
        prog = _to_float(raw.get("progress"))
        if prog is not None:
            item["progress"] = max(0.0, min(100.0, prog))
        note = raw.get("note") or raw.get("notes") or raw.get("description")
        if isinstance(note, str) and note.strip():
            item["note"] = note.strip()
        clean_items.append(item)
    out = dict(b)
    out["items"] = clean_items
    return out


def _gantt_ok(b) -> bool:
    items = b.get("items")
    return isinstance(items, list) and bool(items) and all(
        isinstance(i, dict) and i.get("label") and i.get("start") for i in items
    )


def _chart_items(data):
    out = []
    for d in data or []:
        if isinstance(d, dict):
            label = d.get("label") or d.get("name") or d.get("category")
            raw_val = d.get("value", d.get("val", d.get("count")))
            tone = d.get("tone")
        elif isinstance(d, (list, tuple)) and len(d) >= 2:
            label, raw_val, tone = d[0], d[1], None
        else:
            continue
        val = _to_float(raw_val)
        if label is None or val is None:
            continue
        item = {"label": str(label), "value": val}
        if isinstance(tone, str) and tone.strip():
            item["tone"] = tone.strip()
        out.append(item)
    return out


def _normalize_chart(b):
    """Loose chart shapes: data[] → items / labels+series; coerce numeric strings."""
    t = b.get("type")
    if t == "gantt_chart":
        return _normalize_gantt(b)
    if t not in CHART_BLOCK_TYPES:
        return b
    data = b.get("data") or b.get("values") or b.get("points")
    if isinstance(data, list) and data:
        items = _chart_items(data)
        if items:
            if t in ("bar_chart", "pie_chart"):
                if not (isinstance(b.get("items"), list) and b["items"]):
                    b = dict(b)
                    b["items"] = items
            else:
                if not (isinstance(b.get("labels"), list) and isinstance(b.get("series"), list)):
                    b = dict(b)
                    b["labels"] = [i["label"] for i in items]
                    b.setdefault("series", [{"name": b.get("title") or "value", "values": [i["value"] for i in items]}])
    # Coerce numeric strings on canonical fields so downstream renderers get clean floats.
    if t in ("bar_chart", "pie_chart") and isinstance(b.get("items"), list):
        clean_items = []
        for i in b["items"]:
            if not isinstance(i, dict):
                continue
            val = _to_float(i.get("value"))
            if val is None:
                continue
            if t == "pie_chart" and val <= 0:
                continue
            clean = dict(i)
            clean["label"] = str(i.get("label") or i.get("name") or "")
            clean["value"] = val
            clean_items.append(clean)
        b = dict(b)
        b["items"] = clean_items
    elif t in ("line_chart", "vertical_bar_chart") and isinstance(b.get("series"), list):
        clean_series = []
        for s in b["series"]:
            if not isinstance(s, dict) or not isinstance(s.get("values"), list):
                continue
            nums = [_to_float(v) for v in s["values"]]
            if all(n is not None for n in nums):
                cs = dict(s)
                cs["values"] = nums
                clean_series.append(cs)
        b = dict(b)
        b["series"] = clean_series
    return b


_BLOCK_CHECKS = {
    "kpi_row": lambda b: isinstance(b.get("items"), list) and bool(b["items"])
    and all(isinstance(i, dict) for i in b["items"]),
    "line_chart": _chart_shape_ok,
    "vertical_bar_chart": _chart_shape_ok,
    "pie_chart": _pie_ok,
    "data_table": lambda b: isinstance(b.get("columns"), list) and isinstance(b.get("rows"), list),
    "comparison_card": lambda b: isinstance(b.get("subjects"), list) and isinstance(b.get("metrics"), list),
    "tabs": lambda b: isinstance(b.get("tabs"), list) and all(
        isinstance(t, dict) and isinstance(t.get("blocks"), list) for t in b["tabs"]),
    "bar_chart": _bar_ok,
    "gantt_chart": _gantt_ok,
}


def _normalize_chart_obj(obj):
    """Map loose 'Chart' component variants (component/chart_type/data[]) to blocks."""
    if not _is_loose_chart_obj(obj):
        return obj
    ct = str(obj.get("chart_type") or "").lower()
    items = _chart_items(obj.get("data"))
    if not items:
        return obj
    title = obj.get("title")
    unit = obj.get("unit")
    if ct in ("pie", "donut", "doughnut"):
        block = {"type": "pie_chart", "title": title, "donut": ct != "pie", "items": items}
        if unit:
            block["unit"] = unit
        return {"type": "blocks", "blocks": [block]}
    if ct == "horizontal":
        block = {"type": "bar_chart", "title": title, "items": items}
        if unit:
            block["unit"] = unit
        return {"type": "blocks", "blocks": [block]}
    btype = "line_chart" if ct == "line" else "vertical_bar_chart"
    block = {
        "type": btype,
        "title": title,
        "labels": [i["label"] for i in items],
        "series": [{"name": title or "value", "values": [i["value"] for i in items]}],
    }
    if unit:
        block["unit"] = unit
    return {"type": "blocks", "blocks": [block]}


def _normalize_table(b):
    """columns-as-strings + rows-as-arrays → object rows keyed by column keys."""
    if b.get("type") != "data_table":
        return b
    cols = b.get("columns")
    if isinstance(cols, list) and cols and all(isinstance(c, str) for c in cols):
        keys = [c.strip().lower().replace(" ", "_") or f"c{i}" for i, c in enumerate(cols)]
        b = dict(b)
        b["columns"] = [{"key": k, "label": c} for k, c in zip(keys, cols)]
        rows = b.get("rows")
        if isinstance(rows, list) and rows and all(isinstance(r, list) for r in rows):
            b["rows"] = [dict(zip(keys, r)) for r in rows]
    return b


def _validate_blocks(obj) -> list:
    """Per-block validation: keep valid blocks, silently drop malformed ones."""
    if not isinstance(obj, dict) or obj.get("type") != "blocks":
        raise ValueError("not a blocks payload")
    blocks = obj.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("'blocks' must be a list")
    kept = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        check = _BLOCK_CHECKS.get(b.get("type"))
        if check is None:
            continue
        try:
            b = _normalize_chart(b)
            if check(b):
                kept.append(_normalize_table(b))
        except Exception:
            continue
    if not kept:
        raise ValueError("no valid blocks")
    return kept


def parse_ui_response(text: str) -> dict:
    """Validate a response that may carry one or more UI fences.

    Returns {"mode": "markdown"|"openui", "text": str, "payload": node|None}.
    Multiple valid block fences are merged in order (matching the frontend renderer).
    On invalid/missing/malformed UI payload, `mode` is "markdown" and the broken
    block is stripped from `text`.
    """
    if not text:
        return {"mode": "markdown", "text": "", "payload": None}
    stripped, raw = _extract_ui_fence(text)
    if raw is None:
        return {"mode": "markdown", "text": text, "payload": None}
    merged_blocks: list = []
    other_payload = None
    while raw is not None:
        try:
            obj = json.loads(raw)
            obj = _normalize_chart_obj(obj)
            if isinstance(obj, dict) and (obj.get("type") == "blocks" or isinstance(obj.get("blocks"), list)):
                obj.setdefault("type", "blocks")
                merged_blocks.extend(_validate_blocks(obj))
            elif isinstance(obj, dict) and obj.get("type") in _BLOCK_CHECKS:
                merged_blocks.extend(_validate_blocks({"type": "blocks", "blocks": [obj]}))
            else:
                other_payload = _validate_node(obj)
        except (json.JSONDecodeError, ValueError, TypeError) as e:
            log.warning("OpenUI payload invalid (%s) — falling back to Markdown", e)
        stripped, raw = _extract_ui_fence(stripped)
    if merged_blocks:
        return {"mode": "openui", "text": stripped, "payload": {"type": "blocks", "blocks": merged_blocks}}
    if other_payload is not None:
        return {"mode": "openui", "text": stripped, "payload": other_payload}
    return {"mode": "markdown", "text": stripped, "payload": None}


def has_valid_chart_block(text: str) -> bool:
    """Return True if text contains at least one validated OpenUI chart block."""
    res = parse_ui_response(text)
    if res["mode"] != "openui" or not isinstance(res["payload"], dict):
        return False
    blocks = res["payload"].get("blocks")
    if not isinstance(blocks, list):
        return False
    return any(isinstance(b, dict) and b.get("type") in CHART_BLOCK_TYPES for b in blocks)


if __name__ == "__main__":  # quick manual check
    good = "Here are the ships:\n```ui\n{\"type\": \"table\", \"props\": {\"cols\": [\"name\"]}, " \
           "\"children\": [{\"type\": \"row\", \"props\": {}}]}\n```\nDone."
    bad_json = "Answer:\n```ui\n{broken json,,}\n```\ntail"
    bad_schema = "Answer:\n```ui\n{\"props\": 5}\n```\ntail"
    unterminated = "Answer:\n```ui\n{\"type\": \"card\""
    plain = "Just markdown, no block."
    for case in (good, bad_json, bad_schema, unterminated, plain):
        r = parse_ui_response(case)
        print(f"{r['mode']:>8} | payload={'yes' if r['payload'] else 'no'} | text={r['text']!r}")
