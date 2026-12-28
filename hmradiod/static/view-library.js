/* Library: Folders, Artists -> Albums -> Album tracks, Search, Free music (the free catalogues).
 *
 * Every level has its own hash URL (#/library/artists/<artist>/<album>) so that the Back
 * control is a real link that works from a shared address and installed, where there is no
 * browser Back button (design/webapp.md section 7).
 */
import { get, post, q } from '/api.js';
import { h, setKids, ic, well, debounce, fmtDur, toast } from '/dom.js';
import { afterPlay } from '/player.js';

const enc = encodeURIComponent;
const EMPTY = 'The library is empty. Put music on the share, then use Rescan music in Settings.';

const nameOf = (x, ...keys) => (typeof x === 'string' ? x : keys.map((k) => x && x[k]).find(Boolean) || '');
const arr = (r, key) => (Array.isArray(r) ? r : (r && r[key]) || []);

export function mount(root, parts) {
  const tab = ['folders', 'artists', 'search', 'free'].includes(parts[0]) ? parts[0] : 'folders';
  const tabs = h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Library' },
    ...[['folders', 'Folders'], ['artists', 'Artists'], ['search', 'Search'], ['free', 'Free']].map(([k, l]) =>
      h('a', { href: `#/library/${k}`, role: 'tab', 'aria-selected': String(k === tab), class: k === tab ? 'on' : '' }, l)));
  const body = h('div', { class: 'lib-body' });
  root.append(tabs, body);

  let cleanup = () => {};
  const go = { folders, artists, search, free }[tab];
  go(body, parts.slice(1)).then?.((c) => { if (typeof c === 'function') cleanup = c; });
  return () => cleanup();
}

/* ---- shared pieces ---- */

function backLink(href, text = 'Back') {
  return h('a', { class: 'back', href }, ic('back', 20), text);
}

async function playTracks(tracks, pos) {
  try {
    await post('/api/library/play', { uris: tracks.map((t) => t.uri), pos });
    toast(`Playing ${tracks[pos].title || 'track'}`);
    afterPlay();
  } catch (e) { toast(e.detail || 'The track did not start.', 'err'); }
}

function trackList(tracks, { showNo = false } = {}) {
  const ul = h('ul', { class: 'rows' });
  tracks.forEach((t, i) => {
    ul.append(h('li', { class: 'row' },
      h('button', { type: 'button', class: 'row-main', onclick: () => playTracks(tracks, i) },
        h('span', { class: 'logo' }, showNo && t.track ? h('span', { class: 'num' }, String(t.track)) : ic('note', 22)),
        h('span', { class: 'row-text' },
          h('span', { class: 'row-title' }, t.title || t.uri),
          h('span', { class: 'row-sub' }, [t.artist, t.album].filter(Boolean).join(' · '))),
        t.duration > 0 ? h('span', { class: 'num dur' }, fmtDur(t.duration)) : null)));
  });
  return ul;
}

function linkRows(items) {
  const ul = h('ul', { class: 'rows' });
  for (const it of items) {
    ul.append(h('li', { class: 'row' },
      h('a', { class: 'row-main', href: it.href },
        h('span', { class: 'logo' }, ic(it.icon, 22)),
        h('span', { class: 'row-text' }, h('span', { class: 'row-title' }, it.title), it.sub ? h('span', { class: 'row-sub' }, it.sub) : null),
        ic('chevron', 22))));
  }
  return ul;
}

const playAll = (tracks) => h('button', { type: 'button', class: 'btn-primary', onclick: () => playTracks(tracks, 0) }, ic('transport-play'), 'Play all');

async function load(body, fn) {
  body.replaceChildren(well('Loading…'));
  try { return await fn(); }
  catch (e) {
    body.replaceChildren(well(e.status === 0 ? 'The radio cannot be reached.' : 'The library could not be read.',
      { action: 'Try again', onaction: () => load(body, fn), tone: 'err' }));
    return null;
  }
}

/* ---- folders ---- */

async function folders(body, [path = '']) {
  const parts = path ? path.split('/') : [];
  const r = await load(body, () => get(`/api/library/browse?${q({ path })}`));
  if (!r) return;
  const dirs = arr(r.dirs ? r : { dirs: [] }, 'dirs');
  const tracks = r.tracks || [];
  body.replaceChildren();

  const crumbs = h('nav', { class: 'crumbs', 'aria-label': 'Folder' },
    h('a', { href: '#/library/folders' }, 'Library'),
    ...parts.flatMap((p, i) => [h('span', { 'aria-hidden': 'true' }, '/'),
      i === parts.length - 1 ? h('span', { class: 'cur', 'aria-current': 'page' }, p)
        : h('a', { href: `#/library/folders/${enc(parts.slice(0, i + 1).join('/'))}` }, p)]));
  body.append(crumbs);
  if (parts.length) {
    const up = parts.slice(0, -1).join('/');
    body.append(h('div', { class: 'sec-head' }, backLink(up ? `#/library/folders/${enc(up)}` : '#/library/folders'), tracks.length ? playAll(tracks) : null));
  } else if (tracks.length) body.append(h('div', { class: 'sec-head' }, h('span'), playAll(tracks)));

  if (!dirs.length && !tracks.length) {
    body.append(well(parts.length ? 'This folder is empty.' : EMPTY));
    return;
  }
  if (dirs.length) body.append(linkRows(dirs.map((d) => ({ href: `#/library/folders/${enc(d.path)}`, icon: 'folder', title: d.name || d.path }))));
  if (tracks.length) body.append(trackList(tracks));
}

/* ---- artists, albums, album ---- */

async function artists(body, [artist, album]) {
  if (artist && album) return albumView(body, artist, album);
  if (artist) return albumsView(body, artist);
  const r = await load(body, () => get('/api/library/artists'));
  if (!r) return;
  const list = arr(r, 'artists').map((a) => nameOf(a, 'artist', 'name')).filter(Boolean);
  body.replaceChildren();
  if (!list.length) return body.append(well(EMPTY));
  body.append(linkRows(list.map((a) => ({ href: `#/library/artists/${enc(a)}`, icon: 'account', title: a }))));
}

async function albumsView(body, artist) {
  const r = await load(body, () => get(`/api/library/albums?${q({ artist })}`));
  if (!r) return;
  const list = arr(r, 'albums').map((a) => nameOf(a, 'album', 'name', 'title')).filter(Boolean);
  body.replaceChildren(h('div', { class: 'sec-head' }, backLink('#/library/artists'), h('h2', { class: 'grow' }, artist)));
  if (!list.length) return body.append(well('No albums for this artist.'));
  body.append(linkRows(list.map((a) => ({ href: `#/library/artists/${enc(artist)}/${enc(a)}`, icon: 'album', title: a }))));
}

async function albumView(body, artist, album) {
  const r = await load(body, () => get(`/api/library/album?${q({ artist, album })}`));
  if (!r) return;
  const tracks = arr(r, 'tracks');
  body.replaceChildren(
    h('div', { class: 'sec-head' }, backLink(`#/library/artists/${enc(artist)}`), tracks.length ? playAll(tracks) : null),
    h('h2', {}, album), h('p', { class: 'muted' }, artist));
  if (!tracks.length) return body.append(well('This album has no tracks.'));
  body.append(trackList(tracks, { showNo: true }));
}

/* ---- search ---- */

async function search(body) {
  const input = h('input', { type: 'search', placeholder: 'Title, artist or album', 'aria-label': 'Search the library', autocomplete: 'off', enterkeyhint: 'search' });
  const out = h('div', { class: 'list-box', 'aria-live': 'polite' });
  body.replaceChildren(h('div', { class: 'field' }, input), out);
  let seq = 0;
  async function run() {
    const term = input.value.trim();
    const mine = ++seq;
    out.replaceChildren();
    if (!term) return;
    out.append(well('Searching…'));
    let r;
    try { r = await get(`/api/library/search?${q({ q: term })}`); }
    catch (e) { if (mine === seq) out.replaceChildren(well('Search failed.', { action: 'Try again', onaction: run, tone: 'err' })); return; }
    if (mine !== seq) return;
    const tracks = arr(r, 'tracks');
    out.replaceChildren();
    if (!tracks.length) return out.append(well(`Nothing found for "${term}".`));
    out.append(trackList(tracks));
  }
  const deb = debounce(run, 350);
  input.addEventListener('input', deb);
  input.addEventListener('search', () => { deb.cancel(); run(); });
  return () => { deb.cancel(); seq++; };
}


/* ---- free catalogues: pick one, search, open an album, play ---- */

const store = {
  get(k) { try { return sessionStorage.getItem(k) || ''; } catch (_) { return ''; } },
  set(k, v) { try { sessionStorage.setItem(k, v); } catch (_) { /* private mode: the term is simply not kept */ } },
};

function freeTracks(tracks, cat) {
  const ul = h('ul', { class: 'rows' });
  tracks.forEach((t, i) => {
    ul.append(h('li', { class: 'row' },
      h('button', { type: 'button', class: 'row-main', onclick: () => playFree(tracks, i, cat) },
        coverBox(t.art),
        h('span', { class: 'row-text' },
          h('span', { class: 'row-title' }, t.title || 'Track'),
          h('span', { class: 'row-sub' }, [t.artist, t.album, t.preview ? '30 s preview' : ''].filter(Boolean).join(' · '))),
        t.duration > 0 ? h('span', { class: 'num dur' }, fmtDur(t.duration)) : null)));
  });
  return ul;
}

function coverBox(src) {
  const box = h('span', { class: 'logo' }, ic('note', 22));
  if (src) {
    const img = h('img', { src, alt: '', loading: 'lazy' });
    img.addEventListener('load', () => box.replaceChildren(img));
  }
  return box;
}

async function playFree(tracks, pos, cat) {
  try {
    await post('/api/catalogues/play', { catalogue: cat, tracks, pos }, { timeout: 20000 });
    toast(`Playing ${tracks[pos].title || 'track'}`);
    afterPlay();
  } catch (e) { toast(e.detail || 'The track did not start.', 'err'); }
}

async function free(body, [cat, album]) {
  const r = await load(body, () => get('/api/catalogues'));
  if (!r) return;
  const cats = r.items || [];
  const remembered = store.get('free-cat');
  const cur = cats.find((c) => c.id === cat) || cats.find((c) => c.id === remembered) || cats[0];
  if (album) return freeAlbum(body, cur, album);

  const pick = h('select', { id: 'free-cat', 'aria-label': 'Catalogue' },
    ...cats.map((c) => h('option', { value: c.id }, c.ready ? c.name : `${c.name} (needs a key)`)));
  pick.value = cur.id;
  const input = h('input', { type: 'search', id: 'free-search', placeholder: 'Artist, title or genre', 'aria-label': 'Search the catalogue', autocomplete: 'off', enterkeyhint: 'search' });
  input.value = store.get(`free-q-${cur.id}`);
  const why = h('p', { class: 'hint' });
  const out = h('div', { class: 'list-box', 'aria-live': 'polite' });
  body.replaceChildren(h('div', { class: 'field' }, pick), h('div', { class: 'field' }, input), why, out);

  let seq = 0;
  const selected = () => cats.find((c) => c.id === pick.value);
  function showWhy() {
    const c = selected();
    why.textContent = c.ready ? '' : c.why;
    why.hidden = c.ready;
    input.disabled = !c.ready;
  }
  async function run() {
    const c = selected();
    const term = input.value.trim();
    store.set(`free-q-${c.id}`, term);
    const mine = ++seq;
    out.replaceChildren();
    if (!c.ready || term.length < 2) return;
    out.append(well('Searching…'));
    let res;
    try { res = await get(`/api/catalogues/${enc(c.id)}/search?${q({ q: term })}`, { timeout: 20000 }); }
    catch (e) { if (mine === seq) out.replaceChildren(well(e.detail || 'Search failed.', { action: 'Try again', onaction: run, tone: 'err' })); return; }
    if (mine !== seq) return;
    out.replaceChildren();
    const albums = res.albums || [];
    const tracks = res.tracks || [];
    if (!albums.length && !tracks.length) return out.append(well(`Nothing found for "${term}".`));
    if (albums.length) {
      const ul = h('ul', { class: 'rows' });
      for (const a of albums) {
        ul.append(h('li', { class: 'row' }, h('a', { class: 'row-main', href: `#/library/free/${enc(c.id)}/${enc(a.id)}` },
          coverBox(a.art), h('span', { class: 'row-text' }, h('span', { class: 'row-title' }, a.title), a.artist ? h('span', { class: 'row-sub' }, a.artist) : null),
          ic('chevron', 22))));
      }
      out.append(ul);
    }
    if (tracks.length) out.append(freeTracks(tracks, c.id));
  }
  pick.addEventListener('change', () => {
    store.set('free-cat', pick.value);
    history.replaceState(null, '', `#/library/free/${enc(pick.value)}`);
    input.value = store.get(`free-q-${pick.value}`);
    showWhy();
    run();
  });
  const deb = debounce(run, 450);
  input.addEventListener('input', deb);
  input.addEventListener('search', () => { deb.cancel(); run(); });
  showWhy();
  run();
  return () => { deb.cancel(); seq++; };
}

async function freeAlbum(body, cat, id) {
  const a = await load(body, () => get(`/api/catalogues/${enc(cat.id)}/album/${enc(id)}`, { timeout: 20000 }));
  if (!a) return;
  const tracks = a.tracks || [];
  setKids(body,
    h('div', { class: 'sec-head' }, backLink(`#/library/free/${enc(cat.id)}`, cat.name),
      tracks.length ? h('button', { type: 'button', class: 'btn-primary', onclick: () => playFree(tracks, 0, cat.id) }, ic('transport-play'), 'Play all') : null),
    h('h2', {}, a.title), a.artist ? h('p', { class: 'muted' }, a.artist) : null,
    tracks.length ? freeTracks(tracks, cat.id) : well('This item has no tracks to play.'));
}
