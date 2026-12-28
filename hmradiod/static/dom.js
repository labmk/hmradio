/* Small DOM helpers. Text always goes in through textContent, never innerHTML: station names,
 * track titles and tags come from the network and from files on a share, i.e. not from us. */
import { icon, has } from '/icons.js';
import { GLYPHS } from '/glyphs.js';

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  add(el, kids);
  return el;
}

function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
}

export function ic(name, size = 20) {
  const t = document.createElement('template');
  if (has(name)) t.innerHTML = icon(name, { size });
  else if (GLYPHS[name]) {
    t.innerHTML = `<svg class="ic" viewBox="0 0 24 24" width="${size}" height="${size}" fill="currentColor" aria-hidden="true" focusable="false">${GLYPHS[name]}</svg>`;
  }
  return t.content.firstElementChild || document.createTextNode('');
}

/* An icon button always carries a name for a screen reader: an icon-only control that says
 * nothing is no label at all (blocks/ui.md). */
export function iconBtn(name, label, onclick, { cls = '', size = 22, disabled = false } = {}) {
  return h('button', { type: 'button', class: `ibtn ${cls}`, 'aria-label': label, title: label, onclick, disabled }, ic(name, size));
}

/* Replace what an element holds. The browser's own replaceChildren prints a null child as the word
 * "null"; this skips it, as h() does. */
export const setKids = (el, ...kids) => { el.replaceChildren(); add(el, kids); };

export const clear = (el) => { el.replaceChildren(); return el; };

/* mm:ss for a duration. A duration is not a time of day, so the 24-hour rule does not apply. */
export function fmtDur(s) {
  s = Math.max(0, Math.round(Number(s) || 0));
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, '0')}`;
}

/* A time of day or a date and time is ALWAYS 24-hour: "14:05", never "2:05 PM", whatever the
 * device's own setting (blocks/i18n.md). hourCycle alone is not honoured by every engine for
 * every locale, so the pieces are built by hand from a fixed-locale formatter. */
export function fmtWhen(v) {
  if (v == null || v === '') return '';
  let d;
  if (typeof v === 'number') d = new Date(v < 1e12 ? v * 1000 : v);
  else if (typeof v === 'string') d = new Date(v);
  else return '';
  if (isNaN(d)) return typeof v === 'string' ? v : '';
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export function debounce(fn, ms) {
  let t;
  const run = (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
  run.cancel = () => clearTimeout(t);
  return run;
}

/* A state well for a list: empty, error, loading. Every list shows one of these instead of
 * a blank space, because blank reads as broken. */
export function well(text, { action, onaction, tone = '' } = {}) {
  return h('div', { class: `empty ${tone}`, role: tone === 'err' ? 'alert' : 'status' },
    h('p', {}, text),
    action ? h('button', { type: 'button', onclick: onaction }, action) : null);
}

/* Confirmation as a modal <dialog>: a destructive verb is never one tap away, and the button
 * says the verb, not "OK" (style.md: destructive controls carry the word). */
export function confirmDialog({ title, body, verb }) {
  return new Promise((resolve) => {
    const dlg = h('dialog', { class: 'dlg' },
      h('form', { method: 'dialog' },
        h('h2', {}, title),
        body ? h('p', {}, body) : null,
        h('div', { class: 'dlg-actions' },
          h('button', { value: 'cancel', class: 'btn-quiet' }, 'Cancel'),
          h('button', { value: 'ok', class: 'btn-danger' }, verb))));
    dlg.addEventListener('close', () => { const ok = dlg.returnValue === 'ok'; dlg.remove(); resolve(ok); });
    dlg.addEventListener('cancel', () => { dlg.returnValue = 'cancel'; });
    document.body.append(dlg);
    dlg.showModal();
  });
}

let toastTimer;
export function toast(text, tone = '') {
  let t = document.getElementById('toast');
  if (!t) { t = h('div', { id: 'toast', class: 'toast', role: 'status', 'aria-live': 'polite' }); document.body.append(t); }
  t.className = `toast show ${tone}`;
  t.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), tone === 'err' ? 6000 : 2500);
}

export const SOURCES = {
  radio: { label: 'Radio', tone: 'a' },
  library: { label: 'Library', tone: 'd' },
  spotify: { label: 'Spotify', tone: 'c' },
  airplay: { label: 'AirPlay', tone: 'b' },
  podcast: { label: 'Podcast', tone: 'e' },
  catalogue: { label: 'Free music', tone: 'd' },
};
