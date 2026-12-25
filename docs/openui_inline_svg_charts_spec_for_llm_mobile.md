# Spec: OpenUI Inline SVG Charts (`line_chart`, `vertical_bar_chart`, `pie_chart`) for `llm-mobile`

## 1. Objective
Extend the existing OpenUI renderer in **`llm-mobile`** (modular Python/FastAPI backend + reactive Lit frontend) with **three zero-dependency, pure inline SVG chart components**:
1. **`line_chart`** — Multi-series trend lines over time (with optional area fill & hover tooltips).
2. **`vertical_bar_chart`** — Vertical column chart for comparing discrete categories or grouped metrics.
3. **`pie_chart`** — Pie or **donut** chart for part-to-whole breakdowns (≤ 6 slices recommended) with an interactive legend.

**Constraints:**
* **Zero external chart libraries:** Pure inline `<svg>` + CSS inside Lit web components to keep bundle size tiny and match `llm-mobile`'s existing dark-mode palette effortlessly.
* **Flat JSON schemas:** Keep arrays flat (`labels: []`, `values: []`) so local `llama.cpp` models emit valid JSON reliably.
* **Graceful degradation:** Reuse existing per-block Pydantic validation in `openui_adapter.py` so a malformed chart degrades to plain Markdown without breaking sibling blocks.

---

## 2. Phase 1: Agent Inspection (Read-Only First)
Before editing code, inspect `llm-mobile` and report:
* Exact path to `openui_adapter.py` (where discriminated union blocks like `kpi_row`, `data_table`, `bar_chart` are validated).
* Exact path to the Lit OpenUI renderer component (where block types are switched and rendered).
* Existing color/tone CSS tokens (`emerald`, `blue`, `amber`, `purple`, `slate`/`neutral`) used across OpenUI cards.

---

## 3. Backend Schema Extension (`openui_adapter.py`)

Add three new Pydantic models to the existing `blocks` discriminated union (`Field(discriminator="type")`).

### Shared Tone Palette
Support existing tone names: `"emerald" | "blue" | "amber" | "purple" | "neutral"`.

### 1. `line_chart`
Best for time-series, benchmark progression over dates, or latency/progress curves.
```python
class ChartSeries(BaseModel):
    name: str
    values: list[float]
    tone: Literal["emerald", "blue", "amber", "purple", "neutral"] = "emerald"

class LineChartBlock(BaseModel):
    type: Literal["line_chart"]
    title: str | None = None
    labels: list[str]
    series: list[ChartSeries]
    unit: str | None = None
    area: bool = True  # subtle gradient fill under primary line
```
**Validation rule:** Reject block if `len(labels) == 0` or any series has `len(values) != len(labels)`.

### 2. `vertical_bar_chart`
Best for comparing discrete categories, models, or periods side by side.
```python
class VerticalBarChartBlock(BaseModel):
    type: Literal["vertical_bar_chart"]
    title: str | None = None
    labels: list[str]
    series: list[ChartSeries]
    unit: str | None = None
```
**Validation rule:** Same length check as `line_chart`. Supports single-series and grouped multi-series bars.

### 3. `pie_chart`
Best for proportions, budget/status splits, or model counts by category.
```python
class PieSlice(BaseModel):
    label: str
    value: float
    tone: Literal["emerald", "blue", "amber", "purple", "neutral"] = "blue"

class PieChartBlock(BaseModel):
    type: Literal["pie_chart"]
    title: str | None = None
    donut: bool = True  # default to sleek donut style
    items: list[PieSlice]
    unit: str | None = None
```
**Validation rule:** Reject block if `len(items) == 0` or total sum of `value <= 0`. Auto-assign distinct tones if the LLM emits identical tones for all slices.

---

## 4. Lit Frontend Inline SVG Rendering Details

Implement three lightweight render methods (or sub-components) inside your existing OpenUI Lit renderer using responsive `viewBox` attributes and dark-mode CSS custom properties:

### Shared Styling Rules
* Wrap every chart in the same single-border dark card used by `data_table` and `bar_chart` (no nested borders).
* Color mapping:
  * `emerald`: `#10b981`
  * `blue`: `#3b82f6`
  * `amber`: `#f59e0b`
  * `purple`: `#a855f7`
  * `neutral`: `#94a3b8`
* Gridlines: subtle horizontal dashed strokes (`rgba(255, 255, 255, 0.08)`).
* Axis labels & numbers: `11px`, muted slate (`#94a3b8`), `font-variant-numeric: tabular-nums`.
* Interactive hover: use a lightweight `@state()` hovered index to show a clean floating tooltip or highlight the active point/bar/slice (zero dependencies).

### `line_chart` SVG Implementation
* `viewBox="0 0 600 220"`, `width: 100%; height: auto`.
* Compute `yMin` (0 or slightly below min) and `yMax` (slightly above max) with 3–4 horizontal gridlines.
* Render each series as `<polyline>` (or smooth `<path>`) with `stroke-width="2.5"`, `fill="none"`, and `<circle r="3.5">` data points.
* When `area: true` and `series.length === 1`, add a subtle vertical `<linearGradient>` fill (20% opacity fading to 0%).
* Render a compact legend row above the SVG when `series.length > 1`.

### `vertical_bar_chart` SVG Implementation
* `viewBox="0 0 600 220"`, `width: 100%; height: auto`.
* Divide plot width into `labels.length` slots; group multiple series bars side by side inside each slot with rounded top corners (`rx="4"`).
* Show value labels above bars when `labels.length <= 8` and `series.length === 1`.
* Highlight hovered bar (`opacity: 1` vs `0.75`).

### `pie_chart` SVG Implementation
* `viewBox="0 0 180 180"`, centered circle (`cx="90" cy="90" r="70"`).
* Use `stroke-dasharray` and `stroke-dashoffset` segments rotated `-90deg` so slices start cleanly at 12 o'clock:
  * **Donut (`donut: true`):** `stroke-width="28"`, `fill="none"`, display the total sum centered inside the ring.
  * **Pie (`donut: false`):** Use SVG arc paths (`<path d="M 90 90 L ... A ... Z">`).
* Display a clean responsive **legend** beside the ring (`label`, color dot, raw value, and computed percentage `%`).

---

## 5. System Prompt Update (Chart Selection Rules)
Add these concise rules to the Agentic RAG system prompt so the local LLM picks the right chart automatically:
* **`line_chart`:** Use for trends over time (dates, timestamps, versions, sequential benchmark runs).
* **`vertical_bar_chart`:** Use for comparing discrete categories or grouped metrics across 2–10 items (e.g., comparing `tok/s` across backends or models).
* **`pie_chart`:** Use **only** for part-to-whole breakdowns where values sum to a meaningful total (ideally ≤ 6 slices, e.g., file counts by type or status distribution).
* **Keep `bar_chart` (horizontal):** Still preferred for long text labels (like long model names).
* **Always use flat arrays:** `labels` and `series[].values` must have the exact same length.

---

## 6. Verification Checklist
1. **Line Chart:** Ask `"Plot the benchmark tok/s trend over time as a line chart"` → renders smooth SVG polyline, gradient fill, gridlines, and hover values.
2. **Vertical Bar Chart:** Ask `"Compare average tok/s across backends using a vertical bar chart"` → renders rounded vertical bars with clear labels and units.
3. **Pie / Donut Chart:** Ask `"Show the breakdown of OKF docs or models by category as a donut chart"` → renders SVG donut ring with centered total and percentage legend.
4. **Multi-Block Layout:** Confirm a `kpi_row` + `line_chart` render together cleanly in one message bubble with no duplicate `"OpenUI"` headers.
5. **Fallback Safety:** Send a mismatched `labels` / `values` array length in a test payload and verify `openui_adapter.py` degrades only that block cleanly to Markdown without crashing the UI.