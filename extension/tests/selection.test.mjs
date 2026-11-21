import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import test from 'node:test';
import { browserModule } from './helpers/browser-module.mjs';

const browser = process.env.ZHIHU_TEST_BROWSER;

test('跨段引文按全文偏移跳转并高亮各段，对重复引文保留正确位置', { skip: !browser }, () => {
  const prefix = join(tmpdir(), 'zhihu-cross-paragraph-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'cross-paragraph.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8">
      <article class="Post-RichText">
        <p>🐍 教程</p>
        <p>new Vue({</p><p>el: '#app',</p><p>data: {}</p>
        <p>另一个例子</p>
        <p id="opening">new <em>Vue</em>({</p><p id="mount">el: '#app',</p><p id="data">data: {}</p>
      </article><textarea id="result"></textarea><script>
      const api = ${browserModule('src/content.ts')};
      Object.defineProperty(document, 'URL', { value: 'https://zhuanlan.zhihu.com/p/123' });
      const targets = new Map();
      const segments = api.readContentRuns().map(({text,target}, index) => {
        const id = String(index);
        targets.set(id,{target,runIndex:0});
        return {id,text};
      });
      const article = segments.map(segment => segment.text).join('\\n\\n');
      const quote = "Vue({\\n\\nel: '#app',\\n\\ndata:";
      const offset = article.lastIndexOf(quote);
      const result = { id:'cross-paragraph', sourceUrl:document.URL, quote, summary:'fixture',
        suggestion:'', affectedVersions:'fixture', evidenceUrl:'https://example.com' };
      const position = api.checkedQuotePosition(segments, targets, 'article', quote, offset);
      const marked = api.renderCorrections([result], () => {}, [{id:result.id,...position}]);
      const ranges = Array.from(CSS.highlights.get('zhihu-revisit-quote') ?? [],
        range => [range.commonAncestorContainer.parentElement.closest('p')?.id ?? range.commonAncestorContainer.id,range.toString()]);
      const located = api.locateCorrection(result, position.target, true, position.anchor, position.parts);
      const mismatched = !api.checkedQuotePosition(segments, targets, 'article', quote, offset + 1);
      const opening = document.getElementById('opening');
      const mount = document.getElementById('mount');
      const gap = document.createElement('p');
      gap.textContent = '新插入的正文';
      mount.before(gap);
      const moved = api.locateCorrection(result, position.target, true, position.anchor, position.parts);
      gap.remove();
      const suffix = document.createTextNode(' inserted');
      opening.append(suffix);
      const extended = api.locateCorrection(result, position.target, true, position.anchor, position.parts);
      suffix.remove();
      mount.textContent = "el: '#other',";
      const stale = api.locateCorrection(result, position.target, true, position.anchor, position.parts);
      const discarded = api.renderCorrections([result], () => {}, [{id:result.id,...position}]);
      document.getElementById('result').textContent = JSON.stringify({marked,ranges,located,mismatched,moved,extended,stale,discarded});
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run',
      '--disable-background-networking', '--user-data-dir=' + join(directory, 'profile'),
      '--dump-dom', pathToFileURL(fixture).href],
    { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<textarea id="result">(.*?)<\/textarea>/s);
    assert.ok(output, '未找到浏览器测试结果');
    assert.deepEqual(JSON.parse(output[1]), {
      marked: 1, ranges: [['opening', 'Vue({'], ['mount', "el: '#app',"], ['data', 'data:']],
      located: true, mismatched: true, moved: false, extended: false, stale: false, discarded: 0,
    });
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, {recursive:true,force:true});
  }
});

test('事实标记使用准确标题或段落，拒绝缺失锚点和重复引文', { skip: !browser }, () => {
  const directory = mkdtempSync(join(tmpdir(), 'zhihu-fact-location-'));
  try {
    const fixture = join(directory, 'facts.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8">
      <h1 id="heading">Final score 3:0</h1><article class="Post-RichText">
        <p id="one">Final score 3:0</p><p id="two">Final score 3:0</p>
        <p id="ambiguous">3:0 and 3:0</p></article><pre id="result"></pre><script>
      const api = ${browserModule('src/content.ts')};
      Object.defineProperty(document, 'URL', { value: 'https://zhuanlan.zhihu.com/p/123' });
      const sourceUrl = document.URL;
      const heading = document.getElementById('heading');
      const problem = {id:'fact',sourceUrl,quote:'3:0',summary:'Actual score 3:1',
        affectedVersions:'',suggestion:'3:1',evidenceUrl:'https://lolesports.com/'};
      const marked = api.renderCorrections([problem],()=>{},[{id:'fact',target:heading}]);
      const titleLocated = api.locateCorrection(problem,heading,true);
      const missing = api.renderCorrections([problem],()=>{},[{id:'fact'}]);
      const ambiguous = api.renderCorrections([problem],()=>{},[
        {id:'fact',target:document.getElementById('ambiguous')}]);
      const ambiguousLocated = api.locateCorrection(problem,document.getElementById('ambiguous'),true);
      const paragraph = api.renderCorrections([problem],()=>{},[
        {id:'fact',target:document.getElementById('two')}]);
      document.getElementById('result').textContent=JSON.stringify(
        {marked,titleLocated,missing,ambiguous,ambiguousLocated,paragraph});
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run',
      '--disable-background-networking', '--user-data-dir=' + join(directory, 'profile'),
      '--dump-dom', pathToFileURL(fixture).href],
    { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<pre id="result">(.*?)<\/pre>/s);
    assert.ok(output);
    assert.deepEqual(JSON.parse(output[1]), {
      marked:1,titleLocated:true,missing:0,ambiguous:0,ambiguousLocated:false,paragraph:1,
    });
  } finally {
    assert.ok(directory.startsWith(join(tmpdir(), 'zhihu-fact-location-')));
    rmSync(directory, {recursive:true,force:true});
  }
});

test('使用各自的 UTF-16 偏移标记并跳转到同一代码块的四处重复引文', { skip: !browser }, () => {
  const prefix = join(tmpdir(), 'zhihu-repeat-location-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'repeated.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8">
      <article class="Post-RichText"><pre id="code"><code>
  🐍 first
  <span id="first">start</span> = <span>time</span>.clock()
  second
  <span id="second">start</span> = <span>time</span>.clock()
  third
  <span id="third">start</span> = <span>time</span>.clock()
  fourth
  <span id="fourth">start</span> = <span>time</span>.clock()
      </code></pre></article><pre id="result"></pre><script>
      const api = ${browserModule('src/content.ts')};
      Object.defineProperty(document, 'URL', { value: 'https://zhuanlan.zhihu.com/p/123' });
      const [{ text, target }] = api.readContentRuns();
      const quote = 'start = time.clock()';
      const offsets = Array.from(text.matchAll(/start = time\\.clock\\(\\)/g), match => match.index);
      const findings = offsets.map((_, index) => ({ id: String(index), sourceUrl: document.URL,
        quote, summary: 'Changed', affectedVersions: '3.8+', suggestion: 'Use perf_counter' }));
      const positions = offsets.map((offset, index) => ({ id: String(index), target,
        anchor: { offset, runIndex: 0 } }));
      const marked = api.renderCorrections(findings, () => {}, positions);
      const ranges = Array.from(CSS.highlights.get('zhihu-revisit-quote') ?? [], range =>
        [range.startContainer.parentElement.id, range.toString()]);
      const scrollTargets = [];
      window.scrollBy = ({ top }) => scrollTargets.push(top);
      const located = positions.map(({ anchor }) => api.locateCorrection(findings[0], target, true, anchor));
      const shifted = { offset: offsets[0] + 1, runIndex: 0 };
      const invalid = api.locateCorrection(findings[0], target, true, shifted);
      document.getElementById('result').textContent = JSON.stringify({ marked, ranges, located, invalid, scrollTargets });
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-background-networking',
      '--user-data-dir=' + join(directory, 'profile'), '--dump-dom', pathToFileURL(fixture).href,
    ], { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<pre id="result">(.*?)<\/pre>/s);
    assert.ok(output, '未找到浏览器测试结果');
    const { scrollTargets, ...result } = JSON.parse(output[1]);
    assert.deepEqual(result, {
      marked: 4,
      ranges: ['first', 'second', 'third', 'fourth'].map(id => [id, 'start = time.clock()']),
      located: [true, true, true, true], invalid: false,
    });
    assert.equal(new Set(scrollTargets).size, 4);
    assert.deepEqual(scrollTargets, [...scrollTargets].sort((first, second) => first - second));
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, { recursive: true, force: true });
  }
});

test('真实浏览器读取跨段正文并保留代码格式', { skip: !browser }, () => {
  const contentModule = browserModule('src/content.ts');
  const css = readFileSync(new URL('../src/markers.css', import.meta.url), 'utf8');
  const prefix = join(tmpdir(), 'zhihu-selection-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'selection.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8"><style>${css}</style>
      <div class="Post-RichText" id="body"><p id="a">First paragraph</p><pre><code><span>if ready:</span>\n    <span>run()</span></code></pre><button class="zhihu-revisit-marker" data-zhihu-revisit-marker="1">Update</button><p id="b">Second paragraph</p></div>
      <aside id="aside">Outside article</aside><pre id="result"></pre><script>
      const exports = ${contentModule};
      Object.defineProperty(document, 'URL', { value: 'https://zhuanlan.zhihu.com/p/123' });
      const selection = window.getSelection();
      const body = document.getElementById('body');
      const start = document.getElementById('a').firstChild;
      const end = document.getElementById('b').firstChild;
      const read = () => exports.readDiagnosisSelection();
      selection.setBaseAndExtent(start, 6, end, 6);
      const forward = read();
      selection.setBaseAndExtent(end, 6, start, 6);
      const backward = read();
      selection.selectAllChildren(body);
      const all = read();
      const comment = document.createElement('div');
      comment.className = 'CommentItem';
      comment.textContent = 'A comment';
      document.getElementById('b').before(comment);
      selection.setBaseAndExtent(start, 0, end, 6);
      const crossesComment = read();
      const outside = document.getElementById('aside').firstChild;
      selection.setBaseAndExtent(outside, 0, outside, outside.length);
      const aside = read();
      document.getElementById('result').textContent = JSON.stringify({ forward, backward, all, crossesComment, aside });
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-background-networking',
      '--user-data-dir=' + join(directory, 'profile'), '--dump-dom', pathToFileURL(fixture).href,
    ], { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<pre id="result">(.*?)<\/pre>/s);
    assert.ok(output, '未找到浏览器测试结果');
    const result = JSON.parse(output[1]);
    assert.match(result.forward, /^paragraph\n+if ready:\n    run\(\)\n+Second$/);
    assert.equal(result.backward, result.forward);
    assert.match(result.all, /^First paragraph.*Second paragraph$/s);
    assert.doesNotMatch(result.all, /Update/);
    assert.equal(result.crossesComment, '');
    assert.equal(result.aside, '');
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, { recursive: true, force: true });
  }
});

test('英文回答页读取唯一 RichText 正文并隔离推荐回答', { skip: !browser }, () => {
  const contentModule = browserModule('src/content.ts');
  const prefix = join(tmpdir(), 'zhihu-answer-body-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'answer.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8">
      <main role="main"><h1>Why is append in Python lists returning None?</h1>
        <div class="RichText ztext" id="body"><p>Append rows to a pandas DataFrame.</p>
          <div class="highlight"><pre id="code"><code class="language-text">import pandas as pd\n\ndf = pd.DataFrame({'A': [1, 2]})\nnew_rows = pd.DataFrame({'A': [3, 4]})\ndf = df.append(new_rows, ignore_index=True)</code></pre></div>
          <div class="RichText"><p>Nested body paragraph.</p></div>
          <div class="CommentItem"><p>Comment text.</p></div>
        </div>
        <section><h2>Other answers under this question</h2><p>Recommended answer text.</p></section>
        <aside><div class="RichText"><p>Sidebar recommendation.</p></div></aside>
      </main><pre id="result"></pre><script>
      const exports = ${contentModule};
      Object.defineProperty(document, 'URL', { value: 'https://www.zhihu.com/en/answer/3091553232' });
      const correction = {
        id: 'shared', sourceUrl: document.URL,
        quote: 'df = df.append(new_rows, ignore_index=True)',
        summary: 'Pandas 2.0 removed DataFrame.append().', affectedVersions: 'Pandas 2.0+',
        suggestion: 'df = pd.concat([df, new_rows], ignore_index=True)',
        evidenceUrl: 'https://pandas.pydata.org/docs/whatsnew/v2.0.0.html',
      };
      const blocks = exports.readContentBlocks();
      const target = exports.findCorrectionTarget(correction)?.id;
      const selection = window.getSelection();
      selection.selectAllChildren(document.querySelector('#code code'));
      const selected = exports.readDiagnosisSelection();
      const rendered = exports.renderCorrections([correction], () => {});
      const markerCount = document.querySelectorAll('[data-zhihu-revisit-marker]').length;
      const afterRender = exports.readContentBlocks();
      const competing = document.createElement('div');
      competing.className = 'RichText';
      competing.innerHTML = '<p>Another answer body.</p>';
      document.querySelector('main').append(competing);
      const ambiguous = exports.readContentBlocks();
      competing.remove();
      const otherAnswer = document.createElement('div');
      otherAnswer.className = 'AnswerItem';
      otherAnswer.dataset.answerId = '999';
      otherAnswer.innerHTML = '<div class="RichText"><p>Known different answer.</p></div>';
      document.querySelector('main').append(otherAnswer);
      const differentAnswer = exports.readContentBlocks();
      otherAnswer.remove();
      const repeated = document.createElement('blockquote');
      repeated.innerHTML = '<p id="first-repeat">Same code</p><p id="second-repeat">Same code</p>';
      document.querySelector('#body').append(repeated);
      const quote = { sourceUrl: document.URL, quote: 'Same code' };
      const repeatedRuns = exports.readContentRuns().filter(run => run.text === quote.quote);
      const ambiguousQuote = exports.findCorrectionTarget(quote) === null;
      const preferred = repeatedRuns[1].target;
      const preferredId = exports.findCorrectionTarget(quote, document, preferred)?.id;
      let scrollTop;
      window.scrollBy = options => { scrollTop = options.top; };
      const firstLine = preferred.getBoundingClientRect().top;
      const scrolled = exports.locateCorrection(quote, preferred);
      const scrolledToPreferred = scrolled && Math.abs(scrollTop + window.innerHeight / 2 - firstLine) < 6;
      preferred.remove();
      const staleTarget = exports.findCorrectionTarget(quote, document, preferred) === null;
      document.getElementById('result').textContent = JSON.stringify({
        blocks, target, selected, rendered, markerCount, afterRender, ambiguous, differentAnswer, ambiguousQuote, preferredId,
        scrolledToPreferred, staleTarget,
      });
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-background-networking',
      '--user-data-dir=' + join(directory, 'profile'), '--dump-dom', pathToFileURL(fixture).href,
    ], { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<pre id="result">(.*?)<\/pre>/s);
    assert.ok(output, '未找到浏览器测试结果');
    const result = JSON.parse(output[1]);
    assert.equal(result.blocks.length, 3);
    assert.match(result.blocks[1], /^import pandas as pd\n\ndf = pd.DataFrame/);
    assert.match(result.blocks[1], /df = df\.append\(new_rows, ignore_index=True\)$/);
    assert.equal(result.blocks[2], 'Nested body paragraph.');
    assert.doesNotMatch(result.blocks.join('\n'), /Comment|Recommended|Sidebar/);
    assert.equal(result.target, 'code');
    assert.equal(result.selected, result.blocks[1]);
    assert.equal(result.rendered, 1);
    assert.equal(result.markerCount, 1);
    assert.deepEqual(result.afterRender, result.blocks);
    assert.deepEqual(result.ambiguous, []);
    assert.deepEqual(result.differentAnswer, []);
    assert.equal(result.ambiguousQuote, true);
    assert.equal(result.preferredId, 'second-repeat');
    assert.equal(result.scrolledToPreferred, true);
    assert.equal(result.staleTarget, true);
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, { recursive: true, force: true });
  }
});

test('表格正文保留行列边界，新旧勘误均可定位并高亮', { skip: !browser }, () => {
  const contentModule = browserModule('src/content.ts');
  const prefix = join(tmpdir(), 'zhihu-table-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'table.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8">
      <article class="Post-RichText"><p>Before the table.</p>
        <table id="steps"><thead><tr><th>Time step</th><th>blank</th><th>A</th></tr></thead>
          <tbody>
            <tr>
              <td>1</td><td><span>0.1</span></td><td><p>0.6</p></td>
            </tr>
            <tr><td>2</td><td></td><td>0.4</td></tr>
          </tbody>
        </table>
        <table id="legacy"><tr><td>old</td><td>row</td></tr><tr><td>two</td><td>cells</td></tr></table>
        <p>After the table.</p></article>
      <pre id="result"></pre><script>
      const exports = ${contentModule};
      Object.defineProperty(document, 'URL', { value: 'https://zhuanlan.zhihu.com/p/123' });
      const base = { sourceUrl: document.URL, summary: 'Version updated' };
      const current = { ...base, id: 'current', quote: 'blank\\tA\\n1\\t0.1\\t0.6' };
      const legacy = { ...base, id: 'legacy', quote: 'oldrowtwocells' };
      const blocks = exports.readContentBlocks();
      const targets = [current, legacy].map(item => exports.findCorrectionTarget(item)?.id);
      window.getSelection().selectAllChildren(document.querySelector('#steps thead'));
      const selected = exports.readDiagnosisSelection().trim().replace(/\\s+/g, ' ');
      const rendered = exports.renderCorrections([current, legacy], () => {});
      const highlights = Array.from(CSS.highlights.get('zhihu-revisit-quote') ?? [], range => ({
        start: range.startContainer.textContent,
        end: range.endContainer.textContent,
      }));
      const markerTargets = Array.from(document.querySelectorAll('[data-zhihu-revisit-marker]'),
        marker => marker.previousElementSibling?.id);
      const afterRender = exports.readContentBlocks();
      document.querySelector('#steps tbody tr td').textContent = '100';
      const staleTarget = exports.findCorrectionTarget(current)?.id ?? null;
      document.getElementById('result').textContent = JSON.stringify({
        blocks, targets, selected, rendered, highlights, markerTargets, afterRender, staleTarget,
      });
      </script>`);
    const run = spawnSync(browser, ['--headless=new', '--disable-gpu', '--no-first-run', '--disable-background-networking',
      '--user-data-dir=' + join(directory, 'profile'), '--dump-dom', pathToFileURL(fixture).href,
    ], { windowsHide: true, encoding: 'utf8', timeout: 30_000 });
    assert.equal(run.status, 0, run.error?.message || run.stderr);
    const output = run.stdout.match(/<pre id="result">(.*?)<\/pre>/s);
    assert.ok(output, '未找到浏览器测试结果');
    const result = JSON.parse(output[1]);
    assert.deepEqual(result.blocks, [
      'Before the table.', 'Time step\tblank\tA\n1\t0.1\t0.6\n2\t\t0.4', 'old\trow\ntwo\tcells', 'After the table.',
    ]);
    assert.deepEqual(result.targets, ['steps', 'legacy']);
    assert.equal(result.selected, 'Time step blank A');
    assert.equal(result.rendered, 2);
    assert.deepEqual(result.highlights, [{ start: 'blank', end: '0.6' }, { start: 'old', end: 'cells' }]);
    assert.deepEqual(result.markerTargets, result.targets);
    assert.deepEqual(result.afterRender, result.blocks);
    assert.equal(result.staleTarget, null);
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, { recursive: true, force: true });
  }
});
