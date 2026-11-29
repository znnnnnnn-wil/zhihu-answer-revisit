<script setup lang="ts">
import { computed } from 'vue';
import { browser } from 'wxt/browser';
import AuthorComment from './AuthorComment.vue';
import DemoSetup from './DemoSetup.vue';
import { formatAuthorComment } from '../../src/sidepanel/author-comment';
import { findingCards as buildFindingCards } from '../../src/sidepanel/finding-groups';
import { safeLink } from '../../src/sidepanel/safe-link';
import { usePageSession } from '../../src/sidepanel/use-page-session';
import { useDiagnosis } from '../../src/sidepanel/use-diagnosis';
import { useCorrections } from '../../src/sidepanel/use-corrections';
import { useConfirmations } from '../../src/sidepanel/use-confirmations';
import type { Finding } from '../../src/types';

const session = usePageSession();
const {
  page, findings, groups, status, checkStatus, pageNeedsReload, reloadingPage, busy, pageLabel,
  refresh, readCheck, analyze, stopAnalysis, reloadPage,
} = session;
const {
  diagnosisQuote, problemDescription, diagnosis, diagnosisStatus, diagnosing, environment, sourceUrl, sourceExcerpt,
  useSelectedText, diagnose,
} = useDiagnosis(session);
const {
  selectedCorrection, locationError, unlocatedFinding, locateFinding,
} = useCorrections(session, browser, false);
const {
  confirmations, confirming, confirmationStatus, confirmationErrors, refreshConfirmations, toggleConfirmation,
} = useConfirmations(session);
const findingCards = computed(() => buildFindingCards(findings.value, groups.value).map(card => ({
  ...card, item: card.members[0]!.item, targetId: card.id, commentDraft: formatAuthorComment(card),
})));
const correctionComment = computed(() => {
  const item = selectedCorrection.value;
  return item ? formatAuthorComment({
    summary: item.summary, affectedVersions: item.affectedVersions, members: [{ item }],
  }) : '';
});

function onFindingCardClick(finding: Finding) {
  if (window.getSelection()?.isCollapsed !== false) void locateFinding(finding);
}
</script>

<template>
  <DemoSetup>
    <template #header="{ sampleUrl }">
      <header>
        <img class="brand" src="/icons/128.png" alt="">
        <h1>旧答案回访</h1>
        <div class="header-actions">
          <a v-if="sampleUrl" class="sample-link" :href="sampleUrl" target="_blank" rel="noopener noreferrer">示例文章</a>
          <button class="link settings" type="button" @click="browser.runtime.openOptionsPage()">服务设置</button>
        </div>
      </header>
    </template>
    <template #default="{ sampleUrl }">
      <div v-if="page" class="page-title">
        <span class="field-label">{{ pageLabel }}</span>
        <p v-if="page.title">{{ page.title }}</p>
      </div>
      <button v-if="page && busy" class="check" type="button" @click="stopAnalysis">停止检查</button>
      <button v-else-if="page || sampleUrl" class="primary check" type="button" :disabled="!page" @click="analyze">检查文章错误</button>
      <template v-if="page">
        <div v-if="pageNeedsReload" class="notice" role="status">
          <p>请刷新知乎页面，重新读取正文。</p>
          <button class="reload" type="button" :disabled="reloadingPage" @click="reloadPage">刷新文章</button>
        </div>
        <p v-if="checkStatus" class="notice" role="status">{{ checkStatus }}</p>
        <p v-if="status" class="notice" role="status">{{ status }}</p>

        <article v-if="selectedCorrection" class="card selected">
          <div class="row"><strong>{{ selectedCorrection.summary }}</strong><button type="button" class="link" @click="selectedCorrection = null">关闭</button></div>
          <p v-if="locationError" class="notice" role="status">{{ locationError }}</p>
          <blockquote>{{ selectedCorrection.quote }}</blockquote>
          <p class="versions">受影响版本 · {{ selectedCorrection.affectedVersions }}</p>
          <p class="field-label">修改建议</p>
          <pre>{{ selectedCorrection.suggestion }}</pre>
          <a v-if="safeLink(selectedCorrection.evidenceUrl)" :href="safeLink(selectedCorrection.evidenceUrl)" target="_blank" rel="noopener noreferrer">查看参考来源 ↗</a>
          <AuthorComment :key="selectedCorrection.id" :draft="correctionComment" />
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

        <section v-if="findingCards.length">
          <h2>错误提醒</h2>
          <div v-if="confirmationStatus" class="notice" role="status">
            <p>{{ confirmationStatus }}</p>
            <button class="reload" type="button" @click="refreshConfirmations">重试读取确认</button>
          </div>
          <article v-for="{ item, targetId, grouped, members, suggestion, summary, affectedVersions, commentDraft } in findingCards"
            :key="grouped ? targetId : item.id ?? targetId"
            class="card finding-card" @click="onFindingCardClick(item)">
            <button class="item link finding-title" type="button" :aria-label="'定位原文：' + summary"
              title="定位原文" @click.stop="locateFinding(item)"><strong>{{ summary }}</strong></button>
            <p class="versions">受影响版本 · {{ affectedVersions }}</p>
            <div v-if="grouped" class="finding-locations">
              <button v-for="(member, index) in members" :key="member.index" type="button"
                @click.stop="locateFinding(member.item)">定位第 {{ index + 1 }} 处</button>
            </div>
            <blockquote v-else>{{ item.quote }}</blockquote>
            <p class="field-label">修改建议</p>
            <pre v-if="suggestion || !grouped">{{ suggestion || item.suggestion }}</pre>
            <template v-else>
              <div v-for="(member, index) in members" :key="member.index">
                <p class="field-label">第 {{ index + 1 }} 处</p>
                <pre>{{ member.item.suggestion }}</pre>
              </div>
            </template>
            <p v-if="members.some(member => unlocatedFinding === member.item)" class="notice finding-location-error" role="status">暂时无法定位原文。请展开正文或刷新后重试。</p>
            <template v-if="item.evidenceQuote">
              <p class="field-label">来源摘录</p>
              <blockquote>{{ item.evidenceQuote }}</blockquote>
            </template>
            <a v-if="safeLink(item.evidenceUrl)" :href="safeLink(item.evidenceUrl)" target="_blank" rel="noopener noreferrer" @click.stop>查看参考来源 ↗</a>
            <div v-if="confirmations[targetId]" class="reader-confirmation">
              <div class="row">
                <span class="field-label">{{ confirmations[targetId].count }} 次读者确认</span>
                <button type="button" :aria-pressed="confirmations[targetId].confirmed" :disabled="confirming !== null"
                  @click.stop="toggleConfirmation(targetId)">{{ confirming === targetId ? '正在保存…' : confirmations[targetId].confirmed ? '已确认，撤回' : '我也遇到了' }}</button>
              </div>
              <p v-if="confirmationErrors[targetId]" class="field-label" role="status">{{ confirmationErrors[targetId] }}</p>
            </div>
            <AuthorComment :draft="commentDraft" />
          </article>
        </section>
      </template>
      <p v-else class="notice">打开一篇知乎专栏文章或具体回答后即可检查。</p>
    </template>
  </DemoSetup>
</template>

<style>
:root { font: 14px/1.55 Inter, "Microsoft YaHei", sans-serif; color: #17253b; background: #f4f7fb; }
* { box-sizing: border-box; }
body { margin: 0; }
header { display: flex; align-items: center; gap: 12px; background: #fff; padding: 19px 20px; border-bottom: 1px solid #e0e7f1; }
.brand { width: 34px; height: 34px; flex-shrink: 0; }
h1, h2, p { margin: 0; }
h1 { min-width: 0; font-size: 18px; }
h2 { font-size: 14px; margin: 19px 0 9px; }
main { padding: 16px 18px 24px; }
.header-actions { display: flex; align-items: center; flex-shrink: 0; gap: 10px; margin-left: auto; }
.page-title { margin-bottom: 9px; font-weight: 600; overflow-wrap: anywhere; }
.sample-link { padding: 4px 9px; border: 1px solid #dce5f1; border-radius: 7px; background: white; font-size: 12px; font-weight: 500; text-decoration: none; white-space: nowrap; }
.sample-link:hover { background: #e9f2ff; }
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
.settings { font-size: 12px; }
.selected { border-color: #9fbaf0; }
.item { display: grid; gap: 5px; width: 100%; text-align: left; white-space: normal; }
.reader-confirmation { border-top: 1px solid #e0e7f1; margin-top: 10px; padding-top: 8px; }
.reader-confirmation .row { align-items: center; flex-wrap: wrap; gap: 6px; }
.reader-confirmation button { font-size: 12px; }
.reader-confirmation p { margin-top: 6px; }
.finding-card { cursor: pointer; }
.finding-card:hover, .finding-card:focus-within { border-color: #9fbaf0; }
.finding-title { color: inherit; background: transparent; }
.finding-title:hover { color: #1c57ca; background: transparent; }
.finding-locations { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.finding-locations button { font-size: 12px; }
.finding-location-error { margin-top: 8px; }
@media (max-width: 340px) {
  header { gap: 8px; padding-inline: 14px; }
  .header-actions { gap: 8px; }
}
</style>
