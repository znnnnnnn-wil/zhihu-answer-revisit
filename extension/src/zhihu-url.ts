export interface ZhihuSource {
  kind: 'article' | 'answer' | 'question';
  id: string;
}

function readUrl(value: string): URL | null {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol)
      && ['zhihu.com', 'www.zhihu.com', 'zhuanlan.zhihu.com'].includes(url.hostname) ? url : null;
  } catch {
    return null;
  }
}

/** Parse source aliases used by page metadata and stored corrections. */
export function parseZhihuSource(value: string): ZhihuSource | null {
  const url = readUrl(value);
  if (!url) return null;
  const path = url.pathname.replace(/^\/en(?=\/)/, '').replace(/\/$/, '');
  const answer = path.match(/^\/(?:question\/\d+\/)?answer\/(\d+)$/);
  if (answer?.[1]) return { kind: 'answer', id: answer[1] };
  const article = path.match(/^\/(?:p|article)\/(\d+)$/);
  if (article?.[1]) return { kind: 'article', id: article[1] };
  const question = path.match(/^\/question\/(\d+)$/);
  return question?.[1] ? { kind: 'question', id: question[1] } : null;
}

/** Browsing support remains narrower than source alias compatibility. */
export function isZhihuContent(value: string): boolean {
  const url = readUrl(value);
  const source = parseZhihuSource(value);
  if (!url || !source || source.kind === 'question' || url.protocol !== 'https:') return false;
  const path = url.pathname.replace(/\/$/, '');
  if (url.hostname === 'zhuanlan.zhihu.com') return path === `/p/${source.id}`;
  return url.hostname === 'www.zhihu.com'
    && (path === `/en/${source.kind}/${source.id}`
      || (source.kind === 'answer' && /^\/question\/\d+\/answer\/\d+$/.test(path)));
}
