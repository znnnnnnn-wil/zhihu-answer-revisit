import { browser } from 'wxt/browser';
import { findCorrectionTarget, locateCorrection, readContentRuns, readDiagnosisSelection, renderCorrections } from '../src/content';
import { isActiveCheck, isPageRequest, isZhihuContent } from '../src/protocol';
import { sendRuntimeMessage } from '../src/messaging';
import { createCheckRunner } from '../src/check-runner';
import { AUTO_CHECK_KEY, BACKEND_URL_KEY, DEFAULT_BACKEND_URL, normalizeBackendUrl } from '../src/backend-config';
import type { PageContent, SharedCorrection } from '../src/protocol';
import '../src/markers.css';

const markerSelector = '[data-zhihu-revisit-marker]';
const automaticRetryDelay = 3000;

type CheckedTarget = { target: HTMLElement; runIndex: number };

function extractPage(url: string, targets?: Map<string, CheckedTarget>): PageContent {
  const blocks = readContentRuns();
  const segments: PageContent['segments'] = [];
  const runsByTarget = new Map<HTMLElement, number>();
  const totalCharacters = blocks.reduce((total, block) => total + block.text.length, 0);
  let remaining = 100000;
  let includedCharacters = 0;
  for (const { text: block, target } of blocks) {
    if (segments.length) remaining -= 2; // The blank line joining two blocks is also sent.
    if (remaining <= 0) break;
    const consumed = Math.min(block.length, remaining);
    let text = block.slice(0, consumed);
    // Do not split a UTF-16 surrogate pair at the request limit.
    if (consumed < block.length) text = text.replace(/[\uD800-\uDBFF]$/, '').trimEnd();
    if (!text) break;
    const id = 'block-' + (segments.length + 1);
    segments.push({ id, text });
    if (targets) {
      const runIndex = runsByTarget.get(target) ?? 0;
      targets.set(id, { target, runIndex });
      runsByTarget.set(target, runIndex + 1);
    }
    remaining -= consumed;
    includedCharacters += text.length;
  }
  return {
    url, title: document.querySelector('h1')?.textContent?.trim() || document.title,
    segments,
    selection: '',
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
    let findings: (SharedCorrection & { segmentId: string; offset?: number | null })[] = [];
    let serviceGeneration = 0;
    let autoEnabled = false;
    let automaticRun = false;
    let automaticBody: string | undefined;
    let automaticRetried = false;
    let serviceUrl = DEFAULT_BACKEND_URL;
    let renderTimer: number | undefined;
    let automaticTimer: number | undefined;
    let retryTimer: number | undefined;
    let disposed = false;
    let pageHidden = false;
    let checkTargets = new Map<string, CheckedTarget>();
    let checkSegments: PageContent['segments'] = [];
    const checks = createCheckRunner(state => {
      if (disposed) return;
      if (!state) {
        checkTargets.clear();
        checkSegments = [];
      }
      const visibleFindings = isActiveCheck(state) ? [] : state?.findings ?? [];
      findings = visibleFindings.map((finding, index) => ({
        ...finding, id: 'preview-' + index, sourceUrl: location.href,
      }));
      render();
      void sendRuntimeMessage({ type: 'check-updated' }).catch(() => {});
      scheduleRetry();
    });

    function canAutomaticallyCheck() {
      return !disposed && !pageHidden && autoEnabled && (!checks.state() || automaticRun)
        && !!serviceUrl && isZhihuContent(location.href);
    }

    function cancelRetry() {
      clearTimeout(retryTimer);
      retryTimer = undefined;
    }

    function canRetry() {
      const state = checks.state();
      return canAutomaticallyCheck() && automaticRun && !automaticRetried
        && state?.phase === 'completed' && (state.retryableWindows ?? 0) > 0;
    }

    function scheduleRetry() {
      if (retryTimer !== undefined || !canRetry()) return;
      const url = location.href;
      const run = checks.run();
      retryTimer = window.setTimeout(() => {
        retryTimer = undefined;
        if (canRetry() && url === location.href && run === checks.run()) checkAutomatically(url, true);
      }, automaticRetryDelay);
    }

    function checkAutomatically(url: string, retry = false) {
      const targets = new Map<string, CheckedTarget>();
      const page = extractPage(url, targets);
      if (!page.segments.length) return;
      const title = page.title.slice(0, 500);
      const text = page.segments.map(segment => segment.text).join('\n\n');
      const body = JSON.stringify([title, text, page.omittedCharacters]);
      const current = checks.state();
      const sameBody = current && body === automaticBody;
      if (retry && !sameBody) {
        scheduleAutomaticCheck();
        return;
      }
      checkTargets = targets;
      checkSegments = page.segments;
      if (sameBody && !retry) {
        render();
        scheduleRetry();
        return;
      }
      cancelRetry();
      automaticRetried = retry;
      automaticBody = body;
      automaticRun = true;
      void checks.start({ sourceUrl: page.url, title, text,
        automatic: true, omittedCharacters: page.omittedCharacters }, serviceUrl, retry ? current : undefined);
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
        checkAutomatically(url);
      }, 1200);
    }

    function checkedPosition(segmentId: string, quote: string, offset?: number | null) {
      if (offset == null) return { target: checkTargets.get(segmentId)?.target };
      let start = 0;
      for (const segment of checkSegments) {
        const localOffset = offset - start;
        if (localOffset < 0) return;
        if (localOffset < segment.text.length) {
          const location = checkTargets.get(segment.id);
          if (location?.target && segment.text.startsWith(quote, localOffset)) {
            return { target: location.target, anchor: { offset: localOffset, runIndex: location.runIndex } };
          }
          return;
        }
        start += segment.text.length + 2;
      }
    }

    function render() {
      renderCorrections(findings, correction => {
        void sendRuntimeMessage({ type: 'open-correction', correction, serviceUrl }).catch(console.warn);
      }, findings.map(item => ({ id: item.id, ...checkedPosition(item.segmentId, item.quote, item.offset) })));
    }

    async function refresh() {
      render();
    }

    function updateUrl() {
      if (pageUrl === location.href) return;
      pageUrl = location.href;
      diagnosisSelection = '';
      automaticRun = false;
      cancelRetry();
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
      if (!relevant || !findings.length) return;
      clearTimeout(renderTimer);
      renderTimer = window.setTimeout(render, 150);
    });
    observer.observe(document.body, { subtree: true, childList: true, characterData: true });
    ctx.addEventListener(window, 'wxt:locationchange', updateUrl);
    ctx.addEventListener(window, 'pagehide', () => {
      pageHidden = true;
      cancelRetry();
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
      cancelRetry();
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
          cancelRetry();
          checks.stop();
        }
        respond({ stopped: current });
      }
      if (message.type === 'start-check') {
        if (message.url !== location.href || message.serviceUrl !== serviceUrl) { respond({ started: false }); return; }
        const targets = new Map<string, CheckedTarget>();
        const page = extractPage(location.href, targets);
        if (!page.segments.length) { respond({ started: false, error: '暂未读取到正文。请展开回答后重试。' }); return; }
        automaticRun = false;
        cancelRetry();
        checkTargets = targets;
        checkSegments = page.segments;
        const text = page.segments.map(segment => segment.text).join('\n\n');
        void checks.start({ sourceUrl: page.url, title: page.title.slice(0, 500), automatic: false,
          text,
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
        const current = message.url === location.href && message.serviceUrl === serviceUrl
          && !!state && !isActiveCheck(state) && state.id === message.checkId;
        const finding = current ? state.findings.find(item => item.segmentId === message.segmentId
          && item.quote === message.quote && (item.offset ?? null) === (message.offset ?? null)) : undefined;
        const position = finding ? checkedPosition(finding.segmentId, finding.quote, finding.offset) : undefined;
        respond({ located: !!position?.target && locateCorrection({ sourceUrl: message.url, quote: message.quote },
          position.target, true, position.anchor) });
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
      automaticRun = false;
      cancelRetry();
      checks.reset();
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
        else {
          cancelRetry();
          if (automaticRun && isActiveCheck(checks.state())) {
            automaticBody = undefined;
            checks.stop();
          }
        }
      }
    };
    browser.storage.onChanged.addListener(onStorageChanged);
    ctx.onInvalidated(() => { serviceGeneration++; browser.storage.onChanged.removeListener(onStorageChanged); });
    void reloadService().catch(console.warn);
  },
});
