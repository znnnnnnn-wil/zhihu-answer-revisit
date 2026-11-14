export const BACKEND_URL_KEY = 'backendUrl';
export const AUTO_CHECK_KEY = 'automaticTutorialChecks';
export const DEFAULT_BACKEND_URL = 'http://127.0.0.1:8000';

export function normalizeBackendUrl(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) throw new Error('请填写服务地址。');
  let url: URL;
  try { url = new URL(value.trim()); } catch { throw new Error('请填写完整地址，例如 https://api.example.com。'); }
  const local = url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname);
  if (url.protocol !== 'https:' && !local) throw new Error('云端服务需使用 HTTPS；本机可使用 HTTP。');
  if (url.username || url.password || url.href.includes('?') || url.href.includes('#')) throw new Error('服务地址不能包含账号、密码、查询参数或锚点。');
  return url.href.replace(/\/+$/, '');
}

export function backendPermission(url: string): string {
  const parsed = new URL(normalizeBackendUrl(url));
  return `${parsed.protocol}//${parsed.hostname}/*`;
}
