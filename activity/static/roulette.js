// Live roulette client: one shared European wheel per server (activity/roulette.py runs it). Everyone bets on the same
// board for BET_TIME seconds and sees each other's chips in their own colours; then the board tilts away, the wheel
// grows to the middle and the ball drops. The server decides every number; this page only animates what it's sent.
// The wheel, board and racetrack are drawn here (SVG and HTML, no image files). Sounds: roulette-sound.js (real
// recordings, off until the player turns them on). The dealer's voice: dealer-voice.js.
import { signIn, retryAfterExpiredSession, go } from './auth.js';
import { sfx, unlock, isMuted, setMuted, decodeAudio, playBuffer, startRoll, setRoll, stopRoll } from './roulette-sound.js';
import { say, hush, voiceOn, setVoiceOn, voiceAvailable, linkMute, useServerVoice, configure } from './dealer-voice.js';
import { fmt, num, sum, times, BIG_UNITS, huge } from './money.js';

configure({ key: 'roulette-voice', audio: { decodeAudio, playBuffer } });
linkMute(isMuted);

const $ = (id) => document.getElementById(id);
// A variant of the game sets these before the first message arrives (lightning-roulette.js: activity/lightning_roulette.py):
// ws (its websocket path), state(m), phase(phase, joining, prev), render(), timer(html), back(spot, stake, number),
// rules() and info(). Plain roulette sets none.
export const hooks = {};
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
{
  const p = new URLSearchParams(location.search);
  if (p.get('platform') === 'mobile' || p.get('mobile') === '1') document.body.classList.add('discord-mobile');
}

// ------------------------------------------------------------------ the wheel and the table
const ORDER = [0, 32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10, 5, 24, 16, 33, 1, 20, 14, 31, 9, 22,
  18, 29, 7, 28, 12, 35, 3, 26];
const REDS = new Set([1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36]);
const colOf = (n) => (n === 0 ? 'z' : REDS.has(n) ? 'r' : 'b');
const colName = (n) => (n === 0 ? 'zero' : REDS.has(n) ? 'red' : 'black');
const PCOL = ['#f3c450', '#36c5f0', '#ff5fa2', '#b6f24a', '#ff9f43', '#a78bfa', '#2dd4bf', '#f87171', '#e879f9', '#93c5fd'];
const CHIP_COL = ['#6f6b62', '#c9303a', '#15803d', '#30343c', '#7c3aed', '#2563eb', '#c2410c', '#be185d', '#0f766e', '#a14a08'];
const STEP = 360 / 37;

// The board in landscape units (14 x 5); phones turn it upright (5 x 14, zero at the top).
const SPOTS = []; const BY = {};
function add(s) { SPOTS.push(s); BY[s.k] = s; }
const pos = (n) => ({ c: Math.ceil(n / 3), r: 2 - ((n - 1) % 3) });
add({ k: 'n0', nums: [0], rect: { x: 0, y: 0, w: 1, h: 3 }, cls: 'z n', label: '0', name: '0' });
for (let n = 1; n <= 36; n++) { const { c, r } = pos(n); add({ k: `n${n}`, nums: [n], rect: { x: c, y: r, w: 1, h: 1 }, cls: `${colOf(n)} n`, label: n, name: String(n) }); }
for (let k = 1; k <= 3; k++) { const nums = []; for (let n = k; n <= 36; n += 3) nums.push(n); add({ k: `col${k}`, nums, rect: { x: 13, y: 3 - k, w: 1, h: 1 }, cls: 'o', label: '2:1', name: `Column ${k}` }); }
['1st 12', '2nd 12', '3rd 12'].forEach((l, i) => add({ k: `doz${i + 1}`, nums: Array.from({ length: 12 }, (_, j) => i * 12 + j + 1), rect: { x: 1 + 4 * i, y: 3, w: 4, h: 1 }, cls: 'o v', label: l, name: `${l.slice(0, 3)} dozen` }));
const ALL = Array.from({ length: 36 }, (_, i) => i + 1);
[['low', '1–18', (n) => n <= 18, '1–18'], ['even', 'Even', (n) => n % 2 === 0, 'Even'], ['red', '<i class="dia r"></i>', (n) => REDS.has(n), 'Red'],
  ['black', '<i class="dia b"></i>', (n) => !REDS.has(n), 'Black'], ['odd', 'Odd', (n) => n % 2 === 1, 'Odd'], ['high', '19–36', (n) => n > 18, '19–36']]
  .forEach(([k, l, f, nm], i) => add({ k, nums: ALL.filter(f), rect: { x: 1 + 2 * i, y: 4, w: 2, h: 1 }, cls: 'o v', label: l, name: nm }));
for (let n = 1; n <= 36; n++) {
  const { c, r } = pos(n);
  if (n % 3) add({ k: `sp${n}-${n + 1}`, nums: [n, n + 1], pt: { x: c + 0.5, y: r }, name: `Split ${n}/${n + 1}` });
  if (n <= 33) add({ k: `sp${n}-${n + 3}`, nums: [n, n + 3], pt: { x: c + 1, y: r + 0.5 }, name: `Split ${n}/${n + 3}` });
}
for (let c = 1; c <= 12; c++) add({ k: `st${c}`, nums: [3 * c - 2, 3 * c - 1, 3 * c], pt: { x: c + 0.5, y: 3 }, name: `Street ${3 * c - 2}–${3 * c}` });
for (let c = 1; c <= 11; c++) add({ k: `sl${c}`, nums: [3 * c - 2, 3 * c - 1, 3 * c, 3 * c + 1, 3 * c + 2, 3 * c + 3], pt: { x: c + 1, y: 3 }, name: `Six line ${3 * c - 2}–${3 * c + 3}` });
for (let n = 1; n <= 32; n++) if (n % 3) { const { c, r } = pos(n); add({ k: `co${n}`, nums: [n, n + 1, n + 3, n + 4], pt: { x: c + 1, y: r }, name: `Corner ${n}·${n + 1}·${n + 3}·${n + 4}` }); }
[1, 2, 3].forEach((n) => add({ k: `sp0-${n}`, nums: [0, n], pt: { x: 1, y: pos(n).r + 0.5 }, name: `Split 0/${n}` }));
add({ k: 'tr1', nums: [0, 1, 2], pt: { x: 1, y: 2 }, name: 'Trio 0·1·2' });
add({ k: 'tr2', nums: [0, 2, 3], pt: { x: 1, y: 1 }, name: 'Trio 0·2·3' });
add({ k: 'ff', nums: [0, 1, 2, 3], pt: { x: 1, y: 3 }, name: 'First four' });

// ------------------------------------------------------------------ state
let W = null;                 // welcome: pays, called bets, times
let myId = null;
let ws = null, session = null, joinInfo = null, fatal = false, retry = 0;
let offset = 0;               // the server's clock minus ours (ms)
const G = { phase: 'betting', deadline: 0, round: 0, history: [], players: new Map(), bets: {}, spin: null, wins: {}, big: null,
  la_partage: false, max_win: 0 };
const ME = { balance: 0, favs: [], can_undo: false, last: {} };
let haveState = false;
let chip = null;
let tab = 'board', view = 'all', nb = 2, favEdit = false;
let U = 40, UX = 40, UY = 40;
let pendingFly = 0;
const serverNow = () => Date.now() + offset;
let portrait = false;

// ------------------------------------------------------------------ money in short
function short(v) {
  if (huge(v)) return huge(v);
  const n = num(v);
  for (const [d, u] of [...BIG_UNITS, [1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']]) {
    if (n >= d) { const x = n / d; return `${+x.toFixed(x < 10 ? 1 : 0)}${u}`; }
  }
  return fmt(n);
}

// ------------------------------------------------------------------ sign in & connect
function loading(text) { $('loading').classList.remove('hidden'); $('loadingText').textContent = text; }
function showFatal(text) {
  fatal = true;
  $('loading').classList.remove('hidden');
  $('loading').querySelector('.spinner').classList.add('hidden');
  $('loadingText').textContent = text;
}
async function boot() {
  loading('Finding the wheel…');
  const auth = await signIn(loading);
  if (auth.error) { showFatal(auth.error); return; }
  session = auth.session; joinInfo = auth.joinInfo;
  connect();
}
function connect() {
  loading('Taking a seat at the wheel…');
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/${hooks.ws || 'roulette'}`);
  ws.onopen = () => { retry = 0; ws.send(JSON.stringify({ type: 'join', session, ...joinInfo })); };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = () => {
    if (fatal) return;
    haveState = false;
    loading('Connection lost, reconnecting…');
    setTimeout(connect, Math.min(8000, 1000 * 2 ** retry++));
  };
}
function send(obj) { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; } return false; }
setInterval(() => send({ type: 'ping' }), 25000);

function onMessage(m) {
  if (typeof m.now === 'number') offset = m.now - Date.now();
  switch (m.type) {
    case 'announce': if (window.showAnnounce) window.showAnnounce(m); break;   // from the admin panel (crux.js)
    case 'welcome':
      W = m; myId = m.you;
      if (m.server_voice) useServerVoice(session, ['Place your bets, please.', 'No more bets, thank you.']);
      setupChat(); updateVoiceBtn();
      break;
    case 'state': applyState(m); $('loading').classList.add('hidden'); break;
    case 'bets': onBets(m); break;
    case 'me': onMe(m); break;
    case 'favs_full': chooseReplace(); break;
    case 'chat': showChat(m); break;
    case 'notice':
      toast(m.message, 'info', m.restore ? { label: 'Undo', run: () => send({ type: 'fav_restore', i: m.restore.i, fav: m.restore.fav }) } : null);
      break;
    case 'error': toast(m.message); break;
    case 'fatal':
      if (m.code === 'session' && retryAfterExpiredSession()) break;
      if (m.code === 'crux' && window.showCrux) window.showCrux(m.until);
      showFatal(m.message); try { ws.close(); } catch (e) { /* closed */ }
      break;
    default: break;
  }
}

// ------------------------------------------------------------------ small UI bits
let toastTimer = null;
function toast(text, kind = 'bad', action = null) {
  const t = $('toast');
  t.replaceChildren(document.createTextNode(text));
  if (action) {
    const b = document.createElement('button'); b.textContent = action.label;
    b.addEventListener('click', () => { action.run(); t.classList.add('hidden'); });
    t.append(b);
  }
  t.className = `toast ${kind === 'bad' ? '' : kind}`;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add('hidden'), action ? 5000 : 3200);
}
let bannerTimer = null;
function banner(text, ms = 1500) {
  const b = $('banner'); b.textContent = text; b.classList.add('show');
  clearTimeout(bannerTimer); bannerTimer = setTimeout(() => b.classList.remove('show'), ms);
}
function setBalance(v, bump = false) {
  $('balance').textContent = (portrait && num(v) >= 1e6) || num(v) >= 1e30 ? short(v) : fmt(v);
  $('balance').parentElement.title = `${fmt(v)} credits`;
  if (bump) { const b = $('balance').parentElement; b.classList.remove('bump'); void b.offsetWidth; b.classList.add('bump'); }
}
function modal(html) { $('modalBody').innerHTML = html; $('modal').classList.remove('hidden'); }
function closeModal() { $('modal').classList.add('hidden'); }
$('modalClose').addEventListener('click', closeModal);
$('modal').addEventListener('click', (e) => { if (e.target === $('modal')) closeModal(); });

// ------------------------------------------------------------------ the board
const UW = () => (portrait ? 5 : 14), UH = () => (portrait ? 14 : 5);
const tr = (r) => (portrait ? { x: 5 - (r.y + r.h), y: r.x, w: r.h, h: r.w } : r);
const tp = (p) => (portrait ? { x: 5 - p.y, y: p.x } : p);
const ctr = (s) => (s.rect ? tp({ x: s.rect.x + s.rect.w / 2, y: s.rect.y + s.rect.h / 2 }) : tp(s.pt));
const pct = (v, of) => `${(v / of) * 100}%`;

function buildBoard() {
  const w = $('bwrap'); w.classList.toggle('portrait', portrait);
  let h = '<div class="felt"></div>';
  for (const s of SPOTS) {
    if (s.rect) {
      const r = tr(s.rect);
      h += `<div class="cell ${s.cls}" data-k="${s.k}" style="left:${pct(r.x, UW())};top:${pct(r.y, UH())};width:${pct(r.w, UW())};height:${pct(r.h, UH())}"><span>${s.label}</span></div>`;
    } else {
      const p = tp(s.pt);
      h += `<div class="hot" data-k="${s.k}" style="left:${pct(p.x, UW())};top:${pct(p.y, UH())}"></div>`;
    }
  }
  w.innerHTML = `${h}<div class="chips" id="chips"></div>`;
  layout(); renderChips();
  if (G.phase === 'payout' && G.spin) markResult(false);
  hooks.render?.();
}
function layout() {
  const a = $('bdarea'), w = $('bwrap'); const pad = portrait ? 18 : 26;
  const open = tab !== 'board'; a.classList.toggle('pan', open);
  const ph = open && !portrait ? a.clientHeight * 0.47 + 22 : 0;
  const aw = a.clientWidth - pad * 2, ah = a.clientHeight - ph - pad * 2;
  U = Math.max(10, Math.min(aw / UW(), ah / UH())); UX = UY = U;
  if (portrait) UX = Math.min(aw / UW(), U * 1.7);
  const bw = UX * UW(), bh = UY * UH();
  Object.assign(w.style, { width: `${bw}px`, height: `${bh}px`, left: `${(a.clientWidth - bw) / 2}px`, top: `${(a.clientHeight - ph - bh) / 2}px` });
  w.style.setProperty('--u', `${U}px`);
  placeWheel();
  if (tab === 'race') drawRT();
}
function spotXY(k) {
  const p = ctr(BY[k]), w = $('bwrap'), a = $('bdarea');
  return { x: a.offsetLeft + w.offsetLeft + p.x * UX, y: a.offsetTop + w.offsetTop + p.y * UY, lx: p.x * UX, ly: p.y * UY };
}
function checkPortrait() {
  const want = innerWidth < 560 || innerWidth / innerHeight < 0.85;
  if (want === portrait && $('bwrap').firstChild) return;
  portrait = want;
  $('app').classList.toggle('portrait', portrait);
  buildBoard();
  if (tab === 'race' || tab === 'spec') renderPanel();
}

// ------------------------------------------------------------------ chips on the board
const colourOf = (id) => PCOL[(G.players.get(id)?.colour ?? 0) % PCOL.length];
const nameOf = (id) => (id === myId ? 'You' : G.players.get(id)?.name || 'Someone');
function myBets() { return G.bets[myId] || {}; }
function chipColour(v) {
  const lad = ladder(); let i = 0;
  for (let j = 0; j < lad.length; j++) if (num(v) >= lad[j]) i = j;
  return CHIP_COL[i % CHIP_COL.length];
}
function spotEntries(k, mineOnly) {
  const out = [];
  for (const [id, b] of Object.entries(G.bets)) if (b[k] && (!mineOnly || id === myId)) out.push([id, b[k]]);
  return out;
}
function renderChips() {
  const c = $('chips'); if (!c) return;
  const heat = view === 'heat', mineOnly = view !== 'all';
  const res = G.phase === 'payout' && G.spin ? G.spin.result : null;
  const keys = new Set(); for (const b of Object.values(G.bets)) for (const k of Object.keys(b)) keys.add(k);
  let h = '';
  for (const k of keys) {
    if (!BY[k]) continue;
    const ent = spotEntries(k, mineOnly); if (!ent.length) continue;
    const total = sum(ent.map(([, v]) => v));
    let bg;
    if (ent.length === 1 && ent[0][0] === myId) bg = `repeating-conic-gradient(${chipColour(total)} 0 30deg,#f6f1e4 30deg 45deg)`;
    else {
      let acc = 0;
      bg = `conic-gradient(${ent.map(([id, v]) => { const a0 = (acc / total) * 360; acc += num(v); return `${colourOf(id)} ${a0}deg ${(acc / total) * 360}deg`; }).join(',')})`;
    }
    const p = ctr(BY[k]);
    const cls = res === null ? '' : BY[k].nums.includes(res) ? ' won' : ' lose';
    h += `<div class="chip${cls}" style="left:${pct(p.x, UW())};top:${pct(p.y, UH())};background:${bg}"><span>${short(total)}</span>${ent.length > 1 ? `<em>${ent.length}</em>` : ''}</div>`;
  }
  c.innerHTML = h;
  // the heat map: where the table's money rides (stake x return, per number)
  const ride = {}; let max = 0;
  if (heat) {
    for (const b of Object.values(G.bets)) for (const [k, v] of Object.entries(b)) {
      if (!BY[k]) continue;
      for (const n of BY[k].nums) { ride[n] = (ride[n] || 0) + num(v) * ((W?.pays?.[k] ?? 0) + 1); max = Math.max(max, ride[n]); }
    }
  }
  document.querySelectorAll('.cell.n').forEach((el) => {
    let hd = el.querySelector('.heat'); const n = +el.dataset.k.slice(1);
    if (heat && ride[n]) {
      if (!hd) { hd = document.createElement('i'); hd.className = 'heat'; el.prepend(hd); }
      hd.style.opacity = (0.12 + (0.68 * ride[n]) / max).toFixed(2);
    } else if (hd) hd.remove();
  });
  const mine = sum(Object.values(myBets()));
  $('mybet').innerHTML = `Your bet <b>${fmt(mine)}</b>`;
  updateButtons();
  if (tipEl && tipEl.isConnected) showTip(tipEl);   // the open tooltip follows the chips
}
function fly(from, k, col) {
  if (!from || (portrait && tab !== 'board')) return 0;
  const st = $('stage').getBoundingClientRect(), f = from.getBoundingClientRect(), t = spotXY(k);
  if (!f.width) return 0;
  const sx = f.left - st.left + f.width / 2 - 12, sy = f.top - st.top + f.height / 2 - 12;
  const el = document.createElement('div'); el.className = 'fly'; el.style.background = col; $('stage').append(el);
  const ms = matchMedia('(prefers-reduced-motion: reduce)').matches ? 1 : 430;
  el.animate([{ transform: `translate(${sx}px,${sy}px) scale(1.2)` }, { transform: `translate(${t.x - 12}px,${t.y - 12}px) scale(.85)` }],
    { duration: ms, easing: 'cubic-bezier(.3,.7,.3,1)' }).onfinish = () => el.remove();
  setTimeout(() => el.remove(), ms + 400);   // a background tab may never finish the animation
  return ms;
}
function onBets(m) {
  const id = m.id, old = G.bets[id] || {}, now = m.bets || {};
  if (Object.keys(now).length) G.bets[id] = now; else delete G.bets[id];
  const p = G.players.get(id);
  if (p) p.staked = sum(Object.values(now));
  else G.players.set(id, { id, name: m.name, colour: m.colour, online: false, avatar: false, staked: 0 });
  const grew = Object.keys(now).filter((k) => num(now[k]) > num(old[k] || 0));
  let wait = 0;
  if (grew.length && G.phase === 'betting') {
    const from = id === myId ? document.querySelector('.chipbtn.on') : $(`pl-${id}`)?.querySelector('.av');
    grew.slice(0, 16).forEach((k, i) => setTimeout(() => fly(from, k, colourOf(id)), i * 45));
    wait = 430 + Math.min(grew.length, 16) * 45;
    setTimeout(() => sfx.chip(), wait - 60);
  }
  if (m.call && id !== myId) $('feed').textContent = `${nameOf(id)} bet ${m.call} (${m.chips} chip${m.chips > 1 ? 's' : ''})`;
  pendingFly++;
  setTimeout(() => { if (--pendingFly <= 0) { pendingFly = 0; renderChips(); } }, wait);
  renderRail();
}

// ------------------------------------------------------------------ chips to bet with
function ladder() {
  const min = W?.min_bet || 10, out = [];
  let v = min;
  const top = Math.max(num(ME.balance), min * 1e5);
  while (num(v) <= top && out.length < 60) { out.push(v); v = times(v, String(v)[0] === '1' ? 5 : 2); }
  return out;
}
function renderChipRow() {
  const lad = ladder();
  const bal = num(ME.balance);
  // no chips above the most any spot takes (when there's a limit): the smaller ones in the row then fit on a number too
  let fit = lad.filter((v) => num(v) <= bal && (!G.max_win || num(v) <= G.max_win));
  if (fit.length < 6) fit = lad.slice(0, 6);
  const shown = fit.slice(-6);
  if (!chip || !shown.includes(chip)) {
    chip = shown.filter((v) => num(v) <= Math.max(bal / 20, num(shown[0]))).pop() || shown[0];
  }
  $('chiprow').innerHTML = shown.map((v) => {
    const c = CHIP_COL[lad.indexOf(v) % CHIP_COL.length];
    return `<button class="chipbtn${v === chip ? ' on' : ''}" data-v="${v}" style="--c:${c}" role="radio" aria-checked="${v === chip}" aria-label="Chip ${fmt(v)}"${num(v) > bal ? ' disabled' : ''}><span>${short(v)}</span></button>`;
  }).join('');
}
$('chiprow').addEventListener('click', (e) => {
  const b = e.target.closest('.chipbtn'); if (!b || b.disabled) return;
  unlock(); chip = num(b.dataset.v) > Number.MAX_SAFE_INTEGER ? b.dataset.v : Number(b.dataset.v);   // big ones stay text: exact
  document.querySelectorAll('.chipbtn').forEach((x) => { x.classList.toggle('on', x === b); x.setAttribute('aria-checked', String(x === b)); });
  if (tab === 'spec') renderPanel();
});

function updateButtons() {
  const open = G.phase === 'betting', mine = Object.keys(myBets()).length > 0;
  $('undoBtn').disabled = !open || !ME.can_undo;
  $('clearBtn').disabled = !open || !mine;
  $('rebetBtn').disabled = !open || !Object.keys(ME.last || {}).length;
  $('dblBtn').disabled = !open || !mine;
}
function onMe(m) {
  const before = ME.balance;
  Object.assign(ME, { balance: m.balance, favs: m.favs || [], can_undo: !!m.can_undo, last: m.last || {} });
  setBalance(ME.balance, haveState && num(ME.balance) > num(before) && G.phase === 'payout');
  renderChipRow(); updateButtons();
  if (tab === 'spec') renderPanel();
}

// ------------------------------------------------------------------ placing bets
function needOpen() {
  if (G.phase !== 'betting') { toast('Bets are closed. Wait for the next round.'); return false; }
  if (!chip) return false;
  return true;
}
let pressTimer = null, pressed = false;
$('bwrap').addEventListener('click', (e) => {
  if (pressed) { pressed = false; return; }
  const t = e.target.closest('[data-k]'); if (!t) return;
  unlock();
  if (needOpen()) send({ type: 'bet', spot: t.dataset.k, amount: chip });
});
// hover (or a long press on a phone): who bet on a spot, and the numbers it covers
let tipEl = null;
function showTip(t) {
  tipEl = t;
  light(BY[t.dataset.k].nums);
  const s = BY[t.dataset.k], tip = $('tip');
  const rows = spotEntries(s.k, false).map(([id, v]) => `<div class="r"><span><i style="--c:${colourOf(id)}"></i>${esc(nameOf(id))}</span><span>${fmt(v)}</span></div>`).join('');
  tip.innerHTML = `<b>${esc(s.name)} · pays ${W?.pays?.[s.k] ?? '?'}:1</b>${rows || '<span class="muted">No chips yet</span>'}`;
  const st = $('stage').getBoundingClientRect(), r = t.getBoundingClientRect();
  tip.style.display = 'block';
  let x = r.left - st.left + r.width / 2 + 12, y = r.top - st.top - 10;
  x = Math.min(x, st.width - tip.offsetWidth - 8); y = Math.max(8, y - tip.offsetHeight);
  tip.style.left = `${x}px`; tip.style.top = `${y}px`;
}
function hideTip() { tipEl = null; $('tip').style.display = 'none'; light([]); }
$('bwrap').addEventListener('mouseover', (e) => {
  if (!matchMedia('(hover: hover)').matches) return;
  const t = e.target.closest('[data-k]'); if (t) showTip(t); else hideTip();
});
$('bwrap').addEventListener('mouseleave', hideTip);
$('bwrap').addEventListener('pointerdown', (e) => {
  if (e.pointerType === 'mouse') return;
  const t = e.target.closest('[data-k]'); if (!t) return;
  clearTimeout(pressTimer);
  pressTimer = setTimeout(() => { pressed = true; showTip(t); setTimeout(hideTip, 2500); }, 450);
});
['pointerup', 'pointercancel', 'pointerleave'].forEach((ev) => $('bwrap').addEventListener(ev, () => clearTimeout(pressTimer)));
$('bwrap').addEventListener('contextmenu', (e) => e.preventDefault());

function light(nums) {
  const set = new Set(nums);
  document.querySelectorAll('.cell.n').forEach((el) => el.classList.toggle('lit', set.has(+el.dataset.k.slice(1))));
  document.querySelectorAll('.rt circle').forEach((c) => c.classList.toggle('on', set.has(+c.dataset.n)));
}
$('undoBtn').addEventListener('click', () => { unlock(); send({ type: 'undo' }); });
$('clearBtn').addEventListener('click', () => { unlock(); send({ type: 'clear' }); });
$('rebetBtn').addEventListener('click', () => { unlock(); send({ type: 'rebet' }); });
$('dblBtn').addEventListener('click', () => { unlock(); send({ type: 'double' }); });
const VIEWS = [['all', 'Everyone'], ['mine', 'Only mine'], ['heat', 'Heat map']];
$('viewBtn').addEventListener('click', () => {
  const i = (VIEWS.findIndex(([v]) => v === view) + 1) % VIEWS.length;
  view = VIEWS[i][0]; $('viewBtn').textContent = VIEWS[i][1];
  try { localStorage.setItem('roulette-view', view); } catch (e) { /* storage blocked */ }
  renderChips();
});
try {
  const v = localStorage.getItem('roulette-view'); const f = VIEWS.find(([k]) => k === v);
  if (f) { view = f[0]; $('viewBtn').textContent = f[1]; }
} catch (e) { /* storage blocked */ }

// ------------------------------------------------------------------ players, history, timer
function renderRail() {
  const list = [...G.players.values()].sort((a, b) => (b.id === myId) - (a.id === myId) || num(b.staked) - num(a.staked) || a.name.localeCompare(b.name));
  const pay = G.phase === 'payout';
  $('rail').innerHTML = `<h4>At the wheel · ${list.filter((p) => p.online).length}</h4>${list.map((p) => {
    const won = pay ? G.wins[p.id] : null;
    const amt = won ? `won ${short(won)}` : num(p.staked) ? short(p.staked) : '–';
    const av = p.avatar ? `style="--c:${colourOf(p.id)};background-image:url('/avatar/${esc(p.id)}')"` : `style="--c:${colourOf(p.id)}"`;
    return `<div class="pl${p.id === myId ? ' me' : ''}${p.online ? '' : ' away'}" id="pl-${esc(p.id)}"><div class="av" ${av}>${p.avatar ? '' : esc((p.name || '?')[0].toUpperCase())}</div><div><div class="nm">${esc(p.id === myId ? 'You' : p.name)}</div><div class="amt${won ? ' w' : ''}">${amt}</div></div></div>`;
  }).join('')}`;
}
function renderHist() { $('hist').innerHTML = G.history.map((n) => `<span class="hn ${colOf(n)}" title="${n} ${colName(n)}">${n}</span>`).join(''); }
function renderRules() {
  const straight = G.max_win ? short(Math.floor(G.max_win / 35)) : null;
  $('rules').innerHTML = `European, single zero${G.la_partage ? ' · <b>La Partage</b>' : ''}${straight ? ` · straight up to ${straight}` : ''}${hooks.rules ? hooks.rules() : ''}`;
  $('crumb').textContent = `Round ${fmt(G.round)}`;
}
function updateTimer() {
  const arc = $('ringArc');
  let f = 1, num_ = '–', text = '';
  if (G.phase === 'betting') {
    if (G.deadline) {
      const left = Math.max(0, (G.deadline - serverNow()) / 1000);
      f = left / (W?.bet_time || 20); num_ = String(Math.ceil(left));
      text = `<b>Place your bets</b>closes in ${Math.ceil(left)} s`;
      arc.setAttribute('stroke', left < 5 ? '#ff6b6b' : '#e8bd57');
    } else { text = '<b>Place your bets</b>the clock starts with the first chip'; arc.setAttribute('stroke', '#e8bd57'); }
  } else if (G.phase === 'closed' || G.phase === 'storm' || G.phase === 'spin') { f = 0; text = '<b>No more bets</b>the ball is spinning'; }
  else { f = 0; const n = G.spin?.result; text = n == null ? '' : `<b>${n} ${colName(n)}</b>${G.phase === 'payout' ? 'paying out' : 'the ball has landed'}`; }
  if (hooks.timer) text = hooks.timer(text);
  arc.setAttribute('stroke-dashoffset', (119.4 * (1 - f)).toFixed(1));
  $('ringNum').textContent = num_;
  if ($('ttext').innerHTML !== text) $('ttext').innerHTML = text;
}
setInterval(updateTimer, 200);

// ------------------------------------------------------------------ the round
function applyState(m) {
  const prev = G.phase, prevRound = G.round, first = !haveState;
  Object.assign(G, { phase: m.phase, deadline: m.deadline, round: m.round, history: m.history || [], spin: m.spin || null,
    wins: m.wins || {}, big: m.big || null, la_partage: !!m.la_partage, max_win: num(m.max_win) || 0 });
  G.players = new Map((m.players || []).map((p) => [p.id, p]));
  G.bets = m.bets || {};
  hooks.state?.(m);
  haveState = true;
  if (first) { checkPortrait(); renderChipRow(); }
  renderHist(); renderRules(); renderRail();
  if (first) {
    enterPhase(G.phase, true);
  } else if (prev !== G.phase || prevRound !== G.round) {
    enterPhase(G.phase, false, prev);
  }
  if (!pendingFly) renderChips();
  updateTimer();
  hooks.render?.();
}
function enterPhase(phase, joining, prev) {
  const stage = $('stage');
  hideTip();
  if (phase === 'betting') {
    stage.classList.remove('spin'); clearMarks(); placeWheel(joining);
    if (!joining && prev === 'payout') { banner('Place your bets', 1400); say('Place your bets, please.'); }
  } else if (phase === 'closed') {
    banner('No more bets', 1300); say('No more bets, thank you.');
  } else if (phase === 'spin' || phase === 'result') {
    if (portrait && tab !== 'board') setTab('board');
    hideTip();
    stage.classList.add('spin'); placeWheel(joining);
    if (G.spin) startSpin(G.spin, joining);
    if (phase === 'result') showResult(joining);
  } else if (phase === 'payout') {
    stage.classList.remove('spin'); placeWheel(joining);
    if (G.spin) { spinDone(G.spin.result); markResult(!joining); }
  }
  hooks.phase?.(phase, joining, prev);
}
function showResult(joining) {
  const n = G.spin?.result; if (n == null) return;
  const c = colOf(n);
  $('hubC')?.setAttribute('fill', c === 'r' ? '#c3202e' : c === 'b' ? '#15171b' : '#0b8a4c');
  if ($('hubT')) { $('hubT').textContent = n; $('hubS').textContent = colName(n).toUpperCase(); $('hub').setAttribute('opacity', '1'); }
  if (!joining) { banner(`${n} ${colName(n)[0].toUpperCase()}${colName(n).slice(1)}`, 2000); say(n === 0 ? 'Zero.' : `${n}, ${colName(n)}.`); }
}
function clearMarks() {
  document.querySelectorAll('.dolly,.winlbl').forEach((e) => e.remove());
  $('hub')?.setAttribute('opacity', '0');
}
function markResult(animate) {
  const n = G.spin.result;
  setTimeout(() => $('hub')?.setAttribute('opacity', '0'), animate ? 900 : 0);
  const show = () => {
    document.querySelectorAll('.dolly').forEach((e) => e.remove());
    const p = spotXY(`n${n}`), d = document.createElement('div'); d.className = 'dolly';
    d.style.left = `${p.lx}px`; d.style.top = `${p.ly}px`; $('bwrap').append(d);
    renderChips(); renderRail();
    if (!animate) return;
    let lost = false;
    for (const b of Object.values(G.bets)) for (const k of Object.keys(b)) if (BY[k] && !BY[k].nums.includes(n)) lost = true;
    if (lost) sfx.sweep();
    const mine = myBets(); let won = 0;
    for (const [k, v] of Object.entries(mine)) {
      if (!BY[k] || !BY[k].nums.includes(n)) continue;
      const back = hooks.back ? hooks.back(k, v, n) : num(v) * ((W?.pays?.[k] ?? 0) + 1); won += back;
      const q = spotXY(k), l = document.createElement('div'); l.className = 'winlbl';
      l.style.left = `${q.lx}px`; l.style.top = `${q.ly}px`; l.textContent = `+${short(back)}`; $('bwrap').append(l);
    }
    const paid = num(G.wins[myId] || 0);
    if (paid > 0) {
      setTimeout(() => sfx.stack(), 350);
      banner(won > 0 ? `You win ${short(paid)}` : `${short(paid)} back`, 2600);
    }
    if (G.big && num(G.big.amount) > 0) {
      const who = G.big.id === myId ? 'You' : G.big.name || nameOf(G.big.id);
      $('feed').textContent = `Biggest win: ${who} +${short(G.big.amount)} on ${BY[G.big.spot]?.name || G.big.spot}`;
    }
  };
  if (animate) setTimeout(show, 900); else show();
}

// ------------------------------------------------------------------ the wheel
const pol = (r, a) => [(r * Math.sin((a * Math.PI) / 180)).toFixed(2), (-r * Math.cos((a * Math.PI) / 180)).toFixed(2)];
function drawWheel() {
  let g = '', fr = '';
  ORDER.forEach((n, i) => {
    const a0 = (i - 0.5) * STEP, a1 = (i + 0.5) * STEP;
    const band = (ro, ri, f, sw) => {
      const [x0, y0] = pol(ro, a0), [x1, y1] = pol(ro, a1), [x2, y2] = pol(ri, a1), [x3, y3] = pol(ri, a0);
      return `<path d="M${x0} ${y0}A${ro} ${ro} 0 0 1 ${x1} ${y1}L${x2} ${y2}A${ri} ${ri} 0 0 0 ${x3} ${y3}Z" fill="${f}"${sw ? ` stroke="#2a1a08" stroke-width="${sw}"` : ''}/>`;
    };
    const f = n === 0 ? '#0c8f4f' : REDS.has(n) ? '#b81c2a' : '#141518';
    g += band(85, 71, f, 0.3);   // number ring
    g += band(71, 58, f, 0.3);   // pocket floor
    const [tx, ty] = pol(78, i * STEP);
    g += `<text x="${tx}" y="${ty}" transform="rotate(${i * STEP} ${tx} ${ty})" fill="#fff7e2" font-size="7.2" font-weight="800" font-family="Manrope" text-anchor="middle" dominant-baseline="central">${n}</text>`;
    const [fx0, fy0] = pol(71.5, a0), [fx1, fy1] = pol(57, a0);
    fr += `<line x1="${fx0}" y1="${fy0}" x2="${fx1}" y2="${fy1}" stroke="url(#fret)" stroke-width="1.3" stroke-linecap="round"/>`;
  });
  let arms = '';
  for (let i = 0; i < 4; i++) arms += `<g transform="rotate(${i * 90})"><rect x="-1.6" y="-30" width="3.2" height="30" rx="1.6" fill="url(#gold)"/><circle cy="-31" r="3.4" fill="url(#gold)" stroke="#7a5512" stroke-width=".4"/></g>`;
  let defl = '';
  for (let i = 0; i < 8; i++) defl += `<g transform="rotate(${i * 45 + 22.5})"><path d="M0 -93.5 L2.6 -90 L0 -86.5 L-2.6 -90Z" fill="url(#gold)" stroke="#6b4a10" stroke-width=".35"/></g>`;
  $('wheel').innerHTML = `<defs>
  <radialGradient id="wood" cx="50%" cy="38%" r="65%"><stop offset="0" stop-color="#9a5328"/><stop offset=".7" stop-color="#5a2a12"/><stop offset="1" stop-color="#2a1006"/></radialGradient>
  <pattern id="grain" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(30)"><path d="M0 1.5h6M0 4.2h6" stroke="#000" stroke-opacity=".13" stroke-width=".5"/></pattern>
  <radialGradient id="cone" cx="42%" cy="36%" r="70%"><stop offset="0" stop-color="#a7612f"/><stop offset=".55" stop-color="#5b2c12"/><stop offset="1" stop-color="#220d04"/></radialGradient>
  <linearGradient id="gold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff4c4"/><stop offset=".45" stop-color="#e8bd57"/><stop offset="1" stop-color="#7a5512"/></linearGradient>
  <linearGradient id="fret" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff6d0"/><stop offset="1" stop-color="#a77d26"/></linearGradient>
  <radialGradient id="track" cx="50%" cy="50%" r="50%"><stop offset=".86" stop-color="#3b1d0c"/><stop offset=".93" stop-color="#5a2e14"/><stop offset="1" stop-color="#24100500"/></radialGradient>
  <radialGradient id="pocketShade" cx="50%" cy="50%" r="50%"><stop offset=".80" stop-color="#000" stop-opacity="0"/><stop offset=".83" stop-color="#000" stop-opacity=".45"/><stop offset=".99" stop-color="#000" stop-opacity="0"/></radialGradient>
  <radialGradient id="sheen" cx="35%" cy="22%" r="75%"><stop offset="0" stop-color="#fff" stop-opacity=".28"/><stop offset=".35" stop-color="#fff" stop-opacity=".07"/><stop offset=".6" stop-color="#fff" stop-opacity="0"/></radialGradient>
  <radialGradient id="ballg" cx="32%" cy="28%" r="70%"><stop offset="0" stop-color="#fff"/><stop offset=".55" stop-color="#ece6d6"/><stop offset="1" stop-color="#9c9584"/></radialGradient>
  </defs>
  <circle r="99.5" fill="url(#wood)"/><circle r="99.5" fill="url(#grain)"/>
  <circle r="97.5" fill="none" stroke="url(#gold)" stroke-width="1.8"/>
  <circle r="95.5" fill="#2c1508"/><circle r="95.5" fill="url(#track)"/>
  <circle r="86.5" fill="none" stroke="url(#gold)" stroke-width=".9"/>
  ${defl}
  <g id="rot">${g}<circle r="71" fill="none" stroke="url(#gold)" stroke-width=".7"/>${fr}<circle r="85" fill="url(#pocketShade)"/>
    <circle r="58" fill="url(#cone)" stroke="url(#gold)" stroke-width="1.6"/><circle r="58" fill="url(#grain)"/>
    <circle r="40" fill="none" stroke="#000" stroke-opacity=".25" stroke-width="2"/>
    ${arms}<circle r="8" fill="url(#gold)" stroke="#7a5512" stroke-width=".5"/><circle r="3.2" cx="-1.4" cy="-1.6" fill="#fff6d0"/></g>
  <circle r="99" fill="url(#sheen)" pointer-events="none"/>
  <g id="hub" opacity="0"><circle r="30" id="hubC" stroke="#fff0b8" stroke-width="2"/><text id="hubT" y="-2" fill="#fff" font-size="26" font-weight="900" font-family="Cinzel" text-anchor="middle" dominant-baseline="central"></text><text id="hubS" y="17" fill="#fff0b8" font-size="7.5" font-weight="800" font-family="Manrope" text-anchor="middle"></text></g>
  <g id="trail"><circle r="3.3" fill="#fff" opacity="0"/><circle r="3.1" fill="#fff" opacity="0"/><circle r="2.9" fill="#fff" opacity="0"/></g>
  <circle id="bshadow" r="3.8" fill="#000" opacity=".45"/>
  <circle id="ball" r="3.6" fill="url(#ballg)" stroke="#6d6658" stroke-width=".3"/>`;
}
function placeWheel(instant = false) {
  const st = $('stage'), th = $('thumb'), wh = $('wheel'); if (!th.clientWidth) return;
  const Wd = st.clientWidth, H = st.clientHeight;
  const big = portrait ? Math.min(Wd * 0.86, H * 0.5) : Math.min(Wd * 0.42, H * 0.74);
  wh.style.width = wh.style.height = `${big}px`;
  if (instant) { wh.classList.add('instant'); requestAnimationFrame(() => requestAnimationFrame(() => wh.classList.remove('instant'))); }
  const a = th.getBoundingClientRect(), s = st.getBoundingClientRect();
  if (G.phase === 'spin' || G.phase === 'result') wh.style.transform = `translate(${(Wd - big) / 2}px,${portrait ? H * 0.06 : (H - big) / 2 - H * 0.04}px)`;
  else wh.style.transform = `translate(${a.left - s.left}px,${a.top - s.top}px) scale(${a.width / big})`;
}

let rot = 0, lastT = performance.now(), lastA = null, restIdx = 0, anim = null;
const easeOut = (x) => 1 - (1 - x) ** 3;
function seeded(seed) { let s = (seed % 2147483646) + 1; return () => (s = (s * 16807) % 2147483647) / 2147483647; }
// The ball's run for a spin the server announced: the same for everyone from the result and the seed.
function startSpin(sp, joining) {
  if (anim && anim.start === sp.start) return;
  const r = seeded(sp.seed || 1);
  const t = Math.min(1, Math.max(0, (serverNow() - sp.start) / sp.ms));
  const turn = 430 + r() * 180, laps = 4 + Math.floor(r() * 3), bounces = 2 + Math.floor(r() * 3);
  anim = { start: sp.start, D: sp.ms, idx: ORDER.indexOf(sp.result), turn, laps, bounces, r0: rot - turn * easeOut(t),
    marks: new Set(), done: false };
  // marks already passed (joining mid-spin) make no sound
  for (let k = 1; k <= bounces; k++) if (t > 0.55 + (0.25 * k) / (bounces + 1)) anim.marks.add(`b${k}`);
  if (t >= 0.8) anim.marks.add('drop');
  if (t < 0.8) startRoll(t * 6);
}
function spinDone(result) {
  if (anim && !anim.done) { anim.done = true; restIdx = anim.idx; stopRoll(0.1); }
  else if (!anim) restIdx = ORDER.indexOf(result);
  anim = null;
}
function frame(now) {
  const dt = Math.min(0.05, (now - lastT) / 1000); lastT = now;
  let rel = restIdx * STEP, rad = 64;
  if (anim) {
    const t = Math.min(1, (serverNow() - anim.start) / anim.D);
    rot = anim.r0 + anim.turn * easeOut(t);
    const u = Math.min(1, t / 0.8); rel = anim.idx * STEP + (1 - easeOut(u)) * 360 * anim.laps;
    if (t < 0.55) rad = 89;
    else if (t < 0.8) { const v = (t - 0.55) / 0.25; rad = 89 - 25 * v + 7 * Math.abs(Math.sin(v * Math.PI * anim.bounces)) * (1 - v); }
    setRoll(Math.min(1, t / 0.8));
    for (let k = 1; k <= anim.bounces; k++) {
      if (t > 0.55 + (0.25 * k) / (anim.bounces + 1) && !anim.marks.has(`b${k}`)) { anim.marks.add(`b${k}`); sfx.bounce(1 - k * 0.15); }
    }
    if (t >= 0.8 && !anim.marks.has('drop')) { anim.marks.add('drop'); stopRoll(0.08); sfx.drop(); }
    if (t >= 1 && !anim.done) { anim.done = true; restIdx = anim.idx; }
  } else rot += 14 * dt;
  const r = $('rot');
  if (r) {
    r.setAttribute('transform', `rotate(${rot.toFixed(2)})`);
    const A = rot + rel; const [x, y] = pol(rad, A);
    $('ball').setAttribute('cx', x); $('ball').setAttribute('cy', y);
    const [sx, sy] = pol(rad - 1.2, A + 1.5);
    $('bshadow').setAttribute('cx', (+sx + 1.2).toFixed(2)); $('bshadow').setAttribute('cy', (+sy + 1.6).toFixed(2));
    const vel = lastA == null ? 0 : (A - lastA) / Math.max(dt, 0.001); lastA = A;
    const sp = Math.min(1, Math.abs(vel) / 900);
    [...$('trail').children].forEach((c, k) => {
      const [tx, ty] = pol(rad, A - vel * 0.012 * (k + 1));
      c.setAttribute('cx', tx); c.setAttribute('cy', ty); c.setAttribute('opacity', (sp * (0.32 - k * 0.09)).toFixed(2));
    });
  }
  requestAnimationFrame(frame);
}

// ------------------------------------------------------------------ Racetrack and Special bets
function setTab(v) {
  tab = v;
  $('segTab').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x.dataset.v === v));
  renderPanel(); layout(); light([]);
}
$('segTab').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { unlock(); setTab(b.dataset.v); } });
const callChips = (id, width = nb) => {
  if (id.startsWith('fin')) { const d = +id.slice(3); return Array.from({ length: 37 }, (_, n) => n).filter((n) => n % 10 === d).map((n) => [`n${n}`, 1]); }
  if (id.startsWith('nb')) { const n = +id.slice(2), i = ORDER.indexOf(n), out = []; for (let d = -width; d <= width; d++) out.push([`n${ORDER[(i + d + 37) % 37]}`, 1]); return out; }
  return W?.calls?.[id]?.chips || [];
};
const numsOf = (chips) => [...new Set(chips.flatMap(([k]) => BY[k]?.nums || []))];
const ROWS = { col1: 'Columns', col2: 'Columns', col3: 'Columns', c12: 'Columns', c23: 'Columns', d12: 'Two dozens', d23: 'Two dozens', d13: 'Two dozens' };
const SHORT = { col1: '1', col2: '2', col3: '3', c12: '1+2', c23: '2+3', d12: '1+2', d23: '2+3', d13: '1+3' };
function hotCold() {
  const counts = new Map(); for (let n = 0; n <= 36; n++) counts.set(n, 0);
  for (const n of G.history) counts.set(n, counts.get(n) + 1);
  const all = [...counts.entries()];
  const hot = all.filter(([, c]) => c > 0).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([n]) => n);
  const cold = all.sort((a, b) => a[1] - b[1] || a[0] - b[0]).slice(0, 4).map(([n]) => n);
  return { hot, cold };
}
function renderPanel() {
  const p = $('pnl');
  if (tab === 'race') {
    const { hot, cold } = hotCold();
    const chipsOf = (ns) => ns.map((n) => `<span class="hn ${colOf(n)}" style="width:22px;height:22px;font-size:11px">${n}</span>`).join('');
    p.innerHTML = `<div class="ph"><span>Tap a number for it and its neighbours</span><span class="stp"><button class="btn" id="nbm" aria-label="Fewer neighbours">−</button><b>±${nb}</b><button class="btn" id="nbp" aria-label="More neighbours">+</button></span>${['voisins', 'tiers', 'orph', 'zero'].map((id) => `<button class="btn" data-sp="${id}">${esc(W?.calls?.[id]?.name || id)}</button>`).join('')}</div>
      <div class="rtbox"><svg id="rt" class="rt" aria-label="Racetrack"></svg></div>
      ${G.history.length >= 10 ? `<div class="ph" style="gap:5px"><span style="display:inline">Hot</span>${chipsOf(hot)}<span style="display:inline;margin-left:10px">Cold</span>${chipsOf(cold)}<span style="display:inline">(last ${G.history.length})</span></div>` : ''}`;
    requestAnimationFrame(drawRT);
  } else if (tab === 'spec') {
    const ch = (c) => c.reduce((a, [, n]) => a + n, 0);
    const calls = Object.entries(W?.calls || {});
    const fav = ME.favs.map((f, i) => {
      const tot = sum(Object.values(f.bets || {}));
      return `<button class="sb fav" data-fav="${i}">${esc(f.name)}<small>${Object.keys(f.bets || {}).length} spots · ${short(tot)}</small>${favEdit ? `<span class="x" data-del="${i}" role="button" aria-label="Delete ${esc(f.name)}">✕</span>` : ''}</button>`;
    }).join('');
    p.innerHTML = `<div class="ph"><span>One tap places the whole bet as normal chips at ${short(chip || 0)} each. Hover to see its numbers on the board.</span></div>
    <div class="sgrid">${calls.filter(([id]) => !ROWS[id]).map(([id, c]) => `<button class="sb" data-sp="${id}">${esc(c.name)}<small>${numsOf(c.chips).length} numbers · ${ch(c.chips)} chip${ch(c.chips) > 1 ? 's' : ''}</small></button>`).join('')}</div>
    <div class="fin">${['Columns', 'Two dozens'].map((r) => `<span>${r}</span>${calls.filter(([id]) => ROWS[id] === r).map(([id, c]) => `<button data-sp="${id}" aria-label="${esc(c.name)}">${SHORT[id]}</button>`).join('')}`).join('<i class="gap"></i>')}</div>
    <div class="fin"><span>Finales</span>${Array.from({ length: 10 }, (_, d) => `<button data-sp="fin${d}" aria-label="Finale ${d}">${d}</button>`).join('')}</div>
    <div class="fin favs${favEdit ? ' editing' : ''}"><span>Favourites</span>${fav || '<span>none saved yet</span>'}
      ${favEdit ? '<button class="btn" id="favDone">Done</button>' : `<button class="btn" id="favSave">Save my current bet</button>${ME.favs.length ? '<button class="btn" id="favEdit">Edit</button>' : ''}`}</div>`;
  } else p.innerHTML = '';
}
function placeCall(id) {
  if (!needOpen()) return;
  const msg = { type: 'call', call: id, unit: chip };
  if (id.startsWith('nb')) msg.width = nb;
  send(msg);
}
$('pnl').addEventListener('click', (e) => {
  unlock();
  const del = e.target.closest('[data-del]');
  if (del) { e.stopPropagation(); deleteFav(+del.dataset.del); return; }
  const t = e.target.closest('[data-sp],[data-n],[data-fav],#favSave,#favEdit,#favDone,#nbm,#nbp'); if (!t) return;
  if (t.id === 'nbm' || t.id === 'nbp') { nb = Math.max(1, Math.min(W?.neighbours_max || 4, nb + (t.id === 'nbp' ? 1 : -1))); renderPanel(); return; }
  if (t.id === 'favSave') { if (!Object.keys(myBets()).length) toast('Put some chips down first, then save them.'); else send({ type: 'fav_save' }); return; }
  if (t.id === 'favEdit' || t.id === 'favDone') { favEdit = t.id === 'favEdit'; renderPanel(); return; }
  if (t.dataset.fav !== undefined) {
    if (favEdit) { favMenu(+t.dataset.fav, t); return; }
    if (needOpen()) send({ type: 'fav_place', i: +t.dataset.fav });
    return;
  }
  placeCall(t.dataset.sp || `nb${t.dataset.n}`);
});
$('pnl').addEventListener('mouseover', (e) => {
  const t = e.target.closest('[data-sp],[data-n],[data-fav]');
  if (!t) { light([]); return; }
  if (t.dataset.fav !== undefined) { const f = ME.favs[+t.dataset.fav]; light(f ? numsOf(Object.keys(f.bets || {}).map((k) => [k, 1])) : []); return; }
  light(numsOf(callChips(t.dataset.sp || `nb${t.dataset.n}`)));
});
$('pnl').addEventListener('mouseleave', () => light([]));
// a favourite's menu: right-click, or a long press on a phone
$('pnl').addEventListener('contextmenu', (e) => {
  const t = e.target.closest('[data-fav]'); if (!t) return;
  e.preventDefault(); favMenu(+t.dataset.fav, t, e.clientX, e.clientY);
});
let favPress = null;
$('pnl').addEventListener('pointerdown', (e) => {
  if (e.pointerType === 'mouse') return;
  const t = e.target.closest('[data-fav]'); if (!t) return;
  clearTimeout(favPress);
  favPress = setTimeout(() => { favPress = 'fired'; favMenu(+t.dataset.fav, t); }, 500);
});
['pointerup', 'pointercancel', 'pointerleave'].forEach((ev) => $('pnl').addEventListener(ev, (e) => {
  if (favPress === 'fired') { e.preventDefault(); setTimeout(() => { favPress = null; }, 0); } else clearTimeout(favPress);
}));
$('pnl').addEventListener('click', (e) => { if (favPress === 'fired') { e.stopImmediatePropagation(); favPress = null; } }, true);

function closeMenu() { document.querySelectorAll('.menu').forEach((m) => m.remove()); }
function favMenu(i, el, x, y) {
  closeMenu();
  const f = ME.favs[i]; if (!f) return;
  const m = document.createElement('div'); m.className = 'menu';
  m.innerHTML = '<button data-a="rename">Rename</button><button data-a="replace">Replace with current bet</button><button data-a="delete" class="danger">Delete</button>';
  document.body.append(m);
  const r = el.getBoundingClientRect();
  const left = Math.min((x ?? r.left), innerWidth - m.offsetWidth - 8), top = Math.min((y ?? r.bottom + 4), innerHeight - m.offsetHeight - 8);
  m.style.left = `${Math.max(8, left)}px`; m.style.top = `${Math.max(8, top)}px`;
  m.addEventListener('click', (e) => {
    const a = e.target.closest('button')?.dataset.a; if (!a) return;
    closeMenu();
    if (a === 'rename') renameFav(i);
    else if (a === 'replace') { if (!Object.keys(myBets()).length) toast('Put the chips you want down first.'); else send({ type: 'fav_replace', i }); }
    else deleteFav(i);
  });
}
document.addEventListener('pointerdown', (e) => { if (!e.target.closest('.menu')) closeMenu(); });
function deleteFav(i) {
  if (ME.favs[i]) send({ type: 'fav_delete', i });
}
function renameFav(i) {
  const f = ME.favs[i]; if (!f) return;
  modal(`<h2>Rename favourite</h2><form class="name-row" id="renameForm"><input id="renameInput" maxlength="${W?.fav_name_max || 24}" value="${esc(f.name)}" aria-label="Name"><button class="btn gold" type="submit">Save</button></form>`);
  const inp = $('renameInput'); inp.focus(); inp.select();
  $('renameForm').addEventListener('submit', (e) => { e.preventDefault(); send({ type: 'fav_rename', i, name: inp.value }); closeModal(); });
}
function chooseReplace() {
  modal(`<h2>Favourites are full</h2><p>You can keep ${W?.max_favs || 5}. Pick the one your current bet replaces.</p>
    <div class="pick-list">${ME.favs.map((f, i) => `<button class="sb fav" data-rep="${i}">${esc(f.name)}<small>${Object.keys(f.bets || {}).length} spots</small></button>`).join('')}</div>`);
  $('modalBody').querySelectorAll('[data-rep]').forEach((b) => b.addEventListener('click', () => { send({ type: 'fav_replace', i: +b.dataset.rep }); closeModal(); }));
}

function drawRT() {
  const rt = $('rt'); if (!rt) return;
  const W0 = rt.clientWidth, H0 = rt.clientHeight; if (!W0 || !H0) return;
  const vert = H0 > W0 * 1.15, Wd = vert ? H0 : W0, H = vert ? W0 : H0, mp = (x, y) => (vert ? [y, x] : [x, y]);
  const m = 18, rr = Math.max(20, (H - 2 * m) / 2), L = Math.max(0, Wd - 2 * m - 2 * rr), P = 2 * L + 2 * Math.PI * rr, cy = H / 2, lx = m + rr, rx = m + rr + L;
  const at = (s) => {
    s = ((s % P) + P) % P; const q = Math.PI * rr;
    if (s < q / 2) { const a = Math.PI + s / rr; return [lx + rr * Math.cos(a), cy + rr * Math.sin(a)]; }
    s -= q / 2; if (s < L) return [lx + s, cy - rr]; s -= L;
    if (s < q) { const a = -Math.PI / 2 + s / rr; return [rx + rr * Math.cos(a), cy + rr * Math.sin(a)]; }
    s -= q; if (s < L) return [rx - s, cy + rr]; s -= L; const a = Math.PI / 2 + s / rr; return [lx + rr * Math.cos(a), cy + rr * Math.sin(a)];
  };
  const cr = Math.max(8, Math.min(15, P / 37 / 2 - 1.5));
  const rect = (x, y, w, h, r, f, st) => { const [X, Y] = mp(x, y), [Wr, Hr] = vert ? [h, w] : [w, h]; return `<rect x="${X}" y="${Y}" width="${Math.max(0, Wr)}" height="${Math.max(0, Hr)}" rx="${Math.max(0, r)}" fill="${f}" stroke="${st}"/>`; };
  let h = rect(m - cr - 4, cy - rr - cr - 4, 2 * rr + L + 2 * cr + 8, 2 * rr + 2 * cr + 8, rr + cr + 4, '#0f6b48', '#3a2216')
    + rect(m + cr + 4, cy - rr + cr + 4, 2 * rr + L - 2 * cr - 8, 2 * rr - 2 * cr - 8, rr - cr - 4, '#0b4f35', 'rgba(255,240,184,.4)');
  ORDER.forEach((n, i) => {
    const [x, y] = mp(...at((i * P) / 37)); const f = n === 0 ? '#0b8a4c' : REDS.has(n) ? '#c3202e' : '#15171b';
    h += `<circle data-n="${n}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${cr.toFixed(1)}" fill="${f}"/><text x="${x.toFixed(1)}" y="${y.toFixed(1)}" style="font-size:${Math.max(9, cr * 0.8).toFixed(0)}px">${n}</text>`;
  });
  // upright, the track is too narrow for three names next to each other: they go under each other, spread over its length
  const spread = vert ? Math.max(L / 2 + rr * 0.3, 26) : 0;
  const lab = (id, t, x) => { const [X, Y] = mp(vert ? (lx + rx) / 2 + (id === 'voisins' ? -spread : id === 'tiers' ? spread : 0) : x, cy); return `<text class="lab" x="${X.toFixed(0)}" y="${Y.toFixed(0)}" style="cursor:pointer;pointer-events:auto" data-sp="${id}">${t}</text>`; };
  if (Wd >= 300) h += lab('voisins', 'Voisins', lx + rr * 0.3) + lab('orph', 'Orphelins', (lx + rx) / 2) + lab('tiers', 'Tiers', rx - rr * 0.3);
  rt.innerHTML = h;
  hooks.render?.();
}

// ------------------------------------------------------------------ chat
let chatCooling = false;
function setupChat() {
  if (!W.emotes) return;
  $('chatEmotes').innerHTML = W.emotes.map((e, i) => `<button data-id="${i}">${esc(e)}</button>`).join('');
  $('chatPhrases').innerHTML = W.phrases.map((t, i) => `<button data-id="${W.emotes.length + i}">${esc(t)}</button>`).join('');
  $('chatBtn').classList.remove('hidden');
}
function toggleChat(open = $('chatPanel').classList.contains('hidden')) {
  $('chatPanel').classList.toggle('hidden', !open);
  $('chatBtn').setAttribute('aria-expanded', String(open));
  if (open && matchMedia('(pointer: fine)').matches) $('chatInput').focus();
}
function coolChat() { chatCooling = true; $('chatPanel').classList.add('cooling'); setTimeout(() => { chatCooling = false; $('chatPanel').classList.remove('cooling'); }, 900); }
$('chatBtn').addEventListener('click', () => { unlock(); toggleChat(); });
$('chatPanel').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-id]'); if (!b || chatCooling) return;
  send({ type: 'chat', id: Number(b.dataset.id) }); toggleChat(false); coolChat();
});
$('chatForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('chatInput').value.trim(); if (!text || chatCooling) return;
  send({ type: 'chat', text }); $('chatInput').value = ''; coolChat();
});
document.addEventListener('pointerdown', (e) => {
  if (!$('chatPanel').classList.contains('hidden') && !e.target.closest('#chatPanel, #chatBtn')) toggleChat(false);
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { toggleChat(false); closeMenu(); closeModal(); } });
function showChat(m) {
  const typed = typeof m.text === 'string';
  const text = typed ? m.text : [...(W?.emotes || []), ...(W?.phrases || [])][m.id];
  if (!text) return;
  const log = $('chatLog');
  const line = document.createElement('div');
  line.innerHTML = `<b>${esc(m.from === myId ? 'You' : m.name)}:</b> ${esc(text)}`;
  log.append(line); while (log.children.length > 40) log.firstElementChild.remove();
  log.classList.remove('hidden'); log.scrollTop = log.scrollHeight;
  const pl = $(`pl-${m.from}`); if (!pl) return;
  const st = $('stage').getBoundingClientRect(), r = pl.getBoundingClientRect();
  const b = document.createElement('div');
  b.className = `bubble${!typed && m.id < (W?.emotes?.length || 0) ? ' emote' : ''}`;
  b.innerHTML = `<span class="who">${esc(m.from === myId ? 'You' : m.name)}</span><span class="say">${esc(text)}</span>`;
  b.style.left = `${r.left - st.left - 6}px`; b.style.top = `${r.top - st.top + r.height / 2}px`;
  $('stage').append(b); setTimeout(() => b.remove(), 3900);
}

// ------------------------------------------------------------------ header buttons, info
function updateMuteBtn() { const on = !isMuted(); $('muteBtn').textContent = on ? '🔊' : '🔇'; $('muteBtn').setAttribute('aria-pressed', String(on)); $('muteBtn').title = on ? 'Sound: on' : 'Sound: off'; }
$('muteBtn').addEventListener('click', () => { setMuted(!isMuted()); unlock(); if (isMuted()) hush(); updateMuteBtn(); if (!isMuted() && anim) startRoll(0); });
updateMuteBtn();
function updateVoiceBtn() {
  const b = $('voiceBtn');
  b.classList.toggle('hidden', !voiceAvailable());
  b.classList.toggle('off', !voiceOn());
  b.title = voiceOn() ? "Dealer's voice: on" : "Dealer's voice: off";
}
$('voiceBtn').addEventListener('click', () => { unlock(); setVoiceOn(!voiceOn()); updateVoiceBtn(); });
$('gamesBtn').addEventListener('click', () => go('/'));
$('infoBtn').addEventListener('click', () => {
  if (hooks.info) { modal(hooks.info()); return; }
  const pays = [['Straight up', 'one number', 35], ['Split', 'the line between two numbers', 17], ['Street', 'the outer edge of a row of three', 11],
    ['Trio', '0 with 1·2 or 2·3', 11], ['Corner', 'where four numbers meet', 8], ['First four', 'the bottom corner of 0 and 1', 8],
    ['Six line', 'the outer edge between two streets', 5], ['Column, dozen', 'a 2:1 box, or 1st/2nd/3rd 12', 2],
    ['Red, black, odd, even, 1–18, 19–36', 'the outside boxes', 1]];
  const straight = G.max_win ? short(Math.floor(G.max_win / 35)) : null;
  modal(`<h2>Roulette</h2>
    <p>European roulette with one zero, on one wheel shared by everyone in this server. Betting is open for ${W?.bet_time || 20} seconds from the first chip of a round; then the ball is spun. The number is drawn by the bot at that moment.</p>
    <p>Pick a chip and tap the board. Tap the line between two numbers for a split, where four meet for a corner, the outer edge for a street or six line. Hover a spot (or press and hold it) to see who bet on it.</p>
    <table>${pays.map(([n, w, p]) => `<tr><td>${n}</td><td>${w}</td><td class="num">${p} : 1</td></tr>`).join('')}</table>
    <p><b>Special bets</b> and the <b>Racetrack</b> place several chips at once: snake, the French sectors (Voisins du zéro, Tiers, Orphelins, Jeu zéro), red or black splits, finales, neighbours on the wheel, two dozens or columns, and your saved favourites. Each is ordinary chips on the board and pays what they pay.</p>
    <p>Every bet returns 97.3% over time.${G.la_partage ? ' <b>La Partage is on:</b> an even-money bet gets half its stake back when the ball lands on zero.' : ''}${straight ? ` One spot can win at most ${short(G.max_win)}, so a straight up takes up to ${straight}.` : ''}</p>
    <p>Undo takes back your last chips (a whole special bet at once), Clear takes back all of them, Rebet repeats last round's bet and ×2 doubles what you have down. Chips stay in play if you close the game.</p>`);
});

// ------------------------------------------------------------------ for a variant (see hooks)
export { G, BY, ORDER, STEP, colOf, colName, pol, spotXY, banner, short, myBets, serverNow, W, myId };

// ------------------------------------------------------------------ start
drawWheel();
const ro = new ResizeObserver(() => { if (haveState) { checkPortrait(); layout(); } });
ro.observe($('bdarea'));
addEventListener('resize', () => { if (haveState) checkPortrait(); });
requestAnimationFrame(frame);
document.addEventListener('pointerdown', () => unlock(), { once: true });
boot().catch((e) => { console.error(e); showFatal(`Couldn't start: ${e.message || e}`); });
