# TODO: OpenUI Inline SVG Charts

Spec: `openui_inline_svg_charts_spec_for_llm_mobile.md`. Previous TODO (RAG speed + Q&A cache) completed and wiped — see git history.

**Reality check vs spec names:** there is no `openui_adapter.py` — backend validation lives in `services/rag/openui.py` (lambda `_BLOCK_CHECKS`, not Pydantic); Lit renderer is `src/components/openui-renderer.js` (tone map already there: emerald/blue/amber/purple/neutral).

---

## Phase 1 — Agent Inspection (read-only first) ⬜
- [ ] Confirm backend block-validation path (`services/rag/openui.py::_validate_blocks`).
- [ ] Confirm Lit renderer switch (`openui-renderer.js::_renderBlock`) + existing tone constants.
- [ ] Confirm chat bubble already dedupes headers (mode pill once) — no duplicate "OpenUI" labels.

## Phase 2 — Backend Schema Extension (`services/rag/openui.py`) ⬜
- [ ] `line_chart`: title?, labels[], series[{name, values[], tone}], unit?, area? — reject if labels empty or any `len(values) != len(labels)`.
- [ ] `vertical_bar_chart`: same shape/rules; single + grouped series.
- [ ] `pie_chart`: donut? (default true), items[{label, value, tone}], unit? — reject if items empty or sum ≤ 0; auto-assign distinct tones when all identical.
- [ ] Register all three in `_BLOCK_CHECKS` / known-blocks list (backend + client `_formatting.js`).

## Phase 3 — Lit Inline SVG Rendering (`openui-renderer.js`) ⬜
- [ ] Shared: same single-border dark card; gridlines `rgba(255,255,255,0.08)` dashed; 11px muted labels, tabular-nums; `@state()` hover tooltip/highlight (zero deps).
- [ ] `line_chart`: viewBox 600×220, polylines + points, area gradient fill (single series), legend row when multi-series.
- [ ] `vertical_bar_chart`: slot-divided grouped bars, rounded tops rx=4, value labels when ≤8 labels single-series, hover opacity.
- [ ] `pie_chart`: viewBox 180×180, stroke-dasharray donut (stroke-width 28, centered total) or arc-path pie; legend with dot + value + %.

## Phase 4 — System Prompt Chart Rules (`services/tools/registry.py`) ⬜
- [ ] line_chart → trends over time; vertical_bar_chart → discrete comparisons 2–10 items; pie_chart → part-to-whole only (≤6 slices); horizontal bar_chart for long labels; flat arrays, equal lengths.

## Phase 5 — Verification ⬜
- [ ] Line chart prompt → polyline + gradient + gridlines + hover.
- [ ] Vertical bar prompt → rounded bars, labels, units.
- [ ] Donut prompt → ring + centered total + %-legend.
- [ ] Multi-block: kpi_row + line_chart in one bubble, no duplicate headers.
- [ ] Fallback: mismatched lengths degrade only that block (unit test).