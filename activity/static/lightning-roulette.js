// Lightning roulette (activity/lightning_roulette.py): the live roulette page (roulette.js) plus the storm. After "no
// more bets" the server strikes 1-5 numbers with a multiplier (50x-500x); this page strikes them one by one with a
// bolt, tags them on the board, wheel and racetrack, and marks struck winning numbers in the history. A straight up
// pays 29:1, or its number's multiplier when it was struck (the server pays; this only shows it).
import { hooks, G, BY, ORDER, STEP, pol, spotXY, banner, short, myBets, W, myId } from './roulette.js';
import { num } from './money.js';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

let strikes = {};             // number -> multiplier, from the storm until the payout
let shown = new Set();        // the struck numbers revealed so far (the storm reveals them one by one)
let histX = [];               // next to G.history: the winning number's multiplier (0: not struck)
let hits = [];                // today's biggest struck wins in this server
let timers = [];

hooks.ws = 'lightning';
hooks.state = (m) => {
  strikes = {};
  for (const [n, x] of Object.entries(m.strikes || {})) strikes[+n] = x;
  for (const n of [...shown]) if (!strikes[n]) shown.delete(n);
  histX = m.history_x || [];
  hits = m.hits || [];
};

// ------------------------------------------------------------------ the storm
function clearTimers() { timers.forEach(clearTimeout); timers = []; }
function storm() {
  clearTimers();
  const list = Object.keys(strikes).map(Number);
  const span = Math.max(1200, ((W?.storm_time || 3.5) - 1.1) * 1000);
  const gap = list.length > 1 ? span / list.length : 0;
  banner('The storm strikes', 1100);
  list.forEach((n, i) => timers.push(setTimeout(() => {
    shown.add(n); bolt(n); render();
  }, 450 + i * gap)));
  timers.push(setTimeout(() => {
    const top = list.sort((a, b) => strikes[b] - strikes[a]);
    if (top.length) banner(top.map((n) => `${n} · ${strikes[n]}x`).join('   '), 1700);
  }, 450 + list.length * gap + 150));
}
function revealAll() { clearTimers(); shown = new Set(Object.keys(strikes).map(Number)); }

// a bolt from the top of the stage to a number's cell, with a flash
function bolt(n) {
  if (calm() || !BY[`n${n}`] || !$('bwrap').offsetWidth) return;
  const st = $('stage'), p = spotXY(`n${n}`);
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.setAttribute('class', 'bolts');
  const path = (x0, y0, x1, y1, jag, cls) => {
    let d = `M${x0.toFixed(1)} ${y0.toFixed(1)}`; const steps = 7 + Math.floor(Math.random() * 4);
    for (let i = 1; i < steps; i++) {
      const t = i / steps;
      d += ` L${(x0 + (x1 - x0) * t + (Math.random() - 0.5) * jag).toFixed(1)} ${(y0 + (y1 - y0) * t + (Math.random() - 0.5) * jag * 0.3).toFixed(1)}`;
    }
    d += ` L${x1.toFixed(1)} ${y1.toFixed(1)}`;
    const el = document.createElementNS('http://www.w3.org/2000/svg', 'path'); el.setAttribute('d', d);
    if (cls) el.setAttribute('class', cls);
    svg.append(el);
  };
  const x0 = p.x + (Math.random() - 0.5) * 140;
  path(x0, -10, p.x, p.y, 46);
  for (let i = 0; i < 2; i++) {   // two thin branches off the main bolt
    const t = 0.3 + Math.random() * 0.4, bx = x0 + (p.x - x0) * t, by = p.y * t;
    path(bx, by, bx + (Math.random() - 0.5) * 120, by + 40 + Math.random() * 60, 22, 'thin');
  }
  const fl = document.createElement('div'); fl.className = 'flash';
  fl.style.setProperty('--fx', `${p.x}px`); fl.style.setProperty('--fy', `${p.y}px`);
  st.append(fl, svg);
  setTimeout(() => { svg.remove(); fl.remove(); }, 650);
}

// ------------------------------------------------------------------ tags on the board, wheel, racetrack and history
function render() {
  document.querySelectorAll('.cell.n').forEach((el) => {
    const n = +el.dataset.k.slice(1), x = shown.has(n) ? strikes[n] : 0;
    el.classList.toggle('struck', !!x);
    let tag = el.querySelector('.lx');
    if (x) {
      if (!tag) { tag = document.createElement('i'); tag.className = 'lx'; el.append(tag); }
      if (tag.textContent !== `${x}x`) tag.textContent = `${x}x`;
    } else if (tag) tag.remove();
  });
  // the wheel: a glowing pocket and its multiplier, turning with the wheel
  const rot = $('rot');
  if (rot) {
    $('lxw')?.remove();
    let g = '';
    for (const n of shown) {
      const i = ORDER.indexOf(n); if (i < 0) continue;
      const a0 = (i - 0.5) * STEP, a1 = (i + 0.5) * STEP;
      const [x0, y0] = pol(85, a0), [x1, y1] = pol(85, a1), [x2, y2] = pol(58, a1), [x3, y3] = pol(58, a0);
      g += `<path d="M${x0} ${y0}A85 85 0 0 1 ${x1} ${y1}L${x2} ${y2}A58 58 0 0 0 ${x3} ${y3}Z" fill="rgba(143,233,255,.22)" stroke="#bff3ff" stroke-width="1.1"/>`;
      const [tx, ty] = pol(64.5, i * STEP);
      g += `<text x="${tx}" y="${ty}" transform="rotate(${i * STEP} ${tx} ${ty})" fill="#ffd34d" font-size="4.6" font-weight="900" font-family="Manrope" text-anchor="middle" dominant-baseline="central">${strikes[n]}x</text>`;
    }
    if (g) rot.insertAdjacentHTML('beforeend', `<g id="lxw">${g}</g>`);
  }
  document.querySelectorAll('.rt circle[data-n]').forEach((c) => c.classList.toggle('struck', shown.has(+c.dataset.n)));
  document.querySelectorAll('#hist .hn').forEach((el, i) => {
    const x = histX[i] || 0;
    el.classList.toggle('lxh', !!x);
    let b = el.querySelector('.x');
    if (x) { if (!b) { b = document.createElement('i'); b.className = 'x'; el.append(b); } b.textContent = `${x}x`; el.title = `${G.history[i]}, struck at ${x}x`; }
    else if (b) b.remove();
  });
  let box = $('lxhits');
  if (!box) { box = document.createElement('div'); box.id = 'lxhits'; box.className = 'lxhits'; $('rules').after(box); }
  box.innerHTML = hits.length
    ? `Best strikes today: ${hits.slice(0, 3).map((h) => `<b>${esc(h.id === myId ? 'You' : h.name || 'Someone')}</b> ${h.x}x on ${h.n} +${short(h.amount)}`).join(' · ')}`
    : '';
}
hooks.render = render;

// ------------------------------------------------------------------ the round
hooks.phase = (phase, joining) => {
  if (phase === 'betting') { clearTimers(); shown = new Set(); render(); return; }
  if (phase === 'storm') { if (joining) revealAll(); else storm(); render(); return; }
  revealAll(); render();
  const n = G.spin?.result, x = n == null ? 0 : strikes[n];
  if (!x || joining) return;
  if (phase === 'result') timers.push(setTimeout(() => bolt(n), 250));
  if (phase === 'payout') {
    const mine = num(myBets()[`n${n}`] || 0);
    timers.push(setTimeout(() => {
      bolt(n);
      if (mine > 0) banner(`${x}x! You win ${short(G.wins[myId] || mine * x)}`, 3200);
      else banner(`${n} was struck at ${x}x`, 2200);
    }, 1000));
  }
};
hooks.timer = (text) => {
  if (G.phase === 'storm') return '<b>No more bets</b>the storm is striking numbers';
  const k = Object.keys(strikes).length;
  if ((G.phase === 'spin' || G.phase === 'closed') && k) return `<b>No more bets</b>${k} number${k > 1 ? 's' : ''} struck · the ball is spinning`;
  return text;
};
hooks.back = (k, v, n) => (k === `n${n}` ? num(v) * (strikes[n] || 30) : num(v) * ((W?.pays?.[k] ?? 0) + 1));
hooks.rules = () => ' · straight up 29:1, struck numbers 50x–500x';
hooks.info = () => {
  const name = esc(W?.name || 'Storm Roulette');
  const pays = [['Straight up', 'one number', '29 : 1'], ['Straight up, struck', 'its number was struck', '50x – 500x'],
    ['Split', 'the line between two numbers', '17 : 1'], ['Street, trio', 'a row of three, or 0 with 1·2 or 2·3', '11 : 1'],
    ['Corner, first four', 'four numbers', '8 : 1'], ['Six line', 'two streets', '5 : 1'], ['Column, dozen', 'a 2:1 box, or 1st/2nd/3rd 12', '2 : 1'],
    ['Red, black, odd, even, 1–18, 19–36', 'the outside boxes', '1 : 1']];
  return `<h2>${name}</h2>
    <p>European roulette with one zero, on one wheel shared by everyone in this server, with a storm before every spin. Betting is open for ${W?.bet_time || 20} seconds from the first chip of a round.</p>
    <p>When betting closes, lightning strikes 1 to ${W?.max_strikes || 5} numbers. Each gets a multiplier: ${(W?.mults || [50, 100, 200, 300, 400, 500]).map((x) => `${x}x`).join(', ')} (the small ones are much more common). Then the ball is spun. The strike and the number are both drawn by the bot at that moment, separately.</p>
    <p>A <b>straight up on a struck number</b> pays its multiplier: 1,000 on a number struck at 500x comes back as 500,000. Any other straight up pays 29:1. Every other bet pays as in normal roulette, even when it covers a struck number. There's no limit on a win.</p>
    <table>${pays.map(([a, b, c]) => `<tr><td>${a}</td><td>${b}</td><td class="num">${c}</td></tr>`).join('')}</table>
    <p>Special bets made of straight ups (snake, finales, neighbours) get the multipliers too. Every bet returns 97.3% over time.${G.la_partage ? ' <b>La Partage is on:</b> an even-money bet gets half its stake back when the ball lands on zero.' : ''}</p>
    <p>Undo, Clear, Rebet, ×2 and favourites work as in roulette. Chips stay in play if you close the game.</p>`;
};
