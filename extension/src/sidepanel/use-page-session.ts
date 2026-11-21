import { computed, onMounted, onUnmounted, ref } from 'vue';
import { browser } from 'wxt/browser';
import { BACKEND_URL_KEY, DEFAULT_BACKEND_URL, normalizeBackendUrl } from '../backend-config';
import { sendPageMessage } from '../messaging';
import { isActiveCheck, isZhihuContent } from '../protocol';
import { parseZhihuSource } from '../zhihu-url';
import type { CheckState, FactCheck, Finding, IssueGroup, PageContent } from '../protocol';

export interface PageSnapshot {
  tabId: number;
  url: string;
  serviceUrl: string;
  generation: number;
  analysis: number;
}

type PageLoaded = (snapshot: PageSnapshot, isCurrent: () => boolean) => Promise<void> | void;

function describeCheck(state?: CheckState): string {
  if (!state) return '';
  switch (state.phase) {
    case 'classifying': return '正在判断这篇内容是否为教程…';
    case 'checking': return ['初筛超时，正在分段补查…', '正文较长，正在分段核对…'].includes(state.message || '')
      ? state.message || '' : '正在查找资料并核对内容…';
    case 'skipped': return '已跳过自动版本检查，你可以手动检查教程版本。';
    case 'stopped': return state.findings.length ? '已停止检查，保留已找到的版本提醒。' : '已停止检查。';
    case 'failed': return state.message || '检查未完成，请重试。';
    case 'completed': {
      const insufficient = Boolean(state.unverifiedVersionFindings?.length) || (state.insufficientEvidence
        ?? state.message?.includes('当前片段缺少可核查的版本依据'));
      const timeout = ['部分正文初筛超时。', '部分正文复核超时。'].find(message => message === state.message);
      const coverage = timeout || (state.incomplete || state.omittedCharacters ? '本次只检查了部分正文。' : '');
      const unlocated = state.unlocatedCandidates ? `有 ${state.unlocatedCandidates} 条疑点暂时无法定位原文。` : '';
      if (state.findings.length) return `有 ${state.findings.length} 处内容可能需要更新。`
        + (insufficient ? '部分内容缺少参考资料，暂时无法判断。' : '') + unlocated + coverage;
      if (insufficient) return '参考资料不足，暂时无法判断是否需要更新。' + unlocated + coverage;
      if (unlocated) return unlocated + coverage;
      if (coverage) return coverage + '已检查的内容暂未发现需要更新的步骤。';
      return '检查已完成，暂未发现需要更新的步骤。';
    }
  }
}

export function usePageSession(client = browser) {
  const page = ref<PageContent | null>(null);
  const activeTabId = ref<number>();
  const serviceUrl = ref(DEFAULT_BACKEND_URL);
  const findings = ref<Finding[]>([]);
  const groups = ref<IssueGroup[]>([]);
  const unverifiedVersionFindings = ref<Finding[]>([]);
  const factChecks = ref<FactCheck[]>([]);
  const selectedFactId = ref('');
  const checkId = ref('');
  const status = ref('');
  const checkStatus = ref('');
  const pageNeedsReload = ref(false);
  const reloadingPage = ref(false);
  const busy = ref(false);
  const pageLabel = computed(() => page.value && parseZhihuSource(page.value.url)?.kind === 'answer'
    ? '当前知乎回答' : '当前知乎文章');
  const resets = new Set<() => void>();
  const pageLoads = new Set<PageLoaded>();
  const analysisStarts = new Set<() => void>();
  let generation = 0;
  let activeAnalysis = 0;
  let refreshNumber = 0;
  let checkRead = 0;
  let disposed = false;

  function capture(): PageSnapshot | undefined {
    if (disposed || activeTabId.value === undefined || !page.value) return;
    return { tabId: activeTabId.value, url: page.value.url, serviceUrl: serviceUrl.value,
      generation, analysis: activeAnalysis };
  }

  function isCurrent(snapshot: PageSnapshot): boolean {
    return !disposed && snapshot.generation === generation && activeTabId.value === snapshot.tabId
      && page.value?.url === snapshot.url && serviceUrl.value === snapshot.serviceUrl;
  }

  function isAnalysisCurrent(snapshot: PageSnapshot): boolean {
    return isCurrent(snapshot) && snapshot.analysis === activeAnalysis;
  }

  function reset() {
    generation++;
    activeAnalysis++;
    checkRead++;
    busy.value = false;
    findings.value = [];
    groups.value = [];
    unverifiedVersionFindings.value = [];
    factChecks.value = [];
    selectedFactId.value = '';
    checkId.value = '';
    checkStatus.value = '';
    for (const listener of resets) listener();
  }

  async function readCheck() {
    const run = ++checkRead;
    const snapshot = capture();
    if (!snapshot) return;
    const result = await sendPageMessage(snapshot.tabId, { type: 'check-state' }, client).catch(() => null);
    if (run !== checkRead || !isAnalysisCurrent(snapshot) || result?.url !== snapshot.url
      || result.serviceUrl !== snapshot.serviceUrl) return;
    const state = result.state;
    const checking = isActiveCheck(state);
    findings.value = checking ? [] : state?.findings ?? [];
    groups.value = checking ? [] : state?.groups ?? [];
    unverifiedVersionFindings.value = state?.phase === 'completed' ? state.unverifiedVersionFindings ?? [] : [];
    factChecks.value = state?.phase === 'completed' ? state.factChecks ?? [] : [];
    checkId.value = state?.id ?? '';
    busy.value = checking;
    const unverified = state?.unverifiedConfirmations ?? 0;
    checkStatus.value = describeCheck(state) + (unverified > 0 ? '有历史反馈本次未能核实。' : '');
  }

  async function selectFact(marker: unknown) {
    const snapshot = capture();
    if (!snapshot || typeof marker !== 'object' || marker === null) return;
    const selected = marker as { id?: string; checkId?: string; url?: string; serviceUrl?: string; timestamp?: number };
    if (selected.url !== snapshot.url || selected.serviceUrl !== snapshot.serviceUrl
      || typeof selected.timestamp !== 'number' || Date.now() - selected.timestamp > 30_000) return;
    await readCheck();
    if (!isAnalysisCurrent(snapshot) || selected.checkId !== checkId.value
      || !factChecks.value.some(fact => fact.id === selected.id)) return;
    selectedFactId.value = selected.id!;
    await client.storage.session.remove('fact-' + snapshot.tabId);
  }

  async function refresh() {
    const run = ++refreshNumber;
    const currentRefresh = () => !disposed && run === refreshNumber;
    checkRead++;
    const stored = await client.storage.local.get(BACKEND_URL_KEY);
    if (!currentRefresh()) return;
    serviceUrl.value = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
    const [tab] = await client.tabs.query({ active: true, currentWindow: true });
    if (!currentRefresh()) return;
    if (tab?.id === undefined || !tab.url || !isZhihuContent(tab.url)) {
      reset();
      page.value = null;
      activeTabId.value = undefined;
      pageNeedsReload.value = false;
      return;
    }
    const extracted = await sendPageMessage(tab.id, { type: 'page-content' }, client).catch(() => null);
    if (!currentRefresh()) return;
    const current = extracted ?? { url: tab.url, title: tab.title || '', segments: [], selection: '' };
    if (page.value?.url !== current.url || activeTabId.value !== tab.id) {
      reset();
      status.value = '';
    }
    page.value = current;
    activeTabId.value = tab.id;
    pageNeedsReload.value = !extracted;
    if (!extracted) {
      findings.value = [];
      groups.value = [];
      unverifiedVersionFindings.value = [];
      factChecks.value = [];
      checkId.value = '';
      checkStatus.value = '';
      busy.value = false;
    } else {
      void readCheck();
    }
    const snapshot = capture();
    if (!snapshot) return;
    const factMarker = await client.storage.session.get('fact-' + snapshot.tabId);
    if (currentRefresh() && isCurrent(snapshot)) await selectFact(factMarker['fact-' + snapshot.tabId]);
    for (const listener of pageLoads) {
      await listener(snapshot, () => currentRefresh() && isCurrent(snapshot));
      if (!currentRefresh()) return;
    }
  }

  async function analyze() {
    if (busy.value) return;
    activeAnalysis++;
    const snapshot = capture();
    if (!snapshot) return;
    busy.value = true;
    findings.value = [];
    groups.value = [];
    unverifiedVersionFindings.value = [];
    factChecks.value = [];
    selectedFactId.value = '';
    checkId.value = '';
    status.value = '';
    for (const listener of analysisStarts) listener();
    const result = await sendPageMessage(snapshot.tabId, {
      type: 'start-check', url: snapshot.url, serviceUrl: snapshot.serviceUrl, context: {},
    }, client).catch(() => null);
    if (!isAnalysisCurrent(snapshot)) return;
    if (!result?.started) {
      pageNeedsReload.value = !result;
      status.value = result?.error ?? (result ? '文章或服务已切换，请重试。' : '');
      busy.value = false;
      return;
    }
    pageNeedsReload.value = false;
    await readCheck();
  }

  async function stopAnalysis() {
    activeAnalysis++;
    const snapshot = capture();
    if (!snapshot) return;
    const result = await sendPageMessage(snapshot.tabId, { type: 'check-state' }, client).catch(() => null);
    if (!isAnalysisCurrent(snapshot)) return;
    if (result?.url === snapshot.url && result.serviceUrl === snapshot.serviceUrl) {
      await sendPageMessage(snapshot.tabId, { type: 'stop-check', url: snapshot.url,
        serviceUrl: snapshot.serviceUrl, run: result.run }, client).catch(() => {});
      if (isAnalysisCurrent(snapshot)) await readCheck();
    } else {
      busy.value = false;
      pageNeedsReload.value = true;
    }
  }

  async function reloadPage() {
    const snapshot = capture();
    if (!snapshot || reloadingPage.value) return;
    reloadingPage.value = true;
    try {
      await client.tabs.reload(snapshot.tabId);
    } catch {
      if (isCurrent(snapshot)) status.value = '请切回知乎文章，按 Ctrl+R 刷新。';
    } finally {
      if (!disposed) reloadingPage.value = false;
    }
  }

  const onCheckUpdated: Parameters<typeof client.runtime.onMessage.addListener>[0] = (message, sender) => {
    if (message.type === 'check-updated' && sender.tab?.id === activeTabId.value) void readCheck();
  };
  function onTabUpdated(tabId: number, change: { url?: string; status?: string }) {
    if ((tabId === activeTabId.value || activeTabId.value === undefined) && (change.url || change.status === 'complete')) void refresh();
  }
  const onTabActivated = () => { void refresh(); };
  const onStorageChanged: Parameters<typeof client.storage.onChanged.addListener>[0] = (changes, area) => {
    if (area === 'session' && activeTabId.value !== undefined) {
      const marker = changes['fact-' + activeTabId.value]?.newValue;
      if (marker) void selectFact(marker);
      return;
    }
    if (area !== 'local' || !changes[BACKEND_URL_KEY]) return;
    refreshNumber++;
    reset();
    serviceUrl.value = '';
    status.value = '服务地址已切换，请重新核查内容。';
    void refresh();
  };

  onMounted(() => {
    client.runtime.onMessage.addListener(onCheckUpdated);
    client.tabs.onUpdated.addListener(onTabUpdated);
    client.tabs.onActivated.addListener(onTabActivated);
    client.storage.onChanged.addListener(onStorageChanged);
    void refresh();
  });
  onUnmounted(() => {
    disposed = true;
    refreshNumber++;
    reset();
    client.runtime.onMessage.removeListener(onCheckUpdated);
    client.tabs.onUpdated.removeListener(onTabUpdated);
    client.tabs.onActivated.removeListener(onTabActivated);
    client.storage.onChanged.removeListener(onStorageChanged);
    resets.clear();
    pageLoads.clear();
    analysisStarts.clear();
  });

  return { page, activeTabId, serviceUrl, findings, groups, unverifiedVersionFindings, factChecks, selectedFactId, checkId, status, checkStatus, pageNeedsReload, reloadingPage, busy, pageLabel,
    refresh, readCheck, analyze, stopAnalysis, reloadPage, capture, isCurrent, isAnalysisCurrent,
    onReset(listener: () => void) { resets.add(listener); },
    onPageLoaded(listener: PageLoaded) { pageLoads.add(listener); },
    onAnalysisStart(listener: () => void) { analysisStarts.add(listener); },
  };
}

export type PageSession = ReturnType<typeof usePageSession>;
