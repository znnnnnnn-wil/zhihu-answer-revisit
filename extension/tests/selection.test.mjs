import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import test from 'node:test';
import ts from 'typescript';

const browser = process.env.ZHIHU_TEST_BROWSER;

test('真实浏览器读取跨段正文并保留代码格式', { skip: !browser }, () => {
  const source = readFileSync(new URL('../src/content.ts', import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  const css = readFileSync(new URL('../src/markers.css', import.meta.url), 'utf8');
  const prefix = join(tmpdir(), 'zhihu-selection-');
  const directory = mkdtempSync(prefix);
  try {
    const fixture = join(directory, 'selection.html');
    writeFileSync(fixture, `<!doctype html><meta charset="utf-8"><style>${css}</style>
      <div class="Post-RichText" id="body"><p id="a">First paragraph</p><pre><code><span>if ready:</span>\n    <span>run()</span></code></pre><button class="zhihu-revisit-marker" data-zhihu-revisit-marker="1">Update</button><p id="b">Second paragraph</p></div>
      <aside id="aside">Outside article</aside><pre id="result"></pre><script>
      const exports = {};
      ${outputText}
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
