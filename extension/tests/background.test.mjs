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
