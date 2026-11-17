import { browser } from 'wxt/browser';
import type { ApiRequest } from '../src/protocol';
import { isActiveCheck, isApiRequest, isRuntimeRequest } from '../src/protocol';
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

type MessageSender = Parameters<Parameters<typeof browser.runtime.onMessage.addListener>[0]>[1];

async function callApi(message: ApiRequest, sender: MessageSender) {
  let endpoint = '/api/corrections';
  let method = 'GET';
  let body: unknown;
  switch (message.type) {
    case 'corrections': endpoint += '?' + new URLSearchParams({ url: message.url }); break;
    case 'analyze': endpoint = '/api/analyze'; method = 'POST'; body = message.input; break;
    case 'diagnose': endpoint = '/api/diagnose'; method = 'POST'; body = message.input; break;
    case 'share': method = 'POST'; body = message.correction; break;
    case 'withdraw': endpoint += '/' + encodeURIComponent(message.id); method = 'DELETE'; break;
    case 'check-create': endpoint = '/api/checks'; method = 'POST'; body = message.input; break;
    case 'check-read': endpoint = '/api/checks/' + encodeURIComponent(message.id); break;
    case 'check-stop': endpoint = '/api/checks/' + encodeURIComponent(message.id); method = 'DELETE'; break;
    case 'confirmation-read': endpoint = '/api/checks/' + encodeURIComponent(message.id) + '/confirmations'; break;
    case 'confirmation-set':
      endpoint = '/api/checks/' + encodeURIComponent(message.id) + '/confirmations/' + encodeURIComponent(message.targetId);
      method = 'PUT'; body = { confirmed: message.confirmed }; break;
  }
  const options: RequestInit = { method, headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body) };
  try {
    const stored = await browser.storage.local.get(BACKEND_URL_KEY);
    let baseUrl = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
    const checkScope = sender.documentId ?? sender.tab?.id;
    const checkKey = (id: string) => `check-service-${checkScope}-${id}`;
    if (message.type !== 'corrections' && message.serviceUrl !== baseUrl) {
      const key = message.type === 'check-stop' && checkScope !== undefined ? checkKey(message.id) : undefined;
      const origin = key ? (await browser.storage.session.get(key))[key] : undefined;
      if (typeof origin !== 'string' || origin !== message.serviceUrl) {
        return { error: '服务地址已切换，请重新检查教程后再操作。' };
      }
      baseUrl = origin;
    }
    if (!await browser.permissions.contains({ origins: [backendPermission(baseUrl)] })) {
      return { error: '缺少服务站点的访问权限，请在服务设置中重新保存地址。' };
    }
    if (['corrections', 'share', 'withdraw', 'check-create', 'confirmation-read', 'confirmation-set'].includes(message.type)) {
      const ownerScope = message.type === 'check-create' && checkScope !== undefined ? `\n${checkScope}` : '';
      const bytes = new TextEncoder().encode(await ownerToken() + '\n' + baseUrl + ownerScope);
      const digest = await crypto.subtle.digest('SHA-256', bytes);
      const owner = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
      options.headers = { ...options.headers, 'X-Revisit-Owner': owner };
    }
    const response = await fetch(baseUrl + endpoint, {
      ...options, redirect: 'error', cache: 'no-store',
      signal: AbortSignal.timeout(['analyze', 'diagnose'].includes(message.type) ? 75_000 : 5_000),
    });
    const data = await response.json();
    if (!response.ok) {
      return { error: typeof data.detail === 'string' ? data.detail : '请求参数有误，请检查输入。' };
    }
    if (checkScope !== undefined && typeof data?.id === 'string') {
      if (message.type === 'check-create' && isActiveCheck(data)) {
        await browser.storage.session.set({ [checkKey(data.id)]: baseUrl }).catch(() => {});
      } else if ((message.type === 'check-read' || message.type === 'check-stop') && !isActiveCheck(data)) {
        await browser.storage.session.remove(checkKey(data.id)).catch(() => {});
      }
    }
    return data;
  } catch {
    return { error: '无法连接勘误服务，请检查服务设置中的地址与后端运行状态。' };
  }
}

export default defineBackground(() => {
  browser.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(console.warn);
  browser.runtime.onMessage.addListener((message, sender, respond) => {
    if (isApiRequest(message)) {
      void callApi(message, sender).then(respond);
      return true;
    }
    if (isRuntimeRequest(message) && message.type === 'open-correction' && sender.tab?.id !== undefined) {
      const tabId = sender.tab.id;
      void browser.sidePanel.open({ tabId }).catch(console.warn);
      void browser.storage.session.set({ ['correction-' + tabId]: {
        correction: message.correction, serviceUrl: message.serviceUrl, url: sender.url, timestamp: Date.now(),
      } });
    }
    if (isRuntimeRequest(message) && message.type === 'open-fact-check' && sender.tab?.id !== undefined) {
      const tabId = sender.tab.id;
      void browser.sidePanel.open({ tabId }).catch(console.warn);
      void browser.storage.session.set({ ['fact-' + tabId]: {
        id: message.id, checkId: message.checkId, serviceUrl: message.serviceUrl, url: sender.url, timestamp: Date.now(),
      } });
    }
  });
});
