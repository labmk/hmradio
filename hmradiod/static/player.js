/* The player state: one place that knows what is playing, however it learned it.
 *
 * Live over WS /api/events. When the socket is down (a proxy that does not pass upgrades, the
 * daemon restarting) the state is polled from GET /api/state every 5 s, so the page keeps
 * moving; the socket keeps retrying in the background and takes over again when it connects.
 * `reachable` is false only when the poll or the socket both fail: that is the "daemon
 * unreachable" state the screens show.
 */
import { get, post } from '/api.js';

const POLL_MS = 5000;
const BACKOFF = [1000, 2000, 4000, 8000, 15000];

export const player = {
  state: null,        // last state object, or null before the first answer
  live: false,        // the socket is open
  reachable: true,    // the last answer came back
  loaded: false,      // at least one answer, good or bad, has arrived
};

const bus = new EventTarget();
export const onChange = (fn) => {
  bus.addEventListener('change', fn);
  return () => bus.removeEventListener('change', fn);
};
const emit = () => bus.dispatchEvent(new Event('change'));

function accept(s) {
  player.state = s;
  player.reachable = true;
  player.loaded = true;
  emit();
}

export async function refresh() {
  try {
    accept(await get('/api/state', { timeout: 4000 }));
  } catch (_) {
    player.reachable = false;
    player.loaded = true;
    emit();
  }
}

let ws = null;
let attempt = 0;
let pollTimer = null;

function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
}
function stopPolling() { clearInterval(pollTimer); pollTimer = null; }

function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  let sock;
  try { sock = new WebSocket(`${proto}://${location.host}/api/events`); } catch (_) { return later(); }
  ws = sock;
  sock.onopen = () => { attempt = 0; player.live = true; stopPolling(); emit(); };
  sock.onmessage = (ev) => { try { accept(JSON.parse(ev.data)); } catch (_) { /* a bad frame is skipped */ } };
  sock.onclose = () => {
    if (ws === sock) ws = null;
    const wasLive = player.live;
    player.live = false;
    startPolling();
    if (wasLive) refresh();
    emit();
    later();
  };
  sock.onerror = () => { try { sock.close(); } catch (_) { /* already closed */ } };
}
function later() {
  const wait = BACKOFF[Math.min(attempt++, BACKOFF.length - 1)];
  setTimeout(connect, wait);
}

export function start() {
  refresh();
  startPolling();      // until the socket proves it is open
  connect();
  document.addEventListener('visibilitychange', () => { if (!document.hidden && !player.live) refresh(); });
}

/* Transport actions. The answer arrives as a push; where there is no push, ask once. */
export async function act(name) {
  await post(`/api/player/${name}`);
  if (!player.live) await refresh();
}
export async function setVolume(level) {
  await post('/api/volume', { level });
  if (!player.live) await refresh();
}
export const afterPlay = () => setTimeout(refresh, 400);
