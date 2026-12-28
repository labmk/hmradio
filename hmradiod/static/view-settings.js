/* Settings: first-run passphrase, login, then the generic settings form and the device cards.
 *
 * The form is built from GET /api/settings {schema, values}, never from a list kept here: a
 * setting added to the daemon appears in the UI with no change to this file. One control per
 * type; only the keys that changed are sent (PUT), so a stale page cannot overwrite what
 * another page saved a moment ago.
 */
import { get, post, put, del, unauth } from '/api.js';
import { h, setKids, ic, well, toast, confirmDialog, fmtWhen } from '/dom.js';
import { refreshAttention } from '/view-attention.js';

const OTHER = '\u0001other'; // the Other… choice of a list-backed string: never a real value

export function mount(root) {
  const box = h('div', { class: 'settings' });
  root.append(box);
  let dead = false;
  let openGroups = new Set();
  let busy = false;

  async function render() {
    if (busy) return;
    busy = true;
    box.replaceChildren(well('Loading…'));
    let st;
    try { st = await get('/api/auth/status'); }
    catch (e) { busy = false; if (dead) return; box.replaceChildren(well('The radio cannot be reached.', { action: 'Try again', onaction: render, tone: 'err' })); return; }
    busy = false;
    if (dead) return;
    box.replaceChildren();
    if (!st.configured) box.append(setupForm());
    else if (!st.signed_in) box.append(loginForm());
    else await signedIn();
  }

  // ---------------- passphrase forms ----------------
  function passField(id, label, autocomplete) {
    const input = h('input', { type: 'password', id, required: true, autocomplete, 'aria-label': label });
    return { input, field: h('div', { class: 'field' }, h('label', { for: id }, label), input) };
  }

  function setupForm() {
    const a = passField('pp1', 'Passphrase', 'new-password');
    const b = passField('pp2', 'Repeat the passphrase', 'new-password');
    const msg = h('p', { class: 'form-msg', role: 'alert' });
    const form = h('form', { class: 'card', onsubmit: async (ev) => {
      ev.preventDefault();
      msg.textContent = ''; msg.className = 'form-msg';
      if (!a.input.value) { msg.textContent = 'Enter a passphrase.'; msg.className = 'form-msg err'; return; }
      if (a.input.value !== b.input.value) { msg.textContent = 'The two passphrases differ.'; msg.className = 'form-msg err'; return; }
      try {
        await post('/api/auth/setup', { passphrase: a.input.value });
        refreshAttention();
        // Setting it may or may not start a session; ask, and sign in if it did not.
        const s = await get('/api/auth/status');
        if (!s.signed_in) await post('/api/auth/login', { passphrase: a.input.value });
        render();
      } catch (e) { msg.textContent = e.detail || 'The passphrase was not saved.'; msg.className = 'form-msg err'; }
    } },
      h('h2', {}, 'Set a passphrase'),
      h('p', { class: 'muted' }, 'Playing music needs no sign-in. Settings, and updates are protected by one passphrase for this radio. Choose it now.'),
      a.field, b.field,
      h('button', { type: 'submit', class: 'btn-primary' }, 'Set passphrase'), msg);
    return form;
  }

  function loginForm() {
    const a = passField('pp', 'Passphrase', 'current-password');
    const msg = h('p', { class: 'form-msg', role: 'alert' });
    return h('form', { class: 'card', onsubmit: async (ev) => {
      ev.preventDefault();
      msg.textContent = ''; msg.className = 'form-msg';
      try { await post('/api/auth/login', { passphrase: a.input.value }); refreshAttention(); render(); }
      catch (e) { msg.textContent = e.status === 401 || e.status === 403 ? 'That passphrase is not right.' : (e.detail || 'Sign-in failed.'); msg.className = 'form-msg err'; a.input.select(); }
    } },
      h('h2', {}, 'Sign in'),
      h('p', { class: 'muted' }, 'Settings are behind this radio\'s passphrase.'),
      a.field,
      h('button', { type: 'submit', class: 'btn-primary' }, 'Sign in'), msg);
  }

  // ---------------- signed in ----------------
  async function signedIn() {
    let data;
    try { data = await get('/api/settings'); }
    catch (e) {
      if (e.status === 401) return; // the unauth listener re-renders into the login form
      box.append(well('The settings could not be loaded.', { action: 'Try again', onaction: render, tone: 'err' }));
      return;
    }
    box.append(searchBar(), settingsForm(data), soundCard(), musicCard(), backupCard(), chatsCard(), apiCard(), updateCard(), healthCard(), deviceCard());
  }

  // ---------------- search ----------------
  // Filters what is on the page: a setting by its label or its group, a card by any text in it.
  // Folds holding a hit open while a search is typed and close again when it is cleared.
  function searchBar() {
    const input = h('input', { type: 'search', id: 'settings-search', placeholder: 'Search settings',
      'aria-label': 'Search settings', autocomplete: 'off', enterkeyhint: 'search' });
    const none = h('p', { class: 'muted', role: 'status' });
    const norm = (t) => t.toLowerCase().replace(/\s+/g, ' ');
    function filter() {
      const q = norm(input.value.trim());
      let hits = 0;
      for (const d of box.querySelectorAll('details.foldsec')) {
        if (!('wasOpen' in d.dataset)) d.dataset.wasOpen = d.open ? '1' : '';
        const group = norm(d.querySelector('summary').textContent);
        let n = 0;
        for (const f of d.querySelectorAll('.fold-body > .field')) {
          const ok = !q || group.includes(q) || norm(f.textContent).includes(q);
          f.hidden = !ok;
          if (ok) n++;
        }
        d.hidden = q && !n;
        if (q) d.open = n > 0; else { d.open = d.dataset.wasOpen === '1'; delete d.dataset.wasOpen; }
        hits += n;
      }
      for (const sec of box.querySelectorAll(':scope > section.sec')) {
        const ok = !q || norm(sec.textContent).includes(q);
        sec.hidden = !ok;
        if (ok && q) hits++;
      }
      none.textContent = q && !hits ? `Nothing matches “${input.value.trim()}”.` : '';
    }
    input.addEventListener('input', filter);
    return h('div', { class: 'settings-search' }, input, none);
  }

  function settingsForm({ schema = [], values = {} }) {
    const groups = new Map();
    for (const s of schema.filter((e) => !e.custom)) {
      const g = s.group || 'General';
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(s);
    }
    const controls = [];
    // What is typed now, saved or not: the Test button tries these before they are saved.
    const ctx = { typed: () => Object.fromEntries(controls.filter((c) => c.key.startsWith('assistant.'))
      .map((c) => [c.key, c.value().value ?? '']).filter(([, v]) => typeof v === 'string')) };
    const msg = h('p', { class: 'form-msg', role: 'status' });
    const save = h('button', { type: 'submit', class: 'btn-primary', disabled: true }, 'Save settings');

    const folds = [...groups.entries()].map(([g, entries], gi) => {
      const body = h('div', { class: 'fold-body' });
      for (const e of entries) {
        const c = control(e, values[e.key], refreshDirty, ctx);
        controls.push(c);
        body.append(c.el);
      }
      const d = h('details', { class: 'foldsec' }, h('summary', {}, h('span', {}, g), h('span', { class: 'fold-n' }, String(entries.length))), body);
      d.open = openGroups.has(g) || (openGroups.size === 0 && gi === 0);
      d.addEventListener('toggle', () => { if (d.open) openGroups.add(g); else openGroups.delete(g); });
      return d;
    });

    // The model list follows the provider, address and key as typed, and is read once on opening.
    if (ctx.loadModels) {
      for (const c of controls) {
        if (['assistant.provider', 'assistant.base_url', 'assistant.key'].includes(c.key)) c.el.addEventListener('change', () => ctx.loadModels());
      }
      ctx.loadModels();
    }

    function refreshDirty() {
      const n = controls.filter((c) => c.changed()).length;
      save.disabled = n === 0;
      // Only touch the label when it differs. A blur from the field fires `change` on the way
      // to the tap, and rewriting an identical label replaces the button's text node under the
      // finger: WebKit then drops the click, so Save did nothing the first time it was pressed.
      const label = n ? `Save ${n} change${n === 1 ? '' : 's'}` : 'Save settings';
      if (save.textContent !== label) save.textContent = label;
    }

    const form = h('form', { class: 'sec', novalidate: true, onsubmit: async (ev) => {
      ev.preventDefault();
      msg.textContent = ''; msg.className = 'form-msg';
      const out = {};
      let bad = null;
      for (const c of controls) {
        if (!c.changed()) continue;
        const r = c.value();
        if (r.error) { c.showError(r.error); bad = bad || c; continue; }
        c.showError('');
        out[c.key] = r.value;
      }
      if (bad) { bad.el.closest('details').open = true; bad.focus(); msg.textContent = 'Fix the marked fields first.'; msg.className = 'form-msg err'; return; }
      if (!Object.keys(out).length) return;
      save.setAttribute('aria-busy', 'true'); save.disabled = true;
      try {
        const res = await put('/api/settings', out);
        const warn = (res && res.warnings) || [];
        toast(warn.length ? `Settings saved. ${warn.join(' ')}` : 'Settings saved', warn.length ? 'err' : undefined);
        if (res && res.reboot && await confirmDialog({ title: 'Reboot now?', body: 'The new speakers work after a reboot. Playback stops for about a minute.', verb: 'Reboot' })) {
          try { await post('/api/system/reboot'); toast('Rebooting. This page reconnects when the radio is back.'); }
          catch (e) { toast(e.detail || 'The reboot did not start.', 'err'); }
        }
        // The page stays as it is: what was sent becomes the saved value, nothing is rebuilt.
        for (const c of controls) if (c.key in out) c.commit();
        save.removeAttribute('aria-busy'); refreshDirty();
      } catch (e) {
        save.removeAttribute('aria-busy'); refreshDirty();
        msg.textContent = e.detail || 'The settings were not saved.'; msg.className = 'form-msg err';
      }
    } },
      h('h2', {}, 'Settings'),
      schema.length ? folds : well('This radio has no settings to show.'),
      h('div', { class: 'save-row' }, save), msg);
    return form;
  }

  function control(e, value, onchange, ctx) {
    const id = `s-${e.key}`;
    const err = h('span', { class: 'field-err', role: 'alert' });
    let input, getRaw, orig, parse, hint = '';
    const t = e.type;
    if (t === 'bool') {
      orig = !!value;
      input = h('input', { type: 'checkbox', role: 'switch', id, checked: orig });
      getRaw = () => input.checked;
      parse = () => ({ value: input.checked });
      const el = h('div', { class: 'field' }, h('label', { class: 'sw', for: id }, h('span', {}, e.label || e.key), input), err);
      input.addEventListener('change', onchange);
      return wrap(el);
    }
    if (t === 'enum') {
      const ch = (e.choices || []).map((c) => (typeof c === 'object' ? c : { value: c, label: String(c) }));
      orig = value ?? '';
      input = h('select', { id }, ch.map((c) => h('option', { value: String(c.value) }, c.label ?? String(c.value))));
      input.value = String(orig);
      getRaw = () => input.value;
      parse = () => {
        const hit = ch.find((c) => String(c.value) === input.value);
        return { value: hit ? hit.value : input.value };
      };
    } else if (t === 'int') {
      orig = value ?? '';
      input = h('input', { type: 'number', id, step: '1', inputmode: 'numeric', min: e.min, max: e.max });
      input.value = String(orig);
      getRaw = () => input.value;
      hint = e.min != null && e.max != null ? `${e.min} to ${e.max}` : e.min != null ? `At least ${e.min}` : e.max != null ? `At most ${e.max}` : '';
      parse = () => {
        const raw = input.value.trim();
        if (raw === '' || !/^-?\d+$/.test(raw)) return { error: 'Enter a whole number.' };
        const n = Number(raw);
        if (e.min != null && n < e.min) return { error: `At least ${e.min}.` };
        if (e.max != null && n > e.max) return { error: `At most ${e.max}.` };
        return { value: n };
      };
    } else if (t === 'json') {
      orig = JSON.stringify(value ?? null, null, 2);
      input = h('textarea', { id, rows: '6', spellcheck: 'false', class: 'mono' });
      input.value = orig;
      getRaw = () => input.value;
      parse = () => { try { return { value: JSON.parse(input.value) }; } catch (x) { return { error: 'This is not valid JSON.' }; } };
      input.addEventListener('input', () => { try { JSON.parse(input.value); err.textContent = ''; } catch (_) { err.textContent = 'This is not valid JSON.'; } });
    } else if (e.choices_from) {
      // A string picked from a list the radio reads when the screen opens (the assistant's
      // models). The saved value is always offered, even when the list could not be read, and
      // "Other" takes a name the list does not have.
      orig = value ?? '';
      input = h('select', { id });
      const other = h('input', { type: 'text', id: `${id}-other`, 'aria-label': `${e.label || e.key}, other`,
        placeholder: 'Model name', autocomplete: 'off', spellcheck: 'false', hidden: true });
      const state = h('span', { class: 'hint', role: 'status' });
      getRaw = () => (input.value === OTHER ? other.value.trim() : input.value);
      parse = () => (input.value === OTHER && !getRaw() ? { error: 'Enter the model name.' } : { value: getRaw() });
      const fill = (models, auto) => {
        const cur = getRaw();
        const ids = models.map((m) => m.id);
        input.replaceChildren(h('option', { value: '' }, auto ? `Automatic (now ${auto})` : 'Automatic: the cheapest'),
          ...models.map((m) => h('option', { value: m.id }, `${m.id} · ${m.tier}`)),
          ...(cur && !ids.includes(cur) ? [h('option', { value: cur }, cur)] : []),
          h('option', { value: OTHER }, 'Other…'));
        input.value = cur;
      };
      fill([], '');
      let seq = 0;
      ctx.fillModels = (models, auto) => { seq++; fill(models, auto); state.textContent = `${models.length} models this key may use.`; state.className = 'hint'; };
      ctx.loadModels = async () => {
        const n = ++seq;
        const typed = ctx.typed();
        if ((typed['assistant.provider'] || 'none') === 'none') { fill([], ''); state.textContent = 'Choose a provider first.'; return; }
        state.textContent = 'Reading the models…'; state.className = 'hint';
        try {
          const r = await post(e.choices_from, typed, { timeout: 15000 });
          if (n === seq) ctx.fillModels(r.models || [], r.auto || '');
        } catch (x) {
          if (n !== seq) return;
          state.textContent = `The model list could not be read: ${x.detail || 'no answer'}.`; state.className = 'hint err';
        }
      };
      input.addEventListener('change', () => {
        other.hidden = input.value !== OTHER;
        if (!other.hidden) other.focus();
      });
      other.addEventListener('input', onchange);
      input.addEventListener('input', onchange);
      input.addEventListener('change', onchange);
      const el = h('div', { class: 'field' }, h('label', { for: id }, e.label || e.key), h('div', { class: 'model-pick' }, input, other), state, err);
      return wrap(el);
    } else {
      // string. A secret comes back as "" when it is set, so "" must mean unchanged and only a
      // typed value is sent; there is no way to clear one here, by design.
      orig = value ?? '';
      input = h('input', { type: e.secret ? 'password' : 'text', id, autocomplete: e.secret ? 'new-password' : 'off', placeholder: e.secret ? 'Leave empty to keep the current one' : null });
      if (!e.secret) input.value = String(orig);
      getRaw = () => input.value;
      parse = () => ({ value: input.value });
    }
    input.addEventListener('input', onchange);
    input.addEventListener('change', onchange);
    let row = input;
    if (e.test) {
      const note = h('span', { class: 'hint', role: 'status' });
      const btn = h('button', { type: 'button', onclick: async () => {
        btn.setAttribute('aria-busy', 'true'); btn.disabled = true; note.textContent = 'Testing…'; note.className = 'hint';
        try {
          const r = await post(e.test, ctx.typed());
          const how = r.automatic ? `picked automatically, ${r.tier} tier` : `${r.tier} tier`;
          note.textContent = `Works. Model in use: ${r.model} (${how}). It answered “${r.reply || '…'}”.`;
          if (ctx.fillModels) ctx.fillModels(r.models, r.automatic ? r.model : '');
        } catch (x) { note.textContent = x.detail || 'The test failed.'; note.className = 'hint err'; }
        btn.removeAttribute('aria-busy'); btn.disabled = false;
      } }, 'Test');
      row = h('div', { class: 'input-btn' }, input, btn);
      const el = h('div', { class: 'field' }, h('label', { for: id }, e.label || e.key), row,
        hint ? h('span', { class: 'hint' }, hint) : null, note, err);
      return wrap(el);
    }
    const el = h('div', { class: 'field' }, h('label', { for: id }, e.label || e.key), row,
      hint ? h('span', { class: 'hint' }, hint) : null, err);
    return wrap(el);

    function wrap(el) {
      return {
        key: e.key, el,
        focus: () => input.focus(),
        showError: (m) => { err.textContent = m; },
        changed: () => {
          if (t === 'bool') return input.checked !== orig;
          if (e.secret) return input.value !== '';
          return getRaw() !== String(orig);
        },
        value: () => parse(),
        commit: () => {
          if (t === 'bool') orig = input.checked;
          else if (e.secret) { input.value = ''; input.placeholder = 'Saved. Leave empty to keep it'; }
          else orig = getRaw();
        },
      };
    }
  }

  // ---------------- device cards ----------------
  function soundCard() {
    const note = h('p', { class: 'muted', role: 'status' }, 'Each speaker says its side. If left and right are swapped, swap the speaker wires.');
    const test = (channel, label) => {
      const btn = h('button', { type: 'button', onclick: async () => {
        btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
        try { await post('/api/system/sound-test', { channel }); note.textContent = `${label}: played. Heard it from the right place?`; }
        catch (e) { toast(e.detail || 'The test sound did not play.', 'err'); }
        btn.removeAttribute('aria-busy'); btn.disabled = false;
      } }, ic('volume'), label);
      return btn;
    };
    return h('section', { class: 'sec' }, h('h2', {}, 'Speaker test'),
      h('div', { class: 'card' }, note, h('div', { class: 'btn-row' }, test('left', 'Left'), test('right', 'Right'), test('both', 'Both'))));
  }

  function musicCard() {
    const btn = h('button', { type: 'button', onclick: async () => {
      btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
      try { await post('/api/library/update'); toast('Scanning the music'); }
      catch (e) { toast(e.detail || 'The scan did not start.', 'err'); }
      btn.removeAttribute('aria-busy'); btn.disabled = false;
    } }, ic('refresh'), 'Rescan music');
    return h('section', { class: 'sec' }, h('h2', {}, 'Music'),
      h('div', { class: 'card' }, h('p', { class: 'muted' }, 'Look for new and changed files in the library.'), btn));
  }

  /* API: one token per program (Home Assistant, an assistant over MCP); a token is shown once. */
  /* Telegram chats: a private chat that writes to the bot waits here until approved; Revoke forgets it. */
  function chatsCard() {
    const list = h('ul', { class: 'rows', id: 'tg-chats' });
    const empty = h('p', { class: 'hint' }, 'No chat has written yet. Someone who wants to use the bot writes it any message, then appears here.');
    async function load() {
      let items;
      try { items = (await get('/api/telegram/chats')).items; }
      catch (e) { list.replaceChildren(h('li', { class: 'row' }, h('div', { class: 'row-main static' }, h('span', { class: 'row-sub' }, e.detail || 'The chats could not be read.')))); return; }
      list.hidden = !items.length; empty.hidden = !!items.length;
      list.replaceChildren(...items.map((c) => {
        const acts = [];
        if (c.state === 'waiting') {
          acts.push(h('button', { type: 'button', class: 'btn-primary', onclick: async () => {
            try { await post(`/api/telegram/chats/${c.id}/approve`); toast(`${c.name} approved`); load(); refreshAttention(); }
            catch (e) { toast(e.detail || 'The chat was not approved.', 'err'); }
          } }, 'Approve'));
        }
        acts.push(h('button', { type: 'button', onclick: async () => {
          if (c.state === 'approved' && !await confirmDialog({ title: `Revoke ${c.name}?`, body: 'This chat can no longer command the radio. If it writes again, it waits again.', verb: 'Revoke' })) return;
          try { await del(`/api/telegram/chats/${c.id}`); toast(c.state === 'approved' ? `${c.name} revoked` : `${c.name} removed`); load(); refreshAttention(); }
          catch (e) { toast(e.detail || 'The chat was not changed.', 'err'); }
        } }, c.state === 'approved' ? 'Revoke' : 'Remove'));
        return h('li', { class: 'row' },
          h('div', { class: 'row-main static' }, h('span', { class: 'row-text' },
            h('span', { class: 'row-title' }, c.name),
            h('span', { class: 'row-sub' }, c.state === 'approved' ? `Approved ${fmtWhen(c.approved)}` : `Waiting, wrote ${fmtWhen(c.seen)}`))),
          h('div', { class: 'row-actions' }, acts));
      }));
    }
    load();
    return h('section', { class: 'sec' }, h('h2', {}, 'Telegram chats'),
      h('div', { class: 'card' },
        h('p', { class: 'muted' }, 'Who may command the radio from Telegram, besides the Reports chat. Approved chats use every command.'),
        list, empty));
  }

  function apiCard() {
    const list = h('ul', { class: 'rows', id: 'api-tokens' });
    const fresh = h('div', { class: 'api-fresh', hidden: true });
    const name = h('input', { type: 'text', id: 'api-name', maxlength: '60', placeholder: 'Home Assistant', autocomplete: 'off' });
    const addr = `${location.origin}/api/v1`;
    async function load() {
      let items;
      try { items = (await get('/api/tokens')).items; }
      catch (e) { list.replaceChildren(h('li', { class: 'row' }, h('div', { class: 'row-main static' }, h('span', { class: 'row-sub' }, e.detail || 'The tokens could not be read.')))); return; }
      list.hidden = !items.length;
      list.replaceChildren(...items.map((t) => {
        const revoke = h('button', { type: 'button', onclick: async () => {
          if (!await confirmDialog({ title: `Revoke ${t.name}?`, body: 'The program using this token loses access at once.', verb: 'Revoke' })) return;
          try { await del(`/api/tokens/${t.id}`); toast(`${t.name} revoked`); load(); }
          catch (e) { toast(e.detail || 'The token was not revoked.', 'err'); }
        } }, 'Revoke');
        return h('li', { class: 'row' },
          h('div', { class: 'row-main static' }, h('span', { class: 'row-text' },
            h('span', { class: 'row-title' }, t.name),
            h('span', { class: 'row-sub' }, t.last_used ? `Last used ${fmtWhen(t.last_used)}` : `Not used yet, made ${fmtWhen(t.created)}`))),
          h('div', { class: 'row-actions' }, revoke));
      }));
    }
    const make = h('button', { type: 'button', id: 'api-make', onclick: async () => {
      make.setAttribute('aria-busy', 'true'); make.disabled = true;
      try {
        const t = await post('/api/tokens', { name: name.value || 'Home Assistant' });
        name.value = '';
        const code = h('code', { class: 'api-token' }, t.token);
        const copy = h('button', { type: 'button', onclick: async () => {
          try { await navigator.clipboard.writeText(t.token); toast('Token copied'); }
          catch (_) { const r = document.createRange(); r.selectNodeContents(code); getSelection().removeAllRanges(); getSelection().addRange(r); toast('Select and copy the token'); }
        } }, 'Copy');
        fresh.replaceChildren(h('p', {}, `${t.name}: copy the token now; it is not shown again.`), code, h('div', { class: 'btn-row' }, copy));
        fresh.hidden = false;
        load();
      } catch (e) { toast(e.detail || 'The token was not made.', 'err'); }
      make.removeAttribute('aria-busy'); make.disabled = false;
    } }, 'New token');
    load();
    return h('section', { class: 'sec' }, h('h2', {}, 'API'),
      h('div', { class: 'card' },
        h('p', { class: 'muted' }, 'Other programs control the radio with a token: Home Assistant, scripts, an AI assistant.'),
        list,
        h('div', { class: 'field' }, h('label', { for: 'api-name' }, 'Program'), name),
        h('div', { class: 'btn-row' }, make), fresh,
        h('p', { class: 'hint' }, 'Address ', h('code', {}, addr), ' · ', h('a', { href: '/api/v1/openapi.json', target: '_blank', rel: 'noopener' }, 'description')),
        h('p', { class: 'hint' }, 'AI assistants (MCP) ', h('code', {}, `${location.origin}/mcp`), ' with the same token.')));
  }

  /* Backup: one file to download, and the same file restored on this or a fresh radio. */
  function backupCard() {
    const secrets = h('input', { type: 'checkbox', role: 'switch', id: 'backup-secrets' });
    const hist = h('input', { type: 'checkbox', role: 'switch', id: 'backup-history' });
    const link = h('a', { class: 'btn', id: 'backup-download', href: '/api/backup', download: '' }, ic('download'), 'Download backup');
    const sync = () => {
      const q = [secrets.checked ? 'secrets=true' : '', hist.checked ? 'history=true' : ''].filter(Boolean).join('&');
      link.href = '/api/backup' + (q ? `?${q}` : '');
    };
    secrets.addEventListener('change', sync); hist.addEventListener('change', sync);
    const file = h('input', { type: 'file', accept: 'application/json,.json', hidden: true, onchange: async () => {
      const f = file.files[0];
      file.value = '';
      if (!f) return;
      let data;
      try { data = JSON.parse(await f.text()); } catch (_) { toast('That file is not an HMRadio backup.', 'err'); return; }
      const when = data && data.created ? ` from ${fmtWhen(data.created)}` : '';
      if (!await confirmDialog({ title: 'Restore this backup?', body: `The backup${when} replaces the stations, the alarm and the settings it holds.${data && data.secrets ? '' : ' Passwords and keys stay as they are.'}`, verb: 'Restore' })) return;
      restore.setAttribute('aria-busy', 'true'); restore.disabled = true;
      try {
        const r = await post('/api/backup/restore', data, { timeout: 30000 });
        const warn = (r.warnings || []).join(' ');
        toast(`Restored ${r.stations} station${r.stations === 1 ? '' : 's'} and ${r.changed.length} setting${r.changed.length === 1 ? '' : 's'}.${warn ? ` ${warn}` : ''}`, warn ? 'err' : undefined);
        render();
      } catch (e) {
        toast(e.detail || 'The backup was not restored.', 'err');
        restore.removeAttribute('aria-busy'); restore.disabled = false;
      }
    } });
    const restore = h('button', { type: 'button', onclick: () => file.click() }, ic('upload'), 'Restore…');
    const nightly = h('p', { class: 'hint' });
    (async () => {
      try {
        const n = await get('/api/backup/nightly');
        nightly.textContent = !n.share ? 'Set a music share to keep a copy there each night.'
          : !n.on ? 'The nightly copy to the share is off (Music).'
          : n.ts ? (n.ok ? `Last nightly copy ${fmtWhen(n.ts)}: ${n.file}.` : n.error) : 'The first nightly copy goes to the share in the next update window.';
        if (n.ok === false && n.share && n.on) nightly.classList.add('err');
      } catch (_) { nightly.textContent = ''; }
    })();
    return h('section', { class: 'sec' }, h('h2', {}, 'Backup'),
      h('div', { class: 'card' },
        h('p', { class: 'muted' }, 'Settings, stations, the alarm and the podcasts in one file.'),
        h('label', { class: 'check', for: 'backup-secrets' }, 'Include passwords and keys', secrets),
        h('label', { class: 'check', for: 'backup-history' }, 'Include the play history', hist),
        h('div', { class: 'btn-row' }, link, restore), file, nightly));
  }

  /* Updates: what is installed and available, the last run, and the window it runs in. While a run
   * is going the card re-reads every few seconds; the radio's own service may restart under it. */
  function updateCard() {
    const body = h('div', { class: 'card' }, well('Loading…'));
    let again = null;
    async function load() {
      clearTimeout(again);
      if (!body.isConnected && again) return;
      let u;
      try { u = await get('/api/system/update'); }
      catch (e) {
        if (again) { again = setTimeout(load, 5000); return; }  // the radio restarts during its own update
        body.replaceChildren(well('The update state could not be read.', { action: 'Try again', onaction: load, tone: 'err' })); return;
      }
      const cand = u.candidate;
      const upToDate = !cand || cand === u.installed;
      const btn = h('button', { type: 'button', onclick: async () => {
        btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
        try { await post('/api/system/update'); toast('Update started. Playback may pause for a moment.'); refreshAttention(); }
        catch (e) { toast(e.detail || 'The update did not start.', 'err'); }
        again = setTimeout(load, 2000);
      } }, ic('download'), u.running ? 'Updating…' : 'Update now');
      if (u.running) { btn.setAttribute('aria-busy', 'true'); btn.disabled = true; }
      const result = u.running ? 'Running now' : u.ok === false ? 'Failed' : u.last_run ? 'Done' : '';
      setKids(body,
        h('dl', { class: 'facts' },
          h('dt', {}, 'Installed'), h('dd', { class: 'num' }, u.installed || 'unknown'),
          h('dt', {}, 'Available'), h('dd', { class: 'num' }, upToDate ? 'Up to date' : cand),
          h('dt', {}, 'Last run'), h('dd', {}, lastRun(u.last_run) + (result ? ` · ${result}` : '')),
          h('dt', {}, 'Automatic updates'), h('dd', {}, u.auto ? `On, ${u.window.replace('-', ' to ')}` : 'Off')),
        u.ok === false && !u.running ? h('p', { class: 'hint err' }, u.error) : null,
        btn);
      if (u.running) again = setTimeout(load, 5000);
      else if (again) { again = null; refreshAttention(); }
    }
    load();
    return h('section', { class: 'sec' }, h('h2', {}, 'Updates'), body);
  }

  /* Health: the issues the regular checks found, the system partition's protection, the channel. */
  function healthCard() {
    const body = h('div', { class: 'card' }, well('Loading…'));
    function show(r) {
      const fs = r.rootfs;
      const fsText = !fs ? 'Not set up on this machine'
        : !fs.data ? (fs.repart_pending ? 'Writable until the data partition is made at the next reboot' : 'Writable: no data partition')
        : fs.read_only ? 'Read-only' : fs.protected ? `Writable now${fs.holders.length ? ` (${fs.holders.join(', ')})` : ''}` : 'Writable';
      const list = r.issues.length
        ? h('ul', { class: 'issues' }, ...r.issues.map((i) => h('li', {}, ic('warning', 18), h('span', {}, i.text, h('small', { class: 'muted' }, ` since ${fmtWhen(i.since)}`)))))
        : h('p', { class: 'ok-line' }, ic('check', 18), r.checked_at ? 'All checks pass' : 'Not checked yet');
      const check = h('button', { type: 'button', onclick: async () => {
        check.setAttribute('aria-busy', 'true'); check.disabled = true;
        try { show(await post('/api/system/health/check')); toast('Checked'); }
        catch (e) { toast(e.detail || 'The check did not run.', 'err'); check.disabled = false; check.removeAttribute('aria-busy'); }
      } }, ic('refresh'), 'Check now');
      const test = h('button', { type: 'button', disabled: !r.channel, onclick: async () => {
        try { await post('/api/system/notify/test'); toast('Test message sent'); }
        catch (e) { toast(e.detail || 'The message was not sent.', 'err'); }
      } }, ic('share'), 'Send test message');
      const buttons = [check, test];
      if (fs && fs.data) {
        const on = !fs.protected;
        buttons.push(h('button', { type: 'button', onclick: async () => {
          if (!on && !await confirmDialog({ title: 'Make the system writable?', body: 'It stays writable after restarts until you protect it again. A power cut can then damage it.', verb: 'Make writable' })) return;
          try { await post('/api/system/protect', { on }); toast(on ? 'The system is protected' : 'The system is writable'); }
          catch (e) { toast(e.detail || 'That did not work.', 'err'); }
          load();
        } }, ic('key'), on ? 'Protect the system' : 'Make writable'));
      }
      body.replaceChildren(list,
        h('dl', { class: 'facts' },
          h('dt', {}, 'Last check'), h('dd', {}, r.checked_at ? fmtWhen(r.checked_at) : 'Never'),
          h('dt', {}, 'System partition'), h('dd', {}, fsText),
          h('dt', {}, 'Telegram'), h('dd', {}, !r.channel ? 'Not set up (Reports)' : r.send_error ? `${r.send_error}${r.queued ? `, ${r.queued} waiting` : ''}` : 'Sending')),
        h('div', { class: 'btn-row' }, ...buttons));
    }
    async function load() {
      try { show(await get('/api/system/health')); }
      catch (e) { body.replaceChildren(well('The health state could not be read.', { action: 'Try again', onaction: load, tone: 'err' })); }
    }
    load();
    return h('section', { class: 'sec' }, h('h2', {}, 'Health'), body,
      h('a', { class: 'btn', id: 'open-status', href: '#/status' }, ic('now'), 'Status: metrics and alerts'));
  }

  function deviceCard() {
    const reboot = h('button', { type: 'button', class: 'btn-danger', onclick: async () => {
      if (!await confirmDialog({ title: 'Reboot the radio?', body: 'Playback stops for about a minute while it restarts.', verb: 'Reboot' })) return;
      try { await post('/api/system/reboot'); toast('Rebooting. This page reconnects when the radio is back.'); }
      catch (e) { toast(e.detail || 'The reboot did not start.', 'err'); }
    } }, ic('power'), 'Reboot');
    const out = h('button', { type: 'button', onclick: async () => {
      try { await post('/api/auth/logout'); } catch (_) { /* the cookie is dropped client-side too */ }
      refreshAttention();
      render();
    } }, ic('logout'), 'Sign out');
    return h('section', { class: 'sec' }, h('h2', {}, 'This radio'), h('div', { class: 'card btn-row' }, out, reboot));
  }

  const onUnauth = () => { if (!dead) render(); };
  unauth.addEventListener('unauth', onUnauth);
  render();
  return () => { dead = true; unauth.removeEventListener('unauth', onUnauth); };
}

/* last_run may be a time, text, or an object with both; show what is there, in 24-hour form. */
function lastRun(v) {
  if (v == null || v === '') return 'Never';
  if (typeof v === 'number') return fmtWhen(v) || String(v);
  if (typeof v === 'string') return fmtWhen(v) && !isNaN(new Date(v)) ? fmtWhen(v) : v;
  if (typeof v === 'object') {
    const when = ['at', 'time', 'when', 'finished', 'finished_at', 'started', 'ts'].map((k) => v[k]).find((x) => x != null);
    const what = ['result', 'status', 'message', 'outcome'].map((k) => v[k]).find((x) => typeof x === 'string');
    const parts = [when != null ? fmtWhen(when) : '', what || (v.ok === true ? 'ok' : v.ok === false ? 'failed' : '')].filter(Boolean);
    return parts.join(' · ') || JSON.stringify(v);
  }
  return String(v);
}
