import { browser } from 'wxt/browser';
import { findCorrectionTarget, locateCorrection, readContentBlocks, renderCorrections } from '../src/content';
import { isZhihuContent } from '../src/protocol';
import { BACKEND_URL_KEY, DEFAULT_BACKEND_URL, normalizeBackendUrl } from '../src/backend-config';
import type { Finding, PageContent, PageRequest, SharedCorrection } from '../src/protocol';
import '../src/markers.css';

function extractPage(url: string): PageContent {
  const selectionText = window.getSelection()?.toString().trim().slice(0, 6000) ?? '';
  const blocks = readContentBlocks();
  const normalizedSelection = selectionText.replace(/\s+/g, ' ');
  const selectedIndex = normalizedSelection
    ? blocks.findIndex(text => text.replace(/\s+/g, ' ').includes(normalizedSelection))
    : -1;
  const selectedBlock = blocks[selectedIndex];
  const segments: PageContent['segments'] = [];
  const totalCharacters = blocks.reduce((total, block) => total + block.length, 0);
  let remaining = 100000;
  let includedCharacters = 0;
  const ordered = selectedBlock ? [selectedBlock, ...blocks.filter((_text, index) => index !== selectedIndex)] : blocks;
  for (const block of ordered) {
    let offset = 0;
    while (offset < block.length && remaining > 0) {
      let end = Math.min(offset + 6000, offset + remaining, block.length);
      if (end < block.length) {
        const naturalEnd = Math.max(block.lastIndexOf('\n', end), block.lastIndexOf(' ', end));
        if (naturalEnd > offset + 3000) end = naturalEnd;
      }
      const text = block.slice(offset, end).trim();
      if (text) segments.push({ id: 'block-' + (segments.length + 1), text });
      const consumed = end - offset;
      remaining -= consumed;
      includedCharacters += consumed;
      offset = end;
    }
    if (remaining <= 0) break;
  }
  return {
    url, title: document.querySelector('h1')?.textContent?.trim() || document.title,
    segments,
    selection: selectedBlock ? selectionText : '',
    totalCharacters,
    omittedCharacters: Math.max(0, totalCharacters - includedCharacters),
  };
}

export default defineContentScript({
  matches: ['https://www.zhihu.com/*', 'https://zhuanlan.zhihu.com/*'],
  runAt: 'document_idle',
  main(ctx) {
    let pageUrl = location.href;
    let shared: SharedCorrection[] = [];
    let findings: SharedCorrection[] = [];
    let generation = 0;
    let serviceGeneration = 0;
    let serviceUrl = DEFAULT_BACKEND_URL;
    let renderTimer: number | undefined;

    function render() {
      const additional = findings.filter(finding => !shared.some(item => item.quote === finding.quote
        && item.affectedVersions === finding.affectedVersions));
      renderCorrections([...shared, ...additional], correction => {
        void browser.runtime.sendMessage({ type: 'open-correction', correction, serviceUrl }).catch(console.warn);
      });
    }

    async function refresh() {
      const requestedUrl = location.href;
      const request = ++generation;
      if (!isZhihuContent(requestedUrl)) return;
      try {
        const result = await browser.runtime.sendMessage({ type: 'corrections', url: requestedUrl });
        if (generation !== request || location.href !== requestedUrl) return;
        if (result?.corrections) shared = result.corrections;
        render();
      } catch {
        // The sidebar reports connection errors when the user starts an analysis.
      }
    }

    function updateUrl() {
      if (pageUrl === location.href) return;
      pageUrl = location.href;
      shared = [];
      findings = [];
      render();
      void refresh();
    }

    const observer = new MutationObserver(records => {
      updateUrl();
      const relevant = records.some(record => record.type === 'characterData'
        || [...record.addedNodes, ...record.removedNodes].some(node =>
          !(node instanceof HTMLElement && node.matches('[data-zhihu-revisit-marker]'))));
      if (!relevant || (!shared.length && !findings.length)) return;
      clearTimeout(renderTimer);
      renderTimer = window.setTimeout(render, 150);
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    ctx.addEventListener(window, 'wxt:locationchange', updateUrl);
    ctx.onInvalidated(() => {
      observer.disconnect();
      clearTimeout(renderTimer);
      renderCorrections([], () => {});
    });

    const listener: Parameters<typeof browser.runtime.onMessage.addListener>[0] = (raw, _sender, respond) => {
      const message = raw as PageRequest;
      updateUrl();
      if (message.type === 'page-content') {
        respond(isZhihuContent(location.href) ? extractPage(location.href) : null);
      }
      if (message.type === 'filter-corrections') {
        respond(message.corrections.filter(correction => findCorrectionTarget(correction)));
      }
      if (message.type === 'locate-correction') {
        const current = message.url === location.href && message.serviceUrl === serviceUrl;
        respond({ located: current && locateCorrection(message.correction) });
      }
      if (message.type === 'show-findings') {
        if (message.url !== location.href || message.serviceUrl !== serviceUrl) { respond({ applied: false }); return; }
        findings = message.findings.map((finding: Finding, index: number) => ({
          ...finding, id: 'preview-' + index, sourceUrl: message.url,
        }));
        render();
        respond({ applied: true });
      }
      if (message.type === 'refresh-corrections') {
        void refresh().then(() => respond({ refreshed: true }));
        return true;
      }
    };
    browser.runtime.onMessage.addListener(listener);
    ctx.onInvalidated(() => browser.runtime.onMessage.removeListener(listener));
    async function reloadService() {
      const request = ++serviceGeneration;
      generation++;
      serviceUrl = '';
      shared = [];
      findings = [];
      render();
      const stored = await browser.storage.local.get(BACKEND_URL_KEY);
      if (request !== serviceGeneration) return;
      serviceUrl = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
      await refresh();
    }
    const onStorageChanged: Parameters<typeof browser.storage.onChanged.addListener>[0] = (changes, area) => {
      if (area === 'local' && changes[BACKEND_URL_KEY]) void reloadService().catch(console.warn);
    };
    browser.storage.onChanged.addListener(onStorageChanged);
    ctx.onInvalidated(() => { generation++; serviceGeneration++; browser.storage.onChanged.removeListener(onStorageChanged); });
    void reloadService().catch(console.warn);
  },
});
