import { ref } from 'vue';
import { browser } from 'wxt/browser';
import { sendApiMessage, sendPageMessage } from '../messaging';
import type { DiagnosisResult } from '../protocol';
import type { PageSession } from './use-page-session';
import { safeLink } from './safe-link';

export function useDiagnosis(session: PageSession, client = browser) {
  const diagnosisQuote = ref('');
  const problemDescription = ref('');
  const diagnosis = ref<DiagnosisResult | null>(null);
  const diagnosisStatus = ref('');
  const diagnosing = ref(false);
  const environment = ref('');
  const sourceUrl = ref('');
  const sourceExcerpt = ref('');
  let diagnosisRun = 0;

  function resetDiagnosis() {
    diagnosisRun++;
    diagnosisQuote.value = '';
    problemDescription.value = '';
    diagnosis.value = null;
    diagnosisStatus.value = '';
    diagnosing.value = false;
    environment.value = '';
    sourceUrl.value = '';
    sourceExcerpt.value = '';
  }

  async function useSelectedText() {
    const snapshot = session.capture();
    if (!snapshot || diagnosing.value) return;
    const run = ++diagnosisRun;
    const selected = await sendPageMessage(snapshot.tabId, {
      type: 'diagnosis-selection', url: snapshot.url,
    }, client).catch(() => null);
    if (run !== diagnosisRun || !session.isCurrent(snapshot)) return;
    session.pageNeedsReload.value = !selected;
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
      problemDescription.value = '';
      diagnosis.value = null;
    }
    diagnosisStatus.value = '';
  }

  async function diagnose() {
    const snapshot = session.capture();
    const quote = diagnosisQuote.value;
    if (!snapshot || !quote || diagnosing.value) return;
    const description = problemDescription.value.trim();
    if (!description) {
      diagnosisStatus.value = '请先描述你遇到的问题。';
      return;
    }
    const referenceUrl = sourceUrl.value.trim();
    if (referenceUrl && !safeLink(referenceUrl)) {
      diagnosisStatus.value = '参考文档链接需要以 http:// 或 https:// 开头，也可以留空。';
      return;
    }
    const run = ++diagnosisRun;
    const current = () => run === diagnosisRun && session.isCurrent(snapshot);
    diagnosing.value = true;
    diagnosis.value = null;
    diagnosisStatus.value = '正在判断问题…';
    try {
      const result = await sendApiMessage({ type: 'diagnose', serviceUrl: snapshot.serviceUrl, input: {
        sourceUrl: snapshot.url, quote, errorReport: description,
        ...(environment.value.trim() ? { targetEnvironment: environment.value.trim() } : {}),
        ...(referenceUrl ? { referenceUrl } : {}),
        ...(sourceExcerpt.value.trim() ? { referenceExcerpt: sourceExcerpt.value.trim() } : {}),
      } }, client);
      if (!current()) return;
      if (result.error !== undefined || !result.cause || !result.fix) {
        diagnosisStatus.value = result?.error || '没有收到判断结果，请重试。';
        return;
      }
      diagnosis.value = result;
      diagnosisStatus.value = '';
    } catch {
      if (current()) diagnosisStatus.value = '判断未完成，请检查服务连接后重试。';
    } finally {
      if (current()) diagnosing.value = false;
    }
  }

  session.onReset(resetDiagnosis);
  return { diagnosisQuote, problemDescription, diagnosis, diagnosisStatus, diagnosing, environment, sourceUrl, sourceExcerpt,
    useSelectedText, diagnose };
}
