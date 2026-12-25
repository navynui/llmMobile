"""Hybrid Agentic RAG — OpenUI validation & graceful fallback (Phase 5).

The agentic loop may emit a fenced ```ui block containing an OpenUI component
tree. This module validates it; anything malformed is stripped and the answer
falls back to clean Markdown, so broken JSON never reaches the user.

Accepted payload shape (recursive):
    {"type": "<component>", "props"?: {..}, "children"?: [<node>, ...]}
Depth-capped, unknown component names tolerated, props must be a JSON object.
"""
import json
import logging

log = logging.getLogger("rag.openui")

MAX_DEPTH = 6


def _extract_ui_fence(text: str) -> tuple[str, str | None]:
    """Return (text_without_first_ui_block, raw_block_or_None).

    Recognizes, in priority order: ```ui fences (always UI), ```json fences
    whose body carries a 'ui' key (stripped, markdown fallback), and bare ```
    fences whose body parses to a component-tree signature ({type, props|children}).
    """
    start = text.find("```ui")
    if start != -1:
        end = text.find("```", start + 5)
        if end == -1:
            # Unterminated fence: strip from the opener to EOF.
            return text[:start].rstrip(), text[start + 5:]
        inner = text[start + 5:end]
        rest = text[end + 3:]
        return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), inner

    start = text.find("```json")
    if start != -1:
        end = text.find("```", start + 7)
        inner = text[start + 7:end] if end != -1 else text[start + 7:]
        try:
            obj = json.loads(inner)
        except (json.JSONDecodeError, ValueError):
            obj = None
        if isinstance(obj, dict) and "ui" in obj:
            rest = text[end + 3:] if end != -1 else ""
            return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), None

    # Bare fences: accept only component-tree-shaped JSON bodies.
    pos = 0
    while True:
        start = text.find("```", pos)
        if start == -1:
            return text, None
        end = text.find("```", start + 3)
        inner = text[start + 3:end] if end != -1 else text[start + 3:]
        pos = (end + 3) if end != -1 else len(text)
        try:
            obj = json.loads(inner)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("type"), str) and ("props" in obj or "children" in obj):
            rest = text[end + 3:] if end != -1 else ""
            return (text[:start].rstrip() + "\n" + rest.lstrip("\n")), inner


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
    length matches labels (flat-array contract)."""
    labels = b.get("labels")
    series = b.get("series")
    if not isinstance(labels, list) or not labels:
        return False
    if not isinstance(series, list) or not series:
        return False
    return all(isinstance(s, dict) and isinstance(s.get("values"), list)
               and len(s["values"]) == len(labels) for s in series)


def _pie_ok(b) -> bool:
    items = b.get("items")
    if not isinstance(items, list) or not items:
        return False
    try:
        return sum(float(i.get("value", 0)) for i in items if isinstance(i, dict)) > 0
    except (TypeError, ValueError):
        return False


def _chart_items(data):
    out = []
    for d in data or []:
        if isinstance(d, dict):
            label = d.get("label") or d.get("name") or d.get("category")
            value = d.get("value", d.get("val", d.get("count")))
        elif isinstance(d, (list, tuple)) and len(d) >= 2:
            label, value = d[0], d[1]
        else:
            continue
        if label is None or value is None:
            continue
        out.append({"label": str(label), "value": float(value)})
    return out


def _normalize_chart(b):
    """Loose chart shapes: data[] → items / labels+series."""
    t = b.get("type")
    if t not in ("bar_chart", "pie_chart", "vertical_bar_chart", "line_chart"):
        return b
    data = b.get("data") or b.get("values") or b.get("points")
    if not isinstance(data, list) or not data:
        return b
    items = _chart_items(data)
    if not items:
        return b
    if t in ("bar_chart", "pie_chart"):
        if not (isinstance(b.get("items"), list) and b["items"]):
            b = dict(b); b["items"] = items
    else:
        if not (isinstance(b.get("labels"), list) and isinstance(b.get("series"), list)):
            b = dict(b)
            b["labels"] = [i["label"] for i in items]
            b.setdefault("series", [{"name": "value", "values": [i["value"] for i in items]}])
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
    "bar_chart": lambda b: isinstance(b.get("items"), list) and bool(b["items"])
                       and all(isinstance(i, dict) for i in b["items"]),
}


def _normalize_chart_obj(obj):
    """Map loose 'Chart' component variants (component/chart_type/data[]) to blocks."""
    if not isinstance(obj, dict):
        return obj
    ct = str(obj.get("chart_type") or "").lower()
    comp = str(obj.get("component") or obj.get("type") or "").lower()
    data = obj.get("data")
    if comp not in ("chart",) or ct not in ("pie", "line", "bar", "column", "vertical") \
            or not isinstance(data, list) or not data:
        return obj
    pairs = [(str(d.get("label", "")), float(d.get("value", 0)))
             for d in data if isinstance(d, dict)]
    title = obj.get("title")
    if ct == "pie":
        return {"type": "blocks", "blocks": [{"type": "pie_chart", "title": title,
                "items": [{"label": l, "value": v} for l, v in pairs]}]}
    labels = [l for l, _ in pairs]
    values = [v for _, v in pairs]
    btype = "line_chart" if ct == "line" else "vertical_bar_chart"
    return {"type": "blocks", "blocks": [{"type": btype, "title": title,
            "labels": labels, "series": [{"name": title or "value", "values": values}]}]}


def _normalize_table(b):
    """columns-as-strings + rows-as-arrays → object rows keyed by column keys."""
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
            continue  # unknown block type — drop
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
    """Validate a response that may carry a ```ui block.

    Returns {"mode": "markdown"|"openui", "text": str, "payload": node|None}.
    On invalid/missing/malformed UI payload, `mode` is "markdown" and the broken
    block is stripped from `text`.
    """
    if not text:
        return {"mode": "markdown", "text": "", "payload": None}
    stripped, raw = _extract_ui_fence(text)
    if raw is None:
        return {"mode": "markdown", "text": text, "payload": None}
    payload = None
    while raw is not None:
        try:
            obj = json.loads(raw)
            obj = _normalize_chart_obj(obj)
            if isinstance(obj, dict) and (obj.get("type") == "blocks" or isinstance(obj.get("blocks"), list)):
                obj.setdefault("type", "blocks")
                candidate = {"type": "blocks", "blocks": _validate_blocks(obj)}
            elif isinstance(obj, dict) and obj.get("type") in _BLOCK_CHECKS:
                # bare single block (model forgot the blocks wrapper) → wrap
                candidate = {"type": "blocks", "blocks": _validate_blocks({"type": "blocks", "blocks": [obj]})}
            else:
                candidate = _validate_node(obj)
            payload = candidate  # last valid block wins
        except (json.JSONDecodeError, ValueError) as e:
            log.warning("OpenUI payload invalid (%s) — falling back to Markdown", e)
        stripped, raw = _extract_ui_fence(stripped)
    if payload is None:
        return {"mode": "markdown", "text": stripped, "payload": None}
    return {"mode": "openui", "text": stripped, "payload": payload}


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