"""Phase 2-5 RAG modules: okf index, read-only db tools, openui fallback."""
import json

from services.rag.db import _validate_single_select, run_readonly_sql
from services.rag.openui import parse_ui_response


def test_validate_single_select_allows_select():
    assert _validate_single_select("SELECT 1").startswith("SELECT")


def test_validate_single_select_blocks_writes():
    for bad in ["DELETE FROM t", "UPDATE t SET x=1", "SELECT 1; DROP TABLE t", "PRAGMA x"]:
        try:
            _validate_single_select(bad)
            raise AssertionError(f"not blocked: {bad}")
        except ValueError:
            pass


def test_run_readonly_sql_blocks_before_execution():
    import pytest
    with pytest.raises(ValueError):
        run_readonly_sql("cmms", "DROP TABLE ships")


def test_openui_valid_payload():
    r = parse_ui_response("text\n```ui\n{\"type\": \"table\", \"props\": {}}\n```\nafter")
    assert r["mode"] == "openui" and r["payload"]["type"] == "table"


def test_openui_fallback_strips_broken_block():
    for bad in ["```ui\n{oops,,}\n```", "```ui\n{\"props\": 1}\n```", "```ui\n{\"type\": \"x\""]:
        r = parse_ui_response(f"before\n{bad}\nafter")
        assert r["mode"] == "markdown" and r["payload"] is None
        assert "```ui" not in r["text"]


def test_openui_plain_markdown_untouched():
    r = parse_ui_response("plain **markdown** answer")
    assert r["mode"] == "markdown" and r["text"] == "plain **markdown** answer"