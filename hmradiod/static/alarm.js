/* The radio's one alarm: on or off, a 24-hour time, the days (Monday first), what it plays.
   No day chosen means once. Every change is saved at once; the summary comes from the radio. */
import { h, toast } from '/dom.js';
import { api } from '/api.js';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

// The same forms the Telegram bot accepts: 6:55, 06:55, 0655, 6 55. 24-hour only.
export function parseTime(text) {
  const m = /^(\d{1,2})(?:[:. ](\d{2})|(\d{2}))$/.exec(text.trim());
  if (!m || (m[1].length === 1 && m[3])) return null;
  const hr = Number(m[1]), mi = Number(m[2] ?? m[3]);
  return hr <= 23 && mi <= 59 ? [hr, mi] : null;
}

const pad = (n) => String(n).padStart(2, '0');

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dayName = (d) => DAYS[(d.getDay() + 6) % 7];

// "Mon 06:55", with the date once the weekday alone would mislead.
function moment(iso) {
  const d = new Date(iso);
  const days = Math.round((new Date(iso).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
  return `${dayName(d)} ${days > 6 ? `${d.getDate()} ${MONTHS[d.getMonth()]} ` : ''}${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function holidayText(a) {
  const cal = a.holidays || {};
  if (!cal.calendars) return 'Needs a holiday calendar: Settings › Alarm.';
  if (cal.error) return `${cal.error} The days read before still count.`;
  if (a.skip_holidays && !a.days.length) return 'An alarm that rings once rings on a holiday too.';
  if (!a.skipped) return 'Stays quiet on the days in the holiday calendar.';
  const last = new Date(new Date(a.skipped.until).getTime() - 6e4);  // the end is the moment after
  return `Quiet: ${a.skipped.title}, until ${dayName(last)} ${last.getDate()} ${MONTHS[last.getMonth()]}.`;
}

export function alarmCard() {
  const on = h('input', { type: 'checkbox', role: 'switch', id: 'alarm-on' });
  const summary = h('p', { class: 'muted', role: 'status' });
  const time = h('input', { id: 'alarm-time', inputmode: 'numeric', autocomplete: 'off', maxlength: '5',
    placeholder: '06:55', 'aria-describedby': 'alarm-time-hint', class: 'num' });
  const timeHint = h('small', { id: 'alarm-time-hint', class: 'muted' }, '24-hour, like 6:55 or 0655');
  const dayBtns = DAYS.map((d, i) => h('button', { type: 'button', 'aria-pressed': 'false', 'data-day': String(i),
    onclick: () => toggleDay(i) }, d.slice(0, 2)));
  const days = h('div', { class: 'seg days', role: 'group', 'aria-label': 'Days' }, ...dayBtns);
  const skip = h('input', { type: 'checkbox', role: 'switch', id: 'alarm-holidays', 'aria-describedby': 'alarm-holidays-hint' });
  const skipHint = h('small', { id: 'alarm-holidays-hint', class: 'muted' });
  const station = h('select', { id: 'alarm-station' });
  // A library track played on repeat when three tries at a station fail (no internet).
  const fallback = h('input', { type: 'search', id: 'alarm-fallback', list: 'alarm-fallback-list', autocomplete: 'off',
    placeholder: 'Beeping tone', 'aria-describedby': 'alarm-fallback-hint' });
  const fallbackList = h('datalist', { id: 'alarm-fallback-list' });
  const fallbackHint = h('small', { id: 'alarm-fallback-hint', class: 'muted' },
    'Played on repeat when no station starts after three tries. Type to search the music library; empty: a beeping tone.');
  const volN = h('span', { class: 'num vol-n' }, '30');
  const vol = h('input', { type: 'range', min: '5', max: '100', step: '1', id: 'alarm-vol', 'aria-label': 'Alarm volume' });

  let cur = null;
  async function save(changes) {
    try {
      cur = await api('/api/alarm', { method: 'PUT', body: changes });
    } catch (e) {
      toast(e.detail || 'The alarm was not changed.', 'err');
    }
    paint();
  }
  function toggleDay(i) {
    if (!cur) return;
    const set = new Set(cur.days);
    if (set.has(i)) set.delete(i); else set.add(i);
    save({ days: [...set].sort() });
  }
  function paint() {
    if (!cur) return;
    on.checked = cur.enabled;
    if (document.activeElement !== time && !time.hasAttribute('aria-invalid')) time.value = `${pad(cur.hour)}:${pad(cur.minute)}`;
    dayBtns.forEach((b, i) => b.setAttribute('aria-pressed', String(cur.days.includes(i))));
    if (document.activeElement !== station) station.value = cur.station == null ? '' : String(cur.station);
    if (document.activeElement !== fallback) fallback.value = cur.fallback || '';
    vol.value = String(cur.volume); volN.textContent = String(cur.volume);
    const next = cur.next ? ` Next: ${moment(cur.next)}.` : '';
    skip.checked = !!cur.skip_holidays;
    skipHint.textContent = holidayText(cur);
    summary.textContent = `${cur.text}.${next}${cur.days.length ? '' : ' Rings once, then switches off.'}`;
  }

  skip.addEventListener('change', () => save({ skip_holidays: skip.checked }));
  on.addEventListener('change', () => save({ enabled: on.checked }));
  time.addEventListener('change', () => {
    const t = parseTime(time.value);
    if (!t) { time.setAttribute('aria-invalid', 'true'); timeHint.textContent = 'Not a time: write it as 6:55 or 0655, 24-hour.'; return; }
    time.removeAttribute('aria-invalid'); timeHint.textContent = '24-hour, like 6:55 or 0655';
    time.value = `${pad(t[0])}:${pad(t[1])}`;
    save({ hour: t[0], minute: t[1], enabled: true });
  });
  station.addEventListener('change', () => save({ station: station.value ? Number(station.value) : null }));
  let found = new Set();
  let seq = 0;
  fallback.addEventListener('input', async () => {
    const q = fallback.value.trim();
    if (found.has(q)) return;
    if (q.length < 2) { fallbackList.replaceChildren(); return; }
    const n = ++seq;
    try {
      const r = await api(`/api/library/search?q=${encodeURIComponent(q)}`);
      if (n !== seq) return;
      const tracks = (r.tracks || []).slice(0, 30);
      found = new Set(tracks.map((t) => t.uri));
      fallbackList.replaceChildren(...tracks.map((t) => h('option', { value: t.uri }, [t.title, t.artist].filter(Boolean).join(' – '))));
    } catch (e) { /* the list stays as it was */ }
  });
  fallback.addEventListener('change', () => {
    const v = fallback.value.trim();
    if (!v) { save({ fallback: null }); fallbackHint.textContent = 'Empty: a beeping tone.'; return; }
    if (!found.has(v) && v !== cur?.fallback) { fallbackHint.textContent = 'Pick a track from the list.'; return; }
    save({ fallback: v });
  });
  vol.addEventListener('input', () => { volN.textContent = vol.value; });
  vol.addEventListener('change', () => save({ volume: Number(vol.value) }));

  const el = h('section', { class: 'sec alarm' }, h('h2', {}, 'Alarm'),
    h('div', { class: 'card' },
      h('label', { for: 'alarm-on' }, 'Alarm', on),
      summary,
      h('div', { class: 'field' }, h('label', { for: 'alarm-time' }, 'Time'), time, timeHint),
      h('div', { class: 'field' }, h('span', { class: 'label' }, 'Days (none: once)'), days),
      h('label', { for: 'alarm-holidays' }, 'Not on holidays', skip), h('div', { class: 'field' }, skipHint),
      h('div', { class: 'field' }, h('label', { for: 'alarm-station' }, 'Plays'), station),
      h('div', { class: 'field' }, h('label', { for: 'alarm-fallback' }, 'Without internet'), fallback, fallbackList, fallbackHint),
      h('label', { class: 'vol' }, 'Volume', vol, volN),
      h('small', { class: 'muted' }, 'Starts at 10 and rises by 10 every minute up to this volume.')));

  (async () => {
    try {
      const [a, st] = await Promise.all([api('/api/alarm'), api('/api/stations').catch(() => [])]);
      station.replaceChildren(h('option', { value: '' }, 'The last station played'),
        ...st.map((s) => h('option', { value: String(s.id) }, s.name)));
      cur = a; paint();
    } catch (e) { summary.textContent = 'The alarm could not be loaded.'; }
  })();
  return el;
}
