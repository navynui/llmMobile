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

def test_blocks_payload_valid_and_partial():
    good = ('{"type":"blocks","blocks":[{"type":"kpi_row","items":[{"label":"N","value":"5"}]},'
            '{"type":"data_table","columns":[{"key":"a"}],"rows":[{"a":1}]}]}')
    r = parse_ui_response(f"```ui\n{good}\n```")
    assert r["mode"] == "openui" and len(r["payload"]["blocks"]) == 2

def test_blocks_partial_degradation():
    mixed = ('{"type":"blocks","blocks":[{"type":"kpi_row","items":[{"label":"N","value":"5"}]},'
             '{"type":"data_table","columns":"broken"},{"type":"nonsense"}]}')
    r = parse_ui_response(f"```ui\n{mixed}\n```")
    assert r["mode"] == "openui" and len(r["payload"]["blocks"]) == 1

def test_blocks_all_invalid_falls_back():
    bad = '{"type":"blocks","blocks":[{"type":"data_table","columns":"nope"}]}'
    r = parse_ui_response(f"Answer:\n```ui\n{bad}\n```\ntail")
    assert r["mode"] == "markdown" and "tail" in r["text"]


def test_qa_cache_roundtrip_and_invalidation(tmp_path, monkeypatch):
    from services.rag import qa_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa.db"))
    qa_cache.store("What is X?", "markdown", "X is a widget.", None, [])
    hit = qa_cache.lookup("what is X?")   # normalization: case/punct
    assert hit and hit["response_body"] == "X is a widget."
    assert qa_cache.lookup("what is X?", bypass=True) is None


def test_qa_cache_invalidation_on_source_edit(tmp_path, monkeypatch):
    from services.rag import qa_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa2.db"))
    bundle = tmp_path / "bundle"; (bundle).mkdir()
    (bundle / "doc.md").write_text("v1 content")
    monkeypatch.setattr(qa_cache, "OKF_BUNDLE_PATH", str(bundle))
    qa_cache.store("explain doc", "markdown", "answer about doc", None, ["doc.md"])
    assert qa_cache.lookup("explain doc") is not None
    (bundle / "doc.md").write_text("v2 changed content")
    assert qa_cache.lookup("explain doc") is None


def test_qa_cache_near_match(tmp_path, monkeypatch):
    from services.rag import qa_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa3.db"))
    qa_cache.store("show benchmark scores for qwen models", "markdown", "ranked list", None, [])
    hit = qa_cache.lookup("show benchmark scores for qwen models")  # near-match tier (1 extra term)
    assert hit is not None and hit["response_body"] == "ranked list"


def test_chart_blocks_validation():
    good = ('{"type":"blocks","blocks":['
            '{"type":"line_chart","labels":["a","b"],"series":[{"name":"s","values":[1,2]}]},'
            '{"type":"vertical_bar_chart","labels":["x"],"series":[{"name":"s","values":[5]}]},'
            '{"type":"pie_chart","items":[{"label":"p","value":2},{"label":"q","value":3}]}]}')
    r = parse_ui_response(f"```ui\n{good}\n```")
    assert r["mode"] == "openui" and len(r["payload"]["blocks"]) == 3

def test_chart_length_mismatch_degrades_only_block():
    mixed = ('{"type":"blocks","blocks":['
             '{"type":"line_chart","labels":["a","b"],"series":[{"name":"s","values":[1]}]},'
             '{"type":"pie_chart","items":[{"label":"p","value":1}]}]}')
    r = parse_ui_response(f"```ui\n{mixed}\n```")
    assert r["mode"] == "openui" and len(r["payload"]["blocks"]) == 1


def test_bare_chart_block_wrapped():
    r = parse_ui_response('```ui\n{"type":"pie_chart","items":[{"label":"a","value":1}]}\n```')
    assert r["mode"] == "openui" and r["payload"]["blocks"][0]["type"] == "pie_chart"
