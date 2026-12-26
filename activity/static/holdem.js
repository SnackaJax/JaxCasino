// Easy Hold'em client for the Activity. The server (activity/holdem.py) runs the tables; this page shows the room, the
// table you're watching or sitting at, and animates what happens: chips put on the ante, call and AA Bonus circles,
// cards dealt from the deck to every seat and the dealer, the flop, turn and river turned over, the dealer's cards
// shown, and the payouts. It's built like poker.js (the green table, the seats, the chat) with blackjack.js's chip
// tray. Sounds come from poker-sound.js; the dealer's voice (dealer-voice.js) calls the round.
import { signIn, retryAfterExpiredSession, go, onBack } from './auth.js';
import { sfx, unlock, isMuted, setMuted, decodeAudio, playBuffer } from './poker-sound.js';
import { say, hush, voiceOn, setVoiceOn, voiceAvailable, linkMute, speakName, speakAmount, useServerVoice,
  configure } from './dealer-voice.js';
import { fmt, num, BIG_UNITS, huge, stepTable } from './money.js';

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
// casino chips: value, colour, edge spots, text (the same set as blackjack.js and poker.js)
const DENOMS = [
  [1, '#f2f2f2', '#3a6fd8', '#222'], [5, '#c8302c', '#fff', '#fff'], [10, '#2b5fc0', '#fff', '#fff'],
  [25, '#178a4c', '#fff', '#fff'], [100, '#1d1d1d', '#e8bd57', '#fff'], [500, '#7b3fb3', '#fff', '#fff'],
  [1000, '#e5a50a', '#5a3400', '#3a2400'], [5000, '#d9468f', '#fff', '#fff'], [10000, '#0f9a9a', '#fff', '#fff'],
  [25000, '#8b5a2b', '#ffe3b0', '#fff'], [100000, '#9aa4b1', '#1d1d1d', '#1d1d1d'], [500000, '#5b1020', '#e8bd57', '#fff'],
  [1000000, '#e8bd57', '#5b1020', '#3a2400'], [2000000, '#1f7a46', '#e8bd57', '#fff'],
  [5000000, '#d0631a', '#fff3d6', '#fff'], [10000000, '#1b2f73', '#e8bd57', '#fff'],
  [25000000, '#2c2c2c', '#c0c7d0', '#fff'], [50000000, '#a3122e', '#f2f2f2', '#fff'],
  [100000000, '#f4f1e8', '#b8860b', '#3a2400'], [250000000, '#6b2fb3', '#f2d27a', '#fff'],
  [500000000, '#0e7c86', '#e8bd57', '#fff'], [1000000000, '#141414', '#e8bd57', '#e8bd57'],
  [2500000000, '#b0b8c4', '#1b2f73', '#1b2f73'], [5000000000, '#0096d6', '#fff', '#fff'],
  [10000000000, '#8fce3a', '#1d1d1d', '#1d1d1d'],
];
const SEAT_CHOICES = [1, 2, 3, 4, 5, 6, 7];

{
  const p = new URLSearchParams(location.search);
  if (p.get('platform') === 'mobile' || p.get('mobile') === '1') document.body.classList.add('discord-mobile');
}

let W = null, myId = null, balance = 0, room = { tables: [], players: [] };
let T = null;              // the table being shown (after its animations)
let ws = null, session = null, joinInfo = null, fatal = false, retry = 0, offset = 0;
let minBet = 100, seatsWanted = 5, myMinBets = null;
const srv = () => Date.now() + offset;
configure({ key: 'holdem-voice', audio: { decodeAudio, playBuffer } });
linkMute(isMuted);
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked */ } },
};

// ------------------------------------------------------------------ connection
function loading(text) { $('loading').classList.remove('hidden'); $('loadingText').textContent = text; }
function showFatal(text) {
  fatal = true; loading(text); $('loading').querySelector('.spinner').classList.add('hidden');
}
async function boot() {
  const auth = await signIn(loading);
  if (auth.error) { showFatal(auth.error); return; }
  session = auth.session; joinInfo = auth.joinInfo;
  // local dev server only: lets a test show any table state (used to check the layout at every window size)
  if (auth.cfg && auth.cfg.dev) window.__holdem = { show: (st) => enqueue(st), state: () => T, pending: () => pending };
  connect();
}
function connect() {
  loading('Joining Easy Hold\'em…');
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/holdem`);
  ws.onopen = () => { retry = 0; ws.send(JSON.stringify({ type: 'join', session, ...joinInfo })); };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
  ws.onclose = () => {
    if (fatal) return;
    loading('Connection lost, reconnecting…');
    setTimeout(connect, Math.min(8000, 1000 * 2 ** retry++));
  };
}
function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
setInterval(() => send({ type: 'ping' }), 25000);

function onMessage(m) {
  if (m.now) offset = m.now - Date.now();
  switch (m.type) {
    case 'announce': if (window.showAnnounce) window.showAnnounce(m); break;   // from the admin panel (crux.js)
    case 'welcome':
      W = m; myId = m.you; setupForm(); setupInfo(); setupChat(); $('loading').classList.add('hidden');
      if (m.server_voice) useServerVoice(session, ['Place your bets, please.', 'No more bets, thank you.', 'Call or fold?']);
      updateVoiceBtn();
      break;
    case 'me': balance = m.balance; myMinBets = m.min_bets; W && (W.next_unlock = m.next_unlock); showBalance(); renderForm();
      if (T) renderControls(T);
      break;
    case 'room': room = m; renderRoom(); break;
    case 'settings':
      room.aa_on = m.aa_on; room.double_side = m.double_side; renderRoom();
      toast(m.double_side ? 'The AA Bonus pays double now!' : m.aa_on ? 'The AA Bonus is open.' : 'The AA Bonus is closed.', true);
      break;
    case 'table': enqueue(m); break;
    case 'chat': showChat(m); break;
    case 'notice': toast(m.message, true); break;
    case 'error': toast(m.message); sfx.error(); setActButtons(true); if (T) renderControls(T); break;
    case 'fatal':
      if (m.code === 'session' && retryAfterExpiredSession()) break;
      if (m.code === 'crux' && window.showCrux) window.showCrux(m.until);   // on a /crux break
      showFatal(m.message); try { ws.close(); } catch (e) { /* closed */ }
      break;
    default: break;
  }
}

// an amount shortened to at most 4 digits: 12.5k, 250k, 2.5M, 9.08M, 487.5M, 1.25B
function shortNum(n) {
  if (num(n) < 1e4) return fmt(n);
  if (huge(n)) return huge(n);
  n = num(n);
  for (const [d, u] of [...BIG_UNITS, [1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) {
    const x = n / d, t = +x.toFixed(x < 10 ? 2 : 1);
    if (t >= 1) return `${t}${u}`;
  }
  return fmt(n);
}
const money = (v) => (v >= 1e6 ? shortNum(v) : fmt(v));
function showBalance() {
  const el = $('balance');
  const from = innerWidth < 420 ? 1e5 : 1e6;
  el.textContent = (innerWidth < 520 && num(balance) >= from) || num(balance) >= 1e30 ? shortNum(balance) : fmt(balance);
  el.parentElement.title = `${fmt(balance)} credits`;
}
window.addEventListener('resize', () => { showBalance(); if (T) renderControls(T); });

let toastTimer = null;
function toast(text, good = false) {
  const t = $('toast'); t.textContent = text; t.classList.remove('hidden'); t.classList.toggle('good', good);
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add('hidden'), 3200);
}
function updateMuteBtn() { $('muteBtn').textContent = isMuted() ? '🔇' : '🔊'; }
$('muteBtn').addEventListener('click', () => { unlock(); setMuted(!isMuted()); updateMuteBtn(); if (isMuted()) hush(); });
updateMuteBtn();
function updateVoiceBtn() {
  const b = $('voiceBtn');
  b.classList.toggle('hidden', !voiceAvailable());
  b.classList.toggle('off', !voiceOn());
  b.title = voiceOn() ? "Dealer's voice: on" : "Dealer's voice: off";
}
$('voiceBtn').addEventListener('click', () => {
  unlock(); setVoiceOn(!voiceOn()); updateVoiceBtn();
  if (voiceOn()) say('The dealer is talking.', { urgent: true });
});
updateVoiceBtn();
document.addEventListener('pointerdown', () => unlock(), { once: true });
$('gamesBtn').addEventListener('click', () => {
  if (T && T.you >= 0) { toast('Leave the table first.'); return; }
  go('/');
});
$('infoBtn').addEventListener('click', () => $('infoModal').classList.remove('hidden'));
$('infoClose').addEventListener('click', () => $('infoModal').classList.add('hidden'));
$('infoModal').addEventListener('click', (e) => { if (e.target === $('infoModal')) $('infoModal').classList.add('hidden'); });

// ------------------------------------------------------------------ chips
const denomFor = (v) => [...DENOMS].reverse().find((d) => d[0] <= v) || DENOMS[0];
function chipHtml(v, style = '', label = '') {
  const [, c, e, t] = denomFor(v);
  return `<div class="chip" style="--c:${c};--e:${e};--t:${t};${style}">${label ? `<span>${label}</span>` : ''}</div>`;
}
function chipsFor(amount, max) {
  const out = [];
  let left = amount;
  for (let k = DENOMS.length - 1; k >= 0 && out.length < max; k--) {
    const v = DENOMS[k][0];
    while (left >= v && out.length < max) { out.push(v); left -= v; }
  }
  return out.length ? out : [DENOMS[0][0]];
}
function stackHtml(amount, max = 5) {
  if (!(amount > 0)) return '';
  const chips = chipsFor(amount, max);
  const step = chips.length > 4 ? 2.5 : 3;
  return chips.map((v, i) => chipHtml(v, `top:${(-i * step).toFixed(1)}px`)).join('');
}
function setChips(el, amount, max) {
  if (el._amount === amount) return;
  el._amount = amount;
  el.innerHTML = stackHtml(amount, max);
}
function chipPile(amount, max = 3) {
  const el = document.createElement('div');
  el.className = 'chips';
  el.innerHTML = stackHtml(amount, max);
  return el;
}
function avatarHtml(p, cls = 'avatar') {
  return p.avatar ? `<div class="${cls}" style="background-image:url('/avatar/${p.id}')"></div>`
    : `<div class="${cls}">${esc((p.name || '?').slice(0, 1).toUpperCase())}</div>`;
}

// ------------------------------------------------------------------ the room
const tiers = () => (myMinBets && myMinBets.length ? myMinBets : W.min_bets);
function tableMax(min) {
  const m = min * W.max_mult;
  return Math.max(min, W.max_bet ? Math.min(m, W.max_bet) : m);
}
function setupForm() {
  const ok = tiers();
  if (!ok.includes(minBet)) minBet = ok.includes(100) ? 100 : ok[0];
  seatsWanted = Math.min(seatsWanted, W.max_seats);
  $('seatPick').innerHTML = SEAT_CHOICES.filter((n) => n <= W.max_seats).map((n) => `<button data-n="${n}">${n}</button>`).join('');
  $('seatPick').querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
    seatsWanted = Number(b.dataset.n); sfx.click(); renderForm();
  }));
  const step = (d) => {   // 3: a hand you call costs three times the ante
    minBet = stepTable(tiers(), minBet, d, balance, 3); sfx.click(); renderForm();
  };
  $('minUp').addEventListener('click', () => step(1));
  $('minDown').addEventListener('click', () => step(-1));
  $('createBtn').addEventListener('click', () => {
    unlock(); sfx.click();
    send({ type: 'create', min_bet: minBet, max_players: seatsWanted });
  });
  renderForm();
}
function renderForm() {
  if (!W) return;
  const ok = tiers();
  if (!ok.includes(minBet)) minBet = ok.filter((v) => v <= minBet).pop() ?? ok[0];
  $('minBet').textContent = minBet >= 1e15 ? shortNum(minBet) : fmt(minBet);
  const next = W.next_unlock;
  const atTop = minBet === ok[ok.length - 1];
  // a hand costs the ante and, if you call, twice that again
  $('limitsHint').textContent = `Antes ${money(minBet)} – ${money(tableMax(minBet))} · calling costs 2× the ante`
    + (minBet * 3 > balance ? ' · more than your balance' : '')
    + (atTop && next ? ` · ${money(next.min_bet)} tables open at a ${money(next.at)} balance` : '');
  $('seatPick').querySelectorAll('button').forEach((b) => b.classList.toggle('on', Number(b.dataset.n) === seatsWanted));
  $('createBtn').disabled = minBet > balance;
}
const tableCards = new Map();
function syncTables(host, list, cardHtml, emptyHtml) {
  const keep = new Set(list.map((t) => t.id));
  for (const [id, el] of tableCards) if (!keep.has(id)) { el.remove(); tableCards.delete(id); }
  for (const c of [...host.children]) if (!c._table && !(c.classList.contains('empty') && !list.length)) c.remove();
  if (!list.length && !host.children.length) host.innerHTML = emptyHtml;
  list.forEach((t, n) => {
    let el = tableCards.get(t.id);
    if (!el) {
      el = document.createElement('div');
      el.className = 'table-card';
      el._table = t.id;
      el.addEventListener('click', (e) => {
        const b = e.target.closest('button');
        if (!b || b.disabled) return;
        unlock(); sfx.click();
        send({ type: 'watch', table: el._table });
        if (b.dataset.sit !== undefined) send({ type: 'sit' });
      });
      tableCards.set(t.id, el);
    }
    const html = cardHtml(t);
    if (el._html !== html) { el._html = html; el.innerHTML = html; }
    if (host.children[n] !== el) host.insertBefore(el, host.children[n] || null);
  });
}
function renderRoom() {
  const list = room.tables;
  $('promo').classList.toggle('hidden', !(room.double_side && room.aa_on));
  syncTables($('tables'), list, (t) => {
    const live = t.phase !== 'betting';
    const full = t.seated >= t.max;
    return `<div class="tstatus ${live ? 'live' : ''}">${live ? `LIVE · round ${t.round}` : 'BETTING'}</div>
      <div class="tname">${esc(t.name)}</div>
      <div class="tmeta">Ante <b>${money(t.min_bet)}</b> – ${money(t.max_bet)} · ${t.seated}/${t.max} seats</div>
      <div class="tplayers">${esc(t.players.join(', '))}</div>
      <div class="tbtns"><button class="btn" data-watch="${t.id}">Watch</button>
      <button class="btn btn-gold" data-sit="${t.id}" ${full || t.min_bet > balance ? 'disabled' : ''}>${full ? 'Full' : 'Sit down'}</button></div>`;
  }, '<div class="empty">No tables open yet. Open one and invite the others!</div>');
  $('roomCount').textContent = `(${room.players.length})`;
  $('people').innerHTML = room.players.map((p) => {
    const t = list.find((x) => x.id === p.table);
    return `<div class="person">${avatarHtml(p)}<div><div>${esc(p.name)}${p.id === myId ? ' (you)' : ''}</div>
      <div class="sub">${p.seated && t ? `at ${esc(t.name)}` : 'in the room'}</div></div></div>`;
  }).join('');
}

function setupInfo() {
  const rows = (list) => list.map(([n, x]) => `<tr><td>${esc(n)}</td><td>${x}:1</td></tr>`).join('');
  $('infoBody').innerHTML = `
    <p>Texas Hold'em against the dealer, with one decision per hand. Everyone at the table plays the same board and the
    same dealer; you only have to beat the dealer.</p>
    <ul>
      <li>Bet an <b>ante</b> (and, if you like, the <b>AA Bonus</b>, at most the ante). Betting closes ${W.bet_time} seconds
      after the first chip, or as soon as everyone has pressed Deal.</li>
      <li>You get two cards, the dealer gets two face down, and the flop comes out.</li>
      <li>Then everyone decides at once, within ${W.decide_time} seconds: <b>fold</b> (you lose the ante) or <b>call</b>
      (a second bet of ${W.call_mult}× the ante). Not deciding in time folds.</li>
      <li>The turn and the river come out and the dealer turns over. The best five of your two cards and the five on
      the table plays.</li>
      <li>The dealer <b>qualifies</b> with a pair of ${W.qualify}s or better. If not, your ante is paid from the table
      below and your call comes back. If the dealer qualifies and you win, the ante is paid from the table and the call
      pays 1:1. A tie gives both back; if the dealer wins, both are lost.</li>
      <li><b>Advice</b> (the switch next to Call) shows what a simple strategy does. Following it pays back about 98.9%;
      always calling about 97.4%.</li>
    </ul>
    <table class="pays"><tr><th>Ante (you win, or the dealer doesn't qualify)</th><th></th></tr>${rows(W.ante_pays)}
      <tr><td>Straight or less</td><td>1:1</td></tr></table>
    <table class="pays"><tr><th>AA Bonus (your two cards and the flop)</th><th></th></tr>${rows(W.aa_pays)}</table>
    <p>The AA Bonus is paid whether you call or fold. If the bot restarts during a round, every bet of that round is
    given back.</p>
    <p>💬 at the top: chat with everyone at the table. 🗣 switches the dealer's voice on or off.</p>`;
}

// ================================================================== the table
const area = $('tableArea');
const fly = $('flyLayer');
let layoutKey = '';
let seatEls = [];
let boardEls = [];
let dealerEls = [];
const G = { seat: [], spots: [], cw: 48, sw: 120, compact: false };
let built = null;

function cardHtml(c) {
  if (!c) return '';
  return `<span class="rk">${c.r}</span><span class="st">${c.s}</span><span class="big">${c.s}</span>`;
}
function makeCard() {
  const el = document.createElement('div');
  el.className = 'card';
  el.innerHTML = '<div class="inner"><div class="face back"></div><div class="face front"></div></div>';
  return el;
}
function setCard(el, c, up) {
  const front = el.querySelector('.front');
  const key = c ? c.r + c.s : '';
  if (front.dataset.key !== key) {
    front.dataset.key = key;
    front.innerHTML = cardHtml(c);
    front.classList.toggle('red', !!c && (c.s === '♥' || c.s === '♦'));
  }
  el.classList.toggle('up', !!up && !!c);
}
const sameCard = (a, b) => a && b && a.r === b.r && a.s === b.s;
const tableNum = (v) => (G.compact || v >= 1e9 ? shortNum(v) : fmt(v));
const amt = (v) => (innerWidth < 600 || v >= 1e9 ? shortNum(v) : fmt(v));

// ------------------------------------------------------------------ table geometry
// Laid out in pixels for the space there is, every time it changes: the card size, the dealer and the board at the
// top of the felt, the seats on the lower half of an ellipse round it (seat 0, the dealer's left, on the right of the
// screen), each seat's bets just above it. Cards get smaller until nothing overlaps.
function layout(st = built) {
  if (!st || !seatEls.length) return;
  const w = area.clientWidth, h = area.clientHeight;
  if (!w || !h) return;
  const n = st.seats.length, pad = 6;
  area.classList.toggle('flat', h < 320);
  let cw = clamp(Math.min(w / (w < 600 ? 7.4 : 11), h / 7), 22, 60);
  for (let pass = 0; pass < 12; pass++) {
    const sw = clamp(cw * 2.3, w < 420 ? (n > 5 ? 60 : 72) : 84, w < 420 && n > 5 ? 66 : 140);
    const spot = clamp(cw * 0.74, 24, 44);
    area.style.setProperty('--card-w', `${cw.toFixed(1)}px`);
    area.style.setProperty('--seat-w', `${Math.round(sw)}px`);
    area.style.setProperty('--spot', `${spot.toFixed(0)}px`);
    area.style.setProperty('--spot-big', `${spot.toFixed(0)}px`);
    G.compact = sw < 110 || w < 600;
    area.classList.toggle('compact', G.compact);
    area.classList.toggle('tiny', sw < 84);
    let sh = 0;
    seatEls.forEach((e) => { sh = Math.max(sh, e.root.offsetHeight); });
    const ch = cw * 1.4;
    const fx = w / 2;
    let dealerTop = pad + 4;
    const dealerH = $('dealerArea').offsetHeight || ch + 18;
    let boardY = dealerTop + dealerH + 8 + ch / 2;
    const boardHw = (cw * 5 + 6 * 4) / 2 + 4;
    const rx = Math.max(20, w / 2 - sw / 2 - pad);
    // the seats' ellipse reaches the bottom, but no further down than a round table would (tall phones): what's left
    // over goes above and below the table
    const spotsH = spot + 30;                            // the circles with their amount above and label below
    let ry = Math.max(20, h - pad - sh / 2 - boardY);
    // a round table, but tall enough for the result line, the bets and the seat under the board
    const round = Math.max(rx * 1.15, (ch / 2 + 22 + spotsH + sh / 2 + 12) * 1.1);
    if (ry > round && w >= 600) {   // (a phone held upright uses its height: the side seats go under the board)
      const spare = ry - round;
      ry = round;
      dealerTop += spare / 2;
      boardY += spare / 2;
    }
    const boardBottom = boardY + ch / 2 + 22;          // the result line under the board
    const seats = [];
    // round the bottom half, from the dealer's left; where the table is narrower than the board and the seats, the
    // first and last seats start low enough for their bets to clear the board
    const need = (boardBottom - boardY + sh / 2 + spotsH + 4) / ry;
    const a0 = Math.max(12, w < 600 ? Math.asin(clamp(need, 0, 0.95)) * 180 / Math.PI : 12);
    const span = 180 - 2 * a0;
    for (let i = 0; i < n; i++) {
      const a = n === 1 ? Math.PI / 2 : (a0 + (i * span) / (n - 1)) * Math.PI / 180;
      seats.push([fx + rx * Math.cos(a), boardY + ry * Math.sin(a)]);
    }
    // how cramped it is: bets that run into the board (seats are as slim as they get already)
    let bad = false;
    const spots = seats.map(([sx, sy]) => [sx + (fx - sx) * 0.1, sy - sh / 2 - spotsH / 2]);
    spots.forEach(([bx, by], i) => {
      if (st.seats[i] && Math.abs(bx - fx) < boardHw + spot * 1.6 && by - spotsH / 2 < boardBottom) bad = true;
    });
    if (bad && cw > 22.5) { cw = Math.max(22, cw * 0.92); continue; }
    Object.assign(G, { w, h, fx, cw, sw, sh, spot, boardY, dealerTop, rx, ry, seat: seats, spots });
    break;
  }
  const { fx, boardY, dealerTop, cw: c, seat, spots, sw } = G;
  // the felt: a half-moon like a casino's table games, flat on the dealer's side, round where the players sit
  const felt = $('felt');
  const frx = clamp(Math.max(G.rx - sw * 0.1, (c * 5 + 24) / 2 + 14), 60, w / 2 - 3), top = Math.max(2, dealerTop - 8);
  const fh = Math.min(h - top - 2, boardY - top + G.ry);   // the seats sit on its rail
  const corner = Math.min(frx * 0.3, 90);
  const bottom = Math.max(40, Math.min(fh - corner, frx * 1.2));
  Object.assign(felt.style, { left: `${fx - frx}px`, top: `${top}px`, width: `${2 * frx}px`, height: `${fh}px`,
    borderRadius: `${corner}px ${corner}px 50% 50% / ${corner}px ${corner}px ${bottom}px ${bottom}px` });
  const da = $('dealerArea');
  da.style.left = `${fx}px`; da.style.top = `${dealerTop}px`;
  const center = $('center');
  center.style.left = `${fx}px`; center.style.top = `${boardY + 11}px`;
  const deck = $('deck');
  // the deck: on the felt, right of the dealer's cards
  deck.style.left = `${Math.min(fx + c * 2.6, fx + frx - c * 0.9)}px`; deck.style.top = `${dealerTop + 12 + c * 0.7}px`;
  const msg = $('centerMsg');
  msg.style.left = `${fx}px`; msg.style.top = `${boardY + c * 0.7 + 22}px`;
  seatEls.forEach((e, i) => {
    if (!seat[i]) return;
    e.root.style.left = `${seat[i][0]}px`; e.root.style.top = `${seat[i][1]}px`;
    e.spots.root.style.left = `${spots[i][0]}px`; e.spots.root.style.top = `${spots[i][1] + 4}px`;
  });
  area.querySelectorAll('[data-v]').forEach((el) => { el.textContent = tableNum(Number(el.dataset.v)); });
}
const resizer = new ResizeObserver(() => layout());
resizer.observe(area);
if (document.fonts) document.fonts.ready.then(() => layout());

function makeSpot(kind, label) {
  const el = document.createElement('div');
  el.className = `spot ${kind}`;
  el.innerHTML = `<span class="amt"></span><div class="chips"></div><span class="lb">${label}</span>`;
  return { el, chips: el.querySelector('.chips'), amt: el.querySelector('.amt') };
}
function buildTable(st) {
  layoutKey = keyOf(st);
  built = st;
  const host = $('seats');
  host.innerHTML = '';
  seatEls = st.seats.map((s, i) => {
    const root = document.createElement('div');
    root.className = 'seat' + (i === st.you ? ' me' : '') + (s ? '' : ' empty-seat');
    const hand = document.createElement('div'); hand.className = 'hand';
    const cards = [makeCard(), makeCard()];
    cards.forEach((c) => hand.appendChild(c));
    const plate = document.createElement('div'); plate.className = 'plate';
    const sit = document.createElement('button');
    sit.className = 'sit-btn hidden'; sit.textContent = 'Sit here';
    sit.addEventListener('click', () => { unlock(); sfx.click(); send({ type: 'sit', seat: i }); });
    if (s) {
      plate.innerHTML = `<div class="ring">${avatarHtml(s)}</div><div class="who"><div class="nm">${esc(s.name)}</div>
        <div class="stk"></div></div><div class="tag hidden"></div><span class="streak hidden"></span>`;
      root.append(hand, plate);
    } else {
      hand.style.visibility = 'hidden';
      root.append(hand, sit);
    }
    host.appendChild(root);
    resizer.observe(root);
    const spots = document.createElement('div');
    spots.className = 'spots hidden';
    const ante = makeSpot('ante', 'ANTE'), call = makeSpot('call', 'CALL'), aa = makeSpot('aa', 'AA');
    spots.append(aa.el, ante.el, call.el);
    host.appendChild(spots);
    return { root, hand: cards, plate, sit, ring: plate.querySelector('.ring'), stk: plate.querySelector('.stk'),
      tag: plate.querySelector('.tag'), streak: plate.querySelector('.streak'),
      spots: { root: spots, ante, call, aa } };
  });
  $('board').innerHTML = '';
  boardEls = [0, 1, 2, 3, 4].map(() => { const c = makeCard(); c.classList.add('slot'); $('board').appendChild(c); return c; });
  $('dealerHand').innerHTML = '';
  dealerEls = [0, 1].map(() => { const c = makeCard(); c.classList.add('slot'); $('dealerHand').appendChild(c); return c; });
  layout(st);
}
const keyOf = (st) => `${st.id}|${st.you}|${st.seats.map((s) => (s ? s.id : '-')).join(',')}`;

function setStreak(el, n) {
  if (!el) return;
  el.classList.toggle('hidden', !(n >= 1));
  if (!(n >= 1)) return;
  if (el.textContent !== String(n)) el.textContent = String(n);
  el.title = n === 1 ? '1 win at this seat' : `${n} wins in a row at this seat`;
  const tier = n >= 10 ? 'blaze' : n >= 5 ? 'gold' : n >= 3 ? 'silver' : 'bronze';
  if (el.dataset.tier !== tier) { el.classList.remove('bronze', 'silver', 'gold', 'blaze'); el.classList.add(tier); el.dataset.tier = tier; }
}
function setSpot(sp, amount, cls = '') {
  setChips(sp.chips, amount, 4);
  sp.amt.textContent = amount > 0 ? tableNum(amount) : '';
  if (amount > 0) sp.amt.dataset.v = amount; else delete sp.amt.dataset.v;
  sp.amt.title = amount > 0 ? fmt(amount) : '';
  sp.el.classList.remove('won', 'lost', 'empty');
  if (cls) sp.el.classList.add(...cls.split(' '));
}
// the cards that make the hand worth showing off: yours if you won, the dealer's if the dealer beat you (or, for
// someone watching, the dealer's when it qualifies)
function winCards(st) {
  if (st.phase !== 'settle') return [];
  const me = st.you >= 0 ? st.seats[st.you] : null;
  const r = me && me.result;
  if (r && (r.outcome === 'win' || r.outcome === 'no_qualify')) return r.best;
  if (st.dealer.qualifies && (!r || r.outcome === 'lose')) return st.dealer.best;
  return [];
}
const OUTCOME = { win: 'Win', no_qualify: 'Ante pays', tie: 'Push', lose: 'Lose', fold: 'Fold' };

// draws a state as it is, without animation (after each animation, and on the first look at a table)
function renderStatic(st, opts = {}) {
  if (!st) return;
  if (keyOf(st) !== layoutKey) buildTable(st);
  const settle = st.phase === 'settle';
  const lit = winCards(st);
  const isLit = (c) => lit.some((b) => sameCard(b, c));
  st.seats.forEach((s, i) => {
    const e = seatEls[i];
    if (!e) return;
    if (!s) {
      e.sit.classList.toggle('hidden', st.you >= 0);
      e.spots.root.classList.add('hidden');
      return;
    }
    const inHand = s.in_hand && st.phase !== 'betting';
    const staked = s.ante + s.aa + s.call;
    e.root.classList.toggle('offline', !s.online);
    e.root.classList.toggle('ready', st.phase === 'betting' && s.ready);
    e.root.classList.toggle('decided', st.phase === 'deciding' && !!s.decision);
    e.root.classList.toggle('folded', inHand && s.decision === 'fold');
    e.root.classList.toggle('winner', settle && s.won > staked);
    setStreak(e.streak, s.streak || 0);
    // under the name: the bet, or how the round went
    let stk = '';
    if (settle && s.in_hand) {
      const net = s.won - staked;
      stk = net > 0 ? `+${tableNum(net)}` : net < 0 ? `−${tableNum(-net)}` : 'Push';
    } else if (staked) stk = `Bet ${tableNum(staked)}`;
    e.stk.textContent = stk;
    e.stk.style.color = settle && s.in_hand ? (s.won > staked ? 'var(--good)' : s.won < staked ? 'var(--bad)' : '') : '';
    // the tag over the plate
    let tag = '', cls = '';
    if (s.leaving) tag = 'Leaving';
    else if (st.phase === 'betting') { if (s.ready) tag = 'Ready'; }
    else if (!s.in_hand) tag = 'Next round';
    else if (settle && s.result) {
      tag = s.result.outcome === 'fold' ? 'Fold' : `${s.hand ? `${s.hand} · ` : ''}${OUTCOME[s.result.outcome]}`;
      cls = s.won > staked ? 'won' : s.won < staked ? 'lost' : '';
    } else if (s.decision === 'call') { tag = st.phase === 'showdown' && s.hand ? s.hand : 'Call'; cls = st.phase === 'showdown' && s.hand ? 'handname' : 'call'; }
    else if (s.decision === 'fold') { tag = 'Fold'; cls = 'fold'; }
    else if (i === st.you && s.hand) { tag = s.hand; cls = 'handname'; }
    e.tag.textContent = tag; e.tag.className = `tag ${cls}` + (tag ? '' : ' hidden');
    // the two cards
    const show = inHand && !opts.hideHole && !(s.decision === 'fold' && i !== st.you);   // others' folded cards are mucked
    e.hand.forEach((c, k) => {
      const card = s.cards ? s.cards[k] : null;
      c.style.visibility = show && s.cards && s.cards.length > k ? 'visible' : 'hidden';
      setCard(c, card, !!card && !(opts.holeDown && i !== st.you) && !(opts.myDown && i === st.you));
      c.classList.toggle('win', !!card && settle && i === st.you && isLit(card));
      c.classList.toggle('dim', s.decision === 'fold' && inHand);
    });
    // the bets
    const sp = e.spots;
    const showSpots = !!(staked || (st.phase === 'betting' && i === st.you) || (settle && s.in_hand));
    sp.root.classList.toggle('hidden', !showSpots || !!opts.hideBets);
    sp.aa.el.classList.toggle('hidden', !(st.aa_on || s.aa));
    if (settle && s.result) {
      const r = s.result;
      setSpot(sp.ante, r.ante_back, r.ante_back > s.ante ? 'won' : r.ante_back ? '' : 'lost');
      setSpot(sp.call, s.call ? r.call_back : 0, s.call ? (r.call_back > s.call ? 'won' : r.call_back ? '' : 'lost') : 'empty');
    } else {
      setSpot(sp.ante, s.ante);
      setSpot(sp.call, s.call, s.call ? '' : 'empty');
    }
    if (s.aa && st.phase !== 'betting' && st.phase !== 'dealing' && !opts.aaOpen) {
      setSpot(sp.aa, s.aa_win ? s.aa_win.payout : 0, s.aa_win ? 'won' : 'lost');
    } else setSpot(sp.aa, s.aa);
    sp.ante.el.classList.toggle('target', st.phase === 'betting' && i === st.you && target === 'ante');
    sp.aa.el.classList.toggle('target', st.phase === 'betting' && i === st.you && target === 'aa');
  });
  // the dealer
  const d = st.dealer;
  dealerEls.forEach((c, k) => {
    const has = d.cards.length > k && !opts.hideDealer;
    c.classList.remove('ghost');
    c.classList.toggle('slot', !has);
    setCard(c, has ? d.cards[k] : null, has && !!d.cards[k] && !opts.dealerDown);
    c.classList.toggle('win', has && !!d.cards[k] && isLit(d.cards[k]));
  });
  const dtag = $('dealerTag');
  const dShown = d.hand && !opts.dealerDown;
  dtag.textContent = dShown ? (d.qualifies ? d.hand : `${d.hand} · doesn't qualify`) : '';
  dtag.className = `tag ${dShown ? (d.qualifies ? 'handname' : 'nq') : 'hidden'}`;
  // the board
  boardEls.forEach((c, k) => {
    const card = st.board[k];
    const shown = !!card && !(opts.boardFrom !== undefined && k >= opts.boardFrom);
    c.classList.remove('ghost');
    c.classList.toggle('slot', !shown);
    setCard(c, shown ? card : null, shown);
    c.classList.toggle('win', shown && isLit(card));
  });
  $('result').textContent = settle ? st.result : '';
  renderSide(st);
  renderControls(st);
  if (area.clientWidth !== G.w || area.clientHeight !== G.h) layout(st);
}

function renderLog(lines) {
  const el = $('log');
  const html = [...lines].reverse().map((l) => `<div>${esc(l)}</div>`).join('');
  if (el.dataset.html === html) return;
  const fromTop = el.scrollTop, before = el.scrollHeight;
  el.innerHTML = html;
  el.dataset.html = html;
  if (fromTop > 2) el.scrollTop = fromTop + (el.scrollHeight - before);
}
function renderSide(st) {
  $('crumb').textContent = `${st.name} · ante ${money(st.min_bet)}–${money(st.max_bet)}`;
  const me = st.you >= 0 ? st.seats[st.you] : null;
  $('tableInfo').innerHTML = `<b>${esc(st.name)}</b><br>Ante ${money(st.min_bet)} – ${money(st.max_bet)}<br>
    ${st.seats.filter(Boolean).length}/${st.max} seats · ${st.round ? `round #${st.round}` : 'not started'}
    ${st.double && st.aa_on ? '<br><b>AA Bonus pays double</b>' : ''}${me ? '' : '<br>You are watching'}`;
  renderLog(st.log);
}

// ------------------------------------------------------------------ controls
let target = 'ante';
function setTarget(k) {
  target = k;
  $('betTarget').querySelectorAll('button[data-t]').forEach((b) => b.classList.toggle('on', b.dataset.t === k));
  if (T) renderStatic(T);
}
$('betTarget').querySelectorAll('button[data-t]').forEach((b) => b.addEventListener('click', () => { unlock(); sfx.click(); setTarget(b.dataset.t); }));
function chipValues(st) {
  const all = DENOMS.map((d) => d[0]);
  const below = all.filter((v) => v < st.min_bet && v * 2 >= st.min_bet).slice(-1);
  const vals = [...below, st.min_bet, ...all.filter((v) => v > st.min_bet && v <= st.max_bet)];
  return vals.slice(0, innerWidth < 420 ? 4 : innerWidth < 600 ? 5 : 6);
}
let chipKey = '';
$('advSwitch').checked = store.get('holdem-advice', '1') === '1';
$('advSwitch').addEventListener('change', () => { store.set('holdem-advice', $('advSwitch').checked ? '1' : '0'); if (T) renderControls(T); });
function renderControls(st) {
  const me = st.you >= 0 ? st.seats[st.you] : null;
  const betting = !!(st.phase === 'betting' && me && !me.leaving);
  const deciding = !!(st.phase === 'deciding' && me && me.in_hand && !me.decision);
  $('betRow').classList.toggle('hidden', !me);
  $('actRow').classList.toggle('hidden', !me);
  $('betRow').classList.toggle('off', !betting);
  $('actRow').classList.toggle('off', !deciding);
  $('waitRow').classList.toggle('off', betting || deciding);
  if (!st.aa_on && target === 'aa') target = 'ante';
  $('aaTarget').classList.toggle('hidden', !st.aa_on);
  $('betTarget').querySelectorAll('button[data-t]').forEach((b) => b.classList.toggle('on', b.dataset.t === target));
  if (betting) {
    const vals = chipValues(st);
    const k = `${st.id}|${vals.join(',')}`;
    if (k !== chipKey) {
      chipKey = k;
      $('chipPick').innerHTML = vals.map((v) => `<button data-v="${v}" title="${fmt(v)}">${chipHtml(v, '', shortNum(v))}</button>`).join('');
      $('chipPick').querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
        unlock(); sfx.chips(2);
        send({ type: 'bet', amount: Number(b.dataset.v), spot: target });
      }));
    }
    // what a chip of value v puts down, as the server does it: an ante is cut to the table's maximum (and must reach
    // its minimum); the AA Bonus needs an ante and is cut to at most the ante
    const room_ = (v) => (target === 'ante'
      ? (me.ante + v < st.min_bet ? 0 : Math.max(0, Math.min(v, st.max_bet - me.ante)))
      : (me.ante ? Math.max(0, Math.min(v, me.ante - me.aa)) : 0));
    $('chipPick').querySelectorAll('button').forEach((b) => {
      const put = room_(Number(b.dataset.v));
      b.disabled = !put || put > balance;
    });
    $('aaTarget').classList.toggle('dim', !me.ante);
    const lastAnte = Math.min(Math.max(me.last_ante, st.min_bet), st.max_bet);
    const last = me.last_ante ? lastAnte + (st.aa_on ? Math.min(me.last_aa, lastAnte) : 0) : 0;
    $('clearBtn').disabled = !me.ante && !me.aa;
    $('rebetBtn').disabled = !me.last_ante || !!me.ante || !!me.aa || last > balance;
    $('rebetBtn').innerHTML = me.last_ante ? `Rebet <small>${amt(last)}</small>` : 'Rebet';
    $('x2Btn').disabled = !me.ante || me.ante >= st.max_bet || me.ante + me.aa > balance;
    $('dealBtn').disabled = !me.ante || me.ready;
    $('dealBtn').textContent = me.ready ? 'Ready ✓' : 'Deal';
  } else if (deciding) {
    const cost = st.to_call || me.ante * W.call_mult;
    $('callBtn').innerHTML = `Call <small>${amt(cost)}</small>`;
    $('callBtn').disabled = cost > balance;
    $('foldBtn').disabled = false;
    const a = st.advice;
    const on = $('advSwitch').checked && a;
    $('advice').innerHTML = on ? `Advice: <b>${a.move === 'call' ? 'Call' : 'Fold'}</b>, ${esc(a.why)}` : (cost > balance ? 'Not enough credits to call' : '');
    $('callBtn').classList.toggle('pick', !!on && a.move === 'call');
    $('foldBtn').classList.toggle('pick', !!on && a.move === 'fold');
  }
  if (!betting && !deciding) {
    const free = st.seats.some((s) => !s);
    $('sitBtn').classList.toggle('hidden', !!me || !free);
    $('leaveBtn').classList.toggle('hidden', !me);
    $('leaveBtn').textContent = me && me.leaving ? 'Stay at table' : 'Leave table';
    $('backBtn').classList.toggle('hidden', !!me);
    let text = '';
    if (st.phase === 'deciding') text = me && me.decision === 'call' ? 'You called. Waiting for the others…'
      : me && me.decision === 'fold' ? 'You folded this hand.' : 'Everyone is deciding…';
    else if (st.phase === 'dealing') text = 'Dealing…';
    else if (st.phase === 'showdown') text = 'The dealer shows…';
    else if (st.phase === 'settle') text = 'Next round in a moment…';
    else if (!me && !free) text = 'This table is full. You can watch.';
    else if (!me) text = 'Sit down to play.';
    $('waitText').textContent = text;
  }
}
function setActButtons(on) { for (const id of ['foldBtn', 'callBtn']) $(id).disabled = !on; }
function act(action) { unlock(); setActButtons(false); send({ type: 'act', action }); }
$('foldBtn').addEventListener('click', () => act('fold'));
$('callBtn').addEventListener('click', () => act('call'));
$('clearBtn').addEventListener('click', () => { unlock(); sfx.click(); send({ type: 'clear' }); });
$('rebetBtn').addEventListener('click', () => { unlock(); sfx.chips(3); send({ type: 'rebet' }); });
$('x2Btn').addEventListener('click', () => { unlock(); sfx.chips(4); send({ type: 'double_bet' }); });
$('dealBtn').addEventListener('click', () => { unlock(); sfx.click(); $('dealBtn').disabled = true; send({ type: 'ready' }); });
$('sitBtn').addEventListener('click', () => { unlock(); sfx.click(); send({ type: 'sit' }); });
const leave = () => {
  unlock(); sfx.click();
  const me = T && T.you >= 0 ? T.seats[T.you] : null;
  send({ type: me && me.leaving ? 'stay' : 'leave' });
};
$('leaveBtn').addEventListener('click', leave);
$('betLeaveBtn').addEventListener('click', leave);
$('backBtn').addEventListener('click', () => { sfx.click(); send({ type: 'watch', table: null }); });
onBack(() => {
  if ($('tableView').classList.contains('hidden')) return false;
  const me = T && T.you >= 0 ? T.seats[T.you] : null;
  if (me) {
    if (me.leaving) toast('You leave the table when this round is paid.');
    else leave();
    return true;
  }
  $('backBtn').click();
  return true;
});

// ================================================================== chat
const bubbles = new Map();
let chatCooling = false;
function setupChat() {
  if (!W.emotes) return;
  $('chatEmotes').innerHTML = W.emotes.map((e, i) => `<button type="button" data-id="${i}">${esc(e)}</button>`).join('');
  $('chatPhrases').innerHTML = W.phrases.map((t, i) => `<button type="button" data-id="${W.emotes.length + i}">${esc(t)}</button>`).join('');
}
function toggleChat(open = $('chatPanel').classList.contains('hidden')) {
  $('chatPanel').classList.toggle('hidden', !open);
  $('chatBtn').setAttribute('aria-expanded', String(open));
  if (open && matchMedia('(pointer: fine)').matches) $('chatInput').focus();
}
function coolChat() {
  chatCooling = true; $('chatPanel').classList.add('cooling'); $('chatSend').disabled = true;
  setTimeout(() => { chatCooling = false; $('chatPanel').classList.remove('cooling'); $('chatSend').disabled = false; }, 900);
}
$('chatBtn').addEventListener('click', () => { unlock(); sfx.click(); toggleChat(); });
$('chatPanel').addEventListener('click', (e) => {
  const b = e.target.closest('button[data-id]');
  if (!b || chatCooling) return;
  unlock();
  send({ type: 'chat', id: Number(b.dataset.id) });
  toggleChat(false);
  coolChat();
});
$('chatForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('chatInput').value.trim();
  if (!text || chatCooling) return;
  unlock();
  send({ type: 'chat', text });
  $('chatInput').value = '';
  coolChat();
});
document.addEventListener('pointerdown', (e) => {
  if (!$('chatPanel').classList.contains('hidden') && !e.target.closest('#chatPanel, #chatBtn')) toggleChat(false);
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') toggleChat(false); });
function logChat(m, text) {
  const log = $('chatLog');
  const line = document.createElement('div');
  if (m.from === myId) line.className = 'mine';
  line.innerHTML = `<b>${esc(m.from === myId ? 'You' : m.name)}:</b> ${esc(text)}`;
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 8;
  log.appendChild(line);
  while (log.children.length > 40) log.firstElementChild.remove();
  log.classList.remove('hidden');
  if (atEnd || m.from === myId) log.scrollTop = log.scrollHeight;
}
function boxIn(el) {
  const a = area.getBoundingClientRect(), r = el.getBoundingClientRect();
  return [r.left - a.left, r.top - a.top, r.right - a.left, r.bottom - a.top];
}
function showChat(m) {
  if (!T || !W || m.table !== T.id || $('tableView').classList.contains('hidden')) return;
  const typed = typeof m.text === 'string';
  const text = typed ? m.text : [...W.emotes, ...W.phrases][m.id];
  if (!text) return;
  logChat(m, text);
  const old = bubbles.get(m.from);
  if (old) old.remove();
  const seat = m.seat >= 0 ? T.seats[m.seat] : null;
  const seatEl = seat && seat.id === m.from && seatEls[m.seat] ? seatEls[m.seat].root : null;
  const mine = m.from === myId;
  const el = document.createElement('div');
  el.className = `bubble${typed ? ' typed' : m.id < W.emotes.length ? ' emote' : ''}${mine ? ' mine' : ''}${seatEl ? '' : ' loose'}`;
  el.innerHTML = `${mine ? '' : `<span class="who">${esc(m.name)}</span>`}<span class="say">${esc(text)}</span>`;
  if (typed) el.style.animationDuration = `${clamp(3.8 + text.length / 20, 3.8, 9).toFixed(1)}s`;
  $('chatLayer').appendChild(el);
  const w = el.offsetWidth, h = el.offsetHeight;
  let ax, ay, below = false;
  if (seatEl) {
    const [l, t, r, b] = boxIn(seatEl);
    ax = (l + r) / 2; ay = t - 2;
    if (ay - h - 8 < 4) { below = true; ay = b + h + 10; el.classList.add('below'); }
  } else {
    const [l, , r, b] = boxIn($('board'));
    ax = (l + r) / 2; ay = b + h + 10;
  }
  const left = clamp(ax - w / 2, 4, Math.max(4, area.clientWidth - w - 4));
  let top = Math.max(4, ay - h - 8);
  for (let pass = 0; pass < 4; pass++) {
    const hit = [...bubbles.values()].find((b) => b !== old && b.isConnected && left < b._x + b._w + 4 && b._x < left + w + 4
      && top < b._y + b._h + 4 && b._y < top + h + 4);
    if (!hit) break;
    top = seatEl && !below ? Math.max(4, hit._y - h - 6) : hit._y + hit._h + 6;
  }
  Object.assign(el, { _x: left, _y: top, _w: w, _h: h });
  el.style.left = `${left.toFixed(0)}px`;
  el.style.top = `${top.toFixed(0)}px`;
  el.style.setProperty('--tail', `${clamp(ax - left, 14, w - 14).toFixed(0)}px`);
  bubbles.set(m.from, el);
  el.addEventListener('animationend', () => { el.remove(); if (bubbles.get(m.from) === el) bubbles.delete(m.from); });
  sfx.pop();
}

// ================================================================== animations
let queue = Promise.resolve();
let pending = 0;
function enqueue(st) {
  pending++;
  queue = queue.then(() => showState(st)).catch((e) => console.error(e)).finally(() => { pending--; });
}
async function showState(st) {
  if (!st.id) {   // back in the room
    T = null; layoutKey = '';
    toggleChat(false); $('chatBtn').classList.add('hidden'); $('chatLayer').replaceChildren(); bubbles.clear();
    $('chatLog').replaceChildren(); $('chatLog').classList.add('hidden');
    $('tableView').classList.add('hidden'); $('room').classList.remove('hidden'); $('crumb').textContent = '';
    return;
  }
  $('room').classList.add('hidden'); $('tableView').classList.remove('hidden');
  $('chatBtn').classList.toggle('hidden', !W || !W.emotes);
  const prev = T;
  const same = prev && prev.id === st.id && layoutKey === keyOf(st);
  if (!same || pending > 3 || document.hidden || st.seq <= (prev ? prev.seq : 0)) {
    T = st; renderStatic(st); return;
  }
  try {
    await animate(prev, st);
  } catch (e) { console.error(e); }
  T = st;
  renderStatic(st);
}
function centerOf(el) {
  const a = area.getBoundingClientRect(), r = el.getBoundingClientRect();
  return [r.left - a.left + r.width / 2, r.top - a.top + r.height / 2, r.width, r.height];
}
function flyEl(el, from, to, ms, { rot0 = 0, rot1 = 0, s0 = 1, s1 = 1, o0 = 1, o1 = 1, easing = 'cubic-bezier(.2,.8,.3,1)' } = {}) {
  fly.appendChild(el);
  const w = el.offsetWidth, h = el.offsetHeight;
  const tf = (p, r, s) => `translate(${p[0] - w / 2}px, ${p[1] - h / 2}px) rotate(${r}deg) scale(${s})`;
  const anim = el.animate([{ transform: tf(from, rot0, s0), opacity: o0 }, { transform: tf(to, rot1, s1), opacity: o1 }],
    { duration: ms, easing, fill: 'forwards' });
  return Promise.race([anim.finished.catch(() => {}), sleep(ms + 250)]).then(() => el.remove());
}
function flyingCard(sizeEl, same = false) {
  // a new face-down card the size of sizeEl, or (same) a copy of it as it lies, face up or down
  const c = same ? sizeEl.cloneNode(true) : makeCard();
  if (same) { c.classList.remove('win', 'dim', 'lift'); c.style.visibility = 'visible'; c.style.transform = ''; }
  const r = sizeEl.getBoundingClientRect();
  c.style.width = `${r.width}px`; c.style.height = `${r.height}px`;
  return c;
}
function floatText(text, el, color = '') {
  const f = document.createElement('div');
  f.className = 'won-float';
  f.textContent = text;
  if (color) f.style.color = color;
  const [x, y] = centerOf(el);
  f.style.left = `${x}px`; f.style.top = `${y - 20}px`;
  area.appendChild(f);
  setTimeout(() => f.remove(), 1900);
}
const dealerSpot = () => centerOf($('dealerHand'));

async function animate(prev, st) {
  const ev = st.event || {};
  switch (ev.kind) {
    case 'bet': return animBet(prev, st, ev, false);
    case 'unbet': return animBet(prev, st, ev, true);
    case 'closed': say('No more bets, thank you.'); return undefined;
    case 'deal': return animDeal(prev, st);
    case 'side': return animSide(prev, st, ev);
    case 'decide': if (st.you >= 0 && st.seats[st.you] && st.seats[st.you].in_hand) { sfx.yourTurn(); say('Call or fold?'); } return undefined;
    case 'act': return animAct(prev, st, ev);
    case 'street': return animStreet(prev, st, ev);
    case 'reveal': return animReveal(prev, st);
    case 'settle': return animSettle(prev, st, ev);
    case 'clear': return animClear(prev, st);
    default: return undefined;
  }
}

// chips from the player to the ante or AA circle (or back again)
async function animBet(prev, st, ev, back) {
  const e = seatEls[ev.seat];
  if (!e || !e.plate) return;
  renderStatic(back ? prev : st);
  const [px, py] = centerOf(e.plate);
  const flights = [];
  for (const k of ['ante', 'aa']) {
    const v = ev.amounts && ev.amounts[k];
    if (!v) continue;
    const [bx, by] = centerOf(e.spots[k].el);
    flights.push(flyEl(chipPile(v, 3), back ? [bx, by] : [px, py], back ? [px, py] : [bx, by], 360));
  }
  if (ev.seat !== st.you) sfx.chips(2);
  await Promise.all(flights);
}

// two cards to every seat and the dealer, one at a time from the deck; then the flop; then your own cards turn over
async function animDeal(prev, st) {
  renderStatic(st, { hideHole: true, hideDealer: true, boardFrom: 0 });
  const [dx, dy] = centerOf($('deck'));
  const seats = st.seats.map((s, i) => [s, i]).filter(([s]) => s && s.in_hand);
  const order = [];
  for (let k = 0; k < 2; k++) {
    for (const [, i] of seats) order.push(seatEls[i].hand[k]);
    order.push(dealerEls[k]);
  }
  const flights = [];
  const each = seats.length > 5 ? 80 : 110;
  for (const target of order) {
    const isDealer = dealerEls.includes(target);
    if (isDealer) { target.classList.remove('ghost', 'slot'); setCard(target, null, false); }
    target.style.visibility = 'hidden';
    const [tx, ty] = centerOf(target);
    sfx.deal();
    flights.push(flyEl(flyingCard(target), [dx, dy], [tx, ty], 300, { rot0: -25, s0: 0.7 }).then(() => {
      target.style.visibility = 'visible';
      setCard(target, null, false);
    }));
    await sleep(each);
  }
  await Promise.all(flights);
  // the flop: three cards out face down, then over one by one
  await Promise.all(boardEls.slice(0, 3).map(async (t, k) => {
    await sleep(k * 120);
    const [tx, ty] = centerOf(t);
    sfx.deal();
    await flyEl(flyingCard(t), [dx, dy], [tx, ty], 320, { rot0: -20, s0: 0.7 });
    t.classList.remove('ghost', 'slot');
    setCard(t, null, false);
  }));
  for (let k = 0; k < 3; k++) {
    await sleep(k === 0 ? 100 : 180);
    setCard(boardEls[k], st.board[k], true);
    sfx.flip();
  }
  if (st.you >= 0 && st.seats[st.you] && st.seats[st.you].cards && st.seats[st.you].in_hand) {
    await sleep(150);
    for (let k = 0; k < 2; k++) {
      setCard(seatEls[st.you].hand[k], st.seats[st.you].cards[k], true);
      sfx.flip();
      await sleep(160);
    }
  }
}

// the AA Bonus: a win gets its winnings stacked on, a loss goes to the dealer
async function animSide(prev, st, ev) {
  renderStatic(st, { aaOpen: true });
  const [dx, dy] = dealerSpot();
  const flights = [];
  let iWon = false;
  for (const r of ev.results || []) {
    const e = seatEls[r.seat];
    if (!e) continue;
    const spot = e.spots.aa.el;
    const [sx, sy] = centerOf(spot);
    if (r.win) {
      flights.push(flyEl(chipPile(r.payout - r.stake, 3), [dx, dy], [sx, sy], 520));
      floatText(`${r.name} ${r.mult}:1${r.double ? ' ×2' : ''}`, spot);
      if (r.seat === st.you) iWon = true;
    } else {
      setSpot(e.spots.aa, 0, 'lost');
      flights.push(flyEl(chipPile(r.stake, 2), [sx, sy], [dx, dy], 480, { o1: 0.4 }));
    }
  }
  if (iWon) sfx.win(false); else if (flights.length) sfx.sweep();
  await Promise.all(flights);
}

// a player calls (chips to the call circle) or folds (cards to the dealer)
async function animAct(prev, st, ev) {
  const e = seatEls[ev.seat];
  if (!e || !e.plate) return;
  if (ev.action === 'call') {
    const [px, py] = centerOf(e.plate);
    e.spots.call.el.classList.remove('empty');
    const [bx, by] = centerOf(e.spots.call.el);
    sfx.chips(4);
    const v = st.seats[ev.seat] ? st.seats[ev.seat].call : 0;
    await Promise.all([0, 1].map((k) => flyEl(chipPile(Math.max(1, Math.floor(v / 2)), 3), [px, py], [bx + (k - 0.5) * 6, by], 380 + k * 60)));
    return;
  }
  sfx.fold();
  if (ev.seat === st.you) return;   // your own cards stay in front of you, dimmed
  const [mx, my] = dealerSpot();
  await Promise.all(e.hand.map((c, k) => {
    if (c.style.visibility === 'hidden') return null;
    const [x, y] = centerOf(c);
    const f = flyingCard(c);
    c.style.visibility = 'hidden';
    return flyEl(f, [x, y], [mx + (k - 0.5) * 14, my], 420, { rot1: 90 + k * 40, s1: 0.6, o1: 0 });
  }));
}

// the turn or the river: out of the deck face down, then over
async function animStreet(prev, st, ev) {
  const k = ev.card;
  renderStatic(st, { boardFrom: k });
  const t = boardEls[k];
  const [dx, dy] = centerOf($('deck'));
  const [tx, ty] = centerOf(t);
  sfx.deal();
  await flyEl(flyingCard(t), [dx, dy], [tx, ty], 340, { rot0: -20, s0: 0.7 });
  t.classList.remove('ghost', 'slot');
  setCard(t, null, false);
  await sleep(140);
  setCard(t, st.board[k], true);
  sfx.flip();
  await sleep(200);
}

// the dealer turns over, then everyone who called shows their cards
async function animReveal(prev, st) {
  renderStatic(st, { dealerDown: true, holeDown: true });
  sfx.reveal();
  for (let k = 0; k < dealerEls.length; k++) {
    setCard(dealerEls[k], st.dealer.cards[k], true);
    sfx.flip();
    await sleep(220);
  }
  const d = st.dealer;
  if (d.words) say(d.qualifies ? `Dealer has ${d.words}.` : `Dealer has ${d.words}, and doesn't qualify.`);
  renderStatic(st, { holeDown: true });
  for (let i = 0; i < st.seats.length; i++) {
    const s = st.seats[i];
    if (!s || i === st.you || s.decision !== 'call' || !s.cards) continue;
    for (let k = 0; k < 2; k++) {
      setCard(seatEls[i].hand[k], s.cards[k], true);
      sfx.flip();
      await sleep(120);
    }
  }
  await sleep(250);
}

// losing bets go to the dealer, winnings come from the dealer; "+amount" floats up over the winners
async function animSettle(prev, st, ev) {
  const [dx, dy] = dealerSpot();
  const flights = [];
  let mine = null;
  for (const p of ev.payouts || []) {
    const e = seatEls[p.seat];
    const s = st.seats[p.seat];
    if (!e || !s) continue;
    for (const [k, stake, back] of [['ante', s.ante, p.ante_back], ['call', s.call, p.call_back]]) {
      if (!stake) continue;
      const [sx, sy] = centerOf(e.spots[k].el);
      if (back > stake) flights.push(flyEl(chipPile(back - stake, 3), [dx, dy], [sx, sy], 560));
      else if (!back) flights.push(flyEl(chipPile(stake, 2), [sx, sy], [dx, dy], 520, { o1: 0.4 }));
    }
    const net = p.total - p.staked;
    if (net > 0) floatText(`+${tableNum(net)}`, e.root);
    if (p.seat === st.you) mine = p;
  }
  renderStatic(st);
  if (mine) {
    if (mine.total > mine.staked) sfx.win(mine.total >= mine.staked * 4);
    else if (mine.total < mine.staked) sfx.lose();
    const me = st.seats[st.you];
    if (me && mine.total > mine.staked) say(`${speakName(me.name)} wins ${speakAmount(mine.total - mine.staked)}.`);
  } else if (flights.length) sfx.sweep();
  await Promise.all(flights);
}

// the cards are cleared off the table
async function animClear(prev, st) {
  if (!prev) return;
  const [dx, dy] = centerOf($('deck'));
  const flights = [];
  // only cards that are on the table: the board, the dealer's, and those of the seats that played the round
  const all = [...boardEls, ...dealerEls,
    ...seatEls.filter((e, i) => prev.seats[i] && prev.seats[i].in_hand).flatMap((e) => e.hand)];
  for (const c of all) {
    if (getComputedStyle(c).visibility !== 'visible' || c.classList.contains('slot')) continue;
    const [x, y] = centerOf(c);
    const f = flyingCard(c, true);
    c.style.visibility = 'hidden';
    flights.push(flyEl(f, [x, y], [dx, dy], 380, { rot1: 30, s1: 0.6, o1: 0 }));
  }
  seatEls.forEach((e) => e.spots.root.classList.add('hidden'));
  if (flights.length) sfx.sweep();
  await Promise.all(flights);
  for (const c of all) c.style.visibility = '';
  if (st.you >= 0) say('Place your bets, please.');
}

// ------------------------------------------------------------------ timers
// the betting countdown and the decision's: a message on the felt, the bar over your buttons, and a ring round
// every player who still has to decide
let lastTick = 0;
let msgShown;
function setMsg(html) {
  if (html === msgShown) return;
  msgShown = html;
  $('centerMsg').classList.toggle('hidden', html === null);
  if (html !== null) $('centerMsg').innerHTML = html;
}
function timerLoop() {
  let frac = -1;
  const tick = (left) => {
    if (left < 5000 && left > 0) { const sec = Math.ceil(left / 1000); if (sec !== lastTick) { lastTick = sec; sfx.tick(); } }
  };
  const st = T;
  if (st && st.deadline && (st.phase === 'betting' || st.phase === 'deciding')) {
    const left = Math.max(0, st.deadline - srv());
    const total = (st.phase === 'betting' ? st.bet_time : st.decide_time) * 1000;
    const me = st.you >= 0 ? st.seats[st.you] : null;
    const mineToDo = me && (st.phase === 'betting' ? !me.leaving : me.in_hand && !me.decision);
    if (mineToDo) { frac = clamp(left / total, 0, 1); tick(left); }
    setMsg(`${st.phase === 'betting' ? 'PLACE YOUR BETS' : 'CALL OR FOLD'}<span class="count">${Math.ceil(left / 1000)}</span>`);
    const ring = st.phase === 'deciding' ? clamp(left / total, 0, 1) : 0;
    seatEls.forEach((e, i) => {
      if (!e.ring) return;
      const s = st.seats[i];
      const v = s && st.phase === 'deciding' && s.in_hand && !s.decision ? ring : 0;
      const t = (Math.round(v * 240) / 240).toFixed(3);
      if (e.ring._t !== t) { e.ring._t = t; e.ring.style.setProperty('--t', t); }
    });
  } else {
    if (st && st.phase === 'betting') setMsg(st.you >= 0 ? 'PLACE YOUR BETS' : st.seats.some(Boolean) ? 'WAITING FOR BETS' : 'TAKE A SEAT');
    else setMsg(null);
    seatEls.forEach((e) => { if (e.ring && e.ring._t !== '0') { e.ring._t = '0'; e.ring.style.setProperty('--t', 0); } });
  }
  const bar = $('timerBar');
  const showBar = frac >= 0;
  if (bar._shown !== showBar) { bar._shown = showBar; bar.classList.toggle('hidden', !showBar); }
  if (showBar) $('timerFill').style.transform = `scaleX(${frac.toFixed(3)})`;
  requestAnimationFrame(timerLoop);
}
requestAnimationFrame(timerLoop);

boot().catch((e) => { console.error(e); showFatal(`Couldn't start: ${e.message || e}`); });
