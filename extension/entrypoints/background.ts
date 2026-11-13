import { browser } from 'wxt/browser';
import type { ApiRequest } from '../src/protocol';

const baseUrl = 'http://127.0.0.1:8000';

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
    const response = await fetch(baseUrl + endpoint, {
      ...options, signal: AbortSignal.timeout(message.type === 'analyze' ? 75_000 : 5_000),
    });
    const data = await response.json();
    if (!response.ok) {
      return { error: typeof data.detail === 'string' ? data.detail : '请求参数有误，请检查输入。' };
    }
    return data;
  } catch {
    return { error: message.type === 'analyze' ? '分析服务暂时不可用，请稍后重试。' : '无法连接本地勘误服务。' };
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
        correction: message.correction, url: sender.url, timestamp: Date.now(),
      } });
    }
  });
});
