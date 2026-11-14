export interface Correction {
  id: string;
  sourceUrl: string;
  quote: string;
  summary: string;
  affectedVersions: string;
  suggestion: string;
  evidenceUrl: string;
}

type Source = { kind: 'article' | 'answer' | 'question'; id: string };

const markerSelector = '[data-zhihu-revisit-marker]';
const answerSelector = '.AnswerItem, [data-answer-id], [itemtype$="/Answer"]';
const articleBodySelector = '.Post-RichText, .Post-RichTextContainer, .Post-Main .RichText, article .RichText, [itemprop="articleBody"]';
const answerBodySelector = '.RichContent-inner .RichText, .RichText, [itemprop="text"]';
const blockSelector = 'pre, p, li, blockquote, h2, h3, h4, table';
const excludedSelector = [
  'nav', 'footer', '[role="navigation"]', 'aside', 'button', '[role="button"]',
  '.ContentItem-actions', '.CommentList', '.Comments-container', '.CommentItem',
  '[class*="CommentList"]', '[class*="CommentItem"]', '[id*="comment"]',
  markerSelector,
].join(', ');

function parseSource(input: string): Source | null {
  let url: URL;
  try {
    url = new URL(input);
  } catch {
    return null;
  }

  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
  if (!['zhihu.com', 'www.zhihu.com', 'zhuanlan.zhihu.com'].includes(url.hostname)) return null;

  const path = url.pathname.replace(/^\/en(?=\/)/, '').replace(/\/$/, '');
  const answer = path.match(/^\/(?:question\/\d+\/)?answer\/(\d+)$/);
  if (answer?.[1]) return { kind: 'answer', id: answer[1] };

  const article = path.match(/^\/(?:p|article)\/(\d+)$/);
  if (article?.[1]) return { kind: 'article', id: article[1] };

  const question = path.match(/^\/question\/(\d+)$/);
  return question?.[1] ? { kind: 'question', id: question[1] } : null;
}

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
  return publicArticles.length === 1 ? publicArticles : [];
}

function normalizeQuote(value: string): string {
  return value.normalize('NFC').replace(/\s+/g, ' ').trim();
}

function blockText(block: HTMLElement): string {
  if (!block.querySelector(excludedSelector + ', br')) return normalizeQuote(block.textContent ?? '');
  const copy = block.cloneNode(true) as HTMLElement;
  copy.querySelectorAll(excludedSelector).forEach((node) => node.remove());
  copy.querySelectorAll('br').forEach(node => node.replaceWith(block.ownerDocument.createTextNode('\n')));
  return normalizeQuote(copy.textContent ?? '');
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

export function readContentBlocks(root: Document = document): string[] {
  const source = parseSource(root.URL);
  if (!source) return [];
  const blocks = contentBlocks(root, source);
  const topBlocks = blocks.filter(block => !blocks.some(other => other !== block && other.contains(block)));
  const runs: string[] = [];
  for (const block of topBlocks) {
    let text = '';
    function flush() {
      if (text.trim()) runs.push(text.trim());
      text = '';
    }
    function visit(node: Node) {
      if (node.nodeType === 3) {
        text += node.textContent ?? '';
        return;
      }
      if (node.nodeType !== 1) return;
      const element = node as HTMLElement;
      if (element.matches(excludedSelector)) {
        flush();
        return;
      }
      if (element.tagName === 'BR') {
        text += '\n';
        return;
      }
      const boundary = element.matches(blockSelector);
      if (boundary) flush();
      for (const child of element.childNodes) visit(child);
      if (boundary) flush();
    }
    visit(block);
    flush();
  }
  return runs;
}

export function findCorrectionTarget(correction: Correction, root: Document = document): HTMLElement | null {
  const source = parseSource(correction.sourceUrl);
  const quote = normalizeQuote(correction.quote);
  if (!source || !quote) return null;
  const matches = contentBlocks(root, source).filter((block) => blockText(block).includes(quote));
  const closest = matches.filter((block) => !matches.some((other) => other !== block && block.contains(other)));
  return closest.length === 1 ? closest[0] ?? null : null;
}

// Syntax highlighting can split a single quote across many text nodes.
function findQuoteRange(block: HTMLElement, quote: string): Range | null {
  type TextSpan = { node: Text; start: number; end: number };
  const root = block.ownerDocument;
  const needle = normalizeQuote(quote);
  let text = '';
  let spans: TextSpan[] = [];
  let match: Range | null = null;
  let ambiguous = false;

  function finishRun() {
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
        const first = spans.find(span => span.start <= rawStart && rawStart < span.end);
        const last = spans.find(span => span.start <= rawEnd && rawEnd < span.end);
        if (first && last) {
          match = root.createRange();
          match.setStart(first.node, rawStart - first.start);
          match.setEnd(last.node, rawEnd - last.start + 1);
        }
      }
    }
    text = '';
    spans = [];
  }

  function visit(node: Node) {
    if (node.nodeType === 3) {
      const value = (node as Text).data;
      spans.push({ node: node as Text, start: text.length, end: text.length + value.length });
      text += value;
      return;
    }
    if (node.nodeType !== 1) return;
    const element = node as HTMLElement;
    if (element.matches(excludedSelector)) {
      finishRun();
      return;
    }
    if (element.tagName === 'BR') {
      text += '\n';
      return;
    }
    const boundary = element !== block && element.matches(blockSelector);
    if (boundary) finishRun();
    for (const child of element.childNodes) visit(child);
    if (boundary) finishRun();
  }

  visit(block);
  finishRun();
  return ambiguous ? null : match;
}

export function locateCorrection(correction: Correction): boolean {
  const target = findCorrectionTarget(correction);
  if (!target) return false;
  const view = target.ownerDocument.defaultView;
  const behavior = view?.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
  const line = findQuoteRange(target, correction.quote)?.getClientRects()[0];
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

export function renderCorrections(corrections: Correction[], onSelect: (item: Correction) => void): number {
  const rendered = new Set<string>();
  const registry = globalThis.CSS?.highlights;
  const highlight = registry && typeof Highlight === 'function' ? new Highlight() : undefined;
  const fallbackBlocks = new Set<HTMLElement>();
  for (const correction of corrections) {
    if (rendered.has(correction.id)) continue;
    const target = findCorrectionTarget(correction);
    if (!target) continue;

    const range = highlight ? findQuoteRange(target, correction.quote) : null;
    if (highlight && range) highlight.add(range);
    else fallbackBlocks.add(target);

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
