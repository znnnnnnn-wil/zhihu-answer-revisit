import assert from 'node:assert/strict';
import test from 'node:test';
import { A, correction, defer, finding, flush, url, load, harness, view } from './helpers/runtime.mjs';

const { correctionKey, groupCorrections } = load('src/corrections.ts');

test('同原句合并卡片保留本人撤回 ID，已复现优先且不同回答独立', () => {
  const mine = { ...correction, id: 'mine', canWithdraw: true, affectedVersions: 'Python >= 3.10' };
  const seed = { ...correction, id: 'seed', verificationStatus: 'reproduced' };
  const duplicate = { ...mine, id: 'mine-2', quote: ' old\n text ' };
  const otherArticle = { ...seed, id: 'other', sourceUrl: 'https://zhuanlan.zhihu.com/p/456' };
  const groups = groupCorrections([mine, seed, duplicate, otherArticle]);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].correction.id, 'seed');
  assert.equal(groups[0].withdrawIds.join(','), 'mine,mine-2');
  assert.equal(correctionKey(seed), correctionKey({ ...seed, sourceUrl: 'https://www.zhihu.com/en/article/123' }));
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
    const panel = await view('entrypoints/sidepanel/App.vue', h);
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
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  panel.findings.value = [finding];

  await panel.share(0, finding);

  assert.equal(panel.status.value, '已共享这条勘误。刷新文章后可查看最新标记。');
  assert.equal(panel.shared.value[0]?.id, mine.id);
  assert.equal(panel.visibleFindings.value.length, 0);
  assert.equal(panel.sharing.value, null);
});
