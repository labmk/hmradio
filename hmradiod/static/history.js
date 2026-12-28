/* History: what played and what made it play or stop, newest first. Loaded when opened and
   refreshed while open as the playback changes. */
import { h, SOURCES } from '/dom.js';
import { api } from '/api.js';
import { onChange } from '/player.js';

const pad = (n) => String(n).padStart(2, '0');

function when(ts) {
  const d = new Date(ts * 1000);
  const today = new Date().toDateString() === d.toDateString();
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return today ? t : `${d.getDate()}.${pad(d.getMonth() + 1)}. ${t}`;
}

export function historyCard() {
  const list = h('ol', { class: 'history' });
  const note = h('p', { class: 'muted', role: 'status' });
  const d = h('details', { class: 'foldsec' }, h('summary', {}, h('span', {}, 'History')), h('div', { class: 'fold-body' }, note, list));
  let timer = 0, last = '';

  async function load() {
    try {
      const r = await api('/api/history?limit=60');
      const items = r.items || [];
      const key = JSON.stringify(items[0] || null) + items.length;
      if (key === last) return;
      last = key;
      note.textContent = items.length ? '' : 'Nothing has played yet.';
      list.replaceChildren(...items.map((i) => {
        const what = [i.title, i.artist].filter(Boolean).join(' · ') || i.station || SOURCES[i.source]?.label || i.source || '—';
        const src = SOURCES[i.source]?.label || i.source;
        const verb = i.event === 'play' ? 'Played' : 'Stopped';
        return h('li', {},
          h('span', { class: 'num muted' }, when(i.ts)),
          h('span', { class: 'h-what' }, what, i.station && i.title ? h('small', { class: 'muted' }, ` · ${i.station}`) : null),
          h('small', { class: 'muted' }, `${verb}${src ? ` · ${src}` : ''} · by ${i.cause || 'unknown'}`));
      }));
    } catch (e) { note.textContent = 'The history could not be loaded.'; }
  }
  d.addEventListener('toggle', () => { if (d.open) load(); });
  onChange(() => {
    if (!d.open) return;
    clearTimeout(timer);
    timer = setTimeout(load, 1500);
  });
  return h('section', { class: 'sec' }, d);
}
