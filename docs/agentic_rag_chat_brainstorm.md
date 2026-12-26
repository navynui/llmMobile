# Agentic RAG Chat — Brainstorm & Phased Roadmap

> **Date:** 2026-12-26  
> **Scope:** Chat tab & Agentic RAG (`services/tools/`, `services/rag/`, `src/components/chat-tab/`, `src/components/openui-renderer.js`, `src/llm-app.js`, `services/push_svc.py`, `public/sw.js`)  
> **Goal:** Design solutions for (1) context-aware Q&A caching on follow-ups, (2) Gantt chart rendering for plans/schedules/events, (3) context window tracking & compaction, and (4) resilient background runs across tab/app switches and mobile PWA suspend.

---

## Current-State Findings (Code Audit)

Before diving into design, inspecting the current codebase surfaced four important facts (including **three real bugs/gaps** directly affecting these topics):

| Area | File & Lines | Finding |
|---|---|---|
| **QA cache keying** | [qa_cache.py](file:///home/nui/dev/llmMobile/services/rag/qa_cache.py#L86), [chat.py](file:///home/nui/dev/llmMobile/services/tools/chat.py#L293) | Tier-1 lookup matches raw `query_norm` globally with **zero conversation context**. `"ok"`, `"yes"`, `"go ahead"` can be cached once and replayed in unrelated conversations. |
| **QA cache Tier-2 bug** | [qa_cache.py](file:///home/nui/dev/llmMobile/services/rag/qa_cache.py#L92-L104) | The Tier-2 FTS near-match query selects `cols[1:]` (omitting `c.id`), then builds `row = (near[0],) + tuple(near[1:])` — **every column after index 0 is shifted by 1** on fuzzy hits. |
| **Follow-up history bug** | [_api.js](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L384) | `const prevCount = Math.min(ctx.messages.length - 2, ctx.messages.length)` runs **before** appending the current user message, silently **dropping the previous user+assistant pair** on normal turns (including an offer the user is saying `"yes"` to). Also line 405 re-sends old `<think>` blocks verbatim on every turn. |
| **Tab switch & background** | [_templates.js](file:///home/nui/dev/llmMobile/src/llm-app/_templates.js#L27-L40), [chat-tab.js](file:///home/nui/dev/llmMobile/src/components/chat-tab.js#L46-L56) | `switch (ctx.currentRoute)` **unmounts `<chat-tab>`** when navigating to another in-app tab. The live `fetch()` continues detached; returning mounts a fresh `<chat-tab>` from stale `localStorage` coerced to `done: true`. Backend `chat_with_tools()` runs inside the HTTP `StreamingResponse` generator, so a dropped mobile socket can abort the entire RAG loop. |
| **Unused timings & slots** | [chat.py](file:///home/nui/dev/llmMobile/services/tools/chat.py#L578), [docker_svc.py](file:///home/nui/dev/llmMobile/services/docker_svc.py#L428) | `_sse_timings()` exists but is never emitted in the tool loop; `get_server_slots_status()` queries `/slots` (which exposes `n_ctx` on llama-server) but chat never reads it. |
| **Push infra already exists** | [push_svc.py](file:///home/nui/dev/llmMobile/services/push_svc.py#L82-L110), [sw.js](file:///home/nui/dev/llmMobile/public/sw.js#L86-L129) | Web Push + Service Worker notification click routing are already wired up (just extend `send_push` to accept a `url` instead of defaulting to `/#/generate`). |

---

## 1. Follow-Up Confirmations (`"ok"`, `"yes"`, `"go ahead"`) & Q&A Cache

### Answer: **Yes — you should never get a cached run/result for those.**

Why it breaks today:
- Tier-2 fuzzy matching requires ≥ 3 words (`len > 2`), so `"ok"` and `"yes"` miss Tier 2 — **but they still hit and write Tier 1 exact match!**
- Because `qa_cache` only keys on `query_norm`, the first time the model offers *"Would you like a breakdown by ship?"* and you answer `"yes"`, that answer gets stored under `query_norm = "yes"`. Next week, when the model offers *"Should I compare top 5 models by VRAM?"* and you answer `"yes"`, you get the ship breakdown from last week.
- Even worse, because of the `prevCount` bug in [_api.js](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L384), on non-tool turns the model might not even see its own offer when you reply `"yes"`.

### Clever Multi-Layer Strategy

Compare the possible approaches:

| Approach | Pros | Cons | Verdict |
|---|---|---|---|
| **A. Naive stoplist** (`{"ok","yes","no"}`) | 5 lines of code | Misses `"sure"`, `"do that"`, `"show me"`, `"plot it"`, `"the second one"`, `"why?"`, Thai equivalents | Too brittle |
| **B. Multi-signal cacheability gate (bypass lookup + skip store)** | Simple, deterministic, zero extra LLM calls, keeps high hit rate on real standalone questions | Slightly fewer hits on exact repeated multi-turn flows | **Recommended** |
| **C. Context-keyed cache** (`hash(prev_assistant + query)`) | Could cache identical offer→reply pairs | Offer text varies slightly across runs; adds complexity for near-zero real hit rate | Not worth it |

**Recommended Layered Design (Approach B):**

1. **Fix `prevCount` first** in [_api.js](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L384) so follow-ups actually include the offer message they refer to.
2. **Add `is_context_dependent(query, messages)`** in `services/rag/qa_cache.py` (used for **both** `lookup()` bypass and `_maybe_cache()` skip-store):
   - **Signal 1 — Ultra-short / low-information query:** fewer than 3 meaningful tokens (after stripping stopwords/punctuation) OR `< 18` chars without a concrete entity/code/SQL keyword.
   - **Signal 2 — Affirmative / continuation / confirmation phrasing** (EN + TH):
     - EN: `ok`, `okay`, `yes`, `yep`, `yeah`, `sure`, `go ahead`, `do it`, `proceed`, `continue`, `next`, `please do`, `yes please`, `confirm`, `approve`, `same`, `again`, `more`, `tell me more`, `expand`, `details`, `elaborate`, `why`, `how`, `no`, `skip`, `nope`, `cancel`.
     - TH (optional): `โอเค`, `ครับ`, `ค่ะ`, `ได้`, `ตกลง`, `ต่อเลย`, `เอาเลย`, `จัดไป`, `ทำต่อ`, `ใช่`, `ไม่`, `ขอรายละเอียดเพิ่ม`.
   - **Signal 3 — Anaphoric / deictic reference:** regex for `it`, `that`, `this`, `those`, `these`, `them`, `above`, `previous`, `former`, `latter`, `same`, `option\s*\d`, `(?:first|second|third|last)\s+one`, `more\s+about`.
   - **Signal 4 — Previous assistant message ended with an offer/question:** inspect the immediately preceding `assistant` message for trailing `?`, numbered choice list, or offer phrases (`would you like`, `shall i`, `want me to`, `do you want`, `should i`, `i can also`, `if you'd like`). If true **and** the user reply is short (`<= 6` words), treat it strictly as a follow-up → bypass cache lookup AND do not store.
3. **Write-time safety net in `_maybe_cache()`** ([chat.py](file:///home/nui/dev/llmMobile/services/tools/chat.py#L492)):
   - Do **not** store answers when `is_context_dependent(query, prior_messages)` is true.
   - Do **not** store answers from multi-turn conversations that reused prior turn context without calling fresh tools (`prior_turns > 0 and not tool_history`).
   - Optional: record `bypass_reason` (`"follow_up"`, `"offer_reply"`, `"chart"`, `"manual"`) in a tiny SSE metadata event or debug log so behavior is observable.
4. **Cache hygiene & bugfix:**
   - Fix the Tier-2 `near` SELECT column-shift bug in [qa_cache.py](file:///home/nui/dev/llmMobile/services/rag/qa_cache.py#L92-L104) (include `c.id`).
   - One-time purge of poisoned short rows (`DELETE FROM qa_cache WHERE length(query_norm) < 12` or matching the affirmative list).
   - Add `cache_age_s` or timestamp on the `⚡ Cached` pill so users immediately see how fresh a cached hit is (alongside the existing `↻` regenerate button).
5. **Stretch UX — Quick-Reply Offer Chips:**
   - Rather than making the user type `"yes"` and guessing intent, optionally allow an assistant message to include clickable follow-up suggestions (or extract simple yes/compare offers) — clicking a chip automatically sends the **explicit standalone question** with `bypass_cache: true` if it depends on context.

---

## 2. Gantt Chart Style for Plans, Activities & Events

### Answer: **Yes — add a native `gantt_chart` block to the existing JSON ```` ```ui ```` protocol (plus an Auto-Gantt fallback for tables with date/time columns).**

Because [openui_lang_vs_json_eval.md](file:///home/nui/dev/llmMobile/docs/openui_lang_vs_json_eval.md) confirmed keeping the compact JSON ` ```ui ` protocol (and prompt size multiplies across every tool round!), we should avoid adding heavy external libraries or bloating `RAG_SYSTEM_PROMPT`.

### Comparing Rendering Options

| Option | Deps / Bundle | Mobile UX | Complexity | Verdict |
|---|---|---|---|---|
| **A. Custom HTML/CSS Grid Timeline in `<openui-renderer>`** | **0 new deps** | **Best:** sticky left task labels, smooth horizontal scroll, status pills, group swimlanes, milestone diamonds, tap popover, matches dark theme natively | Medium (~200–250 lines) | **Recommended** |
| **B. Chart.js floating horizontal bar** (`indexAxis: 'y'`, `data: [[startMs, endMs]]`) | 0 new deps (Chart.js 4.5.1 already installed) | Good for ≤12 bars; weak on narrow phones when spanning months (no sticky labels, crowded axis, harder grouping) | Low (~80 lines) | Good quick MVP |
| **C. Mermaid `gantt` syntax** | Heavy (~1–2 MB JS bundle) | Poor dark-theme/touch control, introduces a second syntax alongside OpenUI JSON | Medium | Avoid |

### Proposed `gantt_chart` Schema (Compact & Model-Friendly)

```json
{
  "type": "gantt_chart",
  "title": "Project / Maintenance Schedule",
  "items": [
    { "label": "Hull inspection", "start": "2026-12-28", "end": "2026-12-30", "group": "Ship A", "status": "in_progress", "progress": 60 },
    { "label": "Parts delivery", "start": "2027-01-01", "end": "2027-01-01", "milestone": true, "status": "planned" },
    { "label": "Sea trial", "start": "2027-01-02T09:00", "end": "2027-01-02T15:30", "group": "Ship A", "status": "pending" }
  ]
}
```

Design details that make this rock-solid for real-world lookups:
- **Date & time flexible:** accept `YYYY-MM-DD`, ISO 8601 (`YYYY-MM-DDTHH:MM`), space-separated (`YYYY-MM-DD HH:MM`), and time-only (`HH:MM` on a shared implicit day).
- **Timezone safety:** parse date-only `YYYY-MM-DD` as **local midnight** (not `new Date("2026-12-28")` UTC, which shifts dates on some devices/timezones!).
- **Adaptive axis scale:** auto-choose ticks based on total span:
  - `<= 24h` → hourly ticks (`09:00`, `12:00`, `15:00`)
  - `<= 14d` → daily ticks (`Dec 28`, `Dec 29`)
  - `<= 90d` → weekly ticks
  - `> 90d` → monthly ticks (`Jan 2027`, `Feb 2027`)
- **Single-point events:** if `end` is missing or `end == start` (or `milestone: true`), render a **diamond marker** instead of a 0px bar.
- **Visual polish reusing existing palette (`TONES` / `CT`):**
  - Status mapping: `done`/`completed` → emerald, `in_progress`/`active` → blue, `delayed`/`warning` → amber, `milestone` → purple, `planned`/`pending` → neutral/indigo, `blocked`/`overdue` → rose (`#f43f5e`).
  - Vertical dashed **"Today / Now"** indicator when current time falls inside (or close to) the range.
  - Optional `progress` (0–100) inner fill bar.
  - Optional `group` collapsible/labeled swimlane headers (great for CMMS ships/factories!).
  - Tap/click a bar → compact detail strip/tooltip showing exact name, start, end, duration (e.g., `2d` or `6h 30m`), status, and optional `note`.
- **Tolerant normalization (mirrors existing `_normalize_chart`):**
  - Alias arrays: `items` ← `tasks` / `events` / `activities` / `schedule`
  - Alias fields: `label` ← `name` / `task` / `title` / `activity`; `start` ← `start_date` / `from` / `begin`; `end` ← `end_date` / `to` / `finish` / `due`
  - Drop invalid rows safely; if `end < start`, swap or coerce to milestone (never crash renderer).

### Integration Points (Following Existing Conventions)

1. **`services/rag/openui.py`** + **`src/components/chat-tab/_formatting.js`** (keep in sync):
   - Add `'gantt_chart'` to `CHART_BLOCK_TYPES` and `KNOWN_BLOCKS`.
   - Add `_gantt_ok()` and `_normalize_gantt()`.
   - Extend `detect_chart_intent()` / `detectChartIntent()` with `'gantt'` for `\b(?:gantt|timeline|schedule\s+chart|roadmap)\b` (avoid false positives on generic prose words like *"my schedule"* if no multi-item visual is requested — or treat explicit `gantt`/`timeline`/`roadmap` as strict intent and table auto-detection as the gentle default).
2. **`services/tools/registry.py`**:
   - Add one compact line to `RAG_SYSTEM_PROMPT`:
     `- gantt_chart (schedules/timelines/events with dates or times): {"type":"gantt_chart","title":"...","items":[{"label":"Task","start":"2026-12-28","end":"2026-12-30","status":"planned"}]}`
3. **`services/tools/chat.py`**:
   - Add `"gantt"` entry to `_CHART_RETRY_TEMPLATES`.
4. **Smart Auto-Gantt Fallback (high value, zero extra LLM tokens!):**
   - Mirror `buildAutoChartFromTable()` in [_formatting.js](file:///home/nui/dev/llmMobile/src/components/chat-tab/_formatting.js#L431).
   - When a completed message contains a `data_table` (or Markdown table) with ≥ 2 rows and columns matching `(name/title/activity/task/event)` + `(start/from/begin)` + `(end/to/finish/due)` where values parse as dates/times, offer a **`[Table | Timeline]`** toggle (or render Gantt automatically when `'gantt'`/`'timeline'` was asked).
5. **Minor bonus alignment from eval report:**
   - Update backend `parse_ui_response()` to validate all fences (not only the last valid fence), matching the frontend renderer.

---

## 3. Context Size, % Usage Indicator & Compaction / Auto-Compaction

### Answer: **Yes — strongly recommended for local GPUs (P100 / GTX 1060).**

Why it matters in `llmMobile`:
- **Agentic RAG balloons context fast.** One `read_okf_file` call can inject up to ~60K chars (~15K tokens), and multi-round SQL/search loops accumulate tool outputs quickly.
- **Hidden cliff on local servers:** when `prompt_tokens` approaches `n_ctx`, llama-server / Strata either errors (400), silently truncates the head (wiping `RAG_SYSTEM_PROMPT`!), or slows prompt evaluation dramatically.
- **Easy immediate token savings exist today:** [_api.js](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L405) currently **re-sends prior `<think>` blocks** in assistant history on every turn!

### Getting Accurate Context Size & Token Numbers

| Metric | Source | Notes |
|---|---|---|
| **Max context (`n_ctx`)** | llama-server: `GET /slots` (already queried by [docker_svc.py](file:///home/nui/dev/llmMobile/services/docker_svc.py#L428)) or `GET /props` (`default_generation_settings.n_ctx`). Strata: `GET /props` / `/models` with `get_strata_headers()`. | Cache per `(chatServer, loadedModelName)`; expose in existing `/api/llm*/models` or a lightweight `/api/chat/context-info` endpoint. Gracefully show `—` if unavailable. |
| **Exact tokens used** | Final SSE chunk `timings.prompt_n`, `timings.predicted_n`, `timings.cache_n` (KV cache reuse!), or `usage.prompt_tokens` / `completion_tokens`. | Request `stream_options: {"include_usage": true}` on streaming calls where supported. Emit the existing (currently unused) `_sse_timings()` event in `services/tools/chat.py` after the final round **plus** cumulative tool-round tokens (`round_count`, `last_prompt_n`). |
| **Pre-send estimate** | Client-side heuristic: `ceil(chars / 3.8)` across system prompt + active tool schemas + message history + draft input + ~1K/image. | Displayed with `~` prefix until exact server `prompt_n` arrives. Note: Thai/code tokenizes denser (~2.0–3.0 chars/token), so use a conservative factor (e.g. `3.0` if non-ASCII > 25%, else `3.8`). |

### UI Design (Mobile-First, Zero Clutter)

1. **Compact Context Pill** in the chat bar (or subtle footer strip right above the input box):
   - `Ctx 3.2k / 16k · 20%` with a slim 3px color bar:
     - **Emerald** `< 60%`
     - **Amber** `60–80%` (suggest compacting)
     - **Rose** `> 80%` (auto-compact imminent / warning)
2. **Tap pill → Popover / Drawer:**
   - Token breakdown: `System & tools`, `Conversation`, `Tool payloads`, `Draft`
   - Server telemetry: `Decode t/s`, `Prompt eval`, `KV cache hit (cache_n / prompt_n)`, `Last tool rounds`
   - Controls:
     - **`Compact now`** button
     - **`Auto-compact`** toggle (default ON) + threshold selector (`70%` / `75%` / `85%`)
3. **Per-message meta line** (keep short):
   - `42.1 t/s · Eval 0.8s · 3.2k ctx`

### Two-Tier Compaction System

Running an LLM summary on every overflow would be slow on local GPUs — so split compaction into **two tiers**:

#### Tier 1: Deterministic Zero-Cost Pruning (always safe, instant, no LLM call)
1. **Drop old `<think>` / `reasoning_content`** when building `apiMessages` (keep only for UI display in chat history; never send past reasoning back to the model).
2. **Prune old `tool` result blobs:** keep raw tool payloads only for the **most recent 1–2 turns**; for older turns replace huge JSON/Markdown bodies with a 1-line stub (e.g., `[Previous tool result omitted: run_readonly_sql on bench — answer summarized below]`).
3. **Drop old inline images:** keep base64 images only for the last 1–2 user turns; replace older images with `[Previous image omitted]`.
4. **Hard single-payload safety cap:** prevent a single `read_okf_file` (~60K chars) from overflowing a small `n_ctx` (cap dynamically to e.g. `min(60000, max(4000, available_tokens * 2.5))`).

*In Agentic RAG sessions, Tier 1 alone typically cuts prompt size by 50–85% with zero quality loss.*

#### Tier 2: Rolling LLM Summary Compaction (manual or auto at threshold)
- **Trigger:**
  - **Manual:** user taps `Compact now`.
  - **Auto:** before sending (or between tool rounds if context jumps past **80%**), if Tier 1 pruning still leaves usage ≥ threshold (default **75%** of `n_ctx`).
- **Windowing rules:**
  - **Always preserve verbatim:** system prompt (`RAG_SYSTEM_PROMPT`), tool definitions, and the **last 2–3 complete user/assistant turns** (never slice mid-tool-chain, and **never compact away the offer message** right before a `"yes"`/`"ok"`!).
  - **Summarize everything older** via a compact summarization call (`POST /api/chat/compact` on the active server):
    - Prompt explicitly tells the model to keep: *key facts, exact numbers/scores, DB table names, file paths `[OKF: ...]`, user constraints/preferences, and unresolved questions*.
    - For Strata/Qwen4: pass `reasoning_effort: "off"` (or minimal) + `max_tokens: 512` so compaction finishes in ~2–4s instead of wasting thinking tokens.
    - For llama-server: keep it deterministic (`temperature: 0.1`, `max_tokens: 512`).
- **UI & History Integrity:**
  - Do **not** delete the user's visible chat history! Insert a compact visual divider message: `🗜️ Compacted 12 earlier messages (~5.8k → 0.4k tokens) · [View summary]`.
  - Store `summary` and `compactedUpToId` so future `apiMessages` send `[system] + [summary] + [recent messages]`.
  - Clicking `Clear` resets the summary too.
- **Note on Q&A Cache:** Tier 1/2 compaction must **never** alter `last_user` or `qa_cache` keys.

---

## 4. Tab Switching, Browser Tabs, Mobile App Switching & PWA Backgrounding

### What Happens Today (All 3 Scenarios)

| Scenario | What Actually Happens in Current Code | Result |
|---|---|---|
| **1. Switch in-app tab** (`#/chat` → `#/server` → `#/chat`) | [llm-app/_templates.js](file:///home/nui/dev/llmMobile/src/llm-app/_templates.js#L27-L40) unmounts `<chat-tab>`. `disconnectedCallback()` clears `statusPoll`. The active `fetch()` closure continues writing to a detached element; coming back creates a new `<chat-tab>` from stale `localStorage` with `done: true, isThinking: false`. | Looks frozen/cut off; active tool calls & stream vanish; sending again can corrupt history. |
| **2. Switch browser tab (desktop)** | JS stays alive (timers may throttle after ~1 min). Stream usually completes, though long silent pauses could hit browser throttling or background tab discard. | Usually works, fragile on long tool loops. |
| **3. Mobile app switch / lock screen / PWA backgrounded** | [llm-app.js](file:///home/nui/dev/llmMobile/src/llm-app.js#L186-L193) stops global SSE on `visibilitychange`. OS freezes JS and suspends timers (so the 120s `stallTimer` can immediately fire on resume!). **iOS Safari & Android Chrome often kill long-lived HTTP/SSE connections within 10–30s.** Because `chat_with_tools()` executes inside `StreamingResponse(_orchestrate())`, disconnecting can cancel the backend run mid-tool-loop. | Lost RAG run, wasted GPU compute, stall error on resume. |

### Direct Answer: Can It Run in the Background & Show Output?

- **Keep generating & running RAG tools on the server while mobile browser/PWA is backgrounded?** **YES — 100% possible**, *once the run is decoupled from the HTTP response* (just like `services/comfy/queue_state.py` and `services/benchmark/runner.py` already work in `llmMobile`!).
- **Update the DOM / stream pixels live while OS suspends the app?** **NO** — OS suspends browser JS/rendering.
- **Notify the user when finished in background?** **YES** — via Web Push (`services/push_svc.py` + `public/sw.js` already exist!).
- **Show the complete output (or live-resume streaming) instantly upon returning?** **YES** — via a resumable event log with monotonic `seq` cursor replay.

### Recommended Architecture (2 Levels)

#### Level 1 — In-App Tab Persistence & Resume Guard (Quick Win, Frontend Only)
1. **Stop unmounting `<chat-tab>`** in [llm-app/_templates.js](file:///home/nui/dev/llmMobile/src/llm-app/_templates.js#L27-L40) (or extract active stream state into a singleton `src/utils/chat-store.js`). Keeping `<chat-tab>` mounted with `hidden` / `display: none` immediately fixes switching `#/chat` ↔ `#/server` ↔ `#/gallery` with minimal risk. (Even better long-term: singleton `chat-store.js`.)
2. **Fix `stallTimer` across backgrounding:** listen to `visibilitychange`; when hidden, pause the stall timer (record timestamp); when visible again, reset the timer with a fresh grace window instead of immediately aborting a healthy stream.

#### Level 2 — Decoupled Server-Side Chat Jobs + Cursor Replay + Push (True Mobile Resilience)

Mirror the repo's existing `comfy/queue_state.py` + `sse_svc.py` pattern:

```text
Browser / PWA                             FastAPI (llm-mobile)                  LLM / RAG
     │                                             │                                │
     │── POST /api/chat/runs ─────────────────────>│ create run_id, start task      │
     │<─ { run_id } ──────────────────────────────│ asyncio.create_task(_run) ────>│ tool rounds + stream
     │                                             │   appends events:              │
     │── GET /api/chat/runs/{id}/stream?since=0 ──>│   seq=1 tool_call              │
     │<─ SSE seq=1,2,3... ────────────────────────│   seq=2 tool_result_done       │
     │                                             │   seq=3 delta / reasoning      │
     │  [mobile switches app / OS kills socket]    │   (TASK KEEPS RUNNING!) ──────>│ finishes!
     │                                             │   seq=N done                   │
     │                                             │   0 active listeners?          │
     │<══ Web Push ("Chat reply ready") ══════════│   -> send_push(url='/#/chat')  │
     │                                             │                                │
     │  [user returns / taps notification]         │                                │
     │── GET /api/chat/runs/{id}/stream?since=3 ──>│ replays seq=4..N (or snapshot) │
     │<─ instant full answer + tool calls + meta ──│                                │
```

Concrete building blocks:
1. **New backend module `services/chat_jobs.py`**:
   - Stores active/recent runs in memory (bounded ring, e.g., keep last 10 runs or 1 hour TTL; optional SQLite mirror later if surviving `llm-mobile` restarts is desired).
   - Each run holds: `run_id`, `server`, `status` (`running` / `done` / `error` / `cancelled`), `created_at`, `updated_at`, `events: list[{seq, payload}]` (coalesce raw token deltas every ~50–100ms or buffer full accumulated `content`/`reasoning` snapshot so replay is instant and memory stays tiny), `subscribers: set[asyncio.Queue]`, and `task: asyncio.Task`.
   - **Backward compatible:** keep `/api/chat*/completions` working unchanged for any external client; add:
     - `POST /api/chat/runs` (starts job for `primary` | `mini` | `strata`, returns `{ run_id }`)
     - `GET /api/chat/runs/{run_id}/stream?since=0` (SSE stream replaying `seq > since`, emitting `: ping` every 10s, streaming live until `done`/`error`/`cancelled`)
     - `GET /api/chat/runs/{run_id}` (JSON snapshot for fast catch-up / status check)
     - `POST /api/chat/runs/{run_id}/cancel` (**real Stop button**! Now that closing the socket won't abort the run, give users an explicit cancel control)
     - `GET /api/chat/runs/active` (lets a freshly reopened PWA discover a running/just-finished job even if `localStorage` was cleared!)
2. **Frontend state recovery (`chat-tab/_api.js` + `chat-tab.js`):**
   - Save `{ activeRunId, lastSeq, assistantMessageId }` in `localStorage`.
   - Do **not** blindly coerce the message matching `activeRunId` to `done: true` on constructor load.
   - On `visibilitychange === 'visible'` and `firstUpdated()`: if `activeRunId` exists (or `/api/chat/runs/active` returns one), re-attach stream from `since=lastSeq` and resume seamlessly.
   - Handle `replace_content` and `tool_history` cleanly via stable message `id` instead of fragile array index `assistantMessageIndex` (which also prevents bugs if multiple updates race!).
3. **Web Push integration (reuse existing stack):**
   - Extend [push_svc.py](file:///home/nui/dev/llmMobile/services/push_svc.py#L82) `send_push(title, body, url='/#/chat')` so `data.url` is passed to [sw.js](file:///home/nui/dev/llmMobile/public/sw.js#L103).
   - Fire push **only** when a run completes/errors while `len(job.subscribers) == 0` (so you aren't spammed while actively watching the chat).
   - Note: on iOS, Web Push only works when the PWA is **installed to Home Screen** (iOS 16.4+) — regular Safari tabs still get full replay on return, just no OS banner.
4. **Idle watchdog safety:**
   - Call `touch_activity(server_key)` periodically inside the running job task (not only at request start) so `llm_lifecycle.py` won't unload a model mid-long-RAG-job.
5. **Storage note:**
   - Long-term, moving chat history out of `localStorage` (5 MB cap, breaks easily with base64 images) to IndexedDB or SQLite on the backend pairs nicely with `services/chat_jobs.py`.

---

## Phased Implementation Roadmap

### Phase 0 — Foundational Bug Fixes (Quick Wins, Low Risk)
- **Fix [_api.js:384](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L384) `prevCount` bug:** send actual prior conversation turns (without dropping the last pair!).
- **Stop re-sending old `<think>` blocks** in [_api.js:405](file:///home/nui/dev/llmMobile/src/components/chat-tab/_api.js#L405) (instant context savings).
- **Fix [qa_cache.py:92-104](file:///home/nui/dev/llmMobile/services/rag/qa_cache.py#L92-L104) Tier-2 column-shift bug** (include `c.id`).
- **Keep `<chat-tab>` alive across in-app tab switches** in [llm-app/_templates.js](file:///home/nui/dev/llmMobile/src/llm-app/_templates.js#L27-L40) + pause/reset `stallTimer` on `visibilitychange`.
- **Add stable `id` field** to assistant messages (replaces fragile `assistantMessageIndex`).
- **Verify:** `npm run build`, unit tests, manual test switching `#/chat` ↔ `#/server` mid-stream, manual `"ok"` follow-up after an offer.

### Phase 1 — Smart Follow-Up & Cache Intelligence (Small, High Impact)
- Implement `is_context_dependent(query, messages)` (short utterance, affirmative EN/TH, anaphora, prior-assistant offer detection) in `services/rag/qa_cache.py`.
- Wire bypass (lookup) + skip-store (`_maybe_cache`) in `services/tools/chat.py`.
- Purge poisoned short/affirmative rows from `qa_cache`.
- Show cache age / bypass indicator subtly on cached pill.
- Add pytest coverage for `"ok"`, `"yes"`, `"go ahead"`, `"tell me more"`, `"plot it"`, offer-reply, and standalone FAQ hit.
- **Verify:** repeat a standalone RAG query → hits cache; answer `"yes"`/`"ok"`/`"go ahead"` to an offer → always live, never cached.

### Phase 2 — Context Meter & Two-Tier Compaction (Medium, High Impact)
- **Step 2A (Visibility):** expose `n_ctx` from `/slots` / `/props` per server; emit `_sse_timings()` + cumulative prompt/completion/cache tokens from `services/tools/chat.py`; request `stream_options: {"include_usage": true}`; add compact `Ctx x/y (%)` pill + detail popover with pre-send heuristic.
- **Step 2B (Tier-1 Pruning):** strip old `tool` payloads (> 2 turns old), old base64 images, and cap single `read_okf_file` relative to remaining `n_ctx`.
- **Step 2C (Tier-2 Compaction):** add `POST /api/chat/compact` (with `reasoning_effort="off"` for Strata), manual `Compact now` button, auto-compact at configurable threshold (default `75%`, preserving last 2–3 complete turns & never slicing mid-tool-chain or dropping an active offer), and visual `Compacted N messages` divider with summary viewer.
- **Verify:** `npm run build`, multi-round RAG session shows real `n_ctx` & rising %, Tier 1 drops old tool payloads, auto/manual compact shrinks context cleanly while preserving facts & recent offer.

### Phase 3 — Native `gantt_chart` OpenUI Block (Medium, High Impact)
- Add `gantt_chart` validation & alias normalization in `services/rag/openui.py` and mirror in `src/components/chat-tab/_formatting.js`.
- Align backend `parse_ui_response()` multi-fence behavior with frontend.
- Add `'gantt'` intent detection and `_CHART_RETRY_TEMPLATES["gantt"]`.
- Add 1 compact schema line to `RAG_SYSTEM_PROMPT` (`services/tools/registry.py`).
- Build custom CSS Grid/HTML timeline renderer inside `src/components/openui-renderer.js` (sticky labels, horizontal mobile scroll, local-time parsing, auto scale hour/day/week/month, status tones, milestones, progress fill, groups, today line, tap detail strip).
- Add **Auto-Gantt fallback / `[Table | Timeline]` toggle** when a table has `(name, start, end)` date/time columns.
- **Verify:** unit tests (backend + frontend formatting), test `demo` command extended with a sample Gantt block, test real DB/OKF schedule queries on mobile viewport width (360–390px) and single-day `HH:MM` events.

### Phase 4 — Decoupled Resumable Chat Runs + Push (Medium–Large, Highest Mobile Reliability)
- Create `services/chat_jobs.py` (background task runner, monotonic `seq` event log, delta coalescing, cancel support, `touch_activity` heartbeat).
- Add `/api/chat/runs`, `/api/chat/runs/{id}/stream?since=`, `/api/chat/runs/{id}`, `/api/chat/runs/{id}/cancel`, `/api/chat/runs/active`.
- Update frontend `chat-tab/_api.js` + `chat-tab.js` to start/attach/replay runs, persist `{ activeRunId, lastSeq }`, and expose an explicit **Stop** button.
- Extend `services/push_svc.py:send_push` to accept `url` and fire `"Chat reply ready"` when a job finishes with `0` active stream subscribers.
- **Verify:** start a multi-round RAG query on mobile → switch app / turn screen off for 60s → confirm backend finishes → receive Web Push (when installed PWA) → return to app → complete reply + tool steps appear seamlessly; test Stop button mid-generation.

### Phase 5 — Optional Polish & Future Ideas
- Clickable follow-up suggestion chips for model offers (solves `"yes"` ambiguity at the UX level).
- Migrate chat history from `localStorage` to IndexedDB (or server SQLite) to remove the 5 MB cap and enable multi-session chats.
- Persist `chat_jobs` in SQLite briefly so runs survive `llm-mobile` restarts.
- Add `gantt_chart` export (PNG/CSV/ICS calendar download) from the tap menu.

---

## Effort vs Impact Summary

| Phase | Effort | User Impact | Risk |
|---|---|---|---|
| **0. Bug fixes + keep `<chat-tab>` alive** | Small | High (fixes broken follow-ups & tab switches immediately) | Very low |
| **1. Smart follow-up cache gate** | Small | High (eliminates wrong cached `"yes"`/`"ok"` replies) | Low |
| **2. Context meter + Tier-1/2 compaction** | Medium | High (prevents RAG overflow & slowdowns on P100/1060) | Low–Medium |
| **3. Native `gantt_chart` + auto-timeline** | Medium | High for planning/CMMS/schedule queries | Low |
| **4. Background chat jobs + push** | Med–Large | Very high on mobile / PWA | Medium |
| **5. Polish (chips, IndexedDB, ICS)** | Variable | Nice-to-have | Low |

---

## Open Decisions to Confirm Before Building

1. **Follow-up languages:** Should the affirmative/continuation detector cover **English only**, or **English + Thai** (and any other phrases you commonly type)?
2. **Gantt data sources & style:** Which schedules will you query most (e.g., CMMS maintenance dates, multi-day plans, or single-day `HH:MM` agendas)? Confirm **Option A (custom CSS grid timeline, 0 deps)** vs **Option B (Chart.js floating bar MVP)**.
3. **Auto-compaction defaults:** Is **auto-compact ON at 75% `n_ctx`** (keeping last 3 full turns + Tier-1 pruning always on) a good default? Should Strata/Qwen4 summarize with `reasoning_effort="off"`?
4. **Background runs & push:** Do you want **single active chat** (simplest, matches current UI) or **multiple named threads**? And should Web Push fire whenever the tab is hidden/disconnected, or only for runs that took > 10s?
5. **Recommended execution order:** Start with **Phase 0 + Phase 1** together (fast, immediately fixes `"ok"`/`"yes"` and in-app tab switching), then **Phase 2**, **Phase 3**, **Phase 4** — or jump straight to a specific phase?
