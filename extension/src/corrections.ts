import type { SharedCorrection } from './protocol';

export function correctionKey(item: { sourceUrl: string; quote: string }): string {
  const path = new URL(item.sourceUrl).pathname;
  const kind = path.includes('/answer/') ? 'answer' : 'article';
  const id = path.match(/\/(\d+)\/?$/)?.[1];
  return JSON.stringify([kind, id, item.quote.normalize('NFC').replace(/\s+/g, ' ').trim()]);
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
