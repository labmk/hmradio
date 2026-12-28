/* Podcasts: the shows you follow (with a count of new episodes), search, add by feed address,
 * and one show's episodes at #/podcasts/<id>, each resuming where it was left. */
import { get, post, del, q } from '/api.js';
import { h, ic, well, debounce, toast, confirmDialog, fmtDur, fmtWhen } from '/dom.js';
import { player, onChange, afterPlay } from '/player.js';

function cover(src, size = 22) {
  const box = h('span', { class: 'logo' }, ic('podcast', size));
  if (src) {
    const img = h('img', { src, alt: '', loading: 'lazy' });
    img.addEventListener('load', () => box.replaceChildren(img));
  }
  return box;
}

const day = (ts) => (ts ? fmtWhen(ts).slice(0, 10) : '');

export function mount(root, parts = []) {
  return parts[0] ? mountShow(root, Number(parts[0])) : mountList(root);
}

function mountList(root) {
  let shows = [];
  let loadState = 'loading';
  const listBox = h('div', { class: 'list-box' });
  const results = h('div', { class: 'list-box', 'aria-live': 'polite' });
  const search = h('input', { type: 'search', placeholder: 'Podcast name or topic', 'aria-label': 'Search podcasts', autocomplete: 'off', enterkeyhint: 'search', id: 'podcast-search' });
  const feed = h('input', { type: 'url', required: true, autocomplete: 'off', inputmode: 'url', placeholder: 'https://…/feed.xml', id: 'add-feed' });
  const addMsg = h('p', { class: 'form-msg', role: 'status' });
  const addBtn = h('button', { type: 'submit', class: 'btn-primary' }, ic('add'), 'Follow');

  root.append(
    h('section', { class: 'sec' }, h('h2', {}, 'Your podcasts'), listBox),
    h('section', { class: 'sec' }, h('h2', {}, 'Find podcasts'), h('div', { class: 'field' }, search), results),
    h('section', { class: 'sec' }, h('h2', {}, 'Add by feed address'),
      h('form', { class: 'card', onsubmit: addByFeed },
        h('div', { class: 'field' }, h('label', { for: 'add-feed' }, 'Feed address (RSS)'), feed),
        addBtn, addMsg)));

  async function load() {
    try { shows = (await get('/api/podcasts')).items || []; loadState = 'ok'; }
    catch (_) { loadState = 'error'; }
    paint();
  }

  function paint() {
    listBox.replaceChildren();
    if (loadState === 'loading') return listBox.append(well('Loading podcasts…'));
    if (loadState === 'error') return listBox.append(well('The podcasts could not be loaded.', { action: 'Try again', onaction: load, tone: 'err' }));
    if (!shows.length) return listBox.append(well('No podcasts yet. Search below, or add one by its feed address.'));
    listBox.append(h('ul', { class: 'rows' }, shows.map((s) => h('li', { class: 'row' },
      h('a', { class: 'row-main', href: `#/podcasts/${s.id}` }, cover(s.image),
        h('span', { class: 'row-text' }, h('span', { class: 'row-title' }, s.title),
          h('span', { class: 'row-sub' }, s.error ? `Not updated: ${s.error}` : s.author || '')),
        s.new ? h('span', { class: 'chip new-chip', 'aria-label': `${s.new} new` }, `${s.new} new`) : ic('chevron', 22))))));
  }

  async function follow(url) {
    const s = await post('/api/podcasts', { feed: url }, { timeout: 30000 });
    await load();
    return s;
  }

  async function addByFeed(ev) {
    ev.preventDefault();
    addMsg.textContent = ''; addMsg.className = 'form-msg';
    addBtn.setAttribute('aria-busy', 'true'); addBtn.disabled = true;
    try { const s = await follow(feed.value.trim()); feed.value = ''; addMsg.textContent = `Following ${s.title}.`; }
    catch (e) { addMsg.textContent = e.detail || 'The podcast was not added.'; addMsg.className = 'form-msg err'; }
    addBtn.removeAttribute('aria-busy'); addBtn.disabled = false;
  }

  let seq = 0;
  async function runSearch() {
    const term = search.value.trim();
    const mine = ++seq;
    results.replaceChildren();
    if (term.length < 2) return;
    results.append(well('Searching…'));
    let found;
    try { found = (await get(`/api/podcasts/search?${q({ q: term })}`, { timeout: 15000 })).results || []; }
    catch (e) {
      if (mine !== seq) return;
      results.replaceChildren(well(e.detail || 'Search is not available right now.', { action: 'Try again', onaction: runSearch, tone: 'err' }));
      return;
    }
    if (mine !== seq) return;
    results.replaceChildren();
    if (!found.length) return results.append(well(`No podcasts found for "${term}".`));
    results.append(h('ul', { class: 'rows' }, found.map((r) => {
      const have = shows.some((s) => s.feed === r.feed);
      const btn = h('button', { type: 'button', disabled: have, 'aria-label': `Follow ${r.title}` }, have ? 'Following' : [ic('add'), 'Follow']);
      btn.addEventListener('click', async () => {
        btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
        try { await follow(r.feed); btn.removeAttribute('aria-busy'); btn.replaceChildren('Following'); }
        catch (e) { btn.removeAttribute('aria-busy'); btn.disabled = false; toast(e.detail || 'The podcast was not added.', 'err'); }
      });
      return h('li', { class: 'row' },
        h('div', { class: 'row-main static' }, cover(r.image),
          h('span', { class: 'row-text' }, h('span', { class: 'row-title' }, r.title), h('span', { class: 'row-sub' }, r.author))),
        h('div', { class: 'row-actions' }, btn));
    })));
  }
  const deb = debounce(runSearch, 400);
  search.addEventListener('input', deb);
  search.addEventListener('search', () => { deb.cancel(); runSearch(); });

  paint();
  load();
  return () => { deb.cancel(); seq++; };
}

function mountShow(root, id) {
  let data = null;
  const head = h('div', { class: 'sec-head' }, h('h2', {}, 'Podcast'));
  const box = h('div', { class: 'list-box' }, well('Loading episodes…'));
  const back = h('a', { class: 'back', href: '#/podcasts' }, ic('back', 20), 'Podcasts');
  root.append(h('section', { class: 'sec' }, back, head, box));

  async function load() {
    try { data = await get(`/api/podcasts/${id}`); }
    catch (e) { box.replaceChildren(well(e.status === 404 ? 'This podcast is not followed any more.' : 'The episodes could not be loaded.', { action: 'Try again', onaction: load, tone: 'err' })); return; }
    paint();
    if (data.show.new) post(`/api/podcasts/${id}/seen`).catch(() => {});
  }

  function playingId() {
    const s = player.state;
    return s && s.source === 'podcast' ? s.episode : null;
  }

  function paint() {
    const s = data.show;
    const unfollow = h('button', { type: 'button', class: 'btn-danger', onclick: async () => {
      if (!await confirmDialog({ title: 'Stop following?', body: `${s.title} and where you were in its episodes will be removed.`, verb: 'Unfollow' })) return;
      try { await del(`/api/podcasts/${id}`); location.hash = '#/podcasts'; }
      catch (e) { toast(e.detail || 'That did not work.', 'err'); }
    } }, 'Unfollow');
    head.replaceChildren(h('h2', {}, s.title), unfollow);
    const now = playingId();
    if (!data.episodes.length) { box.replaceChildren(well('This podcast has no episodes yet.')); return; }
    box.replaceChildren(h('ul', { class: 'rows' }, data.episodes.map((e) => {
      const left = e.played ? 'Played' : e.position > 5 ? `${fmtDur(Math.max(0, (e.duration || 0) - e.position))} left` : fmtDur(e.duration || 0);
      const on = now === e.id;
      return h('li', { class: 'row' + (on ? ' playing' : '') + (e.played ? ' played' : ''), 'data-id': e.id },
        h('button', { type: 'button', class: 'row-main', 'aria-current': on ? 'true' : null, onclick: () => play(e) },
          h('span', { class: 'row-text' },
            h('span', { class: 'row-title' }, e.title),
            h('span', { class: 'row-sub' }, [day(e.published), e.duration || e.played || e.position ? left : ''].filter(Boolean).join(' · '))),
          e.new ? h('span', { class: 'chip new-chip' }, 'New') : null,
          on ? h('span', { class: 'chip play-chip' }, 'Playing') : ic('transport-play', 22)));
    })));
  }

  async function play(e) {
    try {
      const r = await post(`/api/episodes/${e.id}/play`);
      toast(r.start > 0 ? `Resuming at ${fmtDur(r.start)}` : `Playing ${e.title}`);
      afterPlay();
    } catch (err) { toast(err.detail || 'The episode did not start.', 'err'); }
  }

  let shown = null;
  const off = onChange(() => {
    const k = playingId();
    if (k === shown || !data) return;
    shown = k;
    load();
  });
  load();
  return off;
}
