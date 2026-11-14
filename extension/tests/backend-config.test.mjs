import assert from 'node:assert/strict';
import test from 'node:test';
import { A, B, config, harness, view } from './helpers/runtime.mjs';

test('地址校验保留路径前缀，拒绝非 HTTPS 云端、凭据和参数', () => {
  assert.equal(config.normalizeBackendUrl(' https://api.example/revisit/// '), 'https://api.example/revisit');
  for (const local of ['http://127.0.0.1:8000', 'http://localhost:9000']) assert.equal(config.normalizeBackendUrl(local), local);
  assert.equal(config.backendPermission('https://api.example:8443/revisit'), 'https://api.example/*');
  for (const bad of ['', 'garbage', 'http://api.example', 'file:///tmp/a', 'https://u:p@api.example', 'https://api.example?', 'https://api.example#', 'https://api.example?k=1']) {
    assert.throws(() => config.normalizeBackendUrl(bad));
  }
});

test('拒绝授权不保存；允许后规范化地址并保存；支持恢复本机', async () => {
  const h = harness();
  const state = await view('entrypoints/options/App.vue', h);
  state.address.value = B + '/';
  h.browser.permissions.request = async () => false;
  await state.save();
  assert.equal(h.store.backendUrl, A);
  assert.match(state.status.value, /原设置已保留/);
  h.browser.permissions.request = async permission => { assert.equal(permission.origins[0], 'https://b.example/*'); return true; };
  await state.save();
  assert.equal(h.store.backendUrl, B);
  state.address.value = config.DEFAULT_BACKEND_URL;
  h.browser.permissions.request = async () => true;
  await state.save();
  assert.equal(h.store.backendUrl, config.DEFAULT_BACKEND_URL);
});
