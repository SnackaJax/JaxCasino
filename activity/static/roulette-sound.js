// Live roulette sounds: short clips cut from real recordings (roulette-sounds/, CC0, see CREDITS.txt there). Nothing
// here is synthesized. Sound is off until the player turns it on with the speaker button (its own switch, remembered
// on this device). Browsers only allow sound after a tap or click, so unlock() runs on the first interaction.
// The dealer's voice (dealer-voice.js) plays through decodeAudio/playBuffer below, so the same switch covers it.

const DIR = '/static/roulette-sounds/';
const FILES = { roll: 'ball-roll', drop: 'ball-drop', bounce: 'ball-bounce', chip1: 'chip-1', chip2: 'chip-2',
  chip3: 'chip-3', stack: 'chips-stack', sweep: 'chips-sweep' };
const VOLUME = 0.9;
const KEY = 'roulette-sound';

let ctx = null, master = null;
let on = false;
try { on = localStorage.getItem(KEY) === '1'; } catch (e) { /* storage blocked */ }
const buffers = {};
let loading = null;
let roll = null;           // { src, gain } while the ball runs

function audio() {
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    master = ctx.createGain();
    master.gain.value = on ? VOLUME : 0;
    master.connect(ctx.destination);
  }
  if (ctx.state === 'suspended') ctx.resume().catch(() => {});
  return ctx;
}

export function decodeAudio(arrayBuffer) {
  const c = audio();
  if (!c) return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const p = c.decodeAudioData(arrayBuffer, resolve, () => resolve(null));
      if (p && p.catch) p.catch(() => resolve(null));
    } catch (e) { resolve(null); }
  });
}

function load() {
  if (loading || !audio()) return loading;
  loading = Promise.all(Object.entries(FILES).map(async ([k, f]) => {
    try {
      const r = await fetch(`${DIR}${f}.mp3`);
      if (r.ok) buffers[k] = await decodeAudio(await r.arrayBuffer());
    } catch (e) { /* that clip stays quiet */ }
  }));
  return loading;
}

export function unlock() { if (on) { audio(); load(); } }
export const isMuted = () => !on;
export function setMuted(muted) {
  on = !muted;
  try { localStorage.setItem(KEY, on ? '1' : '0'); } catch (e) { /* storage blocked */ }
  if (on) { audio(); load(); }
  if (master) master.gain.setTargetAtTime(on ? VOLUME : 0, ctx.currentTime, 0.03);
  if (!on) stopRoll(0);
}
const ready = () => on && ctx && ctx.state === 'running';

function play(name, { volume = 1, rate = 1, wobble = 0.06 } = {}) {
  const buf = buffers[name];
  if (!ready() || !buf) return null;
  const src = ctx.createBufferSource(), gain = ctx.createGain();
  src.buffer = buf;
  src.playbackRate.value = rate * (1 - wobble / 2 + Math.random() * wobble);
  gain.gain.value = volume;
  src.connect(gain); gain.connect(master);
  src.start();
  return { src, gain };
}

// the dealer's voice lines
export function playBuffer(buffer, volume = 1.3) {
  if (!ready() || !buffer) return { done: Promise.resolve(), stop() {} };
  const src = ctx.createBufferSource(), g = ctx.createGain();
  src.buffer = buffer; g.gain.value = volume;
  src.connect(g); g.connect(master);
  const done = new Promise((r) => { src.onended = r; });
  src.start();
  return { done, stop() { try { src.stop(); } catch (e) { /* already stopped */ } } };
}

let lastChip = 0;
export const sfx = {
  chip() {   // a chip put down (several at once: one click, a little apart)
    const now = performance.now();
    if (now - lastChip < 45) return;
    lastChip = now;
    play(`chip${1 + Math.floor(Math.random() * 3)}`, { volume: 0.55, wobble: 0.12 });
  },
  stack() { play('stack', { volume: 0.8 }); },       // your win paid out
  sweep() { play('sweep', { volume: 0.5 }); },       // the losing chips swept away
  bounce(v = 1) { play('bounce', { volume: 0.35 * v, rate: 0.9 + Math.random() * 0.3, wobble: 0 }); },
  drop() { play('drop', { volume: 1.6, wobble: 0.04 }); },
};

// The ball's run: the recording loops while the ball is on the track; its speed and level fall as the ball slows.
export function startRoll(offset = 0) {
  stopRoll(0);
  const buf = buffers.roll;
  if (!ready() || !buf) return;
  const src = ctx.createBufferSource(), gain = ctx.createGain();
  src.buffer = buf; src.loop = true;
  // skip the encoder's silence at both ends so the loop has no gap
  src.loopStart = 0.06; src.loopEnd = Math.max(0.5, buf.duration - 0.06);
  gain.gain.value = 0;
  src.connect(gain); gain.connect(master);
  src.start(0, src.loopStart + (offset % (src.loopEnd - src.loopStart)));
  gain.gain.setTargetAtTime(0.95, ctx.currentTime, 0.08);
  roll = { src, gain };
}
/** t: 0 (just thrown) .. 1 (about to drop) */
export function setRoll(t) {
  if (!roll || !ctx) return;
  roll.src.playbackRate.setTargetAtTime(1.18 - 0.5 * t, ctx.currentTime, 0.05);
  roll.gain.gain.setTargetAtTime(Math.max(0.12, 0.95 - 0.75 * t), ctx.currentTime, 0.05);
}
export function stopRoll(fade = 0.12) {
  if (!roll) return;
  const { src, gain } = roll;
  roll = null;
  try {
    if (fade && ctx) { gain.gain.setTargetAtTime(0, ctx.currentTime, fade); src.stop(ctx.currentTime + fade * 5); }
    else src.stop();
  } catch (e) { /* already stopped */ }
}
export const rolling = () => !!roll;
