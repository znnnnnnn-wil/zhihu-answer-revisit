import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import test from 'node:test';
import { browserModule } from './helpers/browser-module.mjs';

const browser = process.env.ZHIHU_TEST_BROWSER;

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
      document.getElementById('result').textContent = JSON.stringify({
        blocks, target, selected, rendered, markerCount, afterRender, ambiguous, differentAnswer,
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
  } finally {
    assert.ok(directory.startsWith(prefix));
    rmSync(directory, { recursive: true, force: true });
  }
});
