/* Radio: saved stations (play, reorder, delete), search, add by address. */
import { get, post, del, q } from '/api.js';
import { h, ic, iconBtn, well, debounce, toast, confirmDialog } from '/dom.js';
import { player, onChange, afterPlay } from '/player.js';

const listOf = (r, key) => (Array.isArray(r) ? r : (r && r[key]) || []);

export function logo(src) {
  const box = h('span', { class: 'logo' }, ic('radio', 22));
  if (src) {
    const img = h('img', { src, alt: '', loading: 'lazy' });
    img.addEventListener('load', () => box.replaceChildren(img));
  }
  return box;
}

export function mount(root) {
  let stations = [];
  let editing = false;
  let loadState = 'loading';   // loading | ok | error

  const listBox = h('div', { class: 'list-box' });
  const editBtn = h('button', { type: 'button', class: 'btn-quiet', onclick: () => { editing = !editing; paintList(); } }, 'Edit');
  const results = h('div', { class: 'list-box', 'aria-live': 'polite' });
  const search = h('input', { type: 'search', placeholder: 'Station name, country or genre', 'aria-label': 'Search stations', autocomplete: 'off', enterkeyhint: 'search' });
  const name = h('input', { type: 'text', required: true, autocomplete: 'off', placeholder: 'Station name', id: 'add-name' });
  const url = h('input', { type: 'url', required: true, autocomplete: 'off', inputmode: 'url', placeholder: 'https://…/stream', id: 'add-url' });
  const addMsg = h('p', { class: 'form-msg', role: 'status' });

  root.append(
    h('section', { class: 'sec' },
      h('div', { class: 'sec-head' }, h('h2', {}, 'Saved stations'), editBtn),
      listBox),
    h('section', { class: 'sec' },
      h('h2', {}, 'Find stations'),
      h('div', { class: 'field' }, search),
      results),
    h('section', { class: 'sec' },
      h('h2', {}, 'Add by address'),
      h('form', { class: 'card', id: 'add-form', onsubmit: addByAddress },
        h('div', { class: 'field' }, h('label', { for: 'add-name' }, 'Name'), name),
        h('div', { class: 'field' }, h('label', { for: 'add-url' }, 'Stream address'), url),
        h('button', { type: 'submit', class: 'btn-primary' }, ic('add'), 'Add station'),
        addMsg)));

  async function load() {
    try {
      stations = listOf(await get('/api/stations'), 'stations');
      loadState = 'ok';
    } catch (e) { loadState = 'error'; }
    paintList();
  }

  function isPlaying(st) {
    const s = player.state;
    return !!(s && s.source === 'radio' && s.station && s.station === st.name);
  }

  function paintList() {
    editBtn.textContent = editing ? 'Done' : 'Edit';
    editBtn.hidden = !stations.length;
    listBox.replaceChildren();
    if (loadState === 'loading') return listBox.append(well('Loading stations…'));
    if (loadState === 'error') return listBox.append(well('The stations could not be loaded.', { action: 'Try again', onaction: load, tone: 'err' }));
    if (!stations.length) return listBox.append(well('No stations yet. Search below, or add one by its address.'));
    const ul = h('ul', { class: 'rows' });
    stations.forEach((st, i) => {
      const li = h('li', { class: 'row' + (isPlaying(st) ? ' playing' : ''), 'data-id': st.id });
      const label = h('span', { class: 'row-text' },
        h('span', { class: 'row-title' }, st.name),
        h('span', { class: 'row-sub' }, [st.country, st.codec, st.bitrate ? `${st.bitrate} kbps` : ''].filter(Boolean).join(' · ') || hostOf(st.url)));
      if (!editing) {
        li.append(h('button', {
          type: 'button', class: 'row-main', 'aria-current': isPlaying(st) ? 'true' : null,
          onclick: () => play(st),
        }, logo(st.favicon), label, isPlaying(st) ? h('span', { class: 'chip play-chip' }, 'Playing') : ic('transport-play', 22)));
      } else {
        li.append(h('div', { class: 'row-main static' }, logo(st.favicon), label),
          h('div', { class: 'row-actions' },
            iconBtn('chev-up', `Move ${st.name} up`, () => move(i, -1), { disabled: i === 0 }),
            iconBtn('chev-down', `Move ${st.name} down`, () => move(i, 1), { disabled: i === stations.length - 1 }),
            h('button', { type: 'button', class: 'btn-danger', onclick: () => remove(st) }, 'Delete')));
      }
      ul.append(li);
    });
    listBox.append(ul);
  }

  async function play(st) {
    try { await post(`/api/stations/${encodeURIComponent(st.id)}/play`); toast(`Playing ${st.name}`); afterPlay(); }
    catch (e) { toast(e.detail || 'The station did not start.', 'err'); }
  }

  async function move(i, d) {
    const j = i + d;
    if (j < 0 || j >= stations.length) return;
    [stations[i], stations[j]] = [stations[j], stations[i]];
    paintList();
    try { await post('/api/stations/order', { ids: stations.map((s) => s.id) }); }
    catch (e) { toast(e.detail || 'The order was not saved.', 'err'); load(); }
  }

  async function remove(st) {
    if (!await confirmDialog({ title: 'Delete this station?', body: `${st.name} will be removed from your stations.`, verb: 'Delete station' })) return;
    try { await del(`/api/stations/${encodeURIComponent(st.id)}`); await load(); toast('Station deleted'); }
    catch (e) { toast(e.detail || 'The station was not deleted.', 'err'); }
  }

  async function addStation(body) {
    await post('/api/stations', body);
    await load();
  }

  async function addByAddress(ev) {
    ev.preventDefault();
    addMsg.textContent = ''; addMsg.className = 'form-msg';
    try {
      await addStation({ name: name.value.trim(), url: url.value.trim() });
      name.value = ''; url.value = '';
      addMsg.textContent = 'Station added.';
    } catch (e) {
      addMsg.textContent = e.detail || 'The station was not added.';
      addMsg.className = 'form-msg err';
    }
  }

  // ---- search ----
  let seq = 0;
  async function runSearch() {
    const term = search.value.trim();
    const mine = ++seq;
    results.replaceChildren();
    if (!term) return;
    results.append(well('Searching…'));
    let found;
    try { found = listOf(await get(`/api/stations/search?${q({ q: term })}`, { timeout: 15000 }), 'results'); }
    catch (e) {
      if (mine !== seq) return;
      results.replaceChildren(well('Search is not available right now.', { action: 'Try again', onaction: runSearch, tone: 'err' }));
      return;
    }
    if (mine !== seq) return;
    results.replaceChildren();
    if (!found.length) return results.append(well(`No stations found for "${term}".`));
    const ul = h('ul', { class: 'rows' });
    for (const r of found) {
      const saved = stations.some((s) => s.url === r.url);
      const btn = h('button', { type: 'button', disabled: saved, 'aria-label': `Add ${r.name}` }, saved ? 'Added' : [ic('add'), 'Add']);
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        try {
          await addStation({ name: r.name, url: r.url, favicon: r.favicon || undefined });
          btn.replaceChildren('Added');
        } catch (e) { btn.disabled = false; toast(e.detail || 'The station was not added.', 'err'); }
      });
      ul.append(h('li', { class: 'row' },
        h('div', { class: 'row-main static' }, logo(r.favicon),
          h('span', { class: 'row-text' },
            h('span', { class: 'row-title' }, r.name),
            h('span', { class: 'row-sub' }, [r.country, r.codec, r.bitrate ? `${r.bitrate} kbps` : ''].filter(Boolean).join(' · ')))),
        h('div', { class: 'row-actions' }, btn)));
    }
    results.append(ul);
  }
  const deb = debounce(runSearch, 400);
  search.addEventListener('input', deb);
  search.addEventListener('search', () => { deb.cancel(); runSearch(); });

  // Repaint only when the playing station changes: a state push arrives every few seconds
  // and rebuilding the rows would reload every logo and drop a tap in flight.
  let shown = '';
  const off = onChange(() => {
    const s = player.state;
    const key = s && s.source === 'radio' ? s.station : '';
    if (key === shown) return;
    shown = key;
    if (loadState === 'ok' && !editing) paintList();
  });
  paintList();
  load();
  return () => { off(); deb.cancel(); seq++; };
}

function hostOf(u) { try { return new URL(u).host; } catch (_) { return u || ''; } }
