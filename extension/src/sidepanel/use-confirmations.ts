import { ref, watch } from 'vue';
import { browser } from 'wxt/browser';
import { sendApiMessage } from '../messaging';
import type { ConfirmationTarget } from '../types';
import type { PageSession } from './use-page-session';

export function useConfirmations(session: PageSession, client = browser) {
  const confirmations = ref<Record<string, ConfirmationTarget>>({});
  const confirming = ref<string | null>(null);
  const confirmationStatus = ref('');
  const confirmationErrors = ref<Record<string, string>>({});
  let request = 0;

  function reset() {
    request++;
    confirmations.value = {};
    confirming.value = null;
    confirmationStatus.value = '';
    confirmationErrors.value = {};
  }

  async function refreshConfirmations() {
    if (confirming.value !== null) return;
    const run = ++request;
    const snapshot = session.capture();
    const id = session.checkId.value;
    if (!snapshot || !id || session.busy.value || !session.findings.value.length) {
      confirmations.value = {};
      return;
    }
    const current = () => run === request && session.isAnalysisCurrent(snapshot) && session.checkId.value === id;
    try {
      const result = await sendApiMessage({ type: 'confirmation-read', serviceUrl: snapshot.serviceUrl, id }, client);
      if (!current()) return;
      if (result.error !== undefined) { confirmationStatus.value = result.error; return; }
      confirmations.value = Object.fromEntries((result.targets ?? []).map(target => [target.id, target]));
      confirmationStatus.value = '';
    } catch {
      if (current()) confirmationStatus.value = '确认次数暂时无法读取，请重试。';
    }
  }

  async function toggleConfirmation(targetId: string) {
    const snapshot = session.capture();
    const id = session.checkId.value;
    const target = confirmations.value[targetId];
    if (!snapshot || !id || !target || session.busy.value || confirming.value !== null) return;
    const run = ++request;
    const current = () => run === request && session.isAnalysisCurrent(snapshot) && session.checkId.value === id;
    confirming.value = targetId;
    confirmationErrors.value = {};
    try {
      const result = await sendApiMessage({ type: 'confirmation-set', serviceUrl: snapshot.serviceUrl,
        id, targetId, confirmed: !target.confirmed }, client);
      if (!current()) return;
      if (result.error !== undefined) { confirmationErrors.value = { [targetId]: result.error }; return; }
      if (result.id === targetId) confirmations.value = { ...confirmations.value, [targetId]: result };
    } catch {
      if (current()) confirmationErrors.value = { [targetId]: '确认未保存，请重试。' };
    } finally {
      if (current()) confirming.value = null;
    }
  }

  session.onReset(reset);
  session.onAnalysisStart(reset);
  session.onPageLoaded(() => refreshConfirmations());
  watch([session.checkId, session.busy], () => {
    reset();
    void refreshConfirmations();
  });
  watch([session.findings, session.groups], () => { void refreshConfirmations(); });
  return { confirmations, confirming, confirmationStatus, confirmationErrors, refreshConfirmations, toggleConfirmation };
}
