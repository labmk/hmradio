/* HMRadio web UI: a hash router over five screens, the shared state, the connection light.
 *
 * Plain ES modules, no build. Every screen is a hash URL, so Back is a real link and an
 * installed app (no browser chrome) can always find its way out of a sub-page.
 */
import { get } from '/api.js';
import { ic, h } from '/dom.js';
import { mount as mountNetdot } from '/netdot.js';
import { start as startPlayer, player, onChange } from '/player.js';
import * as now from '/view-now.js';
import * as radio from '/view-radio.js';
import * as library from '/view-library.js';
import * as podcasts from '/view-podcasts.js';
import * as settings from '/view-settings.js';
import * as attention from '/view-attention.js';
import * as status from '/view-status.js';

const VIEWS = {
  now: { title: 'Now playing', icon: 'now', mod: now },
  radio: { title: 'Radio', icon: 'radio', mod: radio },
  library: { title: 'Library', icon: 'library', mod: library },
  podcasts: { title: 'Podcasts', icon: 'podcast', mod: podcasts },
  settings: { title: 'Settings', icon: 'settings', mod: settings },
  attention: { title: 'Needs attention', icon: 'warning', mod: attention, tab: 'settings' },
  status: { title: 'Status', icon: 'now', mod: status, tab: 'settings' },
};

const root = document.getElementById('view');
const titleEl = document.getElementById('title');
let cleanup = null;
let current = null;

for (const a of document.querySelectorAll('#tabs a')) {
  a.querySelector('.tab-ic').replaceWith(ic(VIEWS[a.dataset.tab].icon, 24));
}

function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  const name = VIEWS[parts[0]] ? parts[0] : 'now';
  const v = VIEWS[name];
  if (cleanup) { try { cleanup(); } catch (_) { /* a view that fails to tidy must not block the next */ } }
  root.replaceChildren();
  titleEl.textContent = v.title;
  document.title = `${v.title} · HMRadio`;
  const tab = v.tab || name;
  document.getElementById('attn').toggleAttribute('aria-current', name === 'attention');
  for (const a of document.querySelectorAll('#tabs a')) {
    if (a.dataset.tab === tab) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  if (name !== current) window.scrollTo(0, 0);
  current = name;
  try {
    cleanup = v.mod.mount(root, parts.slice(1));
  } catch (e) {
    cleanup = null;
    root.append(h('div', { class: 'empty err', role: 'alert' }, h('p', {}, 'This screen failed to open.')));
    console.warn('view failed', e);
  }
}

/* The footer says what is running (version from /api/health, readable without signing in)
 * and how the page is hearing about changes. */
const versionEl = document.getElementById('version');
const foot = document.querySelector('.foot');
const liveEl = h('span', { class: 'live muted' });
foot.append(liveEl);
let haveVersion = false;
/* A page older than the daemon (a cached shell, a phone that kept the app open across an
 * update) offers a reload; it never reloads by itself (webapp.md §5b, as HMC does). The page's
 * own version is stamped into index.html when it is served. */
const mine = document.querySelector('meta[name="hmradio-version"]')?.content || '';
const updateBar = document.getElementById('update-bar');
document.getElementById('reload').addEventListener('click', () => location.reload());
async function readVersion() {
  try {
    const r = await get('/api/health', { timeout: 4000 });
    if (r && r.version) {
      versionEl.textContent = r.version; haveVersion = true;
      if (mine && !mine.startsWith('__') && r.version !== mine) updateBar.hidden = false;
    }
  } catch (_) { /* the light says so */ }
}
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') readVersion(); });
setInterval(readVersion, 30 * 60 * 1000);
let wasReachable = true;
onChange(() => {
  // Back after a gap (a restart, an update): read the version again, the page may now be old.
  if (player.reachable && !wasReachable) { readVersion(); attention.refreshAttention(); }
  wasReachable = player.reachable;
  liveEl.textContent = !player.reachable ? '· unreachable' : player.live ? '· live' : '· refreshing every 5 s';
  if (player.reachable && !haveVersion) readVersion();
});

window.addEventListener('hashchange', route);
attention.startLight(document.getElementById('attn'), document.getElementById('netdot'),
  () => mountNetdot({ ping: '/api/health', labels: { offline: 'HMRadio unreachable', rtt: 'HMRadio' } }));
startPlayer();
readVersion();
route();

if ('serviceWorker' in navigator) {
  // Registered on the first load, signed in or not: the first thing a fresh install opens
  // must already be able to open offline.
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}
