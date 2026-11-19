import assert from 'node:assert/strict';
import test from 'node:test';
import { A, finding, harness, url, view } from './helpers/runtime.mjs';

test('旧服务的事实结论不会成为侧栏版本提醒', async () => {
  const h = harness();
  const send = h.browser.tabs.sendMessage;
  let state = { id: 'task', phase: 'completed', findings: [], insufficientEvidence: false,
    factChecks: [{ id: 'fact', verdict: 'contradicted', statement: '旧赛果', occurrences: [] }] };
  h.browser.tabs.sendMessage = (tab, message) => message.type === 'check-state'
    ? Promise.resolve({ url, serviceUrl: A, state }) : send(tab, message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findings.value.length, 0);
  assert.equal(panel.factSections, undefined);
  assert.equal(panel.checkStatus.value, '检查已完成，暂未发现需要更新的步骤。');

  state = { ...state, findings: [finding], incomplete: true };
  await panel.readCheck();
  assert.equal(panel.findings.value.length, 1);
  assert.equal(panel.checkStatus.value, '有 1 处内容可能需要更新。本次只检查了部分正文。');
});
