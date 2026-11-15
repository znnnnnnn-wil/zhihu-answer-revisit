import type { Finding, IssueGroup } from '../types';
import { safeLink } from './safe-link';

export interface FindingCard {
  id: string;
  summary: string;
  affectedVersions: string;
  grouped?: boolean;
  suggestion?: string;
  evidenceLinks?: string[];
  members: { item: Finding; index: number }[];
}

// Grouping only changes presentation. Members retain their original indexes for sharing.
export function findingCards(findings: Finding[], groups: IssueGroup[] = [], hidden = new Set<number>()): FindingCard[] {
  const byId = new Map<string, number[]>();
  findings.forEach((item, index) => {
    if (item.id) byId.set(item.id, [...(byId.get(item.id) ?? []), index]);
  });
  const candidates = (Array.isArray(groups) ? groups : []).filter(group => group && typeof group.id === 'string' && group.id.trim()
    && typeof group.summary === 'string' && group.summary.trim() && typeof group.affectedVersions === 'string'
    && group.affectedVersions.trim() && Array.isArray(group.findingIds) && group.findingIds.length >= 2
    && new Set(group.findingIds).size === group.findingIds.length
    && group.findingIds.every(id => typeof id === 'string' && byId.get(id)?.length === 1));
  const memberships = new Map<string, number>();
  const groupIds = new Map<string, number>();
  for (const group of candidates) {
    groupIds.set(group.id, (groupIds.get(group.id) ?? 0) + 1);
    for (const id of group.findingIds) memberships.set(id, (memberships.get(id) ?? 0) + 1);
  }
  const owners = new Map<number, IssueGroup>();
  for (const group of candidates) {
    if (groupIds.get(group.id) !== 1 || group.findingIds.some(id => memberships.get(id) !== 1)) continue;
    for (const id of group.findingIds) owners.set(byId.get(id)![0]!, group);
  }
  const cards: FindingCard[] = [];
  const shown = new Set<IssueGroup>();
  findings.forEach((item, index) => {
    if (hidden.has(index)) return;
    const group = owners.get(index);
    if (group) {
      if (shown.has(group)) return;
      shown.add(group);
      const allMembers = group.findingIds.map(id => byId.get(id)![0]!).sort((a, b) => a - b)
        .map(index => ({ item: findings[index]!, index }));
      const members = allMembers.filter(({ index }) => !hidden.has(index));
      const suggestions = new Set(allMembers.map(({ item }) => item.suggestion.trim()));
      const common = suggestions.size === 1 ? allMembers[0]!.item.suggestion.trim() : '';
      const suggestion = (typeof group.suggestion === 'string' ? group.suggestion.trim() : '') || common;
      const evidenceLinks = [...new Set(allMembers.map(({ item }) => safeLink(item.evidenceUrl)))]
        .filter((link): link is string => Boolean(link));
      cards.push({ id: 'group:' + group.id, summary: group.summary, affectedVersions: group.affectedVersions,
        grouped: true, suggestion, evidenceLinks, members });
    } else {
      cards.push({ id: 'finding:' + index, summary: item.summary, affectedVersions: item.affectedVersions, members: [{ item, index }] });
    }
  });
  return cards;
}
