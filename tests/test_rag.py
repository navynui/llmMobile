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
    qa_cache.store("What is the X widget?", "markdown", "X is a widget.", None, [])
    hit = qa_cache.lookup("what is the X widget?")   # normalization: case/punct
    assert hit and hit["response_body"] == "X is a widget."
    assert hit["age_s"] is not None
    assert qa_cache.lookup("what is the X widget?", bypass=True) is None


def test_qa_cache_invalidation_on_source_edit(tmp_path, monkeypatch):
    from services.rag import qa_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa2.db"))
    bundle = tmp_path / "bundle"; (bundle).mkdir()
    (bundle / "doc.md").write_text("v1 content")
    monkeypatch.setattr(qa_cache, "OKF_BUNDLE_PATH", str(bundle))
    qa_cache.store("explain the doc architecture", "markdown", "answer about doc", None, ["doc.md"])
    assert qa_cache.lookup("explain the doc architecture") is not None
    (bundle / "doc.md").write_text("v2 changed content")
    assert qa_cache.lookup("explain the doc architecture") is None


def test_qa_cache_near_match(tmp_path, monkeypatch):
    from services.rag import qa_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa3.db"))
    qa_cache.store("show benchmark scores for qwen models", "markdown", "ranked list", None, [])
    # True Tier-2 fuzzy near-match (1 extra word, Jaccard = 6/7 >= 0.70) — also verifies no column shift!
    hit = qa_cache.lookup("show benchmark scores for qwen models today")
    assert hit is not None
    assert isinstance(hit["id"], int)
    assert hit["query_norm"] == "show benchmark scores for qwen models"
    assert hit["response_body"] == "ranked list"
    assert hit["format"] == "markdown"
    assert hit["hit_count"] == 2


def test_qa_cache_thai_normalization_and_context_gate():
    from services.rag import qa_cache
    # Thai combining vowels/tone marks must survive normalization
    assert qa_cache.normalize_query("สวัสดีครับ!") == "สวัสดีครับ"
    assert qa_cache.normalize_query("อันนั้นเป็นยังไง?") == "อันนั้นเป็นยังไง"

    # EN/TH follow-ups, greetings, affirmatives, anaphora must bypass cache
    for q in [
        "ok", "yes", "go ahead", "sure!", "tell me more", "hi", "hello", "demo",
        "plot it", "make it into pie chart", "can you compare those models",
        "can you show the same plot for อรม", "yeah ships in docks vs standby please",
        "โอเค", "ครับ", "ค่ะ", "ได้", "ตกลง", "ต่อเลย", "เอาเลย", "ใช่ครับ",
        "สวัสดี", "ขอบคุณครับ", "ขอรายละเอียดเพิ่ม", "เอาอันนั้น", "อธิบายเรื่องนี้เพิ่ม",
    ]:
        dep, reason = qa_cache.is_context_dependent(q)
        assert dep is True, f"expected context-dependent for {q!r}, got False"
        assert reason is not None

    # Offer-reply detection (EN + TH)
    offer_en = [{"role": "assistant", "content": "I found 12 ships. Would you like a breakdown by fleet?"}]
    assert qa_cache.is_context_dependent("fleet breakdown please", offer_en) == (True, "offer_reply")
    offer_th = [{"role": "assistant", "content": "พบข้อมูล 12 ลำ ต้องการให้แยกตามกองเรือไหมครับ"}]
    assert qa_cache.is_context_dependent("แยกตามกองเรือ", offer_th) == (True, "offer_reply")

    # Standalone FAQ queries must remain cacheable
    for q in [
        "show the top 5 best score from our ranking table with openui",
        "what is the oldest knowledge document in our okf bundle",
        "how many ships do we have in the cmms database",
        "แสดงรายการเรือทั้งหมดแยกตามกองเรือในฐานข้อมูล",
    ]:
        dep, reason = qa_cache.is_context_dependent(q)
        assert dep is False, f"expected standalone for {q!r}, got reason={reason}"


def test_qa_cache_blocks_poisoned_hits_and_purges(tmp_path, monkeypatch):
    from services.rag import qa_cache
    db = tmp_path / "qa4.db"
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(db))
    qa_cache.store("yes", "markdown", "old ship breakdown", None, [])
    qa_cache.store("hi", "markdown", "stale greeting", None, [])
    qa_cache.store("show the top 5 best score from our ranking table", "markdown", "top 5 table", None, [])

    assert qa_cache.lookup("yes") is None
    assert qa_cache.lookup("hi") is None
    assert qa_cache.lookup("show the top 5 best score from our ranking table") is not None

    removed = qa_cache.purge_poisoned_entries(str(db))
    assert removed == 2
    assert qa_cache.purge_poisoned_entries(str(db)) == 0


def test_maybe_cache_skips_followups_and_multiturn_without_tools(tmp_path, monkeypatch):
    from services.rag import qa_cache
    from services.tools.chat import _maybe_cache
    monkeypatch.setattr(qa_cache, "INDEX_PATH", str(tmp_path / "qa5.db"))

    # Affirmative reply should never be stored
    _maybe_cache("yes", "some answer", [], [], prior_messages=[])
    # Multi-turn without tool calls should never be stored
    prior = [{"role": "user", "content": "explain okf structure"}, {"role": "assistant", "content": "okf has docs"}]
    _maybe_cache("explain how the index handles stale markdown files", "details", [], [], prior_messages=prior)
    # Standalone question WITH tool call should be stored
    _maybe_cache("show the top 5 best score from our ranking table", "top 5 table",
                 [{"role": "assistant", "tool_calls": [{"function": {"name": "run_readonly_sql", "arguments": "{}"}}]}],
                 [], prior_messages=[])

    assert qa_cache.lookup("yes") is None
    assert qa_cache.lookup("explain how the index handles stale markdown files") is None
    hit = qa_cache.lookup("show the top 5 best score from our ranking table")
    assert hit is not None and hit["response_body"] == "top 5 table"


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


def test_chart_intent_detection():
    from services.rag.openui import detect_chart_intent
    assert detect_chart_intent("show a pie chart of categories") == "pie"
    assert detect_chart_intent("display breakdown as a donut") == "pie"
    assert detect_chart_intent("plot tok/s trend over time") == "line"
    assert detect_chart_intent("line chart of latency") == "line"
    assert detect_chart_intent("compare models in a bar chart") == "bar"
    assert detect_chart_intent("show chart of top models") == "bar"
    # False positives that previously triggered bogus chart retries / cache bypasses
    for msg in [
        "show me a piece of the config",
        "how does the RAG pipeline work?",
        "which models are online right now?",
        "what is the baseline score?",
        "give me an outline of the doc",
        "read the guidelines",
        "where is the toolbar button?",
        "which column holds the score?",
    ]:
        assert detect_chart_intent(msg) is None, f"false positive on: {msg!r}"


def test_openui_json_fence_and_loose_chart():
    from services.rag.openui import has_valid_chart_block
    raw = '```json\n{"component":"Chart","chart_type":"pie","title":"Cats","data":[{"label":"A","value":"40%"},{"label":"B","value":"bad"}]}\n```'
    r = parse_ui_response(raw)
    assert r["mode"] == "openui"
    b = r["payload"]["blocks"][0]
    assert b["type"] == "pie_chart" and b["donut"] is False and len(b["items"]) == 1
    assert b["items"][0]["value"] == 40.0
    assert has_valid_chart_block(raw) is True


def test_openui_bare_blocks_and_formatted_numbers():
    from services.rag.openui import has_valid_chart_block
    raw = '```json\n{"type":"vertical_bar_chart","labels":["a","b"],"series":[{"name":"n","values":["1,200","85.5%"]}]}\n```'
    r = parse_ui_response(raw)
    assert r["mode"] == "openui"
    assert r["payload"]["blocks"][0]["series"][0]["values"] == [1200.0, 85.5]
    assert has_valid_chart_block(raw) is True


def test_openui_chart_validation_rejects_bad_values():
    from services.rag.openui import has_valid_chart_block
    raw = '```ui\n{"type":"line_chart","labels":["a","b"],"series":[{"name":"s","values":[1,"nan"]}]}\n```'
    assert has_valid_chart_block(raw) is False


def test_gantt_intent_detection_en_and_th():
    from services.rag.openui import detect_chart_intent
    assert detect_chart_intent("show events in a gantt chart") == "gantt"
    assert detect_chart_intent("make a timeline of dockings") == "gantt"
    assert detect_chart_intent("project roadmap for Q1") == "gantt"
    assert detect_chart_intent("ขอเป็นไทม์ไลน์ของแผนซ่อม") == "gantt"


def test_gantt_normalization_aliases_and_reversed_dates():
    from services.rag.openui import has_valid_chart_block
    raw = (
        '```ui\n{"type":"gantt_chart","title":"Docking","tasks":['
        '{"name":"Hull check","from":"2026-12-30","to":"2026-12-28","ship":"A","progress":"60%"},'
        '{"task":"Delivery","start_date":"2027-01-02"},'
        '{"task":"Bad","start_date":"not-a-date"}'
        ']}\n```'
    )
    r = parse_ui_response(raw)
    assert r["mode"] == "openui"
    items = r["payload"]["blocks"][0]["items"]
    assert len(items) == 2
    assert items[0]["label"] == "Hull check"
    assert items[0]["start"] == "2026-12-28" and items[0]["end"] == "2026-12-30"
    assert items[0]["group"] == "A" and items[0]["progress"] == 60.0
    assert items[1]["milestone"] is True
    assert has_valid_chart_block(raw) is True


def test_parse_ui_response_merges_multiple_fences():
    raw = (
        '```ui\n{"type":"kpi_row","items":[{"label":"N","value":"2"}]}\n```\n'
        'prose\n'
        '```ui\n{"type":"gantt_chart","items":[{"label":"T1","start":"2026-12-28","end":"2026-12-30"}]}\n```'
    )
    r = parse_ui_response(raw)
    assert r["mode"] == "openui"
    types = [b["type"] for b in r["payload"]["blocks"]]
    assert types == ["kpi_row", "gantt_chart"]
