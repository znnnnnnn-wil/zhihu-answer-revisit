import { browser } from 'wxt/browser';
import { findCorrectionTarget, locateCorrection, readContentRuns, readDiagnosisSelection, renderCorrections } from '../src/content';
import { isActiveCheck, isPageRequest, isZhihuContent } from '../src/protocol';
import { sendRuntimeMessage } from '../src/messaging';
import { groupCorrections } from '../src/corrections';
import { createCheckRunner } from '../src/check-runner';
import { AUTO_CHECK_KEY, BACKEND_URL_KEY, DEFAULT_BACKEND_URL, normalizeBackendUrl } from '../src/backend-config';
import type { FactCheck, PageContent, SharedCorrection } from '../src/protocol';
import '../src/markers.css';

const markerSelector = '[data-zhihu-revisit-marker]';

function extractPage(url: string, prioritizeSelection = true, targets?: Map<string, HTMLElement>): PageContent {
  const selectionText = prioritizeSelection ? window.getSelection()?.toString().trim().slice(0, 6000) ?? '' : '';
  const blocks = readContentRuns();
  const heading = document.querySelector<HTMLElement>('h1');
  if (heading) targets?.set('revisit-title', heading);
  const normalizedSelection = selectionText.replace(/\s+/g, ' ');
  const selectedIndex = normalizedSelection
    ? blocks.findIndex(({ text }) => text.replace(/\s+/g, ' ').includes(normalizedSelection))
    : -1;
  const selectedBlock = blocks[selectedIndex];
  const segments: PageContent['segments'] = [];
  const totalCharacters = blocks.reduce((total, block) => total + block.text.length, 0);
  let remaining = 100000;
  let includedCharacters = 0;
  const ordered = selectedBlock ? [selectedBlock, ...blocks.filter((_text, index) => index !== selectedIndex)] : blocks;
  for (const { text: block, target } of ordered) {
    let offset = 0;
    while (offset < block.length && remaining > 0 && segments.length < 1000) {
      let end = Math.min(offset + 6000, offset + remaining, block.length);
      if (end < block.length) {
        const naturalEnd = Math.max(block.lastIndexOf('\n', end), block.lastIndexOf(' ', end));
        if (naturalEnd > offset + 3000) end = naturalEnd;
      }
      const text = block.slice(offset, end).trim();
      if (text) {
        const id = 'block-' + (segments.length + 1);
        segments.push({ id, text });
        targets?.set(id, target);
      }
      const consumed = end - offset;
      remaining -= consumed;
      includedCharacters += consumed;
      offset = end;
    }
    if (remaining <= 0 || segments.length >= 1000) break;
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
    let diagnosisSelection = '';
    let findings: SharedCorrection[] = [];
    let factChecks: FactCheck[] = [];
    let serviceGeneration = 0;
    let autoEnabled = false;
    let automaticRun = false;
    let automaticBody: string | undefined;
    let serviceUrl = DEFAULT_BACKEND_URL;
    let renderTimer: number | undefined;
    let automaticTimer: number | undefined;
    let disposed = false;
    let pageHidden = false;
    let checkTargets = new Map<string, HTMLElement>();
    const checks = createCheckRunner(state => {
      if (disposed) return;
      if (!state) checkTargets.clear();
      const visibleFindings = isActiveCheck(state) ? [] : state?.findings ?? [];
      factChecks = isActiveCheck(state) ? [] : state?.factChecks ?? [];
      findings = visibleFindings.map((finding, index) => ({
        ...finding, id: 'preview-' + index, sourceUrl: location.href,
      }));
      render();
      void sendRuntimeMessage({ type: 'check-updated' }).catch(() => {});
    });

    function canAutomaticallyCheck() {
      return !disposed && !pageHidden && autoEnabled && (!checks.state() || automaticRun)
        && !!serviceUrl && isZhihuContent(location.href);
    }

    function scheduleAutomaticCheck(bodyChanged = false) {
      if (!canAutomaticallyCheck()) return;
      if (automaticTimer !== undefined && !bodyChanged) return;
      clearTimeout(automaticTimer);
      const url = location.href;
      const backend = serviceGeneration;
      automaticTimer = window.setTimeout(() => {
        automaticTimer = undefined;
        if (!canAutomaticallyCheck() || url !== location.href || backend !== serviceGeneration) return;
        const targets = new Map<string, HTMLElement>();
        const page = extractPage(url, false, targets);
        if (!page.segments.length) return;
        const title = page.title.slice(0, 500);
        const body = JSON.stringify([title, page.segments.map(segment => segment.text), page.omittedCharacters]);
        if (checks.state() && body === automaticBody) return;
        automaticBody = body;
        automaticRun = true;
        checkTargets = targets;
        void checks.start({ sourceUrl: page.url, title, segments: page.segments,
          automatic: true, checkFacts: true, omittedCharacters: page.omittedCharacters }, serviceUrl);
      }, 1200);
    }

    function render() {
      const factMarkers = factChecks.filter(item => item.verdict === 'contradicted' && item.evidenceUrl)
        .flatMap(item => item.occurrences.map((occurrence, index) => ({
          ...occurrence, id: `fact-${item.id}-${index}`, factId: item.id, sourceUrl: location.href,
          summary: item.explanation, affectedVersions: '', suggestion: item.explanation,
          evidenceUrl: item.evidenceUrl!,
        })));
      renderCorrections([...groupCorrections(findings).map(group => group.correction), ...factMarkers], correction => {
        const fact = factMarkers.find(marker => marker.id === correction.id);
        if (fact) {
          void sendRuntimeMessage({ type: 'open-fact-check', id: fact.factId,
            checkId: checks.state()!.id, serviceUrl }).catch(console.warn);
          return;
        }
        void sendRuntimeMessage({ type: 'open-correction', correction, serviceUrl }).catch(console.warn);
      }, factMarkers.map(marker => ({ id: marker.id, target: checkTargets.get(marker.segmentId) })));
    }

    async function refresh() {
      render();
    }

    function updateUrl() {
      if (pageUrl === location.href) return;
      pageUrl = location.href;
      diagnosisSelection = '';
      automaticRun = false;
      checks.reset();
      clearTimeout(automaticTimer);
      automaticTimer = undefined;
      findings = [];
      render();
      void refresh();
      scheduleAutomaticCheck();
    }

    function captureDiagnosisSelection() {
      updateUrl();
      if (document.getSelection()?.isCollapsed === false) diagnosisSelection = readDiagnosisSelection();
    }

    const observer = new MutationObserver(records => {
      updateUrl();
      const relevant = records.some(record => (record.type === 'characterData'
        && !record.target.parentElement?.closest(markerSelector))
        || [...record.addedNodes, ...record.removedNodes].some(node =>
          !(node instanceof HTMLElement && node.matches(markerSelector))));
      const bodyChanged = records.some(record => {
        const element = record.target.nodeType === 1 ? record.target as Element : record.target.parentElement;
        return element?.closest('.RichText, article, [itemprop="articleBody"]');
      });
      if (relevant) scheduleAutomaticCheck(bodyChanged);
      if (!relevant || (!findings.length && !factChecks.length)) return;
      clearTimeout(renderTimer);
      renderTimer = window.setTimeout(render, 150);
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    ctx.addEventListener(window, 'wxt:locationchange', updateUrl);
    ctx.addEventListener(window, 'pagehide', () => {
      pageHidden = true;
      clearTimeout(automaticTimer);
      automaticTimer = undefined;
      if (isActiveCheck(checks.state())) checks.reset();
    });
    ctx.addEventListener(window, 'pageshow', () => {
      if (!pageHidden) return;
      pageHidden = false;
      scheduleAutomaticCheck();
    });
    ctx.addEventListener(document, 'selectionchange', captureDiagnosisSelection);
    ctx.addEventListener(document, 'pointerdown', () => { diagnosisSelection = ''; }, { capture: true });
    ctx.onInvalidated(() => {
      disposed = true;
      observer.disconnect();
      clearTimeout(renderTimer);
      clearTimeout(automaticTimer);
      checks.reset();
      renderCorrections([], () => {});
    });

    const listener: Parameters<typeof browser.runtime.onMessage.addListener>[0] = (raw, _sender, respond) => {
      if (!isPageRequest(raw)) return;
      const message = raw;
      updateUrl();
      if (message.type === 'page-content') {
        respond(isZhihuContent(location.href) ? extractPage(location.href) : null);
      }
      if (message.type === 'diagnosis-selection') {
        if (message.url !== pageUrl || !isZhihuContent(pageUrl)) { respond(null); return; }
        captureDiagnosisSelection();
        respond({ quote: diagnosisSelection });
      }
      if (message.type === 'check-state') respond({ url: location.href, serviceUrl, state: checks.state(), run: checks.run() });
      if (message.type === 'stop-check') {
        const current = message.url === location.href && message.serviceUrl === serviceUrl && message.run === checks.run();
        if (current) {
          automaticRun = false;
          checks.stop();
        }
        respond({ stopped: current });
      }
      if (message.type === 'start-check') {
        if (message.url !== location.href || message.serviceUrl !== serviceUrl) { respond({ started: false }); return; }
        const targets = new Map<string, HTMLElement>();
        const page = extractPage(location.href, true, targets);
        if (!page.segments.length) { respond({ started: false, error: '暂未读取到正文。请展开回答后重试。' }); return; }
        const quote = page.selection.replace(/\s+/g, ' ');
        const matching = quote ? page.segments.filter(segment => segment.text.replace(/\s+/g, ' ').includes(quote)) : [];
        automaticRun = false;
        checkTargets = targets;
        void checks.start({ sourceUrl: page.url, title: page.title.slice(0, 500), automatic: false,
          checkFacts: true,
          segments: message.context.errorReport && matching.length ? matching : page.segments,
          omittedCharacters: page.omittedCharacters, ...message.context }, serviceUrl);
        respond({ started: true });
      }
      if (message.type === 'filter-corrections') {
        respond(message.corrections.filter(correction => findCorrectionTarget(correction)));
      }
      if (message.type === 'locate-correction') {
        const current = message.url === location.href && message.serviceUrl === serviceUrl;
        respond({ located: current && locateCorrection(message.correction) });
      }
      if (message.type === 'locate-finding') {
        const state = checks.state();
        const matchesOriginal = (item: { segmentId: string; quote: string }) =>
          item.segmentId === message.segmentId && item.quote === message.quote;
        const factLocation = state?.factChecks?.some(item => item.occurrences.some(
          matchesOriginal));
        const unverifiedVersionLocation = state?.phase === 'completed'
          && state.unverifiedVersionFindings?.some(matchesOriginal);
        const exactLocation = !!(factLocation || unverifiedVersionLocation);
        const current = message.url === location.href && message.serviceUrl === serviceUrl
          && !!state && state.id === message.checkId
          && (state.findings.some(matchesOriginal) || exactLocation)
          && (!exactLocation || checkTargets.has(message.segmentId));
        respond({ located: current && locateCorrection({ sourceUrl: message.url, quote: message.quote },
          checkTargets.get(message.segmentId), exactLocation) });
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
      checks.reset();
      automaticRun = false;
      clearTimeout(automaticTimer);
      automaticTimer = undefined;
      serviceUrl = '';
      findings = [];
      render();
      const stored = await browser.storage.local.get([BACKEND_URL_KEY, AUTO_CHECK_KEY]);
      if (request !== serviceGeneration) return;
      autoEnabled = stored[AUTO_CHECK_KEY] !== false;
      serviceUrl = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
      await refresh();
      scheduleAutomaticCheck();
    }
    const onStorageChanged: Parameters<typeof browser.storage.onChanged.addListener>[0] = (changes, area) => {
      if (area !== 'local') return;
      if (changes[BACKEND_URL_KEY]) void reloadService().catch(console.warn);
      if (changes[AUTO_CHECK_KEY]) {
        autoEnabled = changes[AUTO_CHECK_KEY].newValue !== false;
        if (autoEnabled) scheduleAutomaticCheck();
        else if (automaticRun && isActiveCheck(checks.state())) {
          automaticBody = undefined;
          checks.stop();
        }
      }
    };
    browser.storage.onChanged.addListener(onStorageChanged);
    ctx.onInvalidated(() => { serviceGeneration++; browser.storage.onChanged.removeListener(onStorageChanged); });
    void reloadService().catch(console.warn);
  },
});
