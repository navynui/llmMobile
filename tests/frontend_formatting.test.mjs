// Frontend formatting unit tests (node, no browser): double-escape, multi-fence,
// paired prompt auto-chart, streaming skip, formatted-number parsing.
import { formatMessage, detectChartIntent } from '../src/components/chat-tab/_formatting.js';
import { buildApiMessages, formatCacheAge, makeMessageId, updateAssistantMeta } from '../src/components/chat-tab/_api.js';
import {
  applyTier1Pruning,
  estimateTokens,
  formatTokens,
  splitForCompaction,
} from '../src/components/chat-tab/_context.js';

let failed = 0;
const check = (name, cond) => { console.log(`${cond ? 'PASS' : 'FAIL'}: ${name}`); if (!cond) failed++; };

// 1. Chart intent word boundaries
check('intent none on prose', detectChartIntent('the pipeline is online and baseline is fine') === null);
check('intent bar', detectChartIntent('show a bar chart') === 'bar');
check('intent pie', detectChartIntent('pie chart of fleet ages') === 'pie');

const ctx = { messages: [] };
const fence = (o) => '```ui\n' + JSON.stringify(o) + '\n```\n';
const table = (rows) => fence({ type: 'blocks', blocks: [{ type: 'data_table', columns: ['Model', 'Score'], rows }] });

// 2. Double-escape guard: & and < in labels survive exactly once
const t1 = formatMessage(ctx, table([['A & B <c>', 87.6]]), { prompt: '', done: true });
check('no double escape', !t1.includes('&amp;') && decodeURIComponent(t1.match(/data-payload="([^"]+)"/)[1]).includes('A & B <c>'));

// 3. Multi-fence loop: two ui fences both render
const t2 = formatMessage(ctx, table([['a', 1]]) + '\n' + table([['b', 2]]), { prompt: '', done: true });
check('multi fence', (t2.match(/<openui-renderer /g) || []).length === 2);

// 4. Auto-chart only with paired prompt + done
const md = '| Model | Score |\n|---|---|\n| **a** | 85% |\n| b | 1,200 t/s |\n| c | **18.5** |\n';
const t3 = formatMessage(ctx, md, { prompt: 'bar chart please', done: true });
check('auto chart on formatted numbers', (t3.match(/openui-renderer/g) || []).length >= 2);
const t4 = formatMessage(ctx, md, { prompt: 'bar chart please', done: false });
check('no auto chart while streaming', !t4.includes('Auto chart') && (t4.match(/openui-renderer/g) || []).length === 0);
const t5 = formatMessage(ctx, md, { prompt: 'pipeline online', done: true });
check('no auto chart on false positive', !t5.includes('Auto chart'));

// 5. buildApiMessages keeps the latest user+assistant pair (prevCount bugfix) and strips <think>
const apiMsgs = buildApiMessages([
  { id: 'u1', role: 'user', content: 'List ships' },
  { id: 'a1', role: 'assistant', content: 'Found 5 ships. Want a breakdown?', thinking: 'internal secret reasoning' },
]);
check('buildApiMessages keeps last pair', apiMsgs.length === 2 && apiMsgs[1].content === 'Found 5 ships. Want a breakdown?');
check('buildApiMessages strips thinking', !JSON.stringify(apiMsgs).includes('<think>') && !JSON.stringify(apiMsgs).includes('internal secret reasoning'));
check('formatCacheAge formats seconds/mins/hours', formatCacheAge(45) === '45s' && formatCacheAge(125) === '2m' && formatCacheAge(7200) === '2h');
check('makeMessageId unique', makeMessageId() !== makeMessageId());

// 6. Phase 2 context helpers: estimate, format, Tier-1 pruning, compaction split, summary injection
check('estimateTokens Thai denser than ASCII', estimateTokens('ก'.repeat(380)) > estimateTokens('a'.repeat(380)));
check('formatTokens compact', formatTokens(420) === '420' && formatTokens(3240) === '3.2k' && formatTokens(16000) === '16k');

const bigTool = 'x'.repeat(1000);
const history = [
  { id: 'u1', role: 'user', content: 'turn 1', images: ['BASE64DATA'] },
  { id: 'a1', role: 'assistant', content: 'ans 1', tool_calls: [{ id: 'tc1', name: 'run_readonly_sql', arguments: '{}' }] },
  { id: 't1', role: 'tool', tool_call_id: 'tc1', content: bigTool },
  { id: 'u2', role: 'user', content: 'turn 2' },
  { id: 'a2', role: 'assistant', content: 'ans 2' },
  { id: 'u3', role: 'user', content: 'turn 3' },
  { id: 'a3', role: 'assistant', content: 'ans 3' },
  { id: 'u4', role: 'user', content: 'turn 4' },
  { id: 't4', role: 'tool', tool_call_id: 'tc4', content: bigTool },
];
const pruned = applyTier1Pruning(history, 2);
check('tier1 omits old tool payload', pruned[2].content.includes('omitted: run_readonly_sql'));
check('tier1 omits old image', pruned[0].content.includes('[Previous image omitted]') && !pruned[0].images);
check('tier1 keeps recent tool payload', pruned[8].content === bigTool);

const split = splitForCompaction(history, '', 3);
check('splitForCompaction keeps last 3 user turns', split.compactedUpToId === 't1' && split.toKeep[0].id === 'u2');

const compactedApi = buildApiMessages(
  [
    ...history.slice(0, 3),
    { id: 'div1', role: 'system_divider', type: 'compacted', count: 2, summary: '- fact 1' },
    ...history.slice(3),
  ],
  { contextSummary: '- fact 1', compactedUpToId: 't1' },
);
check('buildApiMessages prepends summary and skips compacted/divider', compactedApi[0].role === 'system' && compactedApi[0].content.includes('fact 1') && compactedApi[1].content === 'turn 2');

// 7. Phase 3 gantt_chart intent, extraction, auto-gantt, and [Table | Timeline] tabs
check('intent gantt EN/TH', detectChartIntent('show a gantt timeline') === 'gantt' && detectChartIntent('แสดงเป็นไทม์ไลน์') === 'gantt');

const ganttFence = fence({
  type: 'gantt_chart',
  title: 'Schedule',
  tasks: [
    { name: 'Hull', from: '2026-12-30', to: '2026-12-28', ship: 'A', progress: '50%' },
    { task: 'Drop', start_date: '2027-01-01' },
  ],
});
const g1 = formatMessage(ctx, ganttFence, { prompt: '', done: true });
const g1Payload = JSON.parse(decodeURIComponent(g1.match(/data-payload="([^"]+)"/)[1]));
check('gantt normalized & swapped', g1Payload.blocks[0].type === 'gantt_chart' && g1Payload.blocks[0].items[0].start === '2026-12-28' && g1Payload.blocks[0].items[1].milestone === true);

const schedMd = '| Task | Start | End | Status |\n|---|---|---|---|\n| Inspect | 2026-12-28 | 2026-12-30 | done |\n| Trial | 2027-01-02 | 2027-01-04 | planned |\n';
const g2 = formatMessage(ctx, schedMd, { prompt: 'show timeline please', done: true });
check('auto gantt on markdown date table', g2.includes('gantt_chart'));

const dateTableFence = fence({
  type: 'data_table',
  title: 'Dockings',
  columns: [{ key: 'task', label: 'Task' }, { key: 'start', label: 'Start' }, { key: 'end', label: 'End' }],
  rows: [
    { task: 'Dry dock', start: '2026-12-28', end: '2026-12-31' },
    { task: 'Sea trial', start: '2027-01-02', end: '2027-01-03' },
  ],
});
const g3 = formatMessage(ctx, dateTableFence, { prompt: 'list dockings', done: true });
const g3Payload = JSON.parse(decodeURIComponent(g3.match(/data-payload="([^"]+)"/)[1]));
check('date data_table wrapped in Table|Timeline tabs', g3Payload.blocks[0].type === 'tabs' && g3Payload.blocks[0].tabs[1].label === 'Timeline');

// 8. Chat meta: trailing OpenAI usage chunk must not erase decode speed t/s
const metaCtx = {
  messages: [{ id: 'm1', role: 'assistant', content: 'hi' }],
  contextInfo: {},
  lastTimings: null,
};
updateAssistantMeta(metaCtx, 'm1', {
  prompt_n: 4, cache_n: 19, predicted_n: 34, prompt_ms: 40, predicted_ms: 500,
});
updateAssistantMeta(metaCtx, 'm1', {
  prompt_tokens: 23, completion_tokens: 34, total_tokens: 57,
});
const meta = metaCtx.messages[0].meta || '';
check('meta keeps t/s after usage chunk', meta.includes('68.0 t/s'));
check('meta shows token in/out', meta.includes('Tokens: 23 in / 34 out'));
check('lastTimings keeps decode speed', metaCtx.lastTimings.tps > 60);

// New message with usage-only must not inherit previous message speed
metaCtx.messages.push({ id: 'm2', role: 'assistant', content: 'next' });
updateAssistantMeta(metaCtx, 'm2', { prompt_tokens: 5, completion_tokens: 2 });
check('usage-only meta has no leaked t/s', metaCtx.messages[1].meta === 'Tokens: 5 in / 2 out');

process.exit(failed ? 1 : 0);