# OpenUI Lang vs JSON ```` ```ui ```` — Evaluation Report (2026-12-25)

**Verdict: do not migrate the chat protocol now. Keep JSON ` ```ui `.**

Evaluated per `TODO.md` Phase 4 Option C: `@openuidev/lang-core` `v1.4.2` (framework-agnostic, no React) against the current custom JSON ` ```ui ` schema.

- **Model:** Strata `swift-qwen4-35b-a3b-gsq-rco-iq3_xxs` (Qwen4-35B-A3B), `reasoning_effort=low`, `max_tokens=4096`.
- **Pipeline:** real RAG tool loop (`search_okf_bundle`, `read_okf_file`, `list_db_tables`, `run_readonly_sql`), max 7 tool iterations, final response without tools (production shape).
- **Prompts:** 11 real prompts covering every block type: horizontal bar, vertical bar, donut, line trend, searchable table with inline bars, comparison card, KPI row + table, CMMS ships bar, CMMS component pie, plain-Markdown OKF Q&A, and a follow-up donut reusing prior turn data.
- **Conditions:** temp 0.2 (run1) and temp 1.0 (run2_t1), one run per prompt each.
- **Lang setup:** 7 components defined with Zod (`Stack`, `KpiRow`, `BarChart`, `VerticalBarChart`, `LineChart`, `PieChart`, `DataTable`, `ComparisonCard`), prompt generated with `generateSystemPrompt(..., inlineMode: true)` plus domain policy matching `RAG_SYSTEM_PROMPT`.

## Results

| Metric (11 prompts) | JSON temp 0.2 | Lang temp 0.2 | JSON temp 1.0 | Lang temp 1.0 |
|---|---|---|---|---|
| Passed | **11/11** | **11/11** | **10/11** | 9/11 |
| Valid output | 10/10 UI + 1 MD | 10/10 UI + 1 MD | 9/10 UI + 1 MD* | 8/10 UI + 1 MD |
| Avg data fidelity | 0.989 | 0.970 | 0.898 | 0.789 |
| Prompt tokens (total) | 96,514 | 144,362 (+49.6%) | 88,120 | 155,459 (+76.5%) |
| Prompt tokens / API call | 1,755 | **2,776 (+58%)** | 1,728 | **2,727 (+58%)** |
| Completion tokens | 8,267 | 8,139 (−1.5%) | 8,130 | 9,231 (+13.5%) |
| API wall time | 199.3 s | 228.0 s (+14.4%) | 194.6 s | 247.1 s (+27.0%) |
| System prompt size | 1,733 chars | 6,674 chars (3.85×) | — | — |
| Tool calls | 35 | 31 | 33 | 35 |

\* JSON `trend_line` at temp 1.0 emitted imitated `<tool_call>` XML; production `_stream_final_guarded` has a retry guard for this that the harness did not emulate. JSON `tps_vertical` at temp 1.0 was re-scored PASS after applying the frontend's multi-fence renderer (it emitted the vertical chart + a KPI row).

## Failure modes (temp 1.0)

- **JSON `trend_line`:** emitted `<tool_call><function=run_readonly_sql>...` as text after 8 tool rounds. Existing production guard would retry with "do not print tool-call syntax".
- **Lang `trend_line`:** `LineChart(..., series)` where `series` was an object instead of an array → parser `type-mismatch LineChart /series expects array but got object`.
- **Lang `category_donut`:** correct data but values emitted as strings (`"97"` …) → strict Zod `z.number()` rejects all six with `type-mismatch PieChart /items/N/value expects number but got string`. JSON's validator coerces numeric strings (`to_float`). Fixable in a Lang integration with `z.coerce.number()` or a validation-retry loop.

## Findings

1. **Correctness is a tie on Qwen4.** Both protocols produced every requested block type with accurate DB data at temp 0.2 (11/11), and both had ~90% at temp 1.0 with one data/format failure each — both failures are integration-fixable.
2. **JSON is much cheaper.** The generated Lang prompt is 3.85× larger (6.7k vs 1.7k chars). Because it is re-sent every API call in the multi-round tool loop, Lang costs **+~1,000 prompt tokens on every call (+58%)**, i.e. +45–77% total tokens and **+14–27% wall time**.
3. **The advertised output-token saving did not materialize.** Completion tokens were roughly equal (Lang −1.5% at temp 0.2, +13.5% at temp 1.0; +5.9% overall). Qwen4 often added extra unrequested `KpiRow` blocks and explicit `tone` fields in Lang, cancelling the syntax brevity.
4. **JSON's tolerant validator beats strict Zod out of the box.** Numeric strings, loose `{chart_type, data[]}` shapes, and multi-fence extraction are already handled by `_to_float`, normalization and the frontend renderer. A Lang integration needs equivalent coercion/retry to reach parity.
5. **Lang advantages are real but not exercised here.** `createStreamingParser` (progressive render), `generateSystemPrompt` as schema single-source-of-truth, `$variables`, `@functions`, and `Query`/`Mutation`. These matter for future interactive UI, not for the current static chart/table answers. The generated prompt also starts with "Your ENTIRE response must be valid openui-lang code" which conflicts with inline Mode; domain instructions had to clarify prose is allowed.
6. **Minor JSON inconsistency found:** backend `parse_ui_response()` keeps only the *last* valid fence, while the frontend renders *all* fences. The frontend path is the user-visible one; worth aligning backend cache/validation with it later.

## Recommendation

- Keep the current JSON ` ```ui ` protocol for the Chat/RAG tab.
- Revisit `@openuidev/lang-core` only if (a) interactive controls (`$variables`, `@functions`, query blocks) become a product requirement, or (b) testing on smaller primary GGUFs shows materially worse JSON schema adherence than Qwen4 had here.
- If migrated later: trim the generated prompt boilerplate, use `z.coerce.number()` for chart values, add parser-error feedback retry, and keep the outer retry guards.

## Raw artifacts

`/tmp/opencode/openui-eval/` — `run_eval.py`, `lib.mjs`, `make_prompt.mjs`, `validate_lang.mjs`, `results/run1/`, `results/run2_t1/`, `analyze.py`.
