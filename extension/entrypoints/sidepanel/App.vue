<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { browser } from 'wxt/browser';
import { usePageSession } from '../../src/sidepanel/use-page-session';
import { correctionKey, groupCorrections } from '../../src/corrections';
import type { DiagnosisResult, Finding, SelectedCorrection, SharedCorrection } from '../../src/protocol';

const session = usePageSession();
const { page, activeTabId, serviceUrl, findings, status, checkStatus, pageNeedsReload, reloadingPage,
  busy, pageLabel, refresh, readCheck, analyze, stopAnalysis, reloadPage } = session;
const shared = ref<SharedCorrection[]>([]);
const selectedCorrection = ref<SharedCorrection | null>(null);
const locationError = ref('');
const diagnosisQuote = ref('');
const errorReport = ref('');
const diagnosis = ref<DiagnosisResult | null>(null);
const diagnosisStatus = ref('');
const diagnosing = ref(false);
const environment = ref('');
const sourceUrl = ref('');
const sourceExcerpt = ref('');
const connection = ref('');
const sharing = ref<number | null>(null);
const sharedGroups = computed(() => groupCorrections(shared.value));
const sharedFindings = computed(() => new Set(findings.value.flatMap((item, index) => ownedIds(item).length ? [index] : [])));
const visibleFindings = computed(() => findings.value.map((item, index) => ({ item, index }))
  .filter(({ index }) => !sharedFindings.value.has(index)));
let locationRequest = 0;
let diagnosisRun = 0;

function resetDiagnosis() {
  diagnosisRun++;
  diagnosisQuote.value = '';
  errorReport.value = '';
  diagnosis.value = null;
  diagnosisStatus.value = '';
  diagnosing.value = false;
  environment.value = '';
  sourceUrl.value = '';
  sourceExcerpt.value = '';
}

async function useSelectedText() {
  const tabId = activeTabId.value;
  const url = page.value?.url;
  if (tabId === undefined || !url || diagnosing.value) return;
  const run = ++diagnosisRun;
  const selected = await browser.tabs.sendMessage(tabId, { type: 'diagnosis-selection', url }).catch(() => null);
  if (run !== diagnosisRun) return;
  pageNeedsReload.value = !selected;
  if (!selected?.quote) {
    diagnosisQuote.value = '';
    diagnosis.value = null;
    diagnosisStatus.value = selected
      ? '没读到选中的内容。请回到知乎正文重新选择一小段文字或代码。'
      : '请刷新知乎页面，然后重新选择原文。';
    return;
  }
  if (diagnosisQuote.value !== selected.quote) {
    diagnosisQuote.value = selected.quote;
    errorReport.value = '';
    diagnosis.value = null;
  }
  diagnosisStatus.value = '';
}

async function diagnose() {
  const articleUrl = page.value?.url;
  const quote = diagnosisQuote.value;
  if (!articleUrl || !quote || diagnosing.value) return;
  const error = errorReport.value.trim();
  if (!error) {
    diagnosisStatus.value = '请先粘贴遇到的报错。';
    return;
  }
  const referenceUrl = sourceUrl.value.trim();
  if (referenceUrl && !safeLink(referenceUrl)) {
    diagnosisStatus.value = '参考文档链接需要以 http:// 或 https:// 开头，也可以留空。';
    return;
  }
  const run = ++diagnosisRun;
  diagnosing.value = true;
  diagnosis.value = null;
  diagnosisStatus.value = '正在分析报错…';
  try {
    const result = await browser.runtime.sendMessage({ type: 'diagnose', serviceUrl: serviceUrl.value, input: {
      sourceUrl: articleUrl, quote, errorReport: error,
      ...(environment.value.trim() ? { targetEnvironment: environment.value.trim() } : {}),
      ...(referenceUrl ? { referenceUrl } : {}),
      ...(sourceExcerpt.value.trim() ? { referenceExcerpt: sourceExcerpt.value.trim() } : {}),
    } }) as (DiagnosisResult & { error?: string }) | undefined;
    if (run !== diagnosisRun) return;
    if (result?.error || !result?.cause || !result.fix) {
      diagnosisStatus.value = result?.error || '没有收到诊断结果，请重试。';
      return;
    }
    diagnosis.value = result;
    diagnosisStatus.value = '';
  } catch {
    if (run === diagnosisRun) diagnosisStatus.value = '诊断请求未完成，请检查服务连接后重试。';
  } finally {
    if (run === diagnosisRun) diagnosing.value = false;
  }
}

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

async function loadSelected(tabId: number, url: string, stillCurrent: () => boolean) {
  const key = 'correction-' + tabId;
  const result = await browser.storage.session.get(key);
  if (!stillCurrent()) return;
  const marker = result[key] as SelectedCorrection | undefined;
  if (marker?.url === url && marker.serviceUrl === serviceUrl.value && Date.now() - marker.timestamp < 30_000) {
    showCorrection(marker.correction);
    await browser.storage.session.remove(key);
  }
}

async function share(index: number, finding: Finding) {
  const current = page.value;
  const tabId = activeTabId.value;
  if (!current || tabId === undefined || sharing.value !== null) return;
  const snapshot = session.capture();
  if (!snapshot) return;
  const stillCurrent = () => session.isAnalysisCurrent(snapshot);
  sharing.value = index;
  try {
    const result = await browser.runtime.sendMessage({
      type: 'share', serviceUrl: serviceUrl.value,
      correction: {
        sourceUrl: current.url, quote: finding.quote, summary: finding.summary,
        affectedVersions: finding.affectedVersions, suggestion: finding.suggestion,
        evidenceUrl: finding.evidenceUrl,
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
  const snapshot = session.capture();
  if (!snapshot || !current || tabId === undefined || busy.value || sharing.value !== null) return;
  const stillCurrent = () => session.isAnalysisCurrent(snapshot);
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

const onStorageChanged: Parameters<typeof browser.storage.onChanged.addListener>[0] = (changes, area) => {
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

session.onReset(() => {
  resetDiagnosis();
  shared.value = [];
  selectedCorrection.value = null;
  connection.value = '';
  sharing.value = null;
});
session.onAnalysisStart(() => { selectedCorrection.value = null; });
session.onPageLoaded(async (snapshot, stillCurrent) => {
  if (pageNeedsReload.value) {
    shared.value = [];
    connection.value = '';
    return;
  }
  const { tabId, url } = snapshot;
  const result = await browser.runtime.sendMessage({ type: 'corrections', url });
  if (!stillCurrent()) return;
  try {
    const matching = await browser.tabs.sendMessage(tabId, {
      type: 'filter-corrections', corrections: result?.corrections ?? [],
    });
    if (!stillCurrent()) return;
    shared.value = matching ?? [];
  } catch {
    if (!stillCurrent()) return;
    shared.value = [];
  }
  connection.value = result?.error ?? '';
  await loadSelected(tabId, url, stillCurrent);
});
onMounted(() => browser.storage.onChanged.addListener(onStorageChanged));
onUnmounted(() => browser.storage.onChanged.removeListener(onStorageChanged));
</script>

<template>
  <header>
    <span class="brand" aria-hidden="true">回</span>
    <h1>旧答案回访</h1>
    <button class="link settings" type="button" @click="browser.runtime.openOptionsPage()">服务设置</button>
  </header>
  <main>
    <template v-if="page">
      <div class="page-title">
        <span class="field-label">{{ pageLabel }}</span>
        <p v-if="page.title">{{ page.title }}</p>
      </div>
      <button v-if="busy" class="check" type="button" @click="stopAnalysis">停止检查</button>
      <button v-else class="primary check" type="button" :disabled="sharing !== null" @click="analyze">检查版本变化</button>
      <div v-if="pageNeedsReload" class="notice" role="status">
        <p>请刷新知乎页面，重新读取正文。</p>
        <button class="reload" type="button" :disabled="reloadingPage" @click="reloadPage">刷新文章</button>
      </div>
      <p v-if="connection && connection !== checkStatus && connection !== status" class="notice">{{ connection }}</p>
      <p v-if="checkStatus" class="notice" role="status">{{ checkStatus }}</p>
      <p v-if="status" class="notice" role="status">{{ status }}</p>

      <article v-if="selectedCorrection" class="card selected">
        <div class="row"><strong>{{ selectedCorrection.summary }}</strong><button type="button" class="link" @click="selectedCorrection = null">关闭</button></div>
        <p v-if="locationError" class="notice" role="status">{{ locationError }}</p>
        <blockquote>{{ selectedCorrection.quote }}</blockquote>
        <p class="versions">受影响版本 · {{ selectedCorrection.affectedVersions }}</p>
        <p class="field-label">修改建议</p>
        <pre>{{ selectedCorrection.suggestion }}</pre>
        <p v-if="selectedCorrection.verificationStatus" class="verification">{{ selectedCorrection.verificationStatus === 'reproduced' ? '已复现' : '读者确认有效' }}<template v-if="selectedCorrection.verifiedEnvironment"> · {{ selectedCorrection.verifiedEnvironment }}</template></p>
        <a v-if="safeLink(selectedCorrection.evidenceUrl)" :href="safeLink(selectedCorrection.evidenceUrl)" target="_blank" rel="noopener noreferrer">查看参考来源 ↗</a>
      </article>

      <details>
        <summary>我遇到了报错</summary>
        <p v-if="!diagnosisQuote && !diagnosisStatus" class="diagnosis-hint">先在知乎正文选中出错的文字或代码。</p>
        <button type="button" :disabled="diagnosing" @click="useSelectedText">读取选中原文</button>
        <template v-if="diagnosisQuote">
          <p class="field-label quote-label">选中的原文</p>
          <blockquote aria-label="选中的原文">{{ diagnosisQuote }}</blockquote>
          <label>报错信息<textarea v-model="errorReport" :disabled="diagnosing" maxlength="2000" rows="3" placeholder="粘贴运行时看到的报错"></textarea></label>
          <details class="diagnosis-options">
            <summary>补充运行环境或参考资料（选填）</summary>
            <label>运行环境<input v-model="environment" :disabled="diagnosing" maxlength="500" placeholder="例如 Python 3.10.11"></label>
            <label>参考文档链接<input v-model="sourceUrl" :disabled="diagnosing" maxlength="500" placeholder="https://…"></label>
            <label>文档中的相关内容<textarea v-model="sourceExcerpt" :disabled="diagnosing" maxlength="3000" rows="3"></textarea></label>
          </details>
          <button type="button" :disabled="diagnosing" @click="diagnose">{{ diagnosing ? '正在诊断…' : '诊断这一步' }}</button>
        </template>
        <p v-if="diagnosisStatus" class="diagnosis-hint" role="status">{{ diagnosisStatus }}</p>
        <div v-if="diagnosis" class="diagnosis-result" role="status">
          <p class="verification">{{ diagnosis.needsMoreInfo ? '需要补充信息' : 'AI 诊断建议 · 待验证' }}</p>
          <strong>报错原因</strong>
          <pre>{{ diagnosis.cause }}</pre>
          <strong>{{ diagnosis.needsMoreInfo ? '下一步排查' : '修复方法' }}</strong>
          <pre>{{ diagnosis.fix }}</pre>
        </div>
      </details>

      <section v-if="visibleFindings.length">
        <h2>版本提醒</h2>
        <article v-for="{ item, index } in visibleFindings" :key="item.segmentId + ':' + index" class="card">
          <strong>{{ item.summary }}</strong>
          <blockquote>{{ item.quote }}</blockquote>
          <p class="versions">受影响版本 · {{ item.affectedVersions }}</p>
          <p class="field-label">修改建议</p>
          <pre>{{ item.suggestion }}</pre>
          <a v-if="safeLink(item.evidenceUrl)" :href="safeLink(item.evidenceUrl)" target="_blank" rel="noopener noreferrer">查看参考来源 ↗</a>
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
.field-label { color: #4d6080; font-size: 12px; font-weight: 500; }
.page-title p { margin-top: 3px; }
.quote-label { margin-top: 8px; }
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
.diagnosis-hint { margin: 8px 0; color: #445672; }
.diagnosis-result { margin-top: 12px; padding: 10px 12px; border-radius: 7px; background: #f1f6fe; }
.diagnosis-options { padding: 8px 0; border: 0; border-radius: 0; }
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
