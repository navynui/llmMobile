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
            candidate = _validate_node(json.loads(raw))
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