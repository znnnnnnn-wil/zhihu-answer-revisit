import type { SharedCorrection } from './types';
import { parseZhihuSource } from './zhihu-url';

export function correctionKey(item: { sourceUrl: string; quote: string }): string {
  const source = parseZhihuSource(item.sourceUrl);
  return JSON.stringify([source?.kind ?? 'unknown', source?.id ?? item.sourceUrl,
    item.quote.normalize('NFC').replace(/\s+/g, ' ').trim()]);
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
