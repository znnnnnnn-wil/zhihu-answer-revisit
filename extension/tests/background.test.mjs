import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, correction, url, load, harness } from './helpers/runtime.mjs';

test('后台使用保存的服务与固定路由，拒绝过期分享和缺少站点权限的请求', async () => {
  const h = harness();
  const fetched = [];
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser } }, {
    defineBackground: cb => cb(), fetch: async (address, options) => { fetched.push({ address, options }); return { ok: true, json: async () => ({ corrections: [] }) }; },
  });
  const request = message => new Promise(resolve => h.browser.message(message, {}, resolve));
  await request({ type: 'corrections', url });
  assert.equal(fetched[0].address, A + '/api/corrections?' + new URLSearchParams({ url }));
  h.change(B);
  assert.match((await request({ type: 'share', serviceUrl: A, correction })).error, /已切换/);
  assert.match((await request({ type: 'analyze', serviceUrl: A, input: {} })).error, /已切换/);
  assert.equal(fetched.length, 1);
  await request({ type: 'corrections', url });
  assert.ok(fetched[1].address.startsWith(B + '/api/'));
  h.browser.permissions.contains = async () => false;
  assert.match((await request({ type: 'corrections', url })).error, /权限/);
  assert.equal(fetched.length, 2);
});

test('并发初始化共享凭据，按服务派生且不向模型发送', async () => {
  const h = harness();
  const fetched = [];
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser } }, {
    defineBackground: cb => cb(), fetch: async (address, options) => {
      fetched.push({ address, options });
      return { ok: true, json: async () => ({ corrections: [] }) };
    },
  });
  const request = message => new Promise(resolve => h.browser.message(message, {}, resolve));
  await Promise.all([request({ type: 'corrections', url }), request({ type: 'corrections', url })]);
  const owner = fetched[0].options.headers['X-Revisit-Owner'];
  assert.equal(owner, fetched[1].options.headers['X-Revisit-Owner']);
  assert.notEqual(owner, h.store.shareOwnerSecret);
  h.change(B);
  await request({ type: 'withdraw', serviceUrl: B, id: 'mine' });
  assert.notEqual(owner, fetched[2].options.headers['X-Revisit-Owner']);
  assert.equal(fetched[2].options.method, 'DELETE');
  assert.equal(fetched[2].options.redirect, 'error');
  await request({ type: 'analyze', serviceUrl: B, input: {} });
  assert.equal(fetched[3].options.headers['X-Revisit-Owner'], undefined);
});

test('切换服务后只允许原页面取消其旧服务上的检查任务', async () => {
  const h = harness();
  const fetched = [];
  const session = new Map();
  h.browser.storage.session.get = async key => ({ [key]: session.get(key) });
  h.browser.storage.session.set = async entries => Object.entries(entries).forEach(([key, value]) => session.set(key, value));
  h.browser.storage.session.remove = async key => session.delete(key);
  load('entrypoints/background.ts', { 'wxt/browser': { browser: h.browser } }, {
    defineBackground: cb => cb(), fetch: async (address, options) => {
      fetched.push({ address, options });
      const phase = options.method === 'DELETE' ? 'stopped' : 'checking';
      return { ok: true, json: async () => ({ id: 'task', phase }) };
    },
  });
  const request = (message, documentId = 'original') =>
    new Promise(resolve => h.browser.message(message, { documentId }, resolve));
  await request({ type: 'check-create', serviceUrl: A, input: {} });
  await request({ type: 'check-create', serviceUrl: A, input: {} }, 'another');
  assert.notEqual(fetched[0].options.headers['X-Revisit-Owner'], fetched[1].options.headers['X-Revisit-Owner']);
  h.change(B);
  const stop = { type: 'check-stop', serviceUrl: A, id: 'task' };
  assert.match((await request(stop, 'unrelated')).error, /已切换/);
  assert.match((await request({ ...stop, id: 'unknown' })).error, /已切换/);
  assert.match((await request({ ...stop, type: 'check-read' })).error, /已切换/);
  assert.equal((await request(stop)).phase, 'stopped');
  assert.equal(fetched[2].address, A + '/api/checks/task');
  assert.equal(fetched[2].options.method, 'DELETE');
  assert.match((await request(stop)).error, /已切换/);
});
