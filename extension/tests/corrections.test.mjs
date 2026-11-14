import assert from 'node:assert/strict';
import test from 'node:test';
import { correction, finding, url, load, harness, view } from './helpers/runtime.mjs';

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
