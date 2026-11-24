import type { Finding } from '../types';
import type { FindingCard } from './finding-groups';
import { safeLink } from './safe-link';

type CommentCard = Pick<FindingCard, 'summary' | 'affectedVersions' | 'suggestion'> & {
  members: { item: Pick<Finding, 'quote' | 'suggestion' | 'authorSuggestion' | 'evidenceUrl'> }[];
};

function fallbackAuthorSuggestion(approach: string): string {
  const request = '建议在教程中注明适用版本，并更新这段示例或操作说明。';
  return approach ? request + ' 更新时可以参考下面的做法。\n' + approach : request;
}

export function formatAuthorComment({ summary, affectedVersions, suggestion, members }: CommentCard): string {
  const sections = [
    '作者你好，感谢分享这篇教程。想反馈一个版本兼容问题，供你参考。',
    summary.trim(),
    '受影响版本\n' + affectedVersions.trim(),
  ];
  const groupApproach = suggestion?.trim();
  const changes = new Map<string, { index: number; quote: string }[]>();
  members.forEach(({ item }, index) => {
    const change = item.authorSuggestion?.trim() || fallbackAuthorSuggestion(groupApproach || item.suggestion.trim());
    const locations = changes.get(change) ?? [];
    locations.push({ index, quote: item.quote.trim() });
    changes.set(change, locations);
  });
  for (const [change, locations] of changes) {
    if (members.length > 1 && locations.length === members.length) {
      const quotes = [...new Set(locations.map(({ quote }) => quote))];
      sections.push('原文位置（共 ' + locations.length + ' 处）\n' + quotes.join('\n'), '建议改法\n' + change);
      continue;
    }
    const originals = locations.flatMap(({ index, quote }) => [
      members.length === 1 ? '原文位置' : '原文第 ' + (index + 1) + ' 处',
      quote,
    ]);
    sections.push([...originals, '建议改法', change].join('\n'));
  }

  const sources = [...new Set(members.map(({ item }) => safeLink(item.evidenceUrl)))].filter(Boolean);
  if (sources.length) sections.push('参考资料\n' + sources.join('\n'));
  return sections.join('\n\n');
}
