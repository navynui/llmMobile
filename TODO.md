# TODO: OpenUI Charts & RAG Chat Hardening

Specs: `openui_inline_svg_charts_spec_for_llm_mobile.md`, plus post-spec reliability work shipped 2026-12-24 (v23 → v38). Previous TODOs (RAG speed + Q&A cache, visual polish) completed and wiped — see git history.

**Reality check vs spec names:** there is no `openui_adapter.py` — backend validation lives in `services/rag/openui.py` (lambda `_BLOCK_CHECKS`, not Pydantic); Lit renderer is `src/components/openui-renderer.js`. SVG rendering was later replaced by pure CSS for `vertical_bar_chart` (div bars) and `pie_chart` (conic-gradient donut) after browser screenshots showed SVG blocks invisible in the user's browser; `line_chart` remains SVG.

## Spec phases — all ✅
- [x] Backend schema: line/vertical_bar/pie checks in `_BLOCK_CHECKS` + client known-blocks.
- [x] Lit rendering (now CSS for vbar/pie; SVG line), hover states, legends, gridlines.
- [x] System-prompt chart rules (`services/tools/registry.py`).
- [x] Verification incl. per-block degradation unit tests (66 passed).

## Post-spec hardening — all ✅
- [x] Auto-chart: chart-requested answers with no chart block get one built client-side from markdown/space-aligned/fenced tables (v29–v37).
- [x] Loose-shape normalization: positional data_table + `data[]` charts → canonical keys, client + backend (v28, v38).
- [x] Chart queries bypass Q&A cache; correction round retries until a table fence exists (v36+).
- [x] Final-stream guard: pure imitated tool-XML re-streamed as corrected prose.
- [x] Assistant bubbles full width; `demo` command renders every block from live ranking data.

## Open items
- none.