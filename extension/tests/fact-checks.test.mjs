import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, url, flush, harness, load, mountSetup, view } from './helpers/runtime.mjs';

const fact = {
  id: 'F1', statement: '主队以三比零获胜', verdict: 'contradicted',
  explanation: '官方赛果为三比一。',
  occurrences: [{ segmentId: 'one', quote: '三比零' }, { segmentId: 'two', quote: '主队三比零' }],
  evidenceUrl: 'https://lolesports.com/en-US/leagues/worlds', evidenceQuote: 'GEN 1 3 BLG',
};

function setupState(h, initial) {
  let state = initial;
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = async (tabId, message) => message.type === 'check-state'
    ? { url, serviceUrl: A, state, run: 1 } : send(tabId, message);
  return next => { state = next; };
}

test('事实核查只为与来源不符和暂无法核实的说法展示卡片', async () => {
  const h = harness();
  setupState(h, { id: 'task', phase: 'completed', findings: [], insufficientEvidence: true,
    factChecks: [fact, { ...fact, id: 'F2', verdict: 'supported' },
      { ...fact, id: 'F3', verdict: 'unverified', evidenceUrl: null, evidenceQuote: null }] });
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.deepEqual(Array.from(panel.factSections.value, section => section.verdict), ['contradicted', 'unverified']);
  const [problem, unverified] = panel.factSections.value;
  assert.equal(problem.items.length, 1);
  assert.equal(problem.items[0].occurrences.length, 2);
  assert.equal(unverified.items[0].id, 'F3');
  assert.equal(panel.checkStatus.value, '发现 1 个事实问题。1 条说法与来源一致，1 条暂无法核实。');
});

test('核查进行中和失败时不展示中间事实结果，切换服务清除旧卡片', async () => {
  const h = harness();
  let state = { id: 'task', phase: 'checking', findings: [], factChecks: [fact] };
  const changeState = setupState(h, state);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.factSections.value.length, 0);
  for (const phase of ['failed', 'stopped']) {
    state = { ...state, phase, message: '检查未完成。' };
    changeState(state);
    await panel.readCheck();
    assert.equal(panel.factChecks.value.length, 0);
  }
  changeState({ ...state, phase: 'completed' });
  await panel.readCheck();
  assert.equal(panel.factSections.value.length, 1);
  h.change(B);
  await flush();
  assert.equal(panel.factChecks.value.length, 0);
});

test('事实卡保留各条引文，同时兼容旧的单条引文', async () => {
  const h = harness();
  const quotes = ['决赛对阵：GEN 对 BLG', '系列赛结果：GEN 1 3 BLG'];
  setupState(h, { id: 'task', phase: 'completed', findings: [], factChecks: [
    { ...fact, evidenceQuote: quotes[0], evidenceQuotes: quotes },
    { ...fact, id: 'F2' },
  ] });
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  const [problem] = panel.factSections.value;
  assert.deepEqual(Array.from(panel.factEvidenceQuotes(problem.items[0])), quotes);
  assert.deepEqual(Array.from(panel.factEvidenceQuotes(problem.items[1])), [fact.evidenceQuote]);
});

test('没有可核查事实和未完成核查显示不同结果', async () => {
  const h = harness();
  let state = { id: 'task', phase: 'completed', findings: [], factChecks: [], factCoverageLimited: false };
  const changeState = setupState(h, state);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.checkStatus.value, '本次未识别到可独立核查的事实说法。');
  state = { ...state, factCoverageLimited: true };
  changeState(state);
  await panel.readCheck();
  assert.match(panel.checkStatus.value, /未取得可用结果/);
  assert.match(panel.checkStatus.value, /未完成事实核查/);
});

test('点击原文标记只打开当前任务的事实卡，并拒绝过期或不同任务的标记', async () => {
  const h = harness();
  setupState(h, { id: 'task', phase: 'completed', findings: [], factChecks: [fact] });
  const opened = [];
  const group = { open: false };
  const component = load('entrypoints/sidepanel/App.vue', { 'wxt/browser': { browser: h.browser } }, {
    window: { scrollTo: () => {} },
    document: { getElementById: id => ({
      closest: () => group, scrollIntoView: () => opened.push(id),
    }) },
  });
  const { state: panel } = await mountSetup(component.default.setup);
  const marker = { id: fact.id, checkId: 'task', url, serviceUrl: A, timestamp: Date.now() };
  h.events.storage.emit({ 'fact-1': { newValue: { ...marker, checkId: 'old-task' } } }, 'session');
  await flush();
  assert.equal(opened.length, 0);
  h.events.storage.emit({ 'fact-1': { newValue: { ...marker, timestamp: Date.now() - 31_000 } } }, 'session');
  await flush();
  assert.equal(opened.length, 0);
  h.events.storage.emit({ 'fact-1': { newValue: marker } }, 'session');
  await flush();
  assert.equal(opened[0], 'fact-' + fact.id);
  assert.equal(group.open, true);
  assert.equal(panel.selectedFactId.value, '');
});
