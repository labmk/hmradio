/* Attention: the one status light in the top right, and the screen it opens.
 *
 * After HMC's attention light: a dot in the worst open level (red, yellow, green) with the count
 * beside it, so colour is never the only signal. It is also the connection light: when the radio
 * stops answering the dot turns red and its label says so first. The items are administration,
 * so the light needs the Settings sign-in; signed out, or never read, there is no light and the
 * plain connection light (netdot) stands in. Never a green that was not computed.
 *
 * The poll uses fetch directly, not api.js: a 401 from api.js tells the Settings screen to show
 * its login form, and a background poll must not rebuild a form somebody is typing into.
 */
import { post } from '/api.js';
import { h, setKids, ic, well, toast, fmtWhen } from '/dom.js';

const POLL_MS = 60 * 1000;
const state = { data: null, net: 'ok', signedIn: false };
const subs = new Set();

async function poll() {
  let r;
  try {
    r = await fetch('/api/attention', { cache: 'no-store', signal: AbortSignal.timeout(5000) });
  } catch (_) {
    state.net = 'down';
    return emit();
  }
  state.net = 'ok';
  if (r.status === 401) { state.signedIn = false; state.data = null; return emit(); }
  if (!r.ok) { state.data = null; return emit(); }
  try { state.data = await r.json(); state.signedIn = true; } catch (_) { state.data = null; }
  emit();
}

function emit() { for (const f of subs) f(state); }

export const refreshAttention = poll;

/* The light. `netdot` is the plain connection light's element, shown only while there is no
 * attention light to carry the connection. */
export function startLight(el, netdot, startNetdot) {
  let stopNetdot = null;
  const draw = (s) => {
    const shown = !!s.data;
    el.hidden = !shown;
    if (shown) {
      if (stopNetdot) { stopNetdot(); stopNetdot = null; }
      netdot.hidden = true;
      const n = s.data.red + s.data.yellow;
      el.dataset.level = s.data.level;
      el.dataset.net = s.net;
      const what = s.data.level === 'green' ? 'nothing needs attention' : `${n} item${n === 1 ? '' : 's'} need${n === 1 ? 's' : ''} attention`;
      const label = s.net === 'down' ? `HMRadio unreachable. ${what}` : `HMRadio connected, ${what}`;
      el.title = label;
      el.setAttribute('aria-label', label);
      el.querySelector('.attn-n').textContent = n ? String(n) : '';
    } else if (!stopNetdot) {
      stopNetdot = startNetdot();
    }
  };
  subs.add(draw);
  draw(state);
  poll();
  setInterval(poll, POLL_MS);
  window.addEventListener('online', poll);
  window.addEventListener('offline', () => { state.net = 'down'; emit(); });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') poll(); });
}

/* The screen: one row per item, worst first, with the action that fixes it where there is one. */
export function mount(root) {
  const box = h('section', { class: 'sec attention' }, h('h2', {}, 'Needs attention'));
  const list = h('div', {});
  const check = h('button', { type: 'button', onclick: async () => {
    check.setAttribute('aria-busy', 'true'); check.disabled = true;
    try { await post('/api/system/health/check', {}, { timeout: 60000 }); await poll(); toast('Checked'); }
    catch (e) { toast(e.detail || 'The check did not run.', 'err'); }
    check.removeAttribute('aria-busy'); check.disabled = false;
  } }, ic('check'), 'Check now');
  box.append(list, h('div', { class: 'btn-row' }, check));
  root.append(box);

  const draw = (s) => {
    if (s.net === 'down') {
      list.replaceChildren(h('ul', { class: 'attn-list' }, item({ level: 'red', title: 'Connection', text: 'The radio does not answer. Check that it is powered and on the same network.' })));
      return;
    }
    if (!s.signedIn || !s.data) {
      list.replaceChildren(well('Sign in under Settings to see what needs attention.', { action: 'Open Settings', onaction: () => { location.hash = '#/settings'; } }));
      return;
    }
    const items = s.data.items || [];
    setKids(list, items.length
      ? h('ul', { class: 'attn-list' }, items.map(item))
      : h('p', { class: 'attn-empty' }, 'Nothing needs attention.'),
      s.data.checked_at ? h('p', { class: 'hint' }, `Last health check ${fmtWhen(s.data.checked_at)}.`) : null);
  };

  function item(i) {
    const acts = [];
    if (i.action === 'update') {
      const b = h('button', { type: 'button', class: 'btn-primary', onclick: async () => {
        b.setAttribute('aria-busy', 'true'); b.disabled = true;
        try { await post('/api/system/update'); toast('Update started. Playback may pause for a moment.'); }
        catch (e) { toast(e.detail || 'The update did not start.', 'err'); b.removeAttribute('aria-busy'); b.disabled = false; }
      } }, ic('download'), 'Update now');
      acts.push(b);
    }
    if (i.action === 'settings') {
      acts.push(h('button', { type: 'button', onclick: () => { location.hash = '#/settings'; } }, 'Open Settings'));
    }
    return h('li', { class: 'attn-item', 'data-level': i.level },
      h('p', { class: 'attn-head' }, h('span', { class: 'attn-dot', 'aria-hidden': 'true' }), h('strong', {}, i.title),
        i.since ? h('span', { class: 'muted' }, `since ${fmtWhen(i.since)}`) : null),
      h('p', { class: 'attn-text' }, i.text),
      acts.length ? h('div', { class: 'btn-row' }, acts) : null);
  }

  subs.add(draw);
  draw(state);
  poll();
  return () => subs.delete(draw);
}
