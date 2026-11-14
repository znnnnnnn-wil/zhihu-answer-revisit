import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setImmediate } from 'node:timers/promises';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import { webcrypto } from 'node:crypto';
import ts from 'typescript';
import { compileScript, parse } from 'vue/compiler-sfc';

function load(file, imports = {}, globals = {}) {
  let source = readFileSync(new URL('../' + file, import.meta.url), 'utf8');
  if (file.endsWith('.vue')) source = compileScript(parse(source).descriptor, { id: 'regression' }).content;
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports = {};
  runInNewContext(code, { exports, URL, URLSearchParams, AbortSignal, console, crypto: webcrypto, TextEncoder,
    require: name => { if (!(name in imports)) throw new Error('Unexpected import: ' + name); return imports[name]; }, ...globals });
  return exports;
}
const config = load('src/backend-config.ts');
const zhihuUrl = load('src/zhihu-url.ts');
const protocol = load('src/protocol.ts', { './zhihu-url': zhihuUrl });
const corrections = load('src/corrections.ts', { './zhihu-url': zhihuUrl });
const A = 'https://a.example/revisit';
const B = 'https://b.example';
const url = 'https://zhuanlan.zhihu.com/p/123';
const finding = { segmentId: 'one', quote: 'old text', summary: 'changed', affectedVersions: '2+', suggestion: 'new text', evidenceUrl: 'https://docs.example' };
const correction = { ...finding, id: 'one', sourceUrl: url };
const defer = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };
async function flush() { for (let i = 0; i < 4; i++) await setImmediate(); }

function contentHarness(h, blocks = ['intro', 'old text']) {
  const location = { href: url };
  const timers = new Map();
  const renders = [];
  const located = [];
  const events = new Map();
  let selection = '';
  let nextTimer = 0;
  const globals = {
    setTimeout: cb => { timers.set(++nextTimer, cb); return nextTimer; },
    clearTimeout: id => timers.delete(id),
  };
  const messaging = load('src/messaging.ts', { 'wxt/browser': { browser: h.browser } });
  const runner = load('src/check-runner.ts', { './messaging': messaging }, globals);
  const script = load('entrypoints/content.ts', { 'wxt/browser': { browser: h.browser }, '../src/backend-config': config,
    '../src/check-runner': runner, '../src/messaging': messaging, '../src/protocol': protocol, '../src/corrections': corrections, '../src/markers.css': {},
    '../src/content': { readContentBlocks: () => blocks, readDiagnosisSelection: () => selection, renderCorrections: rows => renders.push(rows),
      findCorrectionTarget: () => true, locateCorrection: item => { located.push(item); return true; } },
  }, { ...globals, defineContentScript: value => value, location, document: {
    body: {}, querySelector: () => null, title: '教程', getSelection: () => ({ isCollapsed: !selection }),
  },
    window: { setTimeout: globals.setTimeout, getSelection: () => 'old text' },
    MutationObserver: class { observe() {} disconnect() {} } });
  script.default.main({ addEventListener(_target, event, cb) { events.set(event, cb); }, onInvalidated() {} });
  const listener = h.browser.message;
  return {
    renders, located,
    navigate(href) { location.href = href; events.get('wxt:locationchange')(); },
    select(quote) { selection = quote; events.get('selectionchange')(); },
    send(message) { let response; listener(message, {}, value => { response = value; }); return response; },
    async tick() {
      const scheduled = [...timers.values()];
      timers.clear();
      for (const cb of scheduled) cb();
      await flush();
    },
  };
}

function harness() {
  const listeners = new Set();
  const store = { backendUrl: A };
  const calls = [];
  const browser = {
    storage: {
      local: { get: async () => ({ ...store }), set: async value => { Object.assign(store, value); } },
      session: { get: async () => ({}), remove: async () => {} },
      onChanged: { addListener: cb => listeners.add(cb), removeListener: cb => listeners.delete(cb) },
    },
    permissions: { request: async () => true, contains: async () => true },
    runtime: { onMessage: { addListener: cb => { browser.message = cb; }, removeListener: () => {} },
      sendMessage: async message => { calls.push(message); return { corrections: [], findings: [] }; } },
    tabs: { query: async () => [{ id: 1, url }],
      sendMessage: async (_id, message) => message.type === 'page-content'
        ? { url, title: 'Tutorial', segments: [{ id: 'one', text: 'old text' }], selection: '' } : [],
      onUpdated: { addListener() {}, removeListener() {} }, onActivated: { addListener() {}, removeListener() {} } },
    sidePanel: { setPanelBehavior: async () => {}, open: async () => {} },
  };
  return { browser, store, calls, change: backendUrl => {
    store.backendUrl = backendUrl;
    for (const cb of listeners) cb({ backendUrl: { newValue: backendUrl } }, 'local');
  } };
}
async function view(file, h) {
  const mounts = [];
  const vue = { defineComponent: value => value, ref: value => ({ value }), computed: getter => ({ get value() { return getter(); } }), watch() {},
    onMounted: cb => mounts.push(cb), onUnmounted() {} };
  const component = load(file, { vue, 'wxt/browser': { browser: h.browser },
    '../../src/backend-config': config, '../../src/protocol': protocol, '../../src/corrections': corrections });
  const state = component.default.setup({}, { expose() {} });
  for (const cb of mounts) await cb();
  await flush();
  return state;
}

test('地址校验保留路径前缀，拒绝非 HTTPS 云端、凭据和参数', () => {
  assert.equal(config.normalizeBackendUrl(' https://api.example/revisit/// '), 'https://api.example/revisit');
  for (const local of ['http://127.0.0.1:8000', 'http://localhost:9000']) assert.equal(config.normalizeBackendUrl(local), local);
  assert.equal(config.backendPermission('https://api.example:8443/revisit'), 'https://api.example/*');
  for (const bad of ['', 'garbage', 'http://api.example', 'file:///tmp/a', 'https://u:p@api.example', 'https://api.example?', 'https://api.example#', 'https://api.example?k=1']) {
    assert.throws(() => config.normalizeBackendUrl(bad));
  }
});

test('后台使用保存的服务与固定路由，拒绝过期分享和缺少站点权限的请求', async () => {
  const h = harness();
  const fetched = [];
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser }, '../src/backend-config': config, '../src/protocol': protocol }, {
    defineBackground: cb => cb(), fetch: async (address, options) => { fetched.push({ address, options }); return { ok: true, json: async () => ({ corrections: [] }) }; },
  });
  const request = message => new Promise(resolve => h.browser.message(message, {}, resolve));
  await request({ type: 'corrections', url });
  assert.equal(fetched[0].address, A + '/api/corrections?' + new URLSearchParams({ url }));
  h.change(B);
  assert.match((await request({ type: 'share', serviceUrl: A, correction })).error, /已切换/);
  assert.match((await request({ type: 'analyze', serviceUrl: A, input: {} })).error, /已切换/);
  assert.equal(fetched.length, 1);
  await request({ type: 'corrections', url });
  assert.ok(fetched[1].address.startsWith(B + '/api/'));
  h.browser.permissions.contains = async () => false;
  assert.match((await request({ type: 'corrections', url })).error, /权限/);
  assert.equal(fetched.length, 2);
});

test('拒绝授权不保存；允许后规范化地址并保存；支持恢复本机', async () => {
  const h = harness();
  const state = await view('entrypoints/options/App.vue', h);
  state.address.value = B + '/';
  h.browser.permissions.request = async () => false;
  await state.save();
  assert.equal(h.store.backendUrl, A);
  assert.match(state.status.value, /原设置已保留/);
  h.browser.permissions.request = async permission => { assert.equal(permission.origins[0], 'https://b.example/*'); return true; };
  await state.save();
  assert.equal(h.store.backendUrl, B);
  state.address.value = config.DEFAULT_BACKEND_URL;
  h.browser.permissions.request = async () => true;
  await state.save();
  assert.equal(h.store.backendUrl, config.DEFAULT_BACKEND_URL);
});

test('全文检查结果继续显示，报错诊断使用已捕获的选区并独立显示', async () => {
  const h = harness();
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    if (message.type === 'check-create') return { id: 'check', phase: 'checking', findings: [finding], message: '正在检查' };
    if (message.type === 'diagnose') return { cause: '旧 API 已移除', fix: '使用新 API', needsMoreInfo: false };
    return { corrections: [] };
  };
  const page = contentHarness(h);
  await flush();
  await page.tick();

  const creates = () => h.calls.filter(call => call.type === 'check-create');
  assert.equal(creates().length, 1);
  assert.equal(creates()[0].input.automatic, true);
  assert.equal(creates()[0].input.segments.map(segment => segment.text).join(','), 'intro,old text');
  assert.equal(page.renders.at(-1)[0].quote, finding.quote);

  h.browser.tabs.sendMessage = async (_tabId, message) => page.send(message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findings.value[0].quote, finding.quote);
  assert.equal(panel.busy.value, true);
  await panel.useSelectedText();
  assert.match(panel.diagnosisStatus.value, /选中/);
  assert.equal(panel.diagnosisQuote.value, '');
  await panel.diagnose();
  assert.equal(h.calls.some(call => call.type === 'diagnose'), false);
  page.select('old text');
  page.select('');
  await panel.useSelectedText();
  assert.equal(panel.diagnosisQuote.value, 'old text');
  panel.errorReport.value = '版本报错';
  await panel.diagnose();
  assert.equal(creates().length, 1);
  const request = h.calls.find(call => call.type === 'diagnose');
  assert.equal(request.input.quote, 'old text');
  assert.equal(request.input.errorReport, '版本报错');
  assert.equal(request.input.segments, undefined);
  assert.equal(request.input.targetEnvironment, undefined);
  assert.equal(request.input.referenceUrl, undefined);
  assert.equal(request.input.referenceExcerpt, undefined);
  assert.equal(panel.diagnosis.value.fix, '使用新 API');
  assert.equal(panel.findings.value[0].quote, finding.quote);
});

test('报错补充信息各自选填，参考资料会随诊断提交', async () => {
  const h = harness();
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    return { cause: '原因', fix: '改法', needsMoreInfo: false, corrections: [] };
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  panel.diagnosisQuote.value = 'old text';
  panel.errorReport.value = '报错';
  panel.environment.value = '  Python 3.11  ';
  panel.sourceUrl.value = ' https://docs.python.org/3/ ';
  await panel.diagnose();
  let input = h.calls.filter(call => call.type === 'diagnose').at(-1).input;
  assert.equal(input.targetEnvironment, 'Python 3.11');
  assert.equal(input.referenceUrl, 'https://docs.python.org/3/');
  assert.equal(input.referenceExcerpt, undefined);

  panel.sourceUrl.value = '';
  panel.sourceExcerpt.value = '  if ready:\n    run()  ';
  await panel.diagnose();
  input = h.calls.filter(call => call.type === 'diagnose').at(-1).input;
  assert.equal(input.referenceUrl, undefined);
  assert.equal(input.referenceExcerpt, 'if ready:\n    run()');

  panel.sourceUrl.value = 'bad link';
  let checkRequest;
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = (tabId, message) => {
    if (message.type === 'start-check') {
      checkRequest = message;
      return Promise.resolve({ started: true });
    }
    return send(tabId, message);
  };
  await panel.analyze();
  assert.equal(panel.status.value, '');
  assert.equal(Object.keys(checkRequest.context).length, 0);
  const count = h.calls.filter(call => call.type === 'diagnose').length;
  await panel.diagnose();
  assert.equal(h.calls.filter(call => call.type === 'diagnose').length, count);
  assert.match(panel.diagnosisStatus.value, /参考文档链接/);
});

test('侧栏概括检查结果并提示未覆盖的正文', async () => {
  const h = harness();
  const originalSend = h.browser.tabs.sendMessage;
  let state = {
    phase: 'completed', findings: [finding], checked: 86, total: 86,
    message: '已检查 86 段。已结合官方站点检索摘要和可用迁移依据核对。当前片段和来源未形成可核查的勘误建议。',
  };
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'check-state'
    ? Promise.resolve({ url, serviceUrl: A, state }) : originalSend(tabId, message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.pageLabel.value, '当前知乎文章');
  assert.equal(panel.checkStatus.value, '有 1 处内容可能需要更新。');

  state = { ...state, findings: [], omittedCharacters: 100 };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '暂未找到需要更新的证据。本次只检查了部分正文。');

  state = { ...state, phase: 'failed', message: '模型服务额度或请求频率受限，请稍后重试。' };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, state.message);
});

test('切换服务会清除已经读取的选区并忽略迟到的报错诊断', async () => {
  const h = harness();
  const pending = defer();
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'diagnosis-selection'
    ? Promise.resolve({ quote: 'old text' }) : send(tabId, message);
  h.browser.runtime.sendMessage = async message => message.type === 'diagnose' ? pending.promise : { corrections: [] };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  await panel.useSelectedText();
  panel.errorReport.value = '版本报错';
  const diagnosis = panel.diagnose();
  assert.match(panel.diagnosisStatus.value, /正在分析/);
  h.change(B);
  pending.resolve({ cause: '旧结果', fix: '旧建议', needsMoreInfo: false });
  await diagnosis;
  assert.equal(panel.diagnosis.value, null);
  assert.equal(panel.diagnosisQuote.value, '');
  assert.equal(panel.diagnosing.value, false);
});

test('切换文章和停止检查都会丢弃旧检查的晚到结果', async () => {
  const h = harness();
  const oldRead = defer();
  const newRead = defer();
  const nextUrl = url.replace('123', '456');
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    if (message.type === 'check-create') return { id: message.input.sourceUrl, phase: 'checking', findings: [] };
    if (message.type === 'check-read') return message.id === url ? oldRead.promise : newRead.promise;
    return { corrections: [] };
  };
  const page = contentHarness(h);
  await flush();
  await page.tick();
  await page.tick();
  assert.ok(h.calls.some(call => call.type === 'check-read' && call.id === url));

  page.navigate(nextUrl);
  oldRead.resolve({ id: url, phase: 'completed', findings: [finding] });
  await flush();
  assert.equal(page.send({ type: 'check-state' }).state, undefined);
  assert.equal(page.renders.at(-1).length, 0);

  await page.tick();
  await page.tick();
  assert.ok(h.calls.some(call => call.type === 'check-read' && call.id === nextUrl));
  const { run } = page.send({ type: 'check-state' });
  assert.equal(page.send({ type: 'stop-check', url: nextUrl, serviceUrl: A, run }).stopped, true);
  newRead.resolve({ id: nextUrl, phase: 'completed', findings: [finding] });
  await flush();
  assert.ok(h.calls.some(call => call.type === 'check-stop' && call.id === nextUrl));
  assert.equal(page.send({ type: 'check-state' }).state.phase, 'stopped');
  assert.equal(page.renders.at(-1).length, 0);
});

test('关闭自动检查后仍可手动发起检查', async () => {
  const h = harness();
  h.store[config.AUTO_CHECK_KEY] = false;
  const page = contentHarness(h);
  await flush();
  await page.tick();
  assert.equal(h.calls.some(call => call.type === 'check-create'), false);
  assert.equal(page.send({ type: 'start-check', url, serviceUrl: A, context: {} }).started, true);
  await flush();
  assert.equal(h.calls.find(call => call.type === 'check-create').input.automatic, false);
});

test('切换服务后丢弃晚到的分析、分享和原文标记消息', async () => {
  const h = harness();
  const pending = defer();
  const state = await view('entrypoints/sidepanel/App.vue', h);
  const originalSend = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'check-state'
    ? pending.promise : originalSend(tabId, message);
  const reading = state.readCheck();
  h.change(B);
  h.browser.tabs.sendMessage = originalSend;
  await flush();
  pending.resolve({ url, serviceUrl: A, state: { phase: 'completed', findings: [finding], message: 'old' } });
  await reading;
  assert.equal(state.findings.value.length, 0);
  assert.equal(state.serviceUrl.value, B);
  const sharing = defer();
  h.browser.runtime.sendMessage = () => sharing.promise;
  const shared = state.share(0, finding);
  h.change(A);
  h.browser.runtime.sendMessage = async () => ({ corrections: [] });
  await flush();
  sharing.resolve({ correction });
  await shared;
  assert.equal(state.sharedFindings.value.size, 0);
  assert.match(state.status.value, /已切换/);
});

test('切换时挂起的原文勘误选择不能重新出现', async () => {
  const h = harness();
  const selected = defer();
  h.browser.storage.session.get = () => selected.promise;
  const state = await view('entrypoints/sidepanel/App.vue', h);
  h.change(B);
  selected.resolve({ 'correction-1': { correction, serviceUrl: A, url, timestamp: Date.now() } });
  await flush();
  assert.equal(state.selectedCorrection.value, null);
});

test('旧知乎标签无法读取时可刷新该标签，恢复后加载已有勘误', async () => {
  const h = harness();
  h.browser.tabs.query = async () => [{ id: 1, url, title: '知乎标签页' }];
  let contentConnected = false;
  const reloaded = [];
  h.browser.tabs.reload = async tabId => {
    reloaded.push(tabId);
    contentConnected = true;
  };
  h.browser.tabs.sendMessage = async (_id, message) => {
    if (!contentConnected) throw new Error('Receiving end does not exist.');
    if (message.type === 'page-content') return {
      url, title: '教程正文', segments: [{ id: 'one', text: 'old text' }], selection: '',
    };
    if (message.type === 'filter-corrections') return message.corrections;
  };
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    return { corrections: [correction] };
  };
  const state = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(state.pageNeedsReload.value, true);
  assert.equal(state.page.value.title, '知乎标签页');
  await state.analyze(false);
  assert.equal(state.busy.value, false);
  assert.equal(state.status.value, '');
  assert.equal(h.calls.length, 0);

  await state.reloadPage();
  assert.deepEqual(reloaded, [1]);
  await state.refresh();
  assert.equal(state.pageNeedsReload.value, false);
  assert.equal(state.page.value.title, '教程正文');
  assert.deepEqual(state.shared.value, [correction]);
});

test('原文同步清标签，拒绝旧分析；刷新不会取消服务配置同步', async () => {
  const h = harness();
  h.browser.runtime.sendMessage = async message => message.type === 'check-create'
    ? { id: 'check', phase: 'completed', findings: [finding] } : { corrections: [] };
  const { send, renders, located, tick } = contentHarness(h);
  await flush();
  await tick();
  assert.equal(renders.at(-1).length, 1);
  const stored = defer();
  h.browser.storage.local.get = () => stored.promise;
  h.change(B);
  assert.equal(renders.at(-1).length, 0);
  assert.equal(send({ type: 'start-check', serviceUrl: A, url, context: {} }).started, false);
  assert.equal(send({ type: 'locate-correction', serviceUrl: A, url, correction }).located, false);
  send({ type: 'refresh-corrections' });
  stored.resolve({ backendUrl: B });
  await flush();
  assert.equal(send({ type: 'start-check', serviceUrl: B, url, context: {} }).started, true);
  assert.equal(send({ type: 'locate-correction', serviceUrl: B, url: url + '/other', correction }).located, false);
  assert.equal(send({ type: 'locate-correction', serviceUrl: B, url, correction }).located, true);
  assert.deepEqual(located, [correction]);
});

test('同原句合并卡片保留本人撤回 ID，已复现优先且不同回答独立', () => {
  const mine = { ...correction, id: 'mine', canWithdraw: true, affectedVersions: 'Python >= 3.10' };
  const seed = { ...correction, id: 'seed', verificationStatus: 'reproduced' };
  const duplicate = { ...mine, id: 'mine-2', quote: ' old\n text ' };
  const otherArticle = { ...seed, id: 'other', sourceUrl: 'https://zhuanlan.zhihu.com/p/456' };
  const groups = corrections.groupCorrections([mine, seed, duplicate, otherArticle]);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].correction.id, 'seed');
  assert.equal(groups[0].withdrawIds.join(','), 'mine,mine-2');
  assert.equal(corrections.correctionKey(seed), corrections.correctionKey({ ...seed, sourceUrl: 'https://www.zhihu.com/en/article/123' }));
});

test('并发初始化共享凭据，按服务派生且不向模型发送', async () => {
  const h = harness();
  const fetched = [];
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser }, '../src/backend-config': config, '../src/protocol': protocol }, {
    defineBackground: cb => cb(), fetch: async (address, options) => {
      fetched.push({ address, options });
      return { ok: true, json: async () => ({ corrections: [] }) };
    },
  });
  const request = message => new Promise(resolve => h.browser.message(message, {}, resolve));
  await Promise.all([request({ type: 'corrections', url }), request({ type: 'corrections', url })]);
  const owner = fetched[0].options.headers['X-Revisit-Owner'];
  assert.equal(owner, fetched[1].options.headers['X-Revisit-Owner']);
  assert.notEqual(owner, h.store.shareOwnerSecret);
  h.change(B);
  await request({ type: 'withdraw', serviceUrl: B, id: 'mine' });
  assert.notEqual(owner, fetched[2].options.headers['X-Revisit-Owner']);
  assert.equal(fetched[2].options.method, 'DELETE');
  assert.equal(fetched[2].options.redirect, 'error');
  await request({ type: 'analyze', serviceUrl: B, input: {} });
  assert.equal(fetched[3].options.headers['X-Revisit-Owner'], undefined);
});

test('共享后只显示已有勘误，部分撤回失败时保留剩余本人记录', async () => {
  const h = harness();
  const seed = { ...correction, id: 'seed', verificationStatus: 'reproduced' };
  const mine = { ...correction, id: 'mine', canWithdraw: true };
  let rows = [seed];
  h.browser.tabs.sendMessage = async (_tab, message) => message.type === 'page-content'
    ? { url, title: '教程', segments: [{ id: 'one', text: 'old text' }], selection: '' }
    : message.corrections;
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'share') { rows.push(mine); return { correction: mine }; }
    if (message.type === 'withdraw') {
      if (message.id === 'mine-2') return { error: '稍后重试' };
      rows = rows.filter(item => item.id !== message.id);
      return { withdrawn: true };
    }
    return { corrections: [...rows] };
  };
  const state = await view('entrypoints/sidepanel/App.vue', h);
  state.findings.value = [finding];
  await state.share(0, finding);
  assert.equal(state.visibleFindings.value.length, 0);
  assert.equal(state.sharedGroups.value.length, 1);
  rows.push({ ...mine, id: 'mine-2' });
  await state.refresh();
  await state.withdraw(['mine', 'mine-2']);
  assert.equal(state.status.value, '稍后重试');
  assert.equal(state.sharedGroups.value[0].withdrawIds.join(','), 'mine-2');
  assert.equal(state.sharedGroups.value[0].correction.id, 'seed');
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'withdraw') rows = rows.filter(item => item.id !== message.id);
    return { corrections: [...rows] };
  };
  await state.withdraw(['mine-2']);
  assert.equal(state.sharedGroups.value[0].withdrawIds.length, 0);
  assert.equal(state.visibleFindings.value.length, 1);
  assert.equal(state.sharing.value, null);
});
