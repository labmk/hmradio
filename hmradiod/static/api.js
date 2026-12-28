/* Thin fetch wrapper for the daemon's JSON API.
 *
 * Every call has a deadline: a link that drops packets never rejects, so without one a
 * screen would show its spinner for as long as somebody cared to look (design/webapp.md,
 * section 5). A 401 is announced so the Settings screen can fall back to the login form
 * even when the session cookie expired under an open page.
 */
export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `HTTP ${status}`);
    this.status = status;
    this.detail = detail || '';
  }
}

export const unauth = new EventTarget();

export async function api(path, { method = 'GET', body, timeout = 8000 } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeout);
  const init = { method, signal: ctl.signal, cache: 'no-store', headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new ApiError(0, 'The radio cannot be reached.');
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  const text = await res.text().catch(() => '');
  if (text) { try { data = JSON.parse(text); } catch (_) { data = text; } }
  if (!res.ok) {
    let detail = '';
    if (data && typeof data === 'object') {
      detail = typeof data.detail === 'string' ? data.detail
        : Array.isArray(data.detail) ? data.detail.map((d) => d.msg || '').filter(Boolean).join('; ')
        : (data.error || data.message || '');
    }
    if (res.status === 401) unauth.dispatchEvent(new Event('unauth'));
    throw new ApiError(res.status, detail);
  }
  return data;
}

export const get = (p, o) => api(p, o);
export const post = (p, body, o) => api(p, { method: 'POST', body: body ?? {}, ...o });
export const put = (p, body, o) => api(p, { method: 'PUT', body, ...o });
export const del = (p, o) => api(p, { method: 'DELETE', ...o });
export const q = (obj) => Object.entries(obj)
  .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');
