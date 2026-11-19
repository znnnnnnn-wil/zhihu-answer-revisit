import assert from 'node:assert/strict';
import test from 'node:test';
import { B, finding, defer, flush, harness, view, contentHarness } from './helpers/runtime.mjs';

test('全文检查保留结果，提交问题判断只使用已捕获的选区', async () => {
  const h = harness();
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    if (message.type === 'check-create') return { id: 'check', phase: 'completed', findings: [finding], message: '已检查' };
    if (message.type === 'diagnose') return { outcome: 'issue', cause: '旧 API 已移除', fix: '使用新 API', needsMoreInfo: false };
    return { corrections: [] };
  };
  const page = contentHarness(h);
  await flush();
  await page.tick();

  const creates = () => h.calls.filter(call => call.type === 'check-create');
  assert.equal(creates().length, 1);
  assert.equal(creates()[0].input.automatic, true);
  assert.equal(creates()[0].input.text, 'intro\n\nold text');
  assert.equal(creates()[0].input.segments, undefined);
  assert.equal(page.renders.at(-1)[0].quote, finding.quote);

  h.browser.tabs.sendMessage = async (_tabId, message) => page.send(message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findings.value[0].quote, finding.quote);
  assert.equal(panel.busy.value, false);
  await panel.useSelectedText();
  assert.match(panel.diagnosisStatus.value, /选中/);
  assert.equal(panel.diagnosisQuote.value, '');
  await panel.diagnose();
  assert.equal(h.calls.some(call => call.type === 'diagnose'), false);
  page.select('old text');
  page.select('');
  await panel.useSelectedText();
  assert.equal(panel.diagnosisQuote.value, 'old text');
  panel.problemDescription.value = '这行代码在新版还能用吗？';
  await panel.diagnose();
  assert.equal(creates().length, 1);
  const request = h.calls.find(call => call.type === 'diagnose');
  assert.equal(request.input.quote, 'old text');
  assert.equal(request.input.errorReport, '这行代码在新版还能用吗？');
  assert.equal(request.input.segments, undefined);
  assert.equal(request.input.targetEnvironment, undefined);
  assert.equal(request.input.referenceUrl, undefined);
  assert.equal(request.input.referenceExcerpt, undefined);
  assert.equal(panel.diagnosis.value.fix, '使用新 API');
  assert.equal(panel.diagnosis.value.outcome, 'issue');
  assert.equal(panel.findings.value[0].quote, finding.quote);
});

test('补充信息各自选填，参考资料会随问题提交', async () => {
  const h = harness();
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    return { cause: '原因', fix: '改法', needsMoreInfo: false, corrections: [] };
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  panel.diagnosisQuote.value = 'old text';
  panel.problemDescription.value = '报错';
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

test('切换服务会清除已经读取的选区并忽略迟到的报错诊断', async () => {
  const h = harness();
  const pending = defer();
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'diagnosis-selection'
    ? Promise.resolve({ quote: 'old text' }) : send(tabId, message);
  h.browser.runtime.sendMessage = async message => message.type === 'diagnose' ? pending.promise : { corrections: [] };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  await panel.useSelectedText();
  panel.problemDescription.value = '版本报错';
  const diagnosis = panel.diagnose();
  assert.match(panel.diagnosisStatus.value, /正在判断/);
  h.change(B);
  pending.resolve({ cause: '旧结果', fix: '旧建议', needsMoreInfo: false });
  await diagnosis;
  assert.equal(panel.diagnosis.value, null);
  assert.equal(panel.diagnosisQuote.value, '');
  assert.equal(panel.diagnosing.value, false);
});
