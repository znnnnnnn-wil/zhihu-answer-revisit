import { browser } from 'wxt/browser';
import type { ApiRequest } from '../src/protocol';
import { BACKEND_URL_KEY, DEFAULT_BACKEND_URL, backendPermission, normalizeBackendUrl } from '../src/backend-config';

let ownerPromise: Promise<string> | undefined;
function ownerToken() {
  return ownerPromise ??= browser.storage.local.get('shareOwnerSecret').then(async stored => {
    if (typeof stored.shareOwnerSecret === 'string' && stored.shareOwnerSecret.length >= 32) return stored.shareOwnerSecret;
    const secret = crypto.randomUUID();
    await browser.storage.local.set({ shareOwnerSecret: secret });
    return secret;
  }).catch(error => { ownerPromise = undefined; throw error; });
}

async function callApi(message: ApiRequest) {
  const endpoint = message.type === 'corrections'
    ? '/api/corrections?' + new URLSearchParams({ url: message.url })
    : message.type === 'analyze' ? '/api/analyze'
      : message.type === 'withdraw' ? '/api/corrections/' + encodeURIComponent(message.id) : '/api/corrections';
  const options: RequestInit = message.type === 'corrections' ? {} : {
    method: message.type === 'withdraw' ? 'DELETE' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: message.type === 'withdraw' ? undefined : JSON.stringify(message.type === 'analyze' ? message.input : message.correction),
  };
  try {
    const stored = await browser.storage.local.get(BACKEND_URL_KEY);
    const baseUrl = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
    if (message.type !== 'corrections' && message.serviceUrl !== baseUrl) {
      return { error: '服务地址已切换，请重新检查教程后再操作。' };
    }
    if (!await browser.permissions.contains({ origins: [backendPermission(baseUrl)] })) {
      return { error: '缺少服务站点的访问权限，请在服务设置中重新保存地址。' };
    }
    if (message.type !== 'analyze') {
      const bytes = new TextEncoder().encode(await ownerToken() + '\n' + baseUrl);
      const digest = await crypto.subtle.digest('SHA-256', bytes);
      const owner = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
      options.headers = { ...options.headers, 'X-Revisit-Owner': owner };
    }
    const response = await fetch(baseUrl + endpoint, {
      ...options, redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(message.type === 'analyze' ? 75_000 : 5_000),
    });
    const data = await response.json();
    if (!response.ok) {
      return { error: typeof data.detail === 'string' ? data.detail : '请求参数有误，请检查输入。' };
    }
    return data;
  } catch {
    return { error: '无法连接勘误服务，请检查服务设置中的地址与后端运行状态。' };
  }
}

export default defineBackground(() => {
  browser.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(console.warn);
  browser.runtime.onMessage.addListener((message, sender, respond) => {
    const request = message as ApiRequest;
    if (['corrections', 'analyze', 'share', 'withdraw'].includes(request.type)) {
      void callApi(request).then(respond);
      return true;
    }
    if (message.type === 'open-correction' && sender.tab?.id !== undefined) {
      const tabId = sender.tab.id;
      void browser.sidePanel.open({ tabId }).catch(console.warn);
      void browser.storage.session.set({ ['correction-' + tabId]: {
        correction: message.correction, serviceUrl: message.serviceUrl, url: sender.url, timestamp: Date.now(),
      } });
    }
  });
});
