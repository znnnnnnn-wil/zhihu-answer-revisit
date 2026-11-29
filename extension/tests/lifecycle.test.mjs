import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, correction, finding, url, defer, flush, harness, load, mountSetup, view } from './helpers/runtime.mjs';

test('侧栏使用真实 Vue watch 响应勘误选择，卸载时移除全部浏览器监听', async () => {
  const h = harness();
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(h.events.runtime.size, 1);
  assert.equal(h.events.updated.size, 1);
  assert.equal(h.events.activated.size, 1);
  assert.ok(h.events.storage.size > 0);
  panel.selectedCorrection.value = correction;
  await flush();
  assert.equal(h.scrolls.length, 1);
  assert.equal(h.scrolls[0].top, 0);

  panel.unmount();
  for (const event of Object.values(h.events)) assert.equal(event.size, 0);
  panel.selectedCorrection.value = { ...correction, id: 'after-unmount' };
  await flush();
  assert.equal(h.scrolls.length, 1, 'watch must stop with the component');
});

test('卸载后丢弃迟到的检查和诊断结果，不再触发页面请求', async () => {
  const h = harness();
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  const check = defer();
  const diagnosis = defer();
  h.browser.tabs.sendMessage = async () => check.promise;
  h.browser.runtime.sendMessage = async () => diagnosis.promise;
  panel.diagnosisQuote.value = 'old text';
  panel.problemDescription.value = 'error';
  const checking = panel.readCheck();
  const diagnosing = panel.diagnose();
  panel.unmount();
  check.resolve({ url, serviceUrl: A, run: 1,
    state: { phase: 'completed', findings: [finding], checked: 1, total: 1 } });
  diagnosis.resolve({ cause: 'late cause', fix: 'late fix', needsMoreInfo: false });
  await Promise.all([checking, diagnosing]);
  assert.equal(panel.findings.value.length, 0);
  assert.equal(panel.diagnosis.value, null);

  let requests = 0;
  h.browser.tabs.sendMessage = async () => { requests++; };
  h.change(B);
  h.events.activated.emit({ tabId: 1 });
  await flush();
  assert.equal(requests, 0);
});

test('在同一篇文章切换服务后，侧栏只显示当前检查状态', async () => {
  const h = harness();
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  panel.status.value = '上一次检查失败。';
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = async (tabId, message) => message.type === 'check-state'
    ? { url, serviceUrl: B, state: { phase: 'completed', findings: [], checked: 1, total: 1 } }
    : send(tabId, message);

  h.change(B);
  await flush();

  assert.equal(panel.page.value.url, url);
  assert.equal(panel.status.value, '');
  assert.equal(panel.checkStatus.value, '检查已完成，暂未发现需要更新的步骤。');
});

test('独立诊断模块的公开接口可单独挂载，重启检查不取消诊断', async () => {
  const h = harness();
  const { usePageSession } = load('src/sidepanel/use-page-session.ts', { 'wxt/browser': { browser: h.browser } });
  const { useDiagnosis } = load('src/sidepanel/use-diagnosis.ts', { 'wxt/browser': { browser: h.browser } });
  const { state: panel } = await mountSetup(() => {
    const session = usePageSession(h.browser);
    return { ...session, ...useDiagnosis(session, h.browser) };
  });
  const pending = defer();
  h.browser.runtime.sendMessage = async message => message.type === 'diagnose'
    ? pending.promise : { corrections: [] };
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = async (tabId, message) => message.type === 'start-check'
    ? { started: true } : send(tabId, message);
  panel.diagnosisQuote.value = 'old text';
  panel.problemDescription.value = 'error';
  const diagnosis = panel.diagnose();
  await panel.analyze();
  pending.resolve({ cause: 'cause', fix: 'fix', needsMoreInfo: false });
  await diagnosis;
  assert.equal(panel.diagnosis.value.fix, 'fix');
});
