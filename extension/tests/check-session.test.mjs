import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, config, correction, finding, url, defer, flush, harness, legacyPanel, view, contentHarness } from './helpers/runtime.mjs';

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

  state = { ...state, findings: [], insufficientEvidence: false, omittedCharacters: 100 };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '本次只检查了部分正文。已检查的内容暂未发现需要更新的步骤。');

  state = { ...state, insufficientEvidence: true, omittedCharacters: 0 };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '参考资料不足，暂时无法判断是否需要更新。');

  state = { ...state, insufficientEvidence: undefined, message: '当前片段缺少可核查的版本依据，暂时无法给出勘误建议。' };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '参考资料不足，暂时无法判断是否需要更新。');

  state = { ...state, insufficientEvidence: true, findings: [finding] };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '有 1 处内容可能需要更新。部分内容缺少参考资料，暂时无法判断。');

  state = { ...state, insufficientEvidence: false, findings: [], unlocatedCandidates: 2 };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '有 2 条疑点暂时无法定位原文。');

  state = { ...state, phase: 'failed', message: '模型服务额度或请求频率受限，请稍后重试。' };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, state.message);
});

test('侧栏等待复核结束后按原文位置计数，不合并旧分组', async () => {
  const h = harness();
  const send = h.browser.tabs.sendMessage;
  const findings = [1, 2, 3, 4].map(index => ({ ...finding, id: `F${index}`, segmentId: `block-${index}` }));
  const group = { id: 'G1', summary: '同一项变化', affectedVersions: '2+',
    findingIds: findings.map(item => item.id), citations: [], suggestion: '统一改法' };
  let state = { id: 'task', phase: 'checking', findings, groups: [] };
  h.browser.tabs.sendMessage = async (tab, message) => message.type === 'check-state'
    ? { url, serviceUrl: A, state } : send(tab, message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findings.value.length, 0);
  state = { ...state, groups: [group] };
  await panel.readCheck();
  assert.equal(panel.findings.value.length, 0);
  state = { ...state, phase: 'completed' };
  await panel.readCheck();
  assert.equal(panel.findings.value.length, 4);
  assert.equal(panel.checkStatus.value, '有 4 处内容可能需要更新。');
  assert.equal(h.calls.some(message => message.type === 'confirmation-read' && message.id === 'task'), true);
  for (const phase of ['classifying', 'checking', 'stopped', 'failed']) {
    state = { ...state, phase, groups: [] };
    await panel.readCheck();
    assert.equal(panel.findings.value.length, panel.busy.value ? 0 : 4);
  }
});

test('未复核的版本候选只影响资料不足状态，不出现提醒', async () => {
  const h = harness();
  const send = h.browser.tabs.sendMessage;
  let state = { id: 'task', phase: 'checking', findings: [],
    unverifiedVersionFindings: [finding], insufficientEvidence: false };
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'check-state'
    ? Promise.resolve({ url, serviceUrl: A, state }) : send(tabId, message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findings.value.length, 0);
  state = { ...state, phase: 'completed', reviewMessage: '版本复核超时。', unverifiedConfirmations: 1 };
  await panel.readCheck();
  assert.equal(panel.findings.value.length, 0);
  assert.equal(panel.checkStatus.value, '参考资料不足，暂时无法判断是否需要更新。有历史反馈本次未能核实。');
  assert.equal(h.calls.some(message => message.type === 'confirmation-read'), false);
  state = { ...state, incomplete: true, factChecks: [] };
  await panel.readCheck();
  assert.match(panel.checkStatus.value, /只检查了部分正文/);
  h.change(B);
  await flush();
  assert.equal(panel.findings.value.length, 0);
});

test('正文等待终态再标记本次提醒，并保留停止或失败前已经找到的位置', async () => {
  for (const phase of ['completed', 'stopped', 'failed']) {
    const h = harness();
    h.store[config.AUTO_CHECK_KEY] = false;
    let state = { id: 'task', phase: 'checking', findings: [finding] };
    h.browser.runtime.sendMessage = async message => {
      h.calls.push(message);
      if (message.type === 'check-create' || message.type === 'check-read') return state;
      return { corrections: [correction] };
    };
    const page = contentHarness(h);
    await flush();
    assert.equal(h.calls.some(message => message.type === 'corrections'), false);
    page.send({ type: 'start-check', url, serviceUrl: A, context: {} });
    await flush();
    assert.equal(page.send({ type: 'check-state' }).state.findings.length, 1);
    assert.equal(page.renders.at(-1).length, 0);
    if (phase === 'stopped') {
      const { run } = page.send({ type: 'check-state' });
      page.send({ type: 'stop-check', url, serviceUrl: A, run });
    } else {
      state = { ...state, phase };
      await page.tick();
    }
    assert.equal(page.send({ type: 'check-state' }).state.phase, phase);
    assert.equal(page.renders.at(-1).length, 1);
    assert.equal(page.renders.at(-1)[0].quote, finding.quote);
  }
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
  assert.ok(h.calls.some(call => call.type === 'check-stop' && call.id === url && call.serviceUrl === A));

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

test('页面切换后取消晚到的检查任务，保留新页面检查', async () => {
  const h = harness();
  const oldStart = defer();
  const nextUrl = url.replace('123', '456');
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    if (message.type === 'check-create') {
      return message.input.sourceUrl === url ? oldStart.promise : { id: 'new', phase: 'checking', findings: [] };
    }
    return { corrections: [] };
  };
  const page = contentHarness(h);
  await flush();
  await page.tick();
  page.navigate(nextUrl);
  await page.tick();
  oldStart.resolve({ id: 'old', phase: 'checking', findings: [] });
  await flush();
  assert.equal(page.send({ type: 'check-state' }).state.id, 'new');
  assert.deepEqual(h.calls.filter(call => call.type === 'check-stop').map(call => call.id), ['old']);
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

for (const phase of ['completed', 'skipped', 'checking']) {
  test(`自动检查状态为 ${phase} 时，正文展开后合并变化并检查最新内容`, async () => {
    const h = harness();
    const blocks = ['intro'];
    const creates = () => h.calls.filter(call => call.type === 'check-create');
    h.browser.runtime.sendMessage = async message => {
      h.calls.push(message);
      if (message.type === 'check-create') {
        return { id: String(creates().length), phase, findings: [] };
      }
      if (message.type === 'check-read') return { id: message.id, phase, findings: [] };
      return { corrections: [] };
    };
    const page = contentHarness(h, blocks);
    await flush();
    await page.tick();
    assert.equal(creates().length, 1);

    page.mutateBody();
    await page.tick();
    assert.equal(creates().length, 1);

    blocks.push('expanded code');
    page.mutateBody({ marker: true });
    await page.tick();
    assert.equal(creates().length, 1);

    page.mutateBody();
    blocks.push('later paragraph');
    page.mutateBody();
    await page.tick();
    assert.equal(creates().length, 2);
    assert.equal(creates()[1].input.text, blocks.join('\n\n'));
    assert.equal(h.calls.some(call => call.type === 'check-stop' && call.id === '1'), phase === 'checking');
  });
}

test('自动检查对可重试的失败分段只补查一次', async () => {
  const h = harness();
  const creates = () => h.calls.filter(call => call.type === 'check-create');
  const partial = { id: 'partial', phase: 'completed', findings: [finding], incomplete: true, retryableWindows: 1 };
  h.browser.runtime.sendMessage = async message => {
    h.calls.push(message);
    if (message.type === 'check-read') return partial;
    if (message.type === 'check-create') return creates().length === 1
      ? { id: 'partial', phase: 'checking', findings: [] } : { ...partial, id: 'retried' };
  };
  const page = contentHarness(h);
  await flush();
  await page.tick();
  await page.tick();
  assert.equal(creates().length, 1);
  assert.equal(page.send({ type: 'check-state' }).state.id, 'partial');
  await page.tick();
  assert.equal(creates().length, 2);
  assert.deepEqual(creates()[1].input, creates()[0].input);
  page.mutateBody();
  await page.tick();
  await page.tick();
  assert.equal(creates().length, 2);
  assert.equal(page.send({ type: 'check-state' }).state.id, 'retried');
  assert.equal(page.send({ type: 'check-state' }).state.incomplete, true);
});

test('无可重试分段或补查连接失败时保留不完整的结果', async () => {
  for (const transport of ['never', 'create', 'poll']) {
    const h = harness();
    const creates = () => h.calls.filter(call => call.type === 'check-create');
    const partial = { id: 'partial', phase: 'completed', findings: [finding], incomplete: true,
      retryableWindows: Number(transport !== 'never') };
    h.browser.runtime.sendMessage = async message => {
      h.calls.push(message);
      if (message.type === 'check-read') return { error: '服务连接中断' };
      if (message.type === 'check-create') {
        if (creates().length === 1) return partial;
        if (transport === 'create') return { error: '服务连接中断' };
        return { id: 'retry', phase: 'checking', findings: [] };
      }
    };
    const page = contentHarness(h);
    await flush();
    await page.tick();
    await page.tick();
    await page.tick();
    await page.tick();
    assert.equal(creates().length, transport === 'never' ? 1 : 2);
    const state = page.send({ type: 'check-state' }).state;
    assert.deepEqual([state.id, state.incomplete, state.findings.length], ['partial', true, 1]);
  }
});

test('手动操作、关闭自动检查或切页取消同一正文的待补查', async () => {
  for (const action of ['stop', 'manual', 'disable', 'navigate', 'changed']) {
    const h = harness();
    const blocks = ['intro'];
    const nextUrl = url.replace('123', '456');
    const creates = () => h.calls.filter(call => call.type === 'check-create');
    h.browser.runtime.sendMessage = async message => {
      h.calls.push(message);
      if (message.type === 'check-create') return { id: String(creates().length), phase: 'completed',
        findings: [], incomplete: creates().length === 1, retryableWindows: creates().length === 1 ? 1 : 0 };
    };
    const page = contentHarness(h, blocks);
    await flush();
    await page.tick();
    if (action === 'stop') {
      const { run } = page.send({ type: 'check-state' });
      page.send({ type: 'stop-check', url, serviceUrl: A, run });
    } else if (action === 'manual') {
      page.send({ type: 'start-check', url, serviceUrl: A, context: {} });
    } else if (action === 'disable') {
      h.events.storage.emit({ [config.AUTO_CHECK_KEY]: { newValue: false } }, 'local');
    } else if (action === 'navigate') {
      page.navigate(nextUrl);
    } else {
      blocks.push('new paragraph');
      page.mutateBody();
    }
    await page.tick();
    await page.tick();
    assert.equal(creates().length, ['manual', 'navigate', 'changed'].includes(action) ? 2 : 1);
    if (action === 'manual') assert.equal(creates()[1].input.automatic, false);
    if (action === 'navigate') assert.equal(creates()[1].input.sourceUrl, nextUrl);
    if (action === 'changed') assert.equal(creates()[1].input.text, 'intro\n\nnew paragraph');
  }
});

test('手动停止检查或关闭自动检查后，正文变化不会重新启动任务', async () => {
  for (const stop of ['manual', 'setting']) {
    const h = harness();
    const blocks = ['intro'];
    h.browser.runtime.sendMessage = async message => {
      h.calls.push(message);
      if (message.type === 'check-create') return { id: 'task', phase: 'checking', findings: [] };
      return { corrections: [] };
    };
    const page = contentHarness(h, blocks);
    await flush();
    await page.tick();
    if (stop === 'manual') {
      const { run } = page.send({ type: 'check-state' });
      page.send({ type: 'stop-check', url, serviceUrl: A, run });
    } else {
      h.events.storage.emit({ [config.AUTO_CHECK_KEY]: { newValue: false } }, 'local');
    }
    blocks.push('expanded code');
    page.mutateBody();
    await page.tick();
    assert.equal(page.send({ type: 'check-state' }).state.phase, 'stopped');
    assert.equal(h.calls.filter(call => call.type === 'check-create').length, 1);
  }
});

test('切换服务后丢弃晚到的分析、分享和原文标记消息', async () => {
  const h = harness();
  const pending = defer();
  const state = await legacyPanel(h, 'use-corrections', 'useCorrections');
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

test('旧知乎标签刷新后恢复正文，不再自动加载旧共享勘误', async () => {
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
  assert.equal(h.calls.some(message => message.type === 'corrections'), false);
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
