/* Now playing: what plays, from which source, and the controls for it. */
import { h, ic, iconBtn, fmtDur, debounce, toast, SOURCES } from '/dom.js';
import { player, onChange, act, setVolume } from '/player.js';
import { alarmCard } from '/alarm.js';
import { historyCard } from '/history.js';
import { similarCard } from '/similar.js';

export function mount(root) {
  const banner = h('div', { class: 'banner', role: 'alert', hidden: true },
    'The radio cannot be reached. Showing the last known state; trying again.');
  const empty = h('div', { class: 'empty' },
    h('p', {}, 'Nothing is playing.'),
    h('p', { class: 'muted' }, 'Pick a station on ', h('a', { href: '#/radio' }, 'Radio'),
      ' or a track in ', h('a', { href: '#/library' }, 'Library'), '.'));
  const hint = h('p', { class: 'muted hint' });

  const badge = h('span', { class: 'chip' });
  const art = h('div', { class: 'art' });
  const title = h('h2', { class: 'np-title' });
  const sub = h('p', { class: 'np-sub' });
  const album = h('p', { class: 'np-album muted' });
  const elapsedEl = h('span', { class: 'num' }, '0:00');
  const totalEl = h('span', { class: 'num' }, '0:00');
  const fill = h('div', { class: 'prog-fill' });
  const track = h('div', { class: 'prog-track', role: 'progressbar', 'aria-label': 'Position', 'aria-valuemin': '0' }, fill);
  const prog = h('div', { class: 'prog' }, elapsedEl, track, totalEl);

  const prev = iconBtn('transport-prev', 'Previous', () => run('prev'), { size: 28, cls: 'ibtn-lg' });
  const toggle = iconBtn('transport-play', 'Play or pause', () => run('toggle'), { size: 36, cls: 'ibtn-xl btn-primary' });
  const next = iconBtn('transport-next', 'Next', () => run('next'), { size: 28, cls: 'ibtn-lg' });
  const controls = h('div', { class: 'controls' }, prev, toggle, next);

  const volNum = h('span', { class: 'num vol-n' }, '0');
  const vol = h('input', { type: 'range', min: '0', max: '100', step: '1', value: '0', 'aria-label': 'Volume' });
  const volRow = h('label', { class: 'vol' }, ic('volume-low', 22), vol, ic('volume', 22), volNum);

  const card = h('div', { class: 'card now' },
    art,
    h('div', { class: 'meta' }, badge, title, sub, album, prog),
    controls, volRow);

  root.append(banner, empty, card, hint, similarCard(), alarmCard(), historyCard());

  async function run(name) {
    try { await act(name); } catch (e) { toast(e.detail || 'That did not work.', 'err'); }
  }

  let lastLocalVol = 0;
  const sendVol = debounce(async (v) => {
    try { await setVolume(v); } catch (e) { toast(e.detail || 'Volume was not changed.', 'err'); }
  }, 200);
  vol.addEventListener('input', () => {
    lastLocalVol = Date.now();
    volNum.textContent = vol.value;
    sendVol(Number(vol.value));
  });

  let base = 0, t0 = 0, playing = false, duration = 0, artSrc = null, shownPlaying = null;
  function paintProgress() {
    const now = playing ? base + (performance.now() - t0) / 1000 : base;
    const e = duration > 0 ? Math.min(now, duration) : now;
    elapsedEl.textContent = fmtDur(e);
    if (duration > 0) {
      fill.style.width = `${Math.min(100, (e / duration) * 100)}%`;
      track.setAttribute('aria-valuemax', String(Math.round(duration)));
      track.setAttribute('aria-valuenow', String(Math.round(e)));
    }
  }

  function paint() {
    const s = player.state;
    banner.hidden = player.reachable;
    const has = !!(s && s.source);
    empty.hidden = has || !player.loaded || (!player.reachable && !s);
    card.hidden = !has;
    for (const b of [prev, toggle, next]) b.disabled = !has;

    const av = s && s.sources ? Object.entries(s.sources).filter(([, v]) => v && v.available).map(([k]) => SOURCES[k]?.label || k) : [];
    hint.textContent = av.length
      ? `Play from ${av.join(' or ')} to the speaker "${s.name || 'HMRadio'}".` : '';
    hint.hidden = !av.length;
    if (!has) return;

    const src = SOURCES[s.source] || { label: s.source, tone: 'e' };
    badge.textContent = src.label;
    badge.style.setProperty('--tone', `var(--tone-${src.tone})`);
    badge.style.setProperty('--tint', `var(--tint-${src.tone})`);

    // A radio stream's "title" is what the station says is on; its name is the second line.
    title.textContent = s.title || s.station || src.label;
    // The daemon splits a stream's "Artist - Title", so a station line can carry the artist too.
    sub.textContent = s.source === 'radio'
      ? (s.title ? [s.artist, s.station].filter(Boolean).join(' · ') : '')
      : (s.artist || '');
    album.textContent = s.source === 'radio' ? '' : (s.album || '');
    sub.hidden = !sub.textContent; album.hidden = !album.textContent;

    // Rebuilt only when the picture changes: a push arrives every few seconds, and replacing
    // nodes under a finger makes WebKit drop the tap (the same goes for the play button below).
    if (artSrc !== (s.art || '')) {
      artSrc = s.art || '';
      art.replaceChildren();
      if (artSrc) {
        const img = h('img', { src: artSrc, alt: '' });
        img.addEventListener('error', () => { art.replaceChildren(ic('radio', 72)); });
        art.append(img);
      } else art.append(ic('radio', 72));
    }

    playing = !!s.playing;
    base = Number(s.elapsed) || 0;
    t0 = performance.now();
    duration = Number(s.duration) || 0;
    prog.hidden = false;
    totalEl.hidden = !(duration > 0);
    track.hidden = !(duration > 0);
    totalEl.textContent = fmtDur(duration);
    paintProgress();

    if (shownPlaying !== playing) {
      shownPlaying = playing;
      toggle.replaceChildren(ic(playing ? 'transport-pause' : 'transport-play', 36));
      toggle.setAttribute('aria-label', playing ? 'Pause' : 'Play');
      toggle.title = playing ? 'Pause' : 'Play';
    }

    if (Date.now() - lastLocalVol > 1500 && typeof s.volume === 'number') {
      vol.value = String(s.volume);
      volNum.textContent = String(s.volume);
    }
  }

  const off = onChange(paint);
  const tick = setInterval(() => { if (playing && !document.hidden) paintProgress(); }, 1000);
  paint();
  return () => { off(); clearInterval(tick); sendVol.cancel(); };
}
