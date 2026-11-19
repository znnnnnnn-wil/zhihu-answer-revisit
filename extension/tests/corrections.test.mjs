import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, config, contentHarness, correction, defer, finding, flush, url, load, harness, legacyPanel, mountSetup, view } from './helpers/runtime.mjs';

const { correctionKey, groupCorrections } = load('src/corrections.ts');

test('全文检查用 UTF-16 偏移定位重复原文，不移动已选中的段落', async () => {
  const h = harness();
  h.store[config.AUTO_CHECK_KEY] = false;
  const body = ['🐍 repeat', 'repeat', 'old text'];
  const match = { ...finding, segmentId: 'article', offset: '🐍 repeat\n\n'.length, quote: 'repeat' };
  let article;
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'check-create') {
      article = message.input.text;
      return { id: 'check', phase: 'completed', findings: [match], checked: 3, total: 3 };
    }
    return { corrections: [] };
  };
  const content = contentHarness(h, body);
  h.browser.tabs.sendMessage = async (_tab, message) => content.send(message);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  await panel.analyze();
  assert.equal(article, body.join('\n\n'));
  assert.equal(panel.findings.value.length, 1);

  await panel.locateFinding(panel.findings.value[0]);
  assert.equal(content.located[0].quote, 'repeat');
  assert.deepEqual(content.locatedTargets, [2]);
  assert.equal(panel.selectedCorrection.value, null);
  assert.deepEqual(h.scrolls, []);

  const old = { type: 'locate-finding', url, serviceUrl: A, checkId: 'previous', segmentId: match.segmentId, quote: match.quote };
  assert.equal(content.send(old).located, false);
  assert.equal(content.send({ ...old, checkId: 'check', offset: match.offset - 1 }).located, false);
  assert.deepEqual(content.locatedTargets, [2]);
});

test('版本提醒仅在当前侧栏卡片提示定位失败', async () => {
  const h = harness();
  const result = defer();
  const send = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = async (tabId, message) => {
    if (message.type === 'check-state') return { url, serviceUrl: h.store.backendUrl,
      state: { id: 'check', phase: 'completed', findings: [finding] } };
    if (message.type === 'locate-finding') return result.promise;
    return send(tabId, message);
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  const first = panel.locateFinding(panel.findings.value[0]);
  result.resolve({ located: false });
  await first;
  assert.equal(panel.unlocatedFinding.value, panel.findings.value[0]);

  const late = defer();
  h.browser.tabs.sendMessage = (tabId, message) => message.type === 'locate-finding' ? late.promise : send(tabId, message);
  const locating = panel.locateFinding(panel.findings.value[0]);
  h.change(B);
  await flush();
  late.resolve({ located: false });
  await locating;
  assert.equal(panel.unlocatedFinding.value, undefined);
});

test('同一勘误合并卡片保留本人撤回 ID，已复现优先且不同回答独立', () => {
  const mine = { ...correction, id: 'mine', canWithdraw: true };
  const seed = { ...correction, id: 'seed', verificationStatus: 'reproduced' };
  const duplicate = { ...mine, id: 'mine-2', quote: ' old\n text ' };
  const otherArticle = { ...seed, id: 'other', sourceUrl: 'https://zhuanlan.zhihu.com/p/456' };
  const groups = groupCorrections([mine, seed, duplicate, otherArticle]);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].correction.id, 'seed');
  assert.equal(groups[0].withdrawIds.join(','), 'mine,mine-2');
  assert.equal(correctionKey(seed), correctionKey({ ...seed, sourceUrl: 'https://www.zhihu.com/en/article/123' }));
});

test('同一原句的不同原因、版本、改法或依据分别展示', () => {
  const variants = ['summary', 'affectedVersions', 'suggestion', 'evidenceUrl']
    .map((field, index) => ({ ...correction, id: String(index), [field]: 'different' }));
  assert.equal(groupCorrections([correction, ...variants]).length, 5);
});

test('兼容模块仍支持旧共享的部分撤回与恢复', async () => {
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
  const imports = { 'wxt/browser': { browser: h.browser } };
  const { usePageSession } = load('src/sidepanel/use-page-session.ts', imports);
  const { useCorrections } = load('src/sidepanel/use-corrections.ts', imports);
  const { state } = await mountSetup(() => {
    const session = usePageSession(h.browser);
    return { ...session, ...useCorrections(session, h.browser) };
  });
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

for (const [operation, name] of [['share', '分享'], ['withdraw', '撤回']]) {
  test(`同一页面停止检查后，${name}完成并恢复按钮`, async () => {
    const h = harness();
    const pending = defer();
    const mine = { ...correction, canWithdraw: true };
    let rows = operation === 'withdraw' ? [mine] : [];
    let phase = 'completed';
    const sendToTab = h.browser.tabs.sendMessage;
    h.browser.tabs.sendMessage = async (tabId, message) => {
      if (message.type === 'check-state') {
        return { url, serviceUrl: A, run: 1, state: { phase, findings: [finding] } };
      }
      if (message.type === 'stop-check') {
        phase = 'stopped';
        return { stopped: true };
      }
      if (message.type === 'filter-corrections') return message.corrections;
      return sendToTab(tabId, message);
    };
    h.browser.runtime.sendMessage = async message => {
      if (message.type !== operation) return { corrections: rows };
      await pending.promise;
      rows = operation === 'share' ? [mine] : [];
      return operation === 'share' ? { correction: mine } : { withdrawn: true };
    };
    const panel = await legacyPanel(h, 'use-corrections', 'useCorrections');
    const saving = operation === 'share' ? panel.share(0, finding) : panel.withdraw([mine.id]);
    assert.notEqual(panel.sharing.value, null);

    phase = 'checking';
    h.events.updated.emit(1, { status: 'complete' });
    await flush();
    assert.equal(panel.busy.value, true);
    await panel.stopAnalysis();

    pending.resolve();
    await saving;
    assert.equal(panel.busy.value, false);
    assert.equal(panel.sharing.value, null);
    assert.match(panel.status.value, operation === 'share' ? /已共享/ : /已撤回/);
    assert.deepEqual(Array.from(panel.shared.value, item => item.id), rows.map(item => item.id));
  });
}

test('保存共享后页面暂时无法同步，仍显示已共享', async () => {
  const h = harness();
  const mine = { ...correction, canWithdraw: true };
  const sendToTab = h.browser.tabs.sendMessage;
  h.browser.tabs.sendMessage = async (tabId, message) => {
    if (message.type === 'refresh-corrections') throw new Error('Receiving end does not exist.');
    return sendToTab(tabId, message);
  };
  h.browser.runtime.sendMessage = async message => message.type === 'share'
    ? { correction: mine } : { corrections: [] };
  const panel = await legacyPanel(h, 'use-corrections', 'useCorrections');
  panel.findings.value = [finding];

  await panel.share(0, finding);

  assert.equal(panel.status.value, '已共享这条勘误。刷新文章后可查看最新标记。');
  assert.equal(panel.shared.value[0]?.id, mine.id);
  assert.equal(panel.visibleFindings.value.length, 0);
  assert.equal(panel.sharing.value, null);
});
