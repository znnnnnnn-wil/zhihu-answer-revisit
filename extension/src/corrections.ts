import type { SharedCorrection } from './types';
import { parseZhihuSource } from './zhihu-url';

export function correctionKey(item: { sourceUrl: string; quote: string } & Partial<Pick<SharedCorrection,
  'summary' | 'affectedVersions' | 'suggestion' | 'evidenceUrl'>>): string {
  const source = parseZhihuSource(item.sourceUrl);
  return JSON.stringify([source?.kind ?? 'unknown', source?.id ?? item.sourceUrl,
    item.quote.normalize('NFC').replace(/\s+/g, ' ').trim(),
    ...[item.summary, item.affectedVersions, item.suggestion, item.evidenceUrl]
      .map(value => (value ?? '').normalize('NFC').trim())]);
}

export function groupCorrections(items: SharedCorrection[]) {
  const groups = new Map<string, { correction: SharedCorrection; withdrawIds: string[] }>();
  for (const item of items) {
    const key = correctionKey(item);
    let group = groups.get(key);
    if (!group) {
      group = { correction: item, withdrawIds: [] };
      groups.set(key, group);
    }
    if (item.verificationStatus === 'reproduced') group.correction = item;
    if (item.canWithdraw && !group.withdrawIds.includes(item.id)) group.withdrawIds.push(item.id);
  }
  return [...groups.values()];
}
