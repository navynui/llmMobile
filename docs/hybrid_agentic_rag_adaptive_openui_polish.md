# Spec: OpenUI Visual Polish & Rich Components for `llm-mobile`

## 1. Objective
Upgrade the existing Hybrid Agentic RAG + OpenUI rendering pipeline in **`llm-mobile`** (modular Python/FastAPI backend + reactive Lit frontend) from a table-only layout into a richer, more scannable visual experience.

**Goals:**
1. Eliminate redundant/nested `"OpenUI"` headers and empty search boxes above/below rendered tables.
2. Add **5 lightweight, high-impact visual components** directly in Lit (no heavy external chart libraries required unless already bundled).
3. Update the backend Pydantic validator (`openui_adapter.py`) and RAG system prompt so the local LLM selects the best component type automatically—while keeping safe fallback to plain Markdown.

---

## 2. Phase 1: Agent Inspection (Read-Only First)
Before editing code, inspect the existing `llm-mobile` codebase and report back:
* **Backend:** Locate `openui_adapter.py` (or equivalent OpenUI schema/parser), the chat router, and the system prompt defining `format: "openui"`.
* **Frontend (Lit):** Locate the Lit web component(s) responsible for rendering chat messages and OpenUI blocks (e.g., `<openui-renderer>`, `<chat-message>`, or data-table component). Check how CSS/theme tokens (dark slate background, emerald/blue accents, hairline borders) are shared across components.
* **Dependencies:** Confirm whether Chart.js or any SVG icon helper is already installed in `package.json`, or if pure CSS/inline SVG should be used.

---

## 3. UI Cleanup Fixes (Quick Wins)
Fix the visual clutter observed in the current OpenUI render:
* **Deduplicate nested headers:** Render the `OpenUI` mode pill/badge **only once** at the top of the assistant message bubble (alongside the collapsible tool-call pills). Do not render repeated `"OpenUI"` accordion headers inside individual child cards.
* **Conditional search/filter bar:** Only render the `"Search..."` input inside a table card if `rows.length >= 8`. For compact tables (e.g., Top 5 models or 2–4 row comparisons), hide the search bar to save vertical space.
* **Compact card padding:** Reduce nested border depth (`card > card > table`) so OpenUI blocks sit directly inside the message bubble with a single hairline border and clean spacing.

---

## 4. New OpenUI Component Types (Backend Schema + Lit Renderers)

Extend the OpenUI JSON schema (`openui_adapter.py`) to support a `blocks` array inside an `openui` response so the LLM can mix narrative text, KPIs, charts, and tables cleanly in one turn.

### Supported Block Types
| `type` | Purpose | Key Schema Fields |
|---|---|---|
| `kpi_row` | Bold stat tiles at the top of a response (e.g., Top Score, Avg tok/s, Total Models, OKF Docs) | `items: [{ label, value, subtext?, trend?, tone?: "emerald" \| "blue" \| "amber" \| "neutral" }]` |
| `data_table` | Enhanced table with optional **inline progress bars** & **color-coded type pills** | `title?, columns: [{ key, label, render?: "text" \| "mono" \| "bar" \| "badge", max? }], rows: [...]` |
| `comparison_card` | Side-by-side 2–3 column spec comparison with winner highlights | `title?, subjects: string[], metrics: [{ label, values: string[], winner_index?: number }]` |
| `tabs` | Group multiple tables/views under clickable tabs instead of stacking vertically | `tabs: [{ label, blocks: Block[] }]` |
| `bar_chart` | Minimal horizontal SVG/CSS bar chart for quick score/speed ranking | `title?, unit?, items: [{ label, value, tone? }]` |

### Lit Frontend Rendering Details
Implement each block as a reactive Lit sub-component or render method inside your existing OpenUI Lit component, reusing `llm-mobile`'s existing dark-mode CSS custom properties:
* **Inline Progress Bars (`render: "bar"`):** Render a muted track (`rgba(255,255,255,0.08)`) with an emerald/blue fill bar scaled to `value / (col.max || tableMax)`, plus the right-aligned monospace number.
* **Color-Coded Type Pills (`render: "badge"`):** Map common categories to soft tinted pills (e.g., `frontend` → blue, `backend` → emerald, `config` → amber, `agent` / `llm` → purple, fallback → slate).
* **Winner Badges (`comparison_card`):** Highlight the cell matching `winner_index` with a subtle emerald tint and tiny check/star badge.
* **Tab Switching (`tabs`):** Use a reactive Lit `@state() _activeTab = 0` property so switching between `Overview` | `Benchmarks` | `Config Diff` happens instantaneously with zero network round-trips.
* **Hover/Spacing:** Keep subtle zebra striping or row hover highlights, monospace tabular numerals (`font-variant-numeric: tabular-nums`), and hairline dividers consistent with the existing theme.

---

## 5. Backend Validation & Graceful Fallback (`openui_adapter.py`)
* Update Pydantic models for the new block types using discriminated unions (`Field(discriminator="type")`).
* Validate **per block** rather than rejecting the whole message: if 1 block in `blocks[]` is malformed, drop or degrade that single block to plain Markdown/preformatted text while still rendering the valid blocks (`kpi_row`, `data_table`, etc.).
* Keep the global fallback intact: if the entire OpenUI JSON payload fails to parse, strip broken tags and return `format: "markdown"`.

---

## 6. Updated System Prompt Rules (Adaptive Component Selection)
Update the Agentic RAG system prompt instructions for when to pick which format/block:
* **Plain Markdown:** Simple factual Q&A, single-paragraph explanations, or single-number lookups.
* **OpenUI (`kpi_row` + `data_table` / `bar_chart`):** Rankings (e.g., "Top 5 models"), benchmark summaries, or multi-row SQLite results. Use `render: "bar"` for numeric metrics like `score` and `tok/s`.
* **OpenUI (`data_table` with `render: "badge"`):** Directory/component listings from the OKF bundle (e.g., listing frontend/backend modules).
* **OpenUI (`comparison_card` or `tabs`):** Comparing 2–3 models, configs, or ships side-by-side. Use `tabs` whenever a response has **more than 2 distinct tables** so the chat stays compact.

---

## 7. Verification Checklist
1. **Prompt 1 (OKF Component List):** Renders a clean `data_table` with **color-coded type pills**, no redundant `"OpenUI"` nested header, and a search bar (since row count ≥ 8).
2. **Prompt 2 (Top 5 Benchmark Models):** Renders a `kpi_row` above the table, **inline progress bars** for `Score` and `tok/s`, and **no search bar** (since row count < 8).
3. **Prompt 3 (Model/Config Comparison):** Renders a `comparison_card` with winner badges or `tabs` grouping Overview / Benchmarks / Details—no triple-stacked vertical tables.
4. **Fallback Test:** Inject a broken block inside `blocks[]` and verify valid sibling blocks still render while the broken block degrades cleanly to Markdown.
