<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { browser } from 'wxt/browser';
import { isZhihuContent } from '../../src/protocol';
import { BACKEND_URL_KEY, DEFAULT_BACKEND_URL, normalizeBackendUrl } from '../../src/backend-config';
import { correctionKey, groupCorrections } from '../../src/corrections';
import type { AnalysisResult, Finding, PageContent, SelectedCorrection, SharedCorrection } from '../../src/protocol';

const page = ref<PageContent | null>(null);
const activeTabId = ref<number>();
const shared = ref<SharedCorrection[]>([]);
const findings = ref<Finding[]>([]);
const selectedCorrection = ref<SharedCorrection | null>(null);
const locationError = ref('');
const errorReport = ref('');
const environment = ref('');
const sourceUrl = ref('');
const sourceExcerpt = ref('');
const status = ref('');
const connection = ref('');
const pageNeedsReload = ref(false);
const reloadingPage = ref(false);
const busy = ref(false);
const sharing = ref<number | null>(null);
const sharedGroups = computed(() => groupCorrections(shared.value));
const sharedFindings = computed(() => new Set(findings.value.flatMap((item, index) => ownedIds(item).length ? [index] : [])));
const visibleFindings = computed(() => findings.value.map((item, index) => ({ item, index }))
  .filter(({ index }) => !sharedFindings.value.has(index)));
const serviceUrl = ref(DEFAULT_BACKEND_URL);
let refreshNumber = 0;
let activeAnalysis = 0;
let locationRequest = 0;

function ownedIds(finding: Finding): string[] {
  if (!page.value) return [];
  const key = correctionKey({ sourceUrl: page.value.url, quote: finding.quote });
  return sharedGroups.value.find(group => correctionKey(group.correction) === key)?.withdrawIds ?? [];
}

function safeLink(value: string) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : undefined;
  } catch {
    return undefined;
  }
}

function showCorrection(correction: SharedCorrection) {
  locationRequest++;
  locationError.value = '';
  selectedCorrection.value = correction;
}

async function selectSharedCorrection(correction: SharedCorrection) {
  showCorrection(correction);
  const run = locationRequest;
  const tabId = activeTabId.value;
  const url = page.value?.url;
  const backend = serviceUrl.value;
  if (tabId === undefined || !url) return;
  const result = await browser.tabs.sendMessage(tabId, {
    type: 'locate-correction', url, serviceUrl: backend, correction,
  }).catch(() => null);
  if (!result?.located && run === locationRequest && activeTabId.value === tabId
    && page.value?.url === url && serviceUrl.value === backend && selectedCorrection.value?.id === correction.id) {
    locationError.value = '暂时无法定位原文。请展开正文或刷新后重试。';
  }
}

function stopAnalysis() {
  activeAnalysis++;
  busy.value = false;
  status.value = '已停止检查，保留已完成的结果。';
}

async function reloadPage() {
  const tabId = activeTabId.value;
  if (tabId === undefined || reloadingPage.value) return;
  reloadingPage.value = true;
  try {
    await browser.tabs.reload(tabId);
  } catch {
    if (activeTabId.value === tabId) status.value = '请切回知乎文章，按 Ctrl+R 刷新。';
  } finally {
    reloadingPage.value = false;
  }
}

async function loadSelected(tabId: number, url: string, run: number) {
  const key = 'correction-' + tabId;
  const result = await browser.storage.session.get(key);
  if (run !== refreshNumber) return;
  const marker = result[key] as SelectedCorrection | undefined;
  if (marker?.url === url && marker.serviceUrl === serviceUrl.value && Date.now() - marker.timestamp < 30_000) {
    showCorrection(marker.correction);
    await browser.storage.session.remove(key);
  }
}

async function refresh() {
  const run = ++refreshNumber;
  const stored = await browser.storage.local.get(BACKEND_URL_KEY);
  if (run !== refreshNumber) return;
  serviceUrl.value = normalizeBackendUrl(stored[BACKEND_URL_KEY] ?? DEFAULT_BACKEND_URL);
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  if (run !== refreshNumber) return;
  if (tab?.id === undefined || !tab.url || !isZhihuContent(tab.url)) {
    page.value = null;
    activeTabId.value = undefined;
    shared.value = [];
    findings.value = [];
    selectedCorrection.value = null;
    connection.value = '';
    pageNeedsReload.value = false;
    activeAnalysis++;
    busy.value = false;
    sharing.value = null;
    return;
  }
  const tabId = tab.id;
  const extracted = await browser.tabs.sendMessage(tabId, { type: 'page-content' }).catch(() => null) as PageContent | null;
  if (run !== refreshNumber) return;
  const current = extracted ?? { url: tab.url, title: tab.title || '', segments: [], selection: '' };
  if (page.value?.url !== current.url || activeTabId.value !== tabId) {
    activeAnalysis++;
    busy.value = false;
    sharing.value = null;
    findings.value = [];
    shared.value = [];
    selectedCorrection.value = null;
    errorReport.value = '';
    environment.value = '';
    sourceUrl.value = '';
    sourceExcerpt.value = '';
    status.value = '';
  }
  page.value = current;
  activeTabId.value = tabId;
  pageNeedsReload.value = !extracted;
  if (!extracted) {
    shared.value = [];
    connection.value = '';
    return;
  }
  const result = await browser.runtime.sendMessage({ type: 'corrections', url: current.url });
  if (run !== refreshNumber) return;
  try {
    const matching = await browser.tabs.sendMessage(tabId, {
      type: 'filter-corrections', corrections: result?.corrections ?? [],
    });
    if (run !== refreshNumber) return;
    shared.value = matching ?? [];
  } catch {
    if (run !== refreshNumber) return;
    shared.value = [];
  }
  connection.value = result?.error ?? '';
  await loadSelected(tabId, current.url, run);
}

async function analyze(withError: boolean) {
  const tabId = activeTabId.value;
  const current = page.value;
  if (tabId === undefined || !current || busy.value) return;
  if (withError && !errorReport.value.trim()) {
    status.value = '请先填写遇到的报错。';
    return;
  }
  if ((sourceUrl.value.trim() || sourceExcerpt.value.trim())
    && (!safeLink(sourceUrl.value.trim()) || !sourceExcerpt.value.trim())) {
    status.value = '补充依据时，请同时填写有效链接和相关原文。';
    return;
  }
  const run = ++activeAnalysis;
  const backend = serviceUrl.value;
  busy.value = true;
  findings.value = [];
  selectedCorrection.value = null;
  status.value = withError ? '正在结合原文和报错分析…' : '正在核对当前教程的版本变化…';
  try {
    const latest = await browser.tabs.sendMessage(tabId, { type: 'page-content' }).catch(() => null) as PageContent | null;
    if (run !== activeAnalysis) return;
    if (!latest) {
      pageNeedsReload.value = true;
      status.value = '';
      return;
    }
    if (latest.url !== current.url) return;
    pageNeedsReload.value = false;
    const quote = latest.selection.replace(/\s+/g, ' ');
    const matching = quote ? latest.segments.filter(segment => segment.text.replace(/\s+/g, ' ').includes(quote)) : [];
    const segments = withError && matching.length ? matching : latest.segments;
    if (!segments.length) {
      status.value = '暂未读取到正文。请展开回答或刷新页面后再试。';
      return;
    }
    const batches: PageContent['segments'][] = [];
    let batch: PageContent['segments'] = [];
    let batchCharacters = 0;
    for (const segment of segments) {
      if (batch.length >= 24 || batchCharacters + segment.text.length > 16000) {
        batches.push(batch);
        batch = [];
        batchCharacters = 0;
      }
      batch.push(segment);
      batchCharacters += segment.text.length;
    }
    if (batch.length) batches.push(batch);
    const context = {
      ...(withError ? { errorReport: errorReport.value.trim() } : {}),
      ...(environment.value.trim() ? { targetEnvironment: environment.value.trim() } : {}),
      ...(sourceExcerpt.value.trim() ? { evidence: [{ url: sourceUrl.value.trim(), excerpt: sourceExcerpt.value.trim() }] } : {}),
    };
    await browser.tabs.sendMessage(tabId, { type: 'show-findings', serviceUrl: backend, url: latest.url, findings: [] });
    const coverageNotes = new Set<string>();
    let checked = 0;
    for (const segmentsBatch of batches) {
      if (run !== activeAnalysis) return;
      status.value = `正在检查第 ${checked + 1}–${checked + segmentsBatch.length} 段，共 ${segments.length} 段…`;
      const result: (AnalysisResult & { error?: string }) = await browser.runtime.sendMessage({
        type: 'analyze', serviceUrl: backend, input: { sourceUrl: latest.url, segments: segmentsBatch, ...context },
      });
      if (run !== activeAnalysis) return;
      if (result.error) {
        status.value = `已检查 ${checked}/${segments.length} 段。${result.error}`;
        return;
      }
      checked += segmentsBatch.length;
      const existing = new Set(findings.value.map(item => item.segmentId + ':' + item.quote));
      findings.value = [...findings.value, ...result.findings.filter(item => !existing.has(item.segmentId + ':' + item.quote))];
      if (result.message) coverageNotes.add(result.message);
      await browser.tabs.sendMessage(tabId, { type: 'show-findings', serviceUrl: backend, url: latest.url, findings: findings.value });
    }
    if (run !== activeAnalysis) return;
    const omitted = latest.omittedCharacters ? `另有 ${latest.omittedCharacters} 字符超出单次文章上限，尚未检查。` : '';
    status.value = `已检查 ${checked} 段，找到 ${findings.value.length} 处有依据的版本提示。${omitted} ${[...coverageNotes].join(' ')}`.trim();
  } catch {
    if (run === activeAnalysis) status.value = '检查未完成，请重试。';
  } finally {
    if (run === activeAnalysis) busy.value = false;
  }
}

async function share(index: number, finding: Finding) {
  const current = page.value;
  const tabId = activeTabId.value;
  if (!current || tabId === undefined || sharing.value !== null) return;
  const run = activeAnalysis;
  const stillCurrent = () => run === activeAnalysis && page.value?.url === current.url && activeTabId.value === tabId;
  sharing.value = index;
  try {
    const result = await browser.runtime.sendMessage({
      type: 'share', serviceUrl: serviceUrl.value,
      correction: {
        sourceUrl: current.url, quote: finding.quote, summary: finding.summary,
        affectedVersions: finding.affectedVersions, suggestion: finding.suggestion,
        evidenceUrl: finding.evidenceUrl, verifiedEnvironment: environment.value.trim() || undefined,
      },
    });
    if (!stillCurrent()) return;
    if (result.error) { status.value = result.error; return; }
    shared.value = [...shared.value.filter(item => item.id !== result.correction.id), result.correction];
    status.value = '已共享这条勘误。';
    await browser.tabs.sendMessage(tabId, { type: 'refresh-corrections' });
    await refresh();
  } catch {
    if (stillCurrent()) {
      status.value = '共享请求未完成，请检查后端连接。';
    }
  } finally {
    if (stillCurrent()) sharing.value = null;
  }
}

async function withdraw(ids: string[]) {
  const current = page.value;
  const tabId = activeTabId.value;
  const backend = serviceUrl.value;
  const run = activeAnalysis;
  if (!current || tabId === undefined || busy.value || sharing.value !== null) return;
  const stillCurrent = () => run === activeAnalysis && page.value?.url === current.url
    && activeTabId.value === tabId && serviceUrl.value === backend;
  sharing.value = -1;
  try {
    for (const id of ids) {
      const result = await browser.runtime.sendMessage({ type: 'withdraw', serviceUrl: backend, id });
      if (result.error) throw new Error(result.error);
    }
    if (stillCurrent()) {
      selectedCorrection.value = null;
      status.value = '已撤回我的分享。';
    }
  } catch (error) {
    if (stillCurrent()) status.value = error instanceof Error ? error.message : '撤回未完成，请重试。';
  } finally {
    if (stillCurrent()) {
      await browser.tabs.sendMessage(tabId, { type: 'refresh-corrections' }).catch(() => {});
      await refresh().catch(() => { status.value = '请刷新文章确认最新共享状态。'; });
      if (stillCurrent()) sharing.value = null;
    }
  }
}

function onTabUpdated(tabId: number, change: { url?: string; status?: string }) {
  if ((tabId === activeTabId.value || activeTabId.value === undefined) && (change.url || change.status === 'complete')) void refresh();
}

const onTabActivated = () => { void refresh(); };

const onStorageChanged: Parameters<typeof browser.storage.onChanged.addListener>[0] = (changes, area) => {
  if (area === 'local' && changes[BACKEND_URL_KEY]) {
    refreshNumber++;
    activeAnalysis++;
    serviceUrl.value = '';
    busy.value = false;
    sharing.value = null;
    findings.value = [];
    shared.value = [];
    selectedCorrection.value = null;
    status.value = '服务地址已切换，请重新检查教程。';
    void refresh();
    return;
  }
  if (area !== 'session' || activeTabId.value === undefined || !page.value) return;
  const key = 'correction-' + activeTabId.value;
  const marker = changes[key]?.newValue as SelectedCorrection | undefined;
  if (marker?.correction && marker.url === page.value.url && marker.serviceUrl === serviceUrl.value) {
    showCorrection(marker.correction);
    void browser.storage.session.remove(key);
  }
};

watch(selectedCorrection, correction => {
  if (correction) window.scrollTo({ top: 0, behavior: 'smooth' });
});

onMounted(() => {
  browser.tabs.onUpdated.addListener(onTabUpdated);
  browser.tabs.onActivated.addListener(onTabActivated);
  browser.storage.onChanged.addListener(onStorageChanged);
  void refresh();
});

onUnmounted(() => {
  browser.tabs.onUpdated.removeListener(onTabUpdated);
  browser.tabs.onActivated.removeListener(onTabActivated);
  browser.storage.onChanged.removeListener(onStorageChanged);
});
</script>

<template>
  <header>
    <span class="brand" aria-hidden="true">回</span>
    <h1>旧答案回访</h1>
    <button class="link settings" type="button" @click="browser.runtime.openOptionsPage()">服务设置</button>
  </header>
  <main>
    <template v-if="page">
      <p class="page-title">{{ page.title }}</p>
      <button class="primary check" type="button" :disabled="busy || sharing !== null" @click="analyze(false)">检查这篇教程</button>
      <button v-if="busy" class="check" type="button" @click="stopAnalysis">停止检查</button>
      <div v-if="pageNeedsReload" class="notice" role="status">
        <p>插件暂时无法读取这篇知乎文章。刷新文章后可继续检查。</p>
        <button class="reload" type="button" :disabled="reloadingPage" @click="reloadPage">刷新文章</button>
      </div>
      <p v-if="connection" class="notice">{{ connection }}</p>
      <p v-if="status" class="notice" role="status">{{ status }}</p>

      <article v-if="selectedCorrection" class="card selected">
        <div class="row"><strong>{{ selectedCorrection.summary }}</strong><button type="button" class="link" @click="selectedCorrection = null">关闭</button></div>
        <p v-if="locationError" class="notice" role="status">{{ locationError }}</p>
        <blockquote>{{ selectedCorrection.quote }}</blockquote>
        <p class="versions">{{ selectedCorrection.affectedVersions }}</p>
        <pre>{{ selectedCorrection.suggestion }}</pre>
        <p v-if="selectedCorrection.verificationStatus" class="verification">{{ selectedCorrection.verificationStatus === 'reproduced' ? '已复现' : '读者确认有效' }}<template v-if="selectedCorrection.verifiedEnvironment"> · {{ selectedCorrection.verifiedEnvironment }}</template></p>
        <a v-if="safeLink(selectedCorrection.evidenceUrl)" :href="safeLink(selectedCorrection.evidenceUrl)" target="_blank" rel="noopener noreferrer">查看依据 ↗</a>
      </article>

      <details>
        <summary>我遇到了报错</summary>
        <label>报错信息<textarea v-model="errorReport" maxlength="2000" rows="3" placeholder="选中原文出错的那一步，再粘贴报错"></textarea></label>
        <button type="button" :disabled="busy || sharing !== null" @click="analyze(true)">诊断这一步</button>
      </details>
      <details>
        <summary>补充环境和版本依据（选填）</summary>
        <label>运行环境<input v-model="environment" maxlength="500" placeholder="例如 Python 3.10.11"></label>
        <label>官方依据链接<input v-model="sourceUrl" maxlength="500" placeholder="https://…"></label>
        <label>相关文档原文<textarea v-model="sourceExcerpt" maxlength="3000" rows="3"></textarea></label>
      </details>

      <section v-if="visibleFindings.length">
        <h2>本次检查</h2>
        <article v-for="{ item, index } in visibleFindings" :key="item.segmentId + ':' + index" class="card">
          <strong>{{ item.summary }}</strong>
          <blockquote>{{ item.quote }}</blockquote>
          <p class="versions">{{ item.affectedVersions }}</p>
          <pre>{{ item.suggestion }}</pre>
          <a v-if="safeLink(item.evidenceUrl)" :href="safeLink(item.evidenceUrl)" target="_blank" rel="noopener noreferrer">查看依据 ↗</a>
          <button class="share" type="button" :disabled="busy || sharing !== null || sharedFindings.has(index)" @click="share(index, item)">{{ sharedFindings.has(index) ? '已共享' : sharing === index ? '正在共享…' : '对我有效，分享给其他读者' }}</button>
        </article>
      </section>
      <section v-if="shared.length">
        <h2>已有勘误</h2>
        <article v-for="group in sharedGroups" :key="correctionKey(group.correction)" class="card">
          <button type="button" class="item link" @click="selectSharedCorrection(group.correction)">
            <strong>{{ group.correction.summary }}</strong>
            <span>{{ group.correction.affectedVersions }}</span>
          </button>
          <button v-if="group.withdrawIds.length" type="button" class="share" :disabled="busy || sharing !== null" @click="withdraw(group.withdrawIds)">撤回我的分享</button>
        </article>
      </section>
    </template>
    <p v-else class="notice">打开一篇知乎专栏文章或具体回答，再检查教程。</p>
  </main>
</template>

<style>
:root { font: 14px/1.55 Inter, "Microsoft YaHei", sans-serif; color: #17253b; background: #f4f7fb; }
* { box-sizing: border-box; }
body { margin: 0; }
header { display: flex; align-items: center; gap: 12px; background: #fff; padding: 19px 20px; border-bottom: 1px solid #e0e7f1; }
.brand { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 10px; background: #2464e9; color: white; font-size: 21px; font-weight: 700; }
h1, h2, p { margin: 0; }
h1 { font-size: 18px; }
h2 { font-size: 14px; margin: 19px 0 9px; }
main { padding: 16px 18px 24px; }
.page-title { margin-bottom: 13px; font-weight: 600; overflow-wrap: anywhere; }
button, input, textarea { font: inherit; }
button { padding: 7px 11px; border: 1px solid #dce5f1; border-radius: 7px; color: #234f91; background: white; cursor: pointer; }
button:hover { background: #e9f2ff; }
button:disabled { opacity: .6; cursor: default; }
button:focus-visible, a:focus-visible, input:focus-visible, textarea:focus-visible { outline: 2px solid #2464e9; outline-offset: 2px; }
.primary { background: #2464e9; border-color: #2464e9; color: white; font-weight: 600; }
.primary:hover { background: #1954cf; }
.check { width: 100%; margin-bottom: 11px; }
.notice { background: #e8effa; color: #445672; padding: 10px 12px; border-radius: 7px; margin-bottom: 11px; }
.reload { margin-top: 8px; }
details, .card { background: #fff; border: 1px solid #e0e7f1; border-radius: 9px; padding: 12px; margin-bottom: 10px; overflow-wrap: anywhere; }
details summary { cursor: pointer; font-weight: 500; }
label { display: block; margin: 10px 0; color: #465971; }
input, textarea { display: block; width: 100%; padding: 7px; margin-top: 4px; border: 1px solid #dce5f1; border-radius: 5px; color: #17253b; }
textarea { resize: vertical; }
blockquote { margin: 8px 0; padding: 6px 8px; border-left: 2px solid #8babed; background: #f1f6fe; color: #445672; white-space: pre-wrap; }
.versions, .verification { color: #4d6080; font-size: 12px; margin: 7px 0; }
pre { white-space: pre-wrap; font: inherit; margin: 8px 0; }
a { color: #1c57ca; font-size: 12px; }
.row { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.link { padding: 0; border: 0; white-space: nowrap; }
.settings { margin-left: auto; font-size: 12px; }
.selected { border-color: #9fbaf0; }
.share { display: block; margin-top: 10px; }
.item { display: grid; gap: 5px; width: 100%; text-align: left; white-space: normal; }
.item span { color: #4d6080; font-size: 12px; }
</style>
