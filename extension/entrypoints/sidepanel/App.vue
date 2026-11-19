<script setup lang="ts">
import { browser } from 'wxt/browser';
import { computed, nextTick, watch } from 'vue';
import { safeLink } from '../../src/sidepanel/safe-link';
import { usePageSession } from '../../src/sidepanel/use-page-session';
import { useDiagnosis } from '../../src/sidepanel/use-diagnosis';
import { useCorrections } from '../../src/sidepanel/use-corrections';
import { useConfirmations } from '../../src/sidepanel/use-confirmations';
import { findingCards } from '../../src/sidepanel/finding-groups';
import type { FactCheck, Finding } from '../../src/types';

const session = usePageSession();
const {
  page, serviceUrl, findings, unverifiedVersionFindings, factChecks, selectedFactId, status, checkStatus, pageNeedsReload, reloadingPage, busy, pageLabel,
  refresh, readCheck, analyze, stopAnalysis, reloadPage,
} = session;
const {
  diagnosisQuote, problemDescription, diagnosis, diagnosisStatus, diagnosing, environment, sourceUrl, sourceExcerpt,
  useSelectedText, diagnose,
} = useDiagnosis(session);
const {
  shared, selectedCorrection, locationError, unlocatedFinding, connection, sharing, sharedGroups, sharedFindings, visibleFindings, visibleFindingCards,
  selectSharedCorrection, locateFinding, share, withdraw,
} = useCorrections(session, browser, false);
const confirmationCards = computed(() => findingCards(session.findings.value, session.groups.value));
const factSections = computed(() => [
  { verdict: 'contradicted', title: '与来源不符的说法', items: factChecks.value.filter(item => item.verdict === 'contradicted') },
  { verdict: 'unverified', title: '暂无法核实的说法', items: factChecks.value.filter(item => item.verdict === 'unverified') },
].filter(section => section.items.length));
const { confirmations, confirming, confirmationStatus, confirmationErrors, refreshConfirmations, toggleConfirmation } = useConfirmations(session);

function onFindingCardClick(finding: Finding) {
  if (window.getSelection()?.isCollapsed !== false) void locateFinding(finding);
}

function factLocationFailed(fact: FactCheck) {
  return fact.occurrences.some(item => unlocatedFinding.value === item);
}

function factEvidenceQuotes(fact: FactCheck) {
  if (fact.evidenceQuotes?.length) return [...new Set(fact.evidenceQuotes)];
  return fact.evidenceQuote ? [fact.evidenceQuote] : [];
}

watch(selectedFactId, async id => {
  if (!id) return;
  await nextTick();
  const card = document.getElementById('fact-' + id);
  const group = card?.closest<HTMLDetailsElement>('details.fact-group');
  if (group) group.open = true;
  card?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  selectedFactId.value = '';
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
      <div class="page-title">
        <span class="field-label">{{ pageLabel }}</span>
        <p v-if="page.title">{{ page.title }}</p>
      </div>
      <button v-if="busy" class="check" type="button" @click="stopAnalysis">停止检查</button>
      <button v-else class="primary check" type="button" :disabled="confirming !== null" @click="analyze">核查内容</button>
      <div v-if="pageNeedsReload" class="notice" role="status">
        <p>请刷新知乎页面，重新读取正文。</p>
        <button class="reload" type="button" :disabled="reloadingPage" @click="reloadPage">刷新文章</button>
      </div>
      <p v-if="connection && connection !== checkStatus && connection !== status" class="notice">{{ connection }}</p>
      <p v-if="checkStatus" class="notice" role="status">{{ checkStatus }}</p>
      <p v-if="status" class="notice" role="status">{{ status }}</p>
      <p v-if="confirmationStatus" class="notice" role="status">{{ confirmationStatus }} <button class="link" type="button" @click="refreshConfirmations">重试</button></p>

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
        <summary>我遇到了问题</summary>
        <p v-if="!diagnosisQuote && !diagnosisStatus" class="diagnosis-hint">先在知乎正文选中有疑问的段落或代码。</p>
        <button type="button" :disabled="diagnosing" @click="useSelectedText">读取选中原文</button>
        <template v-if="diagnosisQuote">
          <p class="field-label quote-label">选中的原文</p>
          <blockquote aria-label="选中的原文">{{ diagnosisQuote }}</blockquote>
          <label>问题描述<textarea v-model="problemDescription" :disabled="diagnosing" maxlength="2000" rows="3" placeholder="例如：这行代码还能用吗？也可以粘贴报错。"></textarea></label>
          <details class="diagnosis-options">
            <summary>补充运行环境或参考资料（选填）</summary>
            <label>运行环境<input v-model="environment" :disabled="diagnosing" maxlength="500" placeholder="例如 Python 3.10.11"></label>
            <label>参考文档链接<input v-model="sourceUrl" :disabled="diagnosing" maxlength="500" placeholder="https://…"></label>
            <label>文档中的相关内容<textarea v-model="sourceExcerpt" :disabled="diagnosing" maxlength="3000" rows="3"></textarea></label>
          </details>
          <button type="button" :disabled="diagnosing" @click="diagnose">{{ diagnosing ? '正在判断…' : '判断问题' }}</button>
        </template>
        <p v-if="diagnosisStatus" class="diagnosis-hint" role="status">{{ diagnosisStatus }}</p>
        <div v-if="diagnosis" class="diagnosis-result" role="status">
          <template v-if="diagnosis.needsMoreInfo">
            <strong>需要补充信息</strong>
            <pre>{{ diagnosis.fix }}</pre>
          </template>
          <template v-else>
            <strong>{{ diagnosis.outcome === 'issue' ? '发现问题' : diagnosis.outcome === 'no_issue' ? '未发现问题' : '判断结果' }}</strong>
            <pre>{{ diagnosis.cause }}</pre>
            <template v-if="diagnosis.outcome !== 'no_issue'">
              <strong>怎么解决</strong>
              <pre>{{ diagnosis.fix }}</pre>
            </template>
          </template>
        </div>
      </details>

      <component :is="section.verdict === 'contradicted' ? 'section' : 'details'"
        v-for="section in factSections" :key="section.verdict" class="fact-group">
        <h2 v-if="section.verdict === 'contradicted'">{{ section.title }}</h2>
        <summary v-else>{{ section.title }}（{{ section.items.length }}）</summary>
        <article v-for="fact in section.items" :id="'fact-' + fact.id" :key="fact.id"
          class="card fact-card" :class="{ 'fact-problem': fact.verdict === 'contradicted' }">
          <strong>{{ fact.statement }}</strong>
          <p class="fact-explanation">{{ fact.explanation }}</p>
          <blockquote v-for="quote in factEvidenceQuotes(fact)" :key="quote">{{ quote }}</blockquote>
          <a v-if="safeLink(fact.evidenceUrl ?? '')" :href="safeLink(fact.evidenceUrl ?? '')"
            target="_blank" rel="noopener noreferrer">查看参考来源 ↗</a>
          <div class="fact-locations">
            <button v-for="(occurrence, index) in fact.occurrences"
              :key="occurrence.segmentId + occurrence.quote" class="link member-location" type="button"
              @click="locateFinding(occurrence)">
              {{ fact.occurrences.length > 1 ? '定位原文 ' + (index + 1) : '定位原文' }}
            </button>
          </div>
          <p v-if="factLocationFailed(fact)" class="notice finding-location-error" role="status">暂时无法定位原文。请展开正文或刷新后重试。</p>
        </article>
      </component>

      <details v-if="unverifiedVersionFindings.length" class="fact-group">
        <summary>暂无法核实的版本内容（{{ unverifiedVersionFindings.length }}）</summary>
        <article v-for="item in unverifiedVersionFindings" :key="item.id ?? item.segmentId + item.quote" class="card fact-card">
          <blockquote>{{ item.quote }}</blockquote>
          <button class="link member-location" type="button" @click="locateFinding(item)">定位原文</button>
          <p v-if="unlocatedFinding === item" class="notice finding-location-error" role="status">暂时无法定位原文。请展开正文或刷新后重试。</p>
        </article>
      </details>

      <section v-if="confirmationCards.length">
        <h2>版本提醒</h2>
        <article v-for="card in confirmationCards" :key="card.id"
          class="card finding-card" @click="onFindingCardClick(card.members[0]!.item)">
          <button class="item link finding-title" type="button" :aria-label="'定位原文：' + card.summary"
            title="定位原文" @click.stop="locateFinding(card.members[0]!.item)"><strong>{{ card.summary }}</strong></button>
          <p class="versions">受影响版本 · {{ card.affectedVersions }}</p>
          <div v-if="confirmations[card.id]" class="confirmation" @click.stop>
            <button type="button" :aria-pressed="confirmations[card.id]!.confirmed"
              :title="confirmations[card.id]!.confirmed ? '点击撤回确认' : '确认此问题适用于上述版本'"
              :disabled="busy || confirming !== null" @click.stop="toggleConfirmation(card.id)">
              {{ confirming === card.id ? '正在保存…' : confirmations[card.id]!.confirmed ? '已确认' : '确认此问题' }}
            </button>
            <span>{{ confirmations[card.id]!.count }} 次读者确认</span>
          </div>
          <p v-if="confirmationErrors[card.id]" class="notice" role="status">{{ confirmationErrors[card.id] }}</p>
          <template v-if="card.grouped && card.suggestion">
            <p class="field-label">修改建议</p>
            <pre class="group-suggestion">{{ card.suggestion }}</pre>
          </template>
          <div v-if="card.grouped && card.evidenceLinks?.length" class="group-sources">
            <a v-for="(link, index) in card.evidenceLinks" :key="link" :href="link"
              target="_blank" rel="noopener noreferrer" @click.stop>参考来源{{ card.evidenceLinks.length > 1 ? ` ${index + 1}` : '' }} ↗</a>
          </div>
          <p v-if="card.grouped && card.members.some(({ item }) => unlocatedFinding === item)"
            class="notice finding-location-error" role="status">暂时无法定位原文。请展开正文或刷新后重试。</p>
          <component :is="card.grouped ? 'details' : 'div'" :class="{ 'finding-locations': card.grouped }"
            @click.stop>
            <summary v-if="card.grouped">查看 {{ card.members.length }} 处原文{{ card.suggestion ? '' : '与改法' }}</summary>
            <div v-for="({ item, index }, position) in card.members" :key="item.id ?? index"
              class="finding-member" @click.stop="onFindingCardClick(item)">
              <button v-if="card.grouped" class="link member-location" type="button"
                @click.stop="locateFinding(item)">定位原文 {{ position + 1 }}</button>
              <blockquote>{{ item.quote }}</blockquote>
              <template v-if="!card.suggestion">
                <p class="field-label">修改建议</p>
                <pre>{{ item.suggestion }}</pre>
              </template>
              <p v-if="!card.grouped && unlocatedFinding === item" class="notice finding-location-error" role="status">暂时无法定位原文。请展开正文或刷新后重试。</p>
              <a v-if="!card.grouped && safeLink(item.evidenceUrl)" :href="safeLink(item.evidenceUrl)" target="_blank" rel="noopener noreferrer" @click.stop>查看参考来源 ↗</a>
            </div>
          </component>
        </article>
      </section>
    </template>
    <p v-else class="notice">打开一篇知乎专栏文章或具体回答，再核查内容。</p>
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
.confirmation { display: flex; align-items: center; gap: 9px; margin: 8px 0; color: #4d6080; font-size: 12px; }
.item { display: grid; gap: 5px; width: 100%; text-align: left; white-space: normal; }
.item span { color: #4d6080; font-size: 12px; }
.finding-card { cursor: pointer; }
.finding-card:hover, .finding-card:focus-within { border-color: #9fbaf0; }
.finding-title { color: inherit; background: transparent; }
.finding-title:hover { color: #1c57ca; background: transparent; }
.finding-location-error { margin-top: 8px; }
.group-sources { display: flex; gap: 12px; flex-wrap: wrap; }
.finding-locations { border: 0; border-top: 1px solid #e0e7f1; border-radius: 0; margin: 10px 0 0; padding: 9px 0 0; cursor: default; }
.finding-locations > summary { color: #234f91; font-size: 12px; }
.finding-locations[open] > summary { margin-bottom: 10px; }
.finding-member + .finding-member { border-top: 1px solid #e0e7f1; margin-top: 12px; padding-top: 12px; }
.member-location { font-size: 12px; }
.fact-explanation { margin: 8px 0; white-space: pre-wrap; }
.fact-problem { border-color: #b8c9e8; }
.fact-locations { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 10px; }
.fact-group > summary { margin-bottom: 0; }
.fact-group[open] > summary { margin-bottom: 12px; }
.fact-group > .fact-card:last-child { margin-bottom: 0; }
</style>
