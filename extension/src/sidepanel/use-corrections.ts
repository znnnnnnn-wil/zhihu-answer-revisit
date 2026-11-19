import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue';
import { browser } from 'wxt/browser';
import { correctionKey, groupCorrections } from '../corrections';
import { sendApiMessage, sendPageMessage } from '../messaging';
import { findingCards } from './finding-groups';
import type { Finding, SelectedCorrection, SharedCorrection } from '../protocol';
import type { PageSession, PageSnapshot } from './use-page-session';

export function useCorrections(session: PageSession, client = browser, loadShared = true) {
  const shared = ref<SharedCorrection[]>([]);
  const selectedCorrection = ref<SharedCorrection | null>(null);
  const locationError = ref('');
  const unlocatedFinding = shallowRef<Pick<Finding, 'segmentId' | 'quote' | 'offset'>>();
  const connection = ref('');
  const sharing = ref<number | null>(null);
  const sharedGroups = computed(() => groupCorrections(shared.value));
  const sharedFindings = computed(() => new Set(session.findings.value.flatMap((item, index) => ownedIds(item).length ? [index] : [])));
  const visibleFindings = computed(() => session.findings.value.map((item, index) => ({ item, index }))
    .filter(({ index }) => !sharedFindings.value.has(index)));
  const visibleFindingCards = computed(() => findingCards(session.findings.value, session.groups.value, sharedFindings.value));
  let locationRequest = 0;

  function ownedIds(finding: Finding): string[] {
    if (!session.page.value) return [];
    const key = correctionKey({ ...finding, sourceUrl: session.page.value.url });
    return sharedGroups.value.find(group => correctionKey(group.correction) === key)?.withdrawIds ?? [];
  }

  function showCorrection(correction: SharedCorrection) {
    locationRequest++;
    locationError.value = '';
    unlocatedFinding.value = undefined;
    selectedCorrection.value = correction;
  }

  async function selectSharedCorrection(correction: SharedCorrection) {
    showCorrection(correction);
    const run = locationRequest;
    const snapshot = session.capture();
    if (!snapshot) return;
    const result = await sendPageMessage(snapshot.tabId, { type: 'locate-correction',
      url: snapshot.url, serviceUrl: snapshot.serviceUrl, correction }, client).catch(() => null);
    if (!result?.located && run === locationRequest && session.isCurrent(snapshot) && selectedCorrection.value?.id === correction.id) {
      locationError.value = '暂时无法定位原文。请展开正文或刷新后重试。';
    }
  }

  async function locateFinding(finding: Pick<Finding, 'segmentId' | 'quote' | 'offset'>) {
    const snapshot = session.capture();
    const checkId = session.checkId.value;
    if (!snapshot || !checkId) return;
    const run = ++locationRequest;
    unlocatedFinding.value = undefined;
    const result = await sendPageMessage(snapshot.tabId, { type: 'locate-finding',
      url: snapshot.url, serviceUrl: snapshot.serviceUrl, checkId,
      segmentId: finding.segmentId, quote: finding.quote, offset: finding.offset }, client).catch(() => null);
    if (!result?.located && run === locationRequest && session.isAnalysisCurrent(snapshot)
      && session.checkId.value === checkId) {
      unlocatedFinding.value = finding;
    }
  }

  async function loadSelected(snapshot: PageSnapshot, current: () => boolean) {
    const key = 'correction-' + snapshot.tabId;
    const result = await client.storage.session.get(key);
    if (!current()) return;
    const marker = result[key] as SelectedCorrection | undefined;
    if (marker?.url === snapshot.url && marker.serviceUrl === snapshot.serviceUrl && Date.now() - marker.timestamp < 30_000) {
      showCorrection(marker.correction);
      await client.storage.session.remove(key);
    }
  }

  async function refreshCorrections(snapshot: PageSnapshot, current: () => boolean) {
    if (!loadShared) {
      await loadSelected(snapshot, current);
      return;
    }
    if (session.pageNeedsReload.value) {
      shared.value = [];
      connection.value = '';
      return;
    }
    const result = await sendApiMessage({ type: 'corrections', url: snapshot.url }, client);
    if (!current()) return;
    try {
      const matching = await sendPageMessage(snapshot.tabId, {
        type: 'filter-corrections', corrections: result?.corrections ?? [],
      }, client);
      if (!current()) return;
      shared.value = matching ?? [];
    } catch {
      if (!current()) return;
      shared.value = [];
    }
    connection.value = result?.error ?? '';
    await loadSelected(snapshot, current);
  }

  async function share(index: number, finding: Finding) {
    const snapshot = session.capture();
    if (!snapshot || sharing.value !== null) return;
    const current = () => session.isCurrent(snapshot);
    sharing.value = index;
    try {
      const result = await sendApiMessage({ type: 'share', serviceUrl: snapshot.serviceUrl,
        correction: { sourceUrl: snapshot.url, quote: finding.quote, summary: finding.summary,
          affectedVersions: finding.affectedVersions, suggestion: finding.suggestion, evidenceUrl: finding.evidenceUrl },
      }, client);
      if (!current()) return;
      if (result.error !== undefined) { session.status.value = result.error; return; }
      shared.value = [...shared.value.filter(item => item.id !== result.correction.id), result.correction];
      session.status.value = '已共享这条勘误。';
      try {
        await sendPageMessage(snapshot.tabId, { type: 'refresh-corrections' }, client);
        if (current()) await session.refresh();
      } catch {
        if (current()) session.status.value = '已共享这条勘误。刷新文章后可查看最新标记。';
      }
    } catch {
      if (current()) session.status.value = '共享请求未完成，请检查后端连接。';
    } finally {
      if (current()) sharing.value = null;
    }
  }

  async function withdraw(ids: string[]) {
    const snapshot = session.capture();
    if (!snapshot || session.busy.value || sharing.value !== null) return;
    const current = () => session.isCurrent(snapshot);
    sharing.value = -1;
    try {
      for (const id of ids) {
        if (!current()) return;
        const result = await sendApiMessage({ type: 'withdraw', serviceUrl: snapshot.serviceUrl, id }, client);
        if (result.error !== undefined) throw new Error(result.error);
      }
      if (current()) {
        selectedCorrection.value = null;
        session.status.value = '已撤回我的分享。';
      }
    } catch (error) {
      if (current()) session.status.value = error instanceof Error ? error.message : '撤回未完成，请重试。';
    } finally {
      if (current()) {
        await sendPageMessage(snapshot.tabId, { type: 'refresh-corrections' }, client).catch(() => {});
        if (current()) await session.refresh().catch(() => {
          if (current()) session.status.value = '请刷新文章确认最新共享状态。';
        });
        if (current()) sharing.value = null;
      }
    }
  }

  const onStorageChanged: Parameters<typeof client.storage.onChanged.addListener>[0] = (changes, area) => {
    const snapshot = session.capture();
    if (area !== 'session' || !snapshot) return;
    const key = 'correction-' + snapshot.tabId;
    const marker = changes[key]?.newValue as SelectedCorrection | undefined;
    if (marker?.correction && marker.url === snapshot.url && marker.serviceUrl === snapshot.serviceUrl) {
      showCorrection(marker.correction);
      void client.storage.session.remove(key);
    }
  };

  session.onReset(() => {
    locationRequest++;
    shared.value = [];
    selectedCorrection.value = null;
    locationError.value = '';
    unlocatedFinding.value = undefined;
    connection.value = '';
    sharing.value = null;
  });
  session.onAnalysisStart(() => { selectedCorrection.value = null; });
  watch(session.checkId, () => { unlocatedFinding.value = undefined; });
  session.onPageLoaded(refreshCorrections);
  watch(selectedCorrection, correction => {
    if (correction) window.scrollTo({ top: 0, behavior: 'smooth' });
  });
  onMounted(() => client.storage.onChanged.addListener(onStorageChanged));
  onUnmounted(() => client.storage.onChanged.removeListener(onStorageChanged));

  return { shared, selectedCorrection, locationError, unlocatedFinding, connection, sharing, sharedGroups,
    sharedFindings, visibleFindings, visibleFindingCards, selectSharedCorrection, locateFinding, share, withdraw };
}
