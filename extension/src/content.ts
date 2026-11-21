import type { Correction } from './types';
import { parseZhihuSource as parseSource } from './zhihu-url';
import type { ZhihuSource as Source } from './zhihu-url';

export type { Correction } from './types';

const markerSelector = '[data-zhihu-revisit-marker]';
const answerSelector = '.AnswerItem, [data-answer-id], [itemtype$="/Answer"]';
const articleBodySelector = '.Post-RichText, .Post-RichTextContainer, .Post-Main .RichText, article .RichText, [itemprop="articleBody"]';
const answerBodySelector = '.RichContent-inner .RichText, .RichText, [itemprop="text"]';
const blockSelector = 'pre, p, li, blockquote, h2, h3, h4, table';
const tableLayoutSelector = 'table, thead, tbody, tfoot, tr';
const excludedSelector = [
  'nav', 'footer', '[role="navigation"]', 'aside', 'button', '[role="button"]',
  '.ContentItem-actions', '.CommentList', '.Comments-container', '.CommentItem',
  '[class*="CommentList"]', '[class*="CommentItem"]', '[id*="comment"]',
  markerSelector,
].join(', ');

function answerId(scope: HTMLElement): string | undefined {
  const declaredId = scope.dataset.answerId || scope.dataset.id || scope.getAttribute('name');
  if (declaredId && /^\d+$/.test(declaredId)) return declaredId;

  if (scope.dataset.zop) {
    try {
      const detail = JSON.parse(scope.dataset.zop) as { type?: string; itemId?: number | string };
      if (detail.type === 'answer' && typeof detail.itemId === 'string') return detail.itemId;
      if (detail.type === 'answer' && typeof detail.itemId === 'number' && Number.isSafeInteger(detail.itemId)) {
        return String(detail.itemId);
      }
    } catch {
      // Continue with the answer permalink when metadata is malformed.
    }
  }

  for (const link of scope.querySelectorAll<HTMLElement>(
    'meta[itemprop="url"], link[itemprop="url"], .ContentItem-time a[href*="/answer/"]',
  )) {
    const input = link.getAttribute('content') ?? link.getAttribute('href');
    if (!input || link.closest(answerSelector) !== scope) continue;
    try {
      const source = parseSource(new URL(input, scope.ownerDocument.URL).href);
      if (source?.kind === 'answer') return source.id;
    } catch {
      // Ignore malformed metadata links.
    }
  }
}

function answerBodies(scope: HTMLElement): HTMLElement[] {
  const bodies = Array.from(scope.querySelectorAll<HTMLElement>(answerBodySelector));
  return bodies.length ? bodies : [scope];
}

function contentScopes(root: Document, source: Source): HTMLElement[] {
  const current = parseSource(root.URL);
  if (!current) return [];

  if (source.kind === 'article') {
    if (current.kind !== 'article' || current.id !== source.id) return [];
    const body = Array.from(root.querySelectorAll<HTMLElement>(articleBodySelector));
    return body.length ? body : Array.from(root.querySelectorAll<HTMLElement>('main article, article.Post-Main, main'));
  }

  if (source.kind !== 'answer' || current.kind === 'article') return [];
  if (current.kind === 'answer' && current.id !== source.id) return [];

  const answers = Array.from(root.querySelectorAll<HTMLElement>(answerSelector)).filter(
    (scope) => !scope.closest(excludedSelector),
  );
  const matching = answers.filter((scope) => answerId(scope) === source.id);
  if (matching.length) return matching.flatMap(answerBodies);
  if (current.kind !== 'answer') return [];

  const onlyAnswer = answers.length === 1 ? answers[0] : undefined;
  if (onlyAnswer && answerId(onlyAnswer) === undefined) return answerBodies(onlyAnswer);

  if (answers.length || !new URL(root.URL).pathname.startsWith('/en/')) return [];
  const publicArticles = Array.from(root.querySelectorAll<HTMLElement>('main article, article[role="article"]'))
    .filter((scope) => !scope.closest(excludedSelector));
  if (publicArticles.length) return publicArticles.length === 1 ? publicArticles : [];

  const publicBodies = Array.from(root.querySelectorAll<HTMLElement>('main .RichText'))
    .filter((scope) => !scope.closest(excludedSelector) && !scope.parentElement?.closest('.RichText'));
  return publicBodies.length === 1 ? publicBodies : [];
}

function normalizeQuote(value: string): string {
  return value.normalize('NFC').replace(/\s+/g, ' ').trim();
}

function walkBlockText(
  block: HTMLElement,
  append: (value: string, node?: Text) => void,
  boundary: (element?: HTMLElement) => void,
  separateTables = true,
) {
  function visit(node: Node, insideTable: boolean) {
    if (node.nodeType === 3) {
      const text = node as Text;
      if (!insideTable || text.data.trim() || !text.parentElement?.matches(tableLayoutSelector)) {
        append(text.data, text);
      }
      return;
    }
    if (node.nodeType !== 1) return;
    const element = node as HTMLElement;
    if (element.matches(excludedSelector)) {
      if (!insideTable) boundary();
      return;
    }
    if (element.tagName === 'BR') {
      append('\n');
      return;
    }

    const isBlock = element.matches(blockSelector);
    const table = insideTable || (separateTables && element.tagName === 'TABLE');
    if (isBlock) {
      if (!insideTable) boundary(element);
      else if (element.previousSibling) append('\n');
    }
    for (const child of element.childNodes) visit(child, table);
    if (isBlock) {
      if (!insideTable) boundary(element);
      else if (element.nextSibling) append('\n');
    }
    if (table && element.tagName === 'TR') append('\n');
    if (table && element.matches('td, th') && element.nextElementSibling?.matches('td, th')) append('\t');
  }

  visit(block, false);
}

function blockText(block: HTMLElement, separateTables = true): string {
  let text = '';
  walkBlockText(block, value => { text += value; }, () => {}, separateTables);
  return normalizeQuote(text);
}

function contentBlocks(root: Document, source: Source): HTMLElement[] {

  const candidates = new Set<HTMLElement>();
  for (const scope of contentScopes(root, source)) {
    const scopeAnswer = scope.closest(answerSelector);
    const blocks = Array.from(scope.querySelectorAll<HTMLElement>(blockSelector));
    if (scope.matches(blockSelector)) blocks.unshift(scope);
    for (const block of blocks) {
      if (block.closest(excludedSelector)) continue;
      if (source.kind === 'answer' && block.closest(answerSelector) !== scopeAnswer) continue;
      candidates.add(block);
    }
  }

  return Array.from(candidates);
}

export function readDiagnosisSelection(root: Document = document): string {
  const source = parseSource(root.URL);
  const selection = root.getSelection();
  if (!source || !selection || selection.isCollapsed || selection.rangeCount !== 1) return '';

  const quote = selection.toString();
  if (!quote.trim() || quote.length > 6000) return '';
  const range = selection.getRangeAt(0);
  function allowedEndpoint(node: Node) {
    const element = node.nodeType === 1 ? node as Element : node.parentElement;
    return element && !element.closest(excludedSelector);
  }
  if (!allowedEndpoint(range.startContainer) || !allowedEndpoint(range.endContainer)) return '';
  const scope = contentScopes(root, source).find(body => {
    const bounds = root.createRange();
    bounds.selectNodeContents(body);
    return range.compareBoundaryPoints(Range.START_TO_START, bounds) >= 0
      && range.compareBoundaryPoints(Range.END_TO_END, bounds) <= 0;
  });
  if (!scope) return '';
  const boundaries = scope.querySelectorAll(`${excludedSelector}, ${answerSelector}`);
  return Array.from(boundaries).some(node => !node.matches(markerSelector) && range.intersectsNode(node)) ? '' : quote;
}

type TextSpan = { node: Text; start: number; end: number };

function walkContentRuns(block: HTMLElement, onRun: (text: string, target: HTMLElement, spans: TextSpan[]) => void,
                         { collectSpans = false, separateTables = true } = {}) {
  const boundaries: HTMLElement[] = [];
  let text = '';
  let spans: TextSpan[] = [];
  function flush() {
    if (text.trim()) onRun(text, boundaries.at(-1) ?? block, spans);
    text = '';
    spans = [];
  }
  walkBlockText(block, (value, node) => {
    if (collectSpans && node) spans.push({ node, start: text.length, end: text.length + value.length });
    text += value;
  }, element => {
    flush();
    if (!element) return;
    if (boundaries.at(-1) === element) boundaries.pop();
    else boundaries.push(element);
  }, separateTables);
  flush();
}

export function readContentRuns(root: Document = document): { text: string; target: HTMLElement }[] {
  const source = parseSource(root.URL);
  if (!source) return [];
  const blocks = contentBlocks(root, source);
  const topBlocks = blocks.filter(block => !blocks.some(other => other !== block && other.contains(block)));
  const runs: { text: string; target: HTMLElement }[] = [];
  for (const block of topBlocks) {
    walkContentRuns(block, (text, target) => runs.push({ text: text.trim(), target }));
  }
  return runs;
}

export function readContentBlocks(root: Document = document): string[] {
  return readContentRuns(root).map(run => run.text);
}

type OriginalQuote = Pick<Correction, 'sourceUrl' | 'quote'>;
type QuoteOffset = { offset: number; runIndex: number };
type CheckedTarget = { target: HTMLElement; runIndex: number };
type QuotePart = { target: HTMLElement; quote: string; anchor: QuoteOffset };
type QuotePosition = { target?: HTMLElement; anchor?: QuoteOffset; parts?: QuotePart[] };

export function checkedQuotePosition(
  segments: { id: string; text: string }[], targets: ReadonlyMap<string, CheckedTarget>,
  segmentId: string, quote: string, offset?: number | null,
): QuotePosition | undefined {
  if (offset == null) return { target: targets.get(segmentId)?.target };
  if (!Number.isSafeInteger(offset) || offset < 0 || !quote) return;

  const parts: QuotePart[] = [];
  let start = 0;
  let remaining = quote;
  for (const segment of segments) {
    const localOffset = parts.length ? 0 : offset - start;
    if (localOffset < 0) return;
    if (localOffset >= segment.text.length) {
      start += segment.text.length + 2;
      continue;
    }
    const location = targets.get(segment.id);
    const fragment = segment.text.slice(localOffset, localOffset + remaining.length);
    if (!location || !remaining.startsWith(fragment)) return;
    parts.push({ target: location.target, quote: fragment,
      anchor: { offset: localOffset, runIndex: location.runIndex } });
    remaining = remaining.slice(fragment.length);
    if (!remaining) {
      const first = parts[0]!;
      return parts.length === 1 ? { target: first.target, anchor: first.anchor } : { target: first.target, parts };
    }
    // The submitted article inserts a blank line between runs. It has no DOM range.
    if (!remaining.startsWith('\n\n') || remaining.length === 2) return;
    remaining = remaining.slice(2);
  }
}

export function findCorrectionTarget(correction: OriginalQuote, root: Document = document,
                                     preferredTarget?: HTMLElement): HTMLElement | null {
  const source = parseSource(correction.sourceUrl);
  const quote = normalizeQuote(correction.quote);
  if (!source || !quote) return null;
  const blocks = contentBlocks(root, source);
  if (preferredTarget) {
    const heading = root.querySelector('h1');
    return (blocks.includes(preferredTarget) || preferredTarget === heading)
      && preferredTarget.isConnected && blockText(preferredTarget).includes(quote) ? preferredTarget : null;
  }
  let matches = blocks.filter(block => blockText(block).includes(quote));
  if (!matches.length) {
    // Older shared quotes can contain concatenated table cells.
    matches = blocks.filter(block => block.tagName === 'TABLE' && blockText(block, false).includes(quote));
  }
  const closest = matches.filter((block) => !matches.some((other) => other !== block && block.contains(other)));
  return closest.length === 1 ? closest[0] ?? null : null;
}

// Syntax highlighting can split a single quote across many text nodes.
function rangeFromSpans(root: Document, spans: TextSpan[], start: number, end: number): Range | null {
  const first = spans.find(span => span.start <= start && start < span.end);
  const last = spans.find(span => span.start < end && end <= span.end);
  if (!first || !last) return null;
  const range = root.createRange();
  range.setStart(first.node, start - first.start);
  range.setEnd(last.node, end - last.start);
  return range;
}

function findQuoteRange(block: HTMLElement, quote: string, position?: QuoteOffset): Range | null {
  if (position) {
    let runIndex = 0;
    let range: Range | null = null;
    walkContentRuns(block, (text, target, spans) => {
      if (target !== block || runIndex++ !== position.runIndex) return;
      // Extracted runs are trimmed before their UTF-16 offsets are sent to the service.
      const start = text.length - text.trimStart().length + position.offset;
      if (text.startsWith(quote, start)) range = rangeFromSpans(block.ownerDocument, spans, start, start + quote.length);
    }, { collectSpans: true });
    return range;
  }

  const needle = normalizeQuote(quote);
  let match: Range | null = null;
  let ambiguous = false;

  function finishRun(text: string, _target: HTMLElement, spans: TextSpan[]) {
    const folded = text.replace(/\s+/g, ' ');
    const start = folded.indexOf(needle);
    if (start !== -1) {
      if (match || folded.indexOf(needle, start + 1) !== -1) {
        ambiguous = true;
      } else {
        let rawStart = start;
        let rawEnd = start + needle.length - 1;
        let removed = 0;
        for (const whitespace of text.matchAll(/\s+/g)) {
          const index = whitespace.index - removed;
          const extra = whitespace[0].length - 1;
          if (index < start) rawStart += extra;
          if (index < start + needle.length - 1) rawEnd += extra;
          removed += extra;
        }
        match = rangeFromSpans(block.ownerDocument, spans, rawStart, rawEnd + 1);
      }
    }
  }

  walkContentRuns(block, finishRun, { collectSpans: true });
  if (!match && !ambiguous && block.tagName === 'TABLE') {
    walkContentRuns(block, finishRun, { collectSpans: true, separateTables: false });
  }
  return ambiguous ? null : match;
}

function findQuotePartRanges(correction: OriginalQuote, parts: QuotePart[],
                             runs = readContentRuns()): Range[] | null {
  const indexesByTarget = new Map<HTMLElement, number[]>();
  runs.forEach(({ target }, index) => {
    const indexes = indexesByTarget.get(target);
    if (indexes) indexes.push(index);
    else indexesByTarget.set(target, [index]);
  });
  const ranges: Range[] = [];
  let previousIndex: number | undefined;
  for (const [partIndex, part] of parts.entries()) {
    const index = indexesByTarget.get(part.target)?.[part.anchor.runIndex];
    if (index === undefined || (previousIndex !== undefined && index !== previousIndex + 1)) return null;
    // Check that every block boundary in the original quote still joins adjacent text.
    if (partIndex < parts.length - 1 && part.anchor.offset + part.quote.length !== runs[index]!.text.length) return null;
    const target = findCorrectionTarget({ ...correction, quote: part.quote }, document, part.target);
    const range = target && findQuoteRange(target, part.quote, part.anchor);
    if (!range) return null;
    ranges.push(range);
    previousIndex = index;
  }
  return ranges;
}

export function locateCorrection(correction: OriginalQuote, preferredTarget?: HTMLElement, exact = false,
                                 position?: QuoteOffset, parts?: QuotePart[]): boolean {
  const target = parts ? parts[0]?.target : findCorrectionTarget(correction, document, preferredTarget);
  if (!target) return false;
  const view = target.ownerDocument.defaultView;
  const behavior = view?.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
  const range = parts ? findQuotePartRanges(correction, parts)?.[0] : findQuoteRange(target, correction.quote, position);
  if (parts && !range) return false;
  if (exact && !range) return false;
  const line = range?.getClientRects()[0];
  if (view && line?.height) {
    view.scrollBy({ top: line.top - view.innerHeight / 2, behavior });
  } else {
    target.scrollIntoView({ block: 'center', inline: 'nearest', behavior });
  }
  return true;
}

const markers = new Map<string, { button: HTMLButtonElement; target: HTMLElement }>();
const highlightName = 'zhihu-revisit-quote';
const fallbackClass = 'zhihu-revisit-highlight-block';
let highlightedBlocks = new Set<HTMLElement>();

export function renderCorrections(corrections: Correction[], onSelect: (item: Correction) => void,
                                 positions: ({ id: string } & QuotePosition)[] = []): number {
  const rendered = new Set<string>();
  const registry = globalThis.CSS?.highlights;
  const highlight = registry && typeof Highlight === 'function' ? new Highlight() : undefined;
  const fallbackBlocks = new Set<HTMLElement>();
  let currentRuns: ReturnType<typeof readContentRuns> | undefined;
  for (const correction of corrections) {
    if (rendered.has(correction.id)) continue;
    const position = positions.find(item => item.id === correction.id);
    if (position && !position.target) continue;
    const parts = position?.parts;
    const target = parts ? parts[0]?.target : findCorrectionTarget(correction, document, position?.target);
    if (!target) continue;

    if (parts) {
      const ranges = findQuotePartRanges(correction, parts, currentRuns ??= readContentRuns());
      if (!ranges?.length) continue;
      if (highlight) for (const range of ranges) highlight.add(range);
      else for (const part of parts) fallbackBlocks.add(part.target);
    } else {
      const range = highlight || position ? findQuoteRange(target, correction.quote, position?.anchor) : null;
      if (position && !range) continue;
      if (highlight && range) highlight.add(range);
      else fallbackBlocks.add(target);
    }

    const existing = markers.get(correction.id);
    let button = existing?.button;
    if (!button || existing?.target !== target || !button.isConnected) {
      button?.remove();
      button = target.ownerDocument.createElement('button');
      button.type = 'button';
      button.className = 'zhihu-revisit-marker';
      button.dataset.zhihuRevisitMarker = correction.id;
      button.textContent = '有更新';
      if (target.tagName === 'LI') target.append(button);
      else target.after(button);
      markers.set(correction.id, { button, target });
    }
    const label = position ? '版本提醒 · ' + correction.affectedVersions : '有更新';
    if (button.textContent !== label) button.textContent = label;
    button.title = correction.summary;
    button.onclick = () => onSelect(correction);
    rendered.add(correction.id);
  }

  for (const [id, entry] of markers) {
    if (rendered.has(id)) continue;
    entry.button.remove();
    markers.delete(id);
  }
  if (highlight?.size) registry?.set(highlightName, highlight);
  else registry?.delete(highlightName);
  for (const block of highlightedBlocks) {
    if (!fallbackBlocks.has(block)) block.classList.remove(fallbackClass);
  }
  for (const block of fallbackBlocks) block.classList.add(fallbackClass);
  highlightedBlocks = fallbackBlocks;
  return rendered.size;
}
