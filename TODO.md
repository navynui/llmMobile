# Video Generator (tela) — Implementation Plan

> Status: **✅ Implemented (2027-01-01).** Video Generator card lives below Image Edit in the Generator tab and is backed by the host's `tela serve` HTTP API. Run `tela serve --models ~/.tela/models --vram-budget 11gb --listen 0.0.0.0:8765 --start-free` on the host (`127.0.0.1` is not reachable via `host.docker.internal`); `llm-mobile` calls it via `TELA_URL` (default `http://host.docker.internal:8765`, optional `TELA_API_KEY` / `TELA_API_KEY_FILE`).

## Target UX (delivered)

Generator tab order:
- [x] 🎨 Image Generator (`renderForm`)
- [x] 🖌️ Image Edit (`renderEditForm`)
- [x] 🎬 **Video Generator** (`renderVideoForm`)
- [x] Generation Queue (shared with image jobs, shows video previews + lightbox for video jobs)

Video form fields (delivered):
- [x] **Prompt** textarea (dialogue/voice cues supported).
- [x] **Resolution** dropdown: `736x1280`, `1280x736`, `1024x1024`, `480x832`, `832x480`, `512x512`.
- [x] **Duration (seconds)**: default **5 s**, clamped 1–10 s; backend computes `frames = round(duration * 24)`.
- [x] **Steps**: default **8**, clamped 1–50.
- [x] **Audio** checkbox (default ON → `audio=generate`; OFF → `audio=none`).
- [x] **First frame (optional)**: image upload sent as `input_reference` data URI; **omitted entirely** when absent.
- [x] **Generate Video** button with submitting/error states.
- [x] Fixed defaults baked into the backend: host `tela serve`, `--vram-budget 11gb` (host side), output MP4 into `IMAGE_GEN_OUTPUT` as `video-0001.mp4` … `video-9999.mp4` (wrap to next free slot after 9999).

## Phase 0 — Integration contract ✅

- [x] **Transport:** host `tela serve` HTTP API via `host.docker.internal:8765` (`services/video/client.py`), optional Bearer/X-API-Key auth.
- [x] Contract verified: `GET /health`, `POST /v1/videos` (JSON only; **no `fps` field** — tela rejects it), poll `GET /v1/videos/{id}`, download `GET /v1/videos/{id}/content`, delete `DELETE /v1/videos/{id}`, release VRAM `POST /free`.
- [x] Resolution whitelist, 24 fps, 1–10 s duration, audio toggle, optional first frame, first-frame copy persisted with sidecar.

## Phase 1 — Backend video service + queue integration ✅

- [x] `services/video/client.py` — `tela serve` HTTP adapter (health/submit/poll/list/delete/download/free, error parsing).
- [x] `services/video/service.py` — validation, frames calc, atomic output naming/sidecar, first-frame upload + copy, progress polling, cancellation, `.part` cleanup.
- [x] Output naming `video-0001.mp4` … `video-9999.mp4` with wrap-around after 9999, sidecar `video-NNNN.json`, atomic `.part` → rename.
- [x] Shared `IMAGE_GEN_OUTPUT`; uploads under `IMAGE_GEN_OUTPUT/.video_uploads/`.
- [x] Queue item uses `model: "tela-video"`, reuses `_queue_lock`/persistence/SSE/cancel/clear.
- [x] Worker dispatches video jobs serially with image jobs; video-only queues don't start ComfyUI; progress updates, cancellation, push notifications, `POST /free` before next non-video job/queue end.
- [x] Pre-flight resource gate: `services/video/capacity.py` fail-closed MQTT RAM/VRAM gate (11 GB VRAM + RAM reserve) + tela `/health`; unloads llama/Strata and frees/stops ComfyUI before rendering; existing LLM cooldown/reload behavior preserved.
- [x] Guards: `is_video_active()` blocks llama/Strata load/chat/benchmark paths and ComfyUI capacity/start during active video jobs (HTTP 409 / `video_job_active` blocker).

## Phase 2 — Backend API ✅

- [x] `POST /api/generate/video` (multipart: `prompt`, `resolution`, `duration_seconds`, `steps`, `audio`, optional `first_frame`) with validation/clamps and 503 pre-flight refusal.
- [x] Uploaded first frame stored under `IMAGE_GEN_OUTPUT/.video_uploads/`; removed on failed submit.
- [x] `POST /api/generate/video/{queue_id}/rerun` re-queues video items from stored metadata + first frame.
- [x] `GET /api/video/status` (tela reachability/readiness + video defaults/resolutions).
- [x] `GET /api/video/capacity` (structured pre-flight report).
- [x] Routes registered in `app/main.py`; constants/helpers in `utils/common.py` (`MODEL_TELA_VIDEO`, `get_tela_url`, `get_tela_api_key`, `get_tela_headers`).

## Phase 3 — Frontend Video Generator UI ✅

- [x] `src/components/generator-tab/_templates.js`: `renderVideoForm(ctx)` card rendered below `renderEditForm` and before `renderQueue`; prompt, resolution, duration + live frames hint, steps slider, audio checkbox, first-frame file input, status chip, errors, submit button.
- [x] `src/components/generator-tab.js`: reactive video props, `localStorage` prefs (`vid_resolution`, `vid_duration`, `vid_steps`, `vid_audio`), `_submitVideo()`, status polling.
- [x] `src/components/generator-tab/_logic.js`: `VIDEO_RESOLUTIONS`, `VIDEO_FPS = 24`, `computeVideoFrames`, `submitVideoTask` (multipart, offline error), video rerun branch, `refreshVideoStatus`.
- [x] Queue rendering: video `<video>` preview, video lightbox support, `_workflowLabel`/`_subText` for `tela-video`.
- [x] Styles for video form/preview/lightbox; `public/sw.js` `CACHE_NAME` bumped (`llm-mobile-v44`) and video/range requests bypass cache; `npm run build` passes.

## Phase 4 — Gallery & output playback ✅

- [x] `services/gallery_svc.py`: `.mp4` included in browse (`media_type: "video"`, `is_video: true`, sidecar metadata resolution/duration/frames/fps/steps/audio/first_frame) and orphan-sidecar cleanup.
- [x] Gallery grid/video badge, lightbox `<video controls>`, metadata inspector, image-only regenerate hidden for videos, delete label adapted.
- [x] Verified `/images` StaticFiles serves MP4 range requests; service worker bypasses video/Range requests.

## Phase 5 — Tests, docs & deployment ✅

- [x] Backend tests (`tests/test_video.py`): validation/resolutions/frames, naming + 9999 wrap, first-frame upload/copy/cleanup, mocked tela adapter success/failure/cancel/progress, client payload contract (no `fps`), capacity gate, guards, queue submit/rerun/cancel, gallery video browse. Full suite: **133 passed**.
- [x] Manual QA plan documented; live adapter contract verified against `tela serve` v0.6.3.
- [x] Docs updated: `AGENTS.md` Video Generator section + modularization note; `README.md` feature, layout, API table, env.
- [x] `/home/nui/llmaCPP/docker-compose.yml` adds `TELA_URL` (deployed as `http://host.docker.internal:8787`; code default is `:8765`, optional API key env/file). Host user unit `~/.config/systemd/user/tela-serve.service` runs `tela serve --listen 0.0.0.0:8787 --start-free --idle-unload-seconds 900` (ufw allows 8787, not 8765).
- [x] Rebuild/deploy `llm-mobile` executed (`docker compose build llm-mobile && docker compose up -d --no-deps llm-mobile`); container verified reachable to host tela and bundle hash `index-DC_9tWJs.js` matches `CACHE_NAME` v44 bump.

## Resolved Decisions

- [x] **tela transport:** host `tela serve` HTTP API via `host.docker.internal:8765`; no GPU/tela in container; optional API key supported.
- [x] **Smaller resolution presets:** `736x1280`, `1280x736`, `1024x1024`, `480x832`, `832x480`, `512x512`.
- [x] **FPS / duration:** 24 fps, `frames = round(seconds × 24)`, 1–10 s (default 5 s → 120 frames).
- [x] **Audio:** checkbox defaults ON (`generate`), OFF = `none`; steps user-editable default 8; `--vram-budget 11gb` host-side.
- [x] **First frame:** optional, `input_reference` data URI, omitted when absent, no aspect/resolution constraint; copied into output folder for reproducibility.
- [x] **Queue/output naming:** shared Generation Queue, serialized with image jobs, `video-0001.mp4` … `video-9999.mp4` (start at 0001, increment, wrap after 9999), outputs in `IMAGE_GEN_OUTPUT`.
- [x] **ComfyUI/LLM behavior:** unload llama/Strata + free/stop ComfyUI before rendering; block conflicting loads/ComfyUI starts while video active; free tela VRAM and follow existing cooldown/reload afterward.

---

# TODO: Chat Tab RAG & OpenUI Bar/Chart Fixes + Modernization Plan

> Last audited: 2026-12-25. Planning only — **no implementation started yet**.
> Previous completed milestone: 2026-12-24 spec & hardening (v23 → v38); see git history (`be1cee1` and earlier).

## Current State & Root Causes (Why Bars & Charts Don't Show as Expected)

Inspection of the current custom JSON OpenUI stack (`services/rag/openui.py`, `services/tools/registry.py`, `services/tools/chat.py`, `src/components/chat-tab/_formatting.js`, `src/components/openui-renderer.js`) found several concrete bugs behind missing, broken, or mis-triggered bars and charts:

### Rendering Bugs (`src/components/openui-renderer.js`)
- **`pie_chart` invisible when `donut: false`** (line 222): sets `background: ${stops}` without wrapping in `conic-gradient(...)` — invalid CSS makes the entire pie disappear.
- **Double HTML escaping**: `_formatting.js` escapes `&`, `<`, `>` before `JSON.parse`, and `openui-renderer.js` calls `esc()` again inside Lit `html` templates (which already auto-escape). Labels/titles containing `&`, `<`, `>` render literal entities (`&amp;`, `&lt;`).
- **`vertical_bar_chart` drops multi-series & lacks polish** (lines 191–207): renders only `series[0]` (ignores additional series), no legend, no Y-axis/gridlines, no unit, no hover highlight, `Math.max(3, ...)` makes `0` look like a visible bar, negative values break scaling, and `slice(0, 8)` truncates model names.
- **`bar_chart` mobile & scale issues** (lines 135–149): fixed `width: 38%` label and `width: 70px` value squeeze/clip on narrow mobile screens; negative values produce invalid negative CSS widths; small ratios/deltas (`max = Math.max(1, ...)`) look nearly invisible; no hover tooltip for truncated labels.
- **`line_chart` SVG fragile & layout clips** (lines 153–189): still uses inline `<svg>` (which `TODO.md` previously noted was invisible in some browser tests — root cause not yet isolated); single data point divides by `max(1, 0)` and draws a full-width triangle; `PL=10` collides Y-axis text with lines; `PT=14` clips max-value hover tooltip; X-axis labels overlap when `labels.length > 6`.
- **`pie_chart` minor bugs** (lines 209–232): center hole hardcoded to `#0b1220` (mismatches `--bg-card`); ignores `block.unit` and formats integers as `.0`; `this._hi` hover state is set but never applied to slices/legend; partial tone omission collapses remaining slices to `CT.blue`.
- **`data_table` incomplete** (lines 79–96): `if (rows.length >= 8)` is an empty stub (no search/filter/sort); `render: "bar"` inline bars compress poorly on narrow screens.
- **Flicker & state reset during streaming** (lines 25–31): `dataset.payload` is parsed once in `connectedCallback()`, while `formatMessage()` sets `.innerHTML` on every streamed chunk — recreating `<openui-renderer>` repeatedly and resetting `_activeTab` / `_hi`.

### Extraction, Auto-Chart & Trigger Bugs (`src/components/chat-tab/_formatting.js`, `services/rag/openui.py`, `services/tools/chat.py`)
- **No word boundaries on chart intent regex** (`chat.py` lines 222, 315, 388; `_formatting.js` line 321): `/pie|bar|column|line|chart/i` matches `"piece"`, `"pipeline"`, `"online"`, `"baseline"`, `"outline"`, `"guidelines"`, `"toolbar"`, `"sidebar"`. Regular RAG questions falsely bypass Q&A cache, trigger forced `data_table (Model/Score)` retries, and append bogus `"Auto chart"` blocks.
- **Auto-chart reads the WRONG user message** (`_formatting.js` line 319): looks up the **latest** user message in the entire `ctx.messages` array instead of the user message paired with each assistant message. Asking `"show a bar chart"` on turn 3 retroactively attaches `"Auto chart"` to earlier turns' tables!
- **Auto-chart parsing hazards** (`_formatting.js` lines 324–367):
  - Matches the *first* fenced block (`fm`), which may be SQL/code instead of `data_table`.
  - Independent `.filter()` on `labels` and `values` can misalign rows if any cell is empty/non-numeric.
  - Formatted numbers (`"85%"`, `"12.3 t/s"`, `"1,200"`, `**18.5**`) evaluate to `NaN` and break numeric-column detection.
  - Runs while the message is still streaming (half-formed tables flash wrong charts).
  - Hardcodes title `'Auto chart'` and misses loose `{component: "Chart", chart_type: ...}` blocks in its skip regex.
  - Appends placeholder directly without `\n\n`, wrapping block-level `<openui-renderer>` inside `<p>`.
- **Only 1 UI block extracted on frontend; loose shapes rejected before normalization**:
  - `_formatting.js` lines 375–402 uses `if` (single fence) instead of looping like backend `openui.py`, so a second fence (e.g., after correction retry) renders as raw JSON text.
  - Both `_formatting.js` (line 384) and `services/rag/openui.py` (line 62) reject bare block objects (`{"type": "bar_chart", ...}`), bare `{"type": "blocks", ...}`, and loose `Chart` objects unless wrapped in ```` ```ui ```` — even though normalization helpers already exist.
- **Backend correction retry produces messy concatenated replies** (`services/tools/chat.py` lines 90–116):
  - Streams prose-only answer to the client first, then silently streams a second reply appended to the same message.
  - Hardcodes `(columns Model/Score)` even for non-benchmark (e.g., CMMS fleet) queries.
  - Asks for `data_table` instead of the requested chart block (`bar_chart` / `vertical_bar_chart` / `line_chart` / `pie_chart`).
  - Retry check ignores ```` ```json ```` UI blocks and space-aligned tables.
- **Live streaming bypasses backend OpenUI validator**: `services/rag/openui.py` (`parse_ui_response`) is only called inside `_maybe_cache()`, not during stream validation, and client `validateUiNode()` omits `_chart_shape_ok` / `_pie_ok` checks — malformed charts reach `<openui-renderer>` unchecked and can throw or render empty boxes.
- **Unguarded float conversion**: `_normalize_chart_obj` (`openui.py` line 172) does `float(d.get("value", 0))` without catching `TypeError`; `_chart_items` drops an entire chart block on one bad item.

### System Prompt Gap (`services/tools/registry.py`)
- `RAG_SYSTEM_PROMPT` (lines 198–207) lists 7 block names with **zero JSON schema examples** (no field names like `items: [{label, value}]`, `labels`, `series: [{name, values}]`, `columns: [{key, label, render}]`, `rows`, `subjects`, `metrics`, `donut`, `unit`, `tone`). Small local models must guess the shape, driving all the fragile normalization and fallback hacks.
- No concise decision rule for picking horizontal `bar_chart` vs `vertical_bar_chart` vs `line_chart` vs `pie_chart`.

### Repo Asset Note
- `chart.js` **`^4.5.1`** is **already installed** in `package.json` and used by `<benchmark-bubble-chart>` (`src/components/benchmark-bubble-chart.js`). The original "zero external chart library" constraint no longer saves bundle weight.

---

## Phased Improvement Plan

### Phase 1: Immediate Correctness & Rendering Bug Fixes — ✅
- [x] **Fix `pie_chart` CSS & styling** in `src/components/openui-renderer.js` (now rendered with Chart.js doughnut/pie — fixes invisible `donut: false`, center hole contrast, `block.unit`, integer formatting, legend↔slice hover sync, and distinct auto-palette).
- [x] **Fix double HTML escaping** (extract UI fences from raw text before HTML-escaping in `_formatting.js`; removed redundant `esc()` inside Lit `html` templates in `openui-renderer.js`).
- [x] **Fix `bar_chart` & `vertical_bar_chart`** (Chart.js horizontal + multi-series grouped vertical bars with legends, gridlines, Y-axis ticks, units, value labels, negative/zero/small-range handling, and responsive truncation/tooltips).
- [x] **Fix `line_chart` layout & SVG visibility** (replaced inline `<svg>` with Chart.js `<canvas>` for consistent rendering across Chrome & Firefox on Linux; single-point safe, gradient area fill, multi-series legend, auto-skip ticks).
- [x] **Fix `data_table` mobile & interactivity** (search input when rows ≥ 6, numeric-aware clickable column sort, improved `render: "bar"` layout).
- [x] **Fix block-level placeholder wrapping** (OPENUI placeholders surrounded by `\n\n` so `<openui-renderer>` is never nested inside `<p>`).

### Phase 2: Extraction, Validation, Intent & Streaming Pipeline Cleanup — ✅
- [x] **Tighten chart-intent detection (word boundaries + chart phrasing)** in `services/rag/openui.py` (`detect_chart_intent`) and `src/components/chat-tab/_formatting.js` (`detectChartIntent`).
- [x] **Scope auto-chart strictly to paired user turn & finished messages** (`m.prompt` + `m.done`, aligned `(label, value)` tuples, formatted number parsing, metric header title, skips when any valid chart block was extracted).
- [x] **Unify extraction & normalization between backend and frontend** (multi-fence loop, bare blocks/loose `Chart`/`` ```json `` support, full chart validation parity, guarded float conversion).
- [x] **Fix backend chart correction retry UX** (`services/tools/chat.py`: `replace_content` SSE event for pure tool-XML retries; non-streaming validated `` ```ui `` chart-block retry matching requested `chart_kind` and actual queried data — no hardcoded `Model/Score` — appended cleanly).
- [x] **Stabilize `<openui-renderer>` during streaming** (`data-streaming="true"` disables Chart.js re-animation while tokens stream; proper instance cleanup on payload change & disconnect).
- [x] **Q&A cache guard**: never cache prose-only answers to explicit chart requests.

### Phase 3: System Prompt & Small-Model Reliability — ✅
- [x] **Upgrade `RAG_SYSTEM_PROMPT`** (`services/tools/registry.py`) with compact 1-line JSON schema examples for all 7 block types and chart-selection rules.
- [x] **Expand `demo` command** (`src/components/chat-tab/_api.js`) to cover multi-series `vertical_bar_chart`, `line_chart`, `bar_chart` with units, `pie_chart` (donut + `donut: false`), `kpi_row`, `comparison_card`, and 8-row searchable/sortable `data_table`.

### Phase 4: Rendering Engine & OpenUI Modernization
- [x] **Option B chosen & implemented:** `<openui-renderer>` charts now use bundled **`chart.js` `^4.5.1`** (zero new deps, crisp on Chrome & Firefox on Linux, same simple flat JSON schema for models).
- [x] **Option C evaluated — stay on JSON ` ```ui ` for now** (`docs/openui_lang_vs_json_eval.md`, 2026-12-25; `@openuidev/lang-core` `v1.4.2`):
  - Benchmarked Lang vs JSON side-by-side on **Strata Swift Qwen4** (`swift-qwen4-35b-a3b-gsq-rco-iq3_xxs`, `reasoning_effort=low`) using the real RAG tool loop: 11 real prompts covering all 7 block types + OKF Markdown + follow-up donut, at temp 0.2 and temp 1.0.
  - **Accuracy is a tie at temp 0.2 (11/11 both); at temp 1.0 JSON 10/11 vs Lang 9/11.** Failure modes: Lang rejected string chart values (`"97"`) via strict Zod `z.number()` and an object-shaped `series`; JSON only failed on imitated `<tool_call>` XML (already covered by the production retry guard) plus one multi-fence case the frontend renders.
  - **Lang costs ~58% more prompt tokens per API call** (generated prompt 6,674 chars vs JSON's 1,733, re-sent every tool round): +50–77% total prompt tokens and +14–27% wall time. Output-token savings did **not** materialise (completion tokens +5.9% overall; Qwen4 added extra `KpiRow`/`tone` fields).
  - JSON's tolerant validator already handles numeric-string coercion, loose shapes and multi-fence output; a Lang integration would need `z.coerce.number()` + parser-error feedback retries just to reach parity. Lang's streaming parser / `$variables` / `@functions` / `Query` remain relevant only if interactive UI becomes a requirement.
  - Follow-up noted: align backend `parse_ui_response()` (keeps only the last valid fence) with the frontend renderer (renders all fences).
  - Not yet benchmarked on smaller primary GGUF models — revisit Option C only if they show worse JSON adherence or interactive controls are wanted.

### Phase 5: Testing, Verification & Build Discipline
- [x] Expanded `tests/test_rag.py` (chart intent false positives, loose `Chart` + `` ```json `` fence, formatted numbers, invalid chart rejection).
- [x] Add frontend unit tests (jsdom script for `formatMessage()` double-escape, multi-fence, paired `m.prompt`, streaming skip, formatted numbers).
- [x] Manual browser check in Chrome & Firefox on Linux — `demo` verified visually OK on both (2026-12-25, manual run).
- [x] Rebuild Docker container (`/home/nui/llmaCPP`) after the v39/v40 frontend changes (done with the 2027-01-01 video-generator deploy: `index-DC_9tWJs.js`, cache v44).

---

## Latest OpenUI Research & Improvement Pointers (as of Dec 2026)

This repo currently uses a **custom JSON ` ```ui ` block protocol** — *not* the official OpenUI standard. The official OpenUI ecosystem has matured significantly:

### Latest Versions & Repositories
- **Official repo:** [thesysdev/openui](https://github.com/thesysdev/openui) (releases: [github.com/thesysdev/openui/releases](https://github.com/thesysdev/openui/releases)) · Docs: [openui.com](https://www.openui.com)
- **`@openuidev/lang-core` `v1.3.1`** (Dec 2026) — **Framework-agnostic** core (parser, streaming parser, Zod component library contracts, `generateSystemPrompt` / `promptOptions`, runtime evaluation). **No React required** — directly usable from **Lit / Web Components / vanilla JS**.
- **`@openuidev/react-lang` `v1.3.1`** (Dec 2026) — React bindings & `<Renderer />`.
- **`@openuidev/react-ui` `v0.20.7`** (Dec 2026) — Pre-built UI & chart library (not recommended directly here since `llmMobile` is Lit, not React, but a useful API/design reference).
- Other official bindings: `@openuidev/vue-lang`, `@openuidev/svelte-lang`, `@openuidev/angular-lang`, plus SwiftUI / Jetpack Compose mobile runtimes.

### Key OpenUI Lang 1.0+ Capabilities Worth Adopting
1. **Compact line-oriented positional syntax (up to ~67% fewer tokens vs JSON):**
   ```openui
   root = Card([header, chart])
   header = Header("Benchmark Scores", "Top 6 models")
   chart = BarChart(labels, [series])
   labels = ["Model A", "Model B", "Model C"]
   series = Series("avg_score", [92.1, 88.4, 84.0])
   ```
   Directly addresses the #1 pain point for local P100/GTX 1060 models: fewer output tokens = lower latency, fewer syntax errors, and less truncation.
2. **Progressive streaming parser (`createStreamingParser`):**
   Parses statements line-by-line as tokens arrive (no waiting for closing `}` braces). Structure renders immediately, then data fills in — eliminates the blank wait and flicker.
3. **Auto-generated system prompts (`generateSystemPrompt` / `promptOptions` / `toJSONSchema`):**
   Single source of truth between component schemas (Zod) and LLM prompt instructions. Prevents prompt-vs-renderer drift (like our current `RAG_SYSTEM_PROMPT` omitting every field name).
   *Lit integration pattern:* `createLibrary(...)` → `library.toJSONSchema()` → `createParser(schema, 'root')` or `createStreamingParser(schema)` → map parsed AST nodes in `<openui-renderer>`.
4. **Expanded chart component set & props:**
   Standard primitives in `@openuidev/react-ui` cover `BarChart` (with `variant`: `default` / `grouped` / `stacked`, `xLabel`, `yLabel`, `height`, `stackGroups`), `LineChart`, `PieChart`, `AreaChart`, `RadarChart`, `ScatterChart`, and `RadialChart`. Worth aligning our own block/component props (even if rendered with `chart.js`).
5. **Reactive client state (`$variables`):**
   Two-way binding for interactive controls generated by the LLM (e.g., switching Bar ↔ Pie ↔ Line, live table search box, threshold filter slider) without another LLM round-trip.
6. **Client-side `@functions`:**
   Built-in / custom inline functions (`@Filter`, `@Sort`, `@Sum`, `@Round`, etc.) evaluated locally on streamed data for instant derived metrics and filtered views.
7. **Declarative `Query` / `Mutation` primitives:**
   Connects UI blocks directly to read-only endpoints/tools with automatic dependency re-fetching when `$variables` change, plus `idle`/`loading`/`success`/`error` states. *(Future option — keep backend-orchestrated SQL tool loop as the safe boundary first.)*

### Fit / Tradeoff Guidance for `llmMobile`
- **Do NOT pull in `@openuidev/react-ui` / `@openuidev/react-lang`** — unnecessary React runtime alongside Lit.
- **Do consider `@openuidev/lang-core` + `zod` + existing `chart.js`** (Option C) only if interactive controls are needed; evaluation on 2026-12-25 (see `docs/openui_lang_vs_json_eval.md`) found accuracy parity on Qwen4-35B-A3B at temp 0.2 but ~58% higher prompt tokens per call and +14–27% wall time from the larger generated prompt. Re-test on smaller primary GGUFs only if JSON adherence proves to be a problem.
- **Short-term win:** Ship Phases 1–3 first to fix broken rendering, false triggers, and missing prompt schemas immediately; use `chart.js` (Option B) if SVG/CSS rendering still misbehaves; then run the `@openuidev/lang-core` spike as a clean Phase 4 evaluation.

## Decisions to Confirm Before Implementation
1. **Chart rendering backend:** Harden pure CSS/SVG (Option A) vs switch `<openui-renderer>` charts to the already-installed **`chart.js`** (Option B)?
2. **Protocol direction:** Improve current JSON ` ```ui ` schema (Phases 1–3) first, then run a side-by-side eval of **`@openuidev/lang-core`** (Option C) on Strata / primary models?
3. **Correction retry policy:** Keep backend chart retry (fixed to emit a clean replacement + proper schema) or rely on improved prompt examples + client fallback?
4. **Target browser check:** Which browser/device showed invisible SVG blocks earlier, so we can reproduce and verify `line_chart` directly?
