import { browser } from 'wxt/browser';
import type { ApiRequest } from '../src/protocol';
import { BACKEND_URL_KEY, DEFAULT_BACKEND_URL, backendPermission, normalizeBackendUrl } from '../src/backend-config';

async function callApi(message: ApiRequest) {
  const endpoint = message.type === 'corrections'
    ? '/api/corrections?' + new URLSearchParams({ url: message.url })
    : message.type === 'analyze' ? '/api/analyze' : '/api/corrections';
  const options: RequestInit = message.type === 'corrections' ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(message.type === 'analyze' ? message.input : message.correction),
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
    const response = await fetch(baseUrl + endpoint, {
      ...options, signal: AbortSignal.timeout(message.type === 'analyze' ? 75_000 : 5_000),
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
    if (['corrections', 'analyze', 'share'].includes(request.type)) {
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
