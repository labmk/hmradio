/* Status: the open alerts, the current values, and one metric over 24 hours, 7 days or a year.
 *
 * One series per chart, so no legend: the picker names it. The line is the average of each
 * bucket, the band behind it the lowest to highest. A crosshair with the bucket's numbers follows
 * the pointer; the values above the chart are the table view. */
import { get, q } from '/api.js';
import { h, setKids, ic, well, fmtWhen } from '/dom.js';

const GROUPS = [
  ['System', ['cpu', 'ram', 'disk_root', 'disk_data', 'temp', 'net_rx', 'net_tx']],
  ['Playback', ['volume', 'songs', 'play_radio', 'play_library', 'play_podcast', 'play_catalogue', 'play_spotify', 'play_airplay']],
  ['Assistant and Telegram', ['api_requests', 'api_tokens', 'api_errors', 'telegram']],
];
const SVG = 'http://www.w3.org/2000/svg';
const s = (tag, attrs = {}) => { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };
const fmt = (v, unit) => {
  if (v == null) return '—';
  const n = Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10;
  return `${n}${unit === '%' || unit === '°C' ? unit : unit ? ` ${unit}` : ''}`;
};

export function mount(root) {
  let metric = 'cpu';
  let range = '24h';
  let byName = {};
  let dead = false;
  const alerts = h('div', {});
  const facts = h('div', { class: 'status-facts' }, well('Loading…'));
  const pick = h('select', { id: 'status-metric', 'aria-label': 'Metric' });
  const seg = h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Range' });
  const chart = h('div', { class: 'chart', role: 'img' });
  const tip = h('div', { class: 'chart-tip', hidden: true });
  root.append(
    h('a', { class: 'back', href: '#/settings' }, ic('back', 20), 'Settings'),
    h('section', { class: 'sec' }, h('h2', {}, 'Alerts'), alerts),
    h('section', { class: 'sec' }, h('h2', {}, 'Now'), facts),
    h('section', { class: 'sec' }, h('h2', {}, 'Over time'), h('div', { class: 'field' }, pick), seg,
      h('div', { class: 'card chart-card' }, chart, tip)));

  for (const [k, l] of [['24h', '24 hours'], ['7d', '7 days'], ['1y', 'Year']]) {
    seg.append(h('a', { href: '#/status', role: 'tab', 'data-range': k, onclick: (ev) => { ev.preventDefault(); range = k; paintSeg(); loadSeries(); } }, l));
  }
  function paintSeg() {
    for (const a of seg.children) { const on = a.dataset.range === range; a.classList.toggle('on', on); a.setAttribute('aria-selected', String(on)); }
  }
  pick.addEventListener('change', () => { metric = pick.value; loadSeries(); });

  async function loadNow() {
    let r;
    try { r = await get('/api/metrics'); }
    catch (e) { facts.replaceChildren(well(e.status === 401 ? 'Sign in under Settings to see the status.' : 'The status could not be read.', { tone: 'err' })); return; }
    if (dead) return;
    byName = Object.fromEntries(r.metrics.map((m) => [m.name, m]));
    if (!pick.options.length) {
      for (const [g, names] of GROUPS) pick.append(h('optgroup', { label: g }, ...names.filter((n) => byName[n]).map((n) => h('option', { value: n }, byName[n].label))));
      pick.value = metric;
    }
    alerts.replaceChildren(r.alerts.length
      ? h('ul', { class: 'attn-list' }, ...r.alerts.map((a) => h('li', { class: 'attn-item', 'data-level': a.level },
        h('p', { class: 'attn-head' }, h('span', { class: 'attn-dot', 'aria-hidden': 'true' }), h('strong', {}, a.title),
          a.since ? h('span', { class: 'muted' }, `since ${fmtWhen(a.since)}`) : null),
        h('p', { class: 'attn-text' }, a.text))))
      : h('p', { class: 'ok-line' }, ic('check', 18), 'No alerts'));
    facts.replaceChildren(...GROUPS.map(([g, names]) => h('div', { class: 'card' }, h('h3', {}, g),
      h('dl', { class: 'facts' }, ...names.filter((n) => byName[n]).flatMap((n) => [h('dt', {}, byName[n].label), h('dd', { class: 'num' }, fmt(byName[n].value, byName[n].unit))])))),
    h('p', { class: 'hint' }, r.ts ? `Sampled ${fmtWhen(r.ts)} · ${Math.round(r.tokens_today)} API tokens today` : 'The first sample comes within a minute.'));
  }

  async function loadSeries() {
    const want = `${metric}/${range}`;
    chart.replaceChildren(well('Loading…'));
    let r;
    try { r = await get(`/api/metrics/series?${q({ name: metric, range })}`); }
    catch (_) { chart.replaceChildren(well('The chart could not be read.', { tone: 'err' })); return; }
    if (dead || want !== `${metric}/${range}`) return;
    draw(r.points);
  }

  function draw(points) {
    const m = byName[metric] || { label: metric, unit: '' };
    chart.setAttribute('aria-label', `${m.label} over ${range === '24h' ? '24 hours' : range === '7d' ? '7 days' : 'a year'}`);
    if (!points.length) { chart.replaceChildren(well('No samples in this range yet.')); return; }
    const W = Math.max(280, Math.round(chart.clientWidth || 640)), H = 220, L = 44, R = 8, T = 10, B = 24;
    const t0 = points[0][0], t1 = Math.max(points[points.length - 1][0], t0 + 1);
    let hi = Math.max(...points.map((p) => p[3]));
    if (m.unit === '%') hi = 100; else hi = hi <= 0 ? 1 : niceTop(hi);
    const x = (t) => L + (W - L - R) * (t - t0) / (t1 - t0);
    const y = (v) => T + (H - T - B) * (1 - v / hi);
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: 'chart-svg' });
    for (const f of [0, 0.5, 1]) {
      svg.append(s('line', { x1: L, x2: W - R, y1: y(hi * f), y2: y(hi * f), class: 'grid' }));
      const lab = s('text', { x: L - 6, y: y(hi * f) + 4, 'text-anchor': 'end', class: 'axis' });
      lab.textContent = fmt(hi * f, m.unit === '%' ? '%' : '');
      svg.append(lab);
    }
    for (const t of [t0, (t0 + t1) / 2, t1]) {
      const lab = s('text', { x: x(t), y: H - 6, 'text-anchor': t === t0 ? 'start' : t === t1 ? 'end' : 'middle', class: 'axis' });
      lab.textContent = range === '24h' ? fmtWhen(t).slice(11, 16) : fmtWhen(t).slice(5, 10);
      svg.append(lab);
    }
    const band = points.map((p) => `${x(p[0])},${y(p[3])}`).concat(points.slice().reverse().map((p) => `${x(p[0])},${y(p[1])}`));
    svg.append(s('polygon', { points: band.join(' '), class: 'band' }));
    svg.append(s('polyline', { points: points.map((p) => `${x(p[0])},${y(p[2])}`).join(' '), class: 'line' }));
    const cross = s('line', { y1: T, y2: H - B, class: 'cross', visibility: 'hidden' });
    const dot = s('circle', { r: 4, class: 'dot', visibility: 'hidden' });
    svg.append(cross, dot);
    const hit = s('rect', { x: L, y: T, width: W - L - R, height: H - T - B, fill: 'transparent' });
    svg.append(hit);
    const show = (ev) => {
      const box = svg.getBoundingClientRect();
      const px = L + (ev.clientX - box.left) / box.width * W - L;
      const t = t0 + (t1 - t0) * Math.max(0, Math.min(1, px / (W - L - R)));
      const p = points.reduce((a, b) => (Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a));
      cross.setAttribute('x1', x(p[0])); cross.setAttribute('x2', x(p[0])); cross.setAttribute('visibility', 'visible');
      dot.setAttribute('cx', x(p[0])); dot.setAttribute('cy', y(p[2])); dot.setAttribute('visibility', 'visible');
      tip.hidden = false;
      setKids(tip, h('strong', {}, fmtWhen(p[0])), h('span', {}, `average ${fmt(p[2], m.unit)}`),
        p[1] !== p[3] ? h('span', { class: 'muted' }, `${fmt(p[1], m.unit)} to ${fmt(p[3], m.unit)}`) : null);
      const left = (x(p[0]) / W) * box.width;
      tip.style.left = `${Math.min(Math.max(0, left - 70), box.width - 150)}px`;
    };
    const hide = () => { cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); tip.hidden = true; };
    hit.addEventListener('pointermove', show);
    hit.addEventListener('pointerdown', show);
    hit.addEventListener('pointerleave', hide);
    chart.replaceChildren(svg);
  }

  paintSeg();
  loadNow().then(loadSeries);
  const timer = setInterval(loadNow, 60000);
  return () => { dead = true; clearInterval(timer); };
}

function niceTop(v) {
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (v <= m * p) return m * p;
  return 10 * p;
}
