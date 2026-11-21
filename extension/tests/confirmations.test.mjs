import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, finding, url, defer, flush, harness, load, legacyPanel, view } from './helpers/runtime.mjs';

function fixture() {
  const h = harness();
  const original = h.browser.tabs.sendMessage;
  const findings = [1, 2, 3, 4].map(index => ({
    ...finding, id: `F${index}`, segmentId: `block-${Math.ceil(index / 2)}`, offset: index * 20,
  }));
  const group = {
    id: 'G1', summary: '同一问题', affectedVersions: '2+', suggestion: '同一条迁移建议',
    findingIds: findings.map(item => item.id).reverse(), citations: [],
  };
  let state = { id: 'task', phase: 'completed', findings, groups: [group] };
  h.browser.tabs.sendMessage = async (tab, message) => message.type === 'check-state'
    ? { url, serviceUrl: h.store.backendUrl, state } : original(tab, message);
  return { h, setState(value) { state = { ...state, ...value }; } };
}

test('本轮复核的卡片展示当前改法和历史确认数，读取失败可重试', async () => {
  const { h, setState } = fixture();
  const current = { ...finding, id: 'merged', suggestion: '本次复核的改法', evidenceUrl: 'https://docs.example/current' };
  setState({ findings: [current], groups: [] });
  const writes = [];
  const targetId = 'finding:0';
  let available = false;
  let reads = 0;
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'confirmation-read') {
      reads++;
      if (!available) throw new Error('临时断线');
      return { targets: [{ id: targetId, count: 2, confirmed: false }] };
    }
    if (message.type === 'confirmation-set') {
      writes.push(message);
      return { id: targetId, count: message.confirmed ? 3 : 2, confirmed: message.confirmed };
    }
    return { corrections: [] };
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findingCards.value.length, 1);
  assert.equal(panel.findingCards.value[0].targetId, targetId);
  assert.equal(panel.findingCards.value[0].item.suggestion, current.suggestion);
  assert.equal(panel.findingCards.value[0].item.evidenceUrl, current.evidenceUrl);
  assert.match(panel.confirmationStatus.value, /暂时无法读取/);
  assert.equal(reads, 1);

  available = true;
  await panel.refreshConfirmations();
  assert.equal(panel.confirmationStatus.value, '');
  assert.equal(reads, 2);
  assert.equal(panel.confirmations.value[targetId].count, 2);
  await panel.toggleConfirmation(targetId);
  assert.equal(panel.confirmations.value[targetId].count, 3);
  assert.equal(panel.confirmations.value[targetId].confirmed, true);
  await panel.toggleConfirmation(targetId);
  assert.equal(panel.confirmations.value[targetId].count, 2);
  assert.equal(panel.confirmations.value[targetId].confirmed, false);
  assert.equal(panel.findingCards.value.length, 1);
  assert.equal(writes.length, 2);
  assert.ok(writes.every(message => message.id === 'task' && message.targetId === targetId));
});

test('一张问题卡保留四处定位，确认和撤回只操作同一个目标', async () => {
  const { h } = fixture();
  const locate = h.browser.tabs.sendMessage;
  const locations = [];
  h.browser.tabs.sendMessage = async (tab, message) => {
    if (message.type === 'locate-finding') {
      locations.push([message.segmentId, message.quote, message.offset]);
      return { located: true };
    }
    return locate(tab, message);
  };
  const pending = defer();
  const writes = [];
  let target = { id: 'group:G1', count: 2, confirmed: false };
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'confirmation-read') return { targets: [target] };
    if (message.type === 'confirmation-set') {
      writes.push(message);
      if (writes.length === 1) await pending.promise;
      target = { ...target, count: message.confirmed ? 3 : 2, confirmed: message.confirmed };
      return target;
    }
    return { corrections: [] };
  };
  const panel = await view('entrypoints/sidepanel/App.vue', h);
  assert.equal(panel.findingCards.value.length, 1);
  const [card] = panel.findingCards.value;
  assert.equal(card.targetId, target.id);
  assert.equal(card.suggestion, '同一条迁移建议');
  for (const { item } of card.members) await panel.locateFinding(item);
  assert.deepEqual(locations, [
    ['block-1', finding.quote, 20], ['block-1', finding.quote, 40],
    ['block-2', finding.quote, 60], ['block-2', finding.quote, 80],
  ]);
  assert.equal(panel.confirmations.value[target.id].count, 2);
  const first = panel.toggleConfirmation(target.id);
  await panel.toggleConfirmation(target.id);
  assert.equal(writes.length, 1);
  assert.equal(panel.confirming.value, target.id);
  pending.resolve();
  await first;
  assert.equal(panel.confirmations.value[target.id].count, 3);
  assert.equal(panel.confirmations.value[target.id].confirmed, true);
  assert.equal(panel.findingCards.value.length, 1);
  await panel.toggleConfirmation(target.id);
  assert.equal(panel.confirmations.value[target.id].confirmed, false);
  assert.equal(panel.confirmations.value[target.id].count, 2);
  assert.deepEqual(writes.map(message => [message.id, message.targetId, message.confirmed]),
    [['task', 'group:G1', true], ['task', 'group:G1', false]]);
});

test('换任务时清除写入锁并忽略旧任务晚到结果，写入失败保留原计数', async () => {
  const { h, setState } = fixture();
  const pending = defer();
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'confirmation-read') return { targets: [{ id: 'group:G1', count: message.id === 'new' ? 7 : 0, confirmed: false }] };
    if (message.type === 'confirmation-set') return pending.promise;
    return { corrections: [] };
  };
  const panel = await legacyPanel(h, 'use-confirmations', 'useConfirmations');
  const writing = panel.toggleConfirmation('group:G1');
  setState({ id: 'new' });
  await panel.readCheck();
  await flush();
  assert.equal(panel.confirming.value, null);
  assert.equal(panel.confirmations.value['group:G1'].count, 7);
  pending.resolve({ id: 'group:G1', count: 1, confirmed: true });
  await writing;
  assert.equal(panel.confirmations.value['group:G1'].count, 7);
  h.browser.runtime.sendMessage = async () => ({ error: '保存失败' });
  await panel.toggleConfirmation('group:G1');
  assert.equal(panel.confirming.value, null);
  assert.equal(panel.confirmations.value['group:G1'].count, 7);
  assert.equal(panel.confirmationErrors.value['group:G1'], '保存失败');
});

test('切换服务时丢弃旧确认读取，后续页面刷新会重新读取当前计数', async () => {
  const { h } = fixture();
  const pending = defer();
  h.browser.runtime.sendMessage = async message => {
    if (message.type === 'confirmation-read') return message.serviceUrl === A
      ? pending.promise : { targets: [{ id: 'group:G1', count: 9, confirmed: false }] };
    return { corrections: [] };
  };
  const panel = await legacyPanel(h, 'use-confirmations', 'useConfirmations');
  h.change(B);
  await flush();
  pending.resolve({ targets: [{ id: 'group:G1', count: 1, confirmed: true }] });
  await flush();
  assert.equal(panel.confirmations.value['group:G1'].count, 9);
  await panel.refresh();
  assert.equal(panel.confirmations.value['group:G1'].count, 9);
});

test('确认协议按服务安装身份去重，两个标签发送同一身份并编码卡片路径', async () => {
  const h = harness();
  const fetched = [];
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser } }, {
    defineBackground: cb => cb(), fetch: async (address, options) => {
      fetched.push({ address, options });
      return { ok: true, json: async () => ({ id: 'group:G1', count: 1, confirmed: true }) };
    },
  });
  const request = (message, tab) => new Promise(resolve => h.browser.message(message, { documentId: tab }, resolve));
  await request({ type: 'confirmation-read', serviceUrl: A, id: 'task' }, 'first');
  await request({ type: 'confirmation-set', serviceUrl: A, id: 'task', targetId: 'group:G1', confirmed: true }, 'second');
  assert.equal(fetched[0].options.headers['X-Revisit-Owner'], fetched[1].options.headers['X-Revisit-Owner']);
  assert.equal(fetched[1].address, A + '/api/checks/task/confirmations/group%3AG1');
  assert.equal(fetched[1].options.method, 'PUT');
  assert.deepEqual(JSON.parse(fetched[1].options.body), { confirmed: true });
  h.change(B);
  assert.match((await request({ type: 'confirmation-read', serviceUrl: A, id: 'task' }, 'first')).error, /已切换/);
});
