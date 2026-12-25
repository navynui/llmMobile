// Frontend formatting unit tests (node, no browser): double-escape, multi-fence,
// paired prompt auto-chart, streaming skip, formatted-number parsing.
import { formatMessage, detectChartIntent } from '../src/components/chat-tab/_formatting.js';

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

process.exit(failed ? 1 : 0);