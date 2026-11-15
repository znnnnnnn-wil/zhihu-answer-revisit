import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, correction, finding, url, flush, harness, load, view } from './helpers/runtime.mjs';

const { findingCards } = load('src/sidepanel/finding-groups.ts');
const first = { ...finding, id: 'F1' };
const second = { ...finding, id: 'F2', segmentId: 'two', quote: 'wait ten seconds', suggestion: 'wait six seconds' };
const third = { ...finding, id: 'F3', summary: '体力消耗变化' };
const group = { id: 'G1', summary: '冲刺冷却缩短', affectedVersions: 'PC 1.8+', findingIds: ['F1', 'F2'], citations: [] };
const rows = [first, second, third];

test('同一问题只显示一张卡，各处改法与原始分享索引仍独立', () => {
  const cards = findingCards(rows, [group]);
  assert.equal(cards.length, 2);
  assert.equal(cards[0].summary, group.summary);
  assert.deepEqual([...cards[0].members].map(member => member.index), [0, 1]);
  assert.equal(cards[0].members[1].item.suggestion, second.suggestion);
  const remaining = findingCards(rows, [group], new Set([0]));
  assert.equal(remaining[0].members[0].index, 1);
  assert.equal(remaining[1].members[0].item.summary, third.summary);
});

test('统一方案和去重后的来源随问题卡保留，分享一处不改动方案', () => {
  const suggestion = '把冷却时间改为六秒，并同步更新两处步骤。';
  const grouped = { ...group, suggestion: ` ${suggestion} ` };
  for (const hidden of [new Set(), new Set([0])]) {
    const [card] = findingCards(rows, [grouped], hidden);
    assert.equal(card.grouped, true);
    assert.equal(card.suggestion, suggestion);
    assert.deepEqual([...card.evidenceLinks], [new URL(first.evidenceUrl).href]);
    assert.equal(card.members.at(-1).item.suggestion, second.suggestion);
  }
});

test('旧分组只复用确实相同的改法，存在差异时保留各处方案', () => {
  const [different] = findingCards(rows, [group]);
  assert.equal(different.suggestion, '');
  assert.deepEqual([...different.members].map(({ item }) => item.suggestion), [first.suggestion, second.suggestion]);
  const [same] = findingCards([first, { ...second, suggestion: first.suggestion }], [group]);
  assert.equal(same.suggestion, first.suggestion);
});

test('旧服务和无效、冲突的分组回退独立卡片，不丢失原文', () => {
  assert.equal(findingCards(rows).length, 3);
  for (const groups of [
    [{ ...group, findingIds: ['F1', 'missing'] }],
    [{ ...group, findingIds: ['F1', 'F1'] }],
    [group, { ...group, id: 'G2', findingIds: ['F2', 'F3'] }],
    [group, { ...group, findingIds: ['F2', 'F3'] }],
    [null, { ...group, summary: '' }],
  ]) assert.equal(findingCards(rows, groups).length, 3);
  assert.equal(findingCards([first, { ...second, id: 'F1' }], [group]).length, 2);
});

test('侧栏读取分组、分别定位成员，切换服务和旧服务响应会清除旧分组', async () => {
  const h = harness();
  const original = h.browser.tabs.sendMessage;
  const located = [];
  let state = { id: 'check', phase: 'completed', findings: rows, groups: [group] };
  h.browser.tabs.sendMessage = async (tab, message) => {
    if (message.type === 'check-state') return { url, serviceUrl: A, state };
    if (message.type === 'locate-finding') { located.push(message); return { located: true }; }
    return original(tab, message);
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.visibleFindingCards.value.length, 2);
  assert.equal(panel.checkStatus.value, '有 2 个问题可能需要更新，涉及 3 处原文。');
  await panel.locateFinding(panel.visibleFindingCards.value[0].members[1].item);
  assert.equal(located[0].segmentId, 'two');
  assert.equal(located[0].quote, second.quote);
  state = { ...state, groups: undefined };
  await panel.readCheck();
  assert.equal(panel.visibleFindingCards.value.length, 3);
  state = { ...state, groups: [{ ...group, findingIds: ['F1', 'missing'] }],
    reviewMessage: '复核未完成，保留逐处提醒。' };
  await panel.readCheck();
  assert.equal(panel.visibleFindingCards.value.length, 3);
  assert.equal(panel.checkStatus.value, '有 3 处内容可能需要更新。复核未完成，保留逐处提醒。');
  state = { ...state, phase: 'stopped' };
  await panel.readCheck();
  assert.equal(panel.checkStatus.value, '已停止检查，保留已找到的版本提醒。复核未完成，保留逐处提醒。');
  state = { ...state, groups: [group] };
  await panel.readCheck();
  h.change(B);
  await flush();
  assert.equal(panel.visibleFindingCards.value.length, 0);
});

test('同一原文的另一个问题在共享后仍保留', async () => {
  const h = harness();
  const original = h.browser.tabs.sendMessage;
  const other = { ...third, suggestion: 'different fix' };
  h.browser.tabs.sendMessage = (tab, message) => message.type === 'check-state'
    ? { url, serviceUrl: A, state: { id: 'check', phase: 'completed', findings: [first, other] } }
    : original(tab, message);
  h.browser.runtime.sendMessage = async message => message.type === 'share'
    ? { correction: { ...correction, canWithdraw: true } } : { corrections: [] };
  // Leave shared data in place when updating page markers, as after a successful POST.
  h.browser.tabs.sendMessage = ((send) => async (tab, message) => {
    if (message.type === 'refresh-corrections') throw new Error('page disconnected');
    return send(tab, message);
  })(h.browser.tabs.sendMessage);
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  await panel.share(0, first);
  assert.equal(panel.sharedFindings.value.has(0), true);
  assert.equal(panel.sharedFindings.value.has(1), false);
  assert.equal(panel.visibleFindingCards.value.length, 1);
  assert.equal(panel.visibleFindingCards.value[0].members[0].index, 1);
});
