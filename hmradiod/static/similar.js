/* More like this: library tracks and stations like what plays now. Loaded when opened and on
   Refresh, never by itself: the list must not move under a finger when the next song starts. */
import { h, ic, toast, well } from '/dom.js';
import { get, post } from '/api.js';
import { player, onChange, afterPlay } from '/player.js';
import { logo } from '/view-radio.js';

export function similarCard() {
  const box = h('div', { 'aria-live': 'polite' });
  const d = h('details', { class: 'foldsec similar' }, h('summary', {}, h('span', {}, 'More like this')), h('div', { class: 'fold-body' }, box));
  const sec = h('section', { class: 'sec' }, d);
  let seq = 0;

  async function run(what, fn) {
    try { await fn(); toast(`Playing ${what}`); afterPlay(); }
    catch (e) { toast(e.detail || 'That did not start.', 'err'); }
  }

  function row(icon, title, sub, onclick, action) {
    return h('li', { class: 'row' },
      h('button', { type: 'button', class: 'row-main', onclick }, icon,
        h('span', { class: 'row-text' }, h('span', { class: 'row-title' }, title), h('span', { class: 'row-sub' }, sub))),
      action ? h('div', { class: 'row-actions' }, action) : null);
  }

  function addBtn(st) {
    const b = h('button', { type: 'button', 'aria-label': `Add ${st.name}` }, ic('add'), 'Add');
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await post('/api/stations', { name: st.name, url: st.url, favicon: st.favicon || undefined }); b.replaceChildren('Added'); }
      catch (e) { b.disabled = false; toast(e.detail || 'The station was not added.', 'err'); }
    });
    return b;
  }

  async function load() {
    const mine = ++seq;
    box.replaceChildren(well('Looking…'));
    let r;
    try { r = await get('/api/recommendations', { timeout: 25000 }); }
    catch (e) {
      if (mine === seq) box.replaceChildren(well(e.detail || 'Nothing could be loaded.', { action: 'Try again', onaction: load, tone: 'err' }));
      return;
    }
    if (mine !== seq) return;
    const like = [r.artist, ...r.tags].filter(Boolean).join(' · ');
    const play = (i) => run(r.tracks[i].title, () => post('/api/library/play', { uris: r.tracks.map((t) => t.uri), pos: i }));
    box.replaceChildren(h('div', { class: 'sec-head' },
      h('p', { class: 'muted' }, like ? `Like ${like}` : 'No artist or genre to go by for what plays now.'),
      h('button', { type: 'button', class: 'btn-quiet', onclick: load }, 'Refresh')));
    if (r.tracks.length) {
      box.append(h('div', { class: 'sec-head' }, h('h3', {}, 'From your library'),
        h('button', { type: 'button', class: 'btn-primary', onclick: () => play(0) }, ic('transport-play'), 'Play all')),
      h('ul', { class: 'rows' }, r.tracks.map((t, i) => row(h('span', { class: 'logo' }, ic('note', 22)), t.title,
        [t.artist, t.album].filter(Boolean).join(' · '), () => play(i)))));
    }
    if (r.stations.length) {
      box.append(h('h3', {}, 'Stations'), h('ul', { class: 'rows' }, r.stations.map((st) => row(logo(st.favicon), st.name,
        [st.country, st.codec, st.bitrate ? `${st.bitrate} kbps` : ''].filter(Boolean).join(' · '),
        () => run(st.name, () => post('/api/stations/play', { name: st.name, url: st.url, favicon: st.favicon })), addBtn(st)))));
    }
    if (r.error) box.append(h('p', { class: 'muted' }, r.error));
    else if (like && !r.tracks.length && !r.stations.length) box.append(h('p', { class: 'muted' }, 'Nothing similar was found.'));
  }

  d.addEventListener('toggle', () => { if (d.open) load(); else { seq++; box.replaceChildren(); } });
  const paint = () => { sec.hidden = !(player.state && player.state.source); };
  onChange(paint);
  paint();
  return sec;
}
