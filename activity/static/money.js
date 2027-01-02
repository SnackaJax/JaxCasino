// Credit amounts of any size. JavaScript numbers are only exact up to 2^53 (about 9 quadrillion), so the server sends
// bigger whole numbers as strings of digits. These helpers show both forms exactly and do the few sums the pages do
// with a balance (BigInt when it's big). Comparisons such as `cost > balance` keep working as they are: JavaScript
// turns the string into a number for those, which is close enough to compare a bet with a huge balance.

const SAFE = Number.MAX_SAFE_INTEGER;
const isBig = (v) => typeof v === 'bigint' || typeof v === 'string' || (typeof v === 'number' && Math.abs(v) > SAFE);
const big = (v) => (typeof v === 'bigint' ? v : BigInt(typeof v === 'number' ? Math.round(v) : String(v).trim()));
// a BigInt back to what the server would send: a number while it's exact, digits otherwise
const norm = (b) => (b >= -BigInt(SAFE) && b <= BigInt(SAFE) ? Number(b) : b.toString());

/** 1,234,567 in full (exact for any size). */
export function fmt(v) {
  if (typeof v === 'number' && (Math.abs(v) <= SAFE || !Number.isFinite(v))) return Math.round(v).toLocaleString('en-US');
  try { return big(v).toLocaleString('en-US'); } catch { return String(v); }
}

/** a credit amount as a plain number, for comparing and drawing (inexact past 2^53) */
export const num = (v) => (typeof v === 'number' ? v : Number(v));

/** a - b, exact at any size */
export function minus(a, b) {
  if (!isBig(a) && !isBig(b)) return a - b;
  try { return norm(big(a) - big(b)); } catch { return num(a) - num(b); }
}

/** a + b, exact at any size */
export function plus(a, b) {
  if (!isBig(a) && !isBig(b)) return a + b;
  try { return norm(big(a) + big(b)); } catch { return num(a) + num(b); }
}

/** all of these together, exact at any size */
export const sum = (list) => list.reduce(plus, 0);

/** a * n for a whole n, exact at any size */
export function times(a, n) {
  const v = num(a) * n;
  if (!isBig(a) && Math.abs(v) <= SAFE) return v;
  try { return norm(big(a) * BigInt(n)); } catch { return v; }
}

/** whether a is more than b, exact at any size (two strings of digits can't be compared with > or <) */
export function over(a, b) {
  if (!isBig(a) && !isBig(b)) return a > b;
  try { return big(a) > big(b); } catch { return num(a) > num(b); }
}

// Short forms past a trillion: quadrillion (Qa), quintillion (Qi), sextillion (Sx), septillion (Sp), octillion (Oc),
// nonillion (No), decillion (Dc), undecillion (Ud), duodecillion (Dd), tredecillion (Td), quattuordecillion (Qad),
// quindecillion (Qid), sexdecillion (Sxd), septendecillion (Spd), octodecillion (Ocd), novemdecillion (Nod) and
// vigintillion (Vg). Past that, every ten names there's a new one (Tg = trigintillion, 1e93) and the nine after it put
// a 1 to 9 in front of it: Uvg = unvigintillion (1e66), Dvg ... up to centillion (Ce, 1e303). Each is [value, unit,
// name], the biggest first. Each page puts these in front of its own k/M/B/T list. Same list as utils/bignum.py.
const ONES = [['', ''], ['U', 'un'], ['D', 'duo'], ['T', 'tre'], ['Qa', 'quattuor'], ['Qi', 'quin'], ['Sx', 'sex'],
  ['Sp', 'septen'], ['Oc', 'octo'], ['No', 'novem']];
const TENS = [['Vg', 'vigintillion'], ['Tg', 'trigintillion'], ['Qag', 'quadragintillion'], ['Qig', 'quinquagintillion'],
  ['Sxg', 'sexagintillion'], ['Spg', 'septuagintillion'], ['Ocg', 'octogintillion'], ['Nog', 'nonagintillion']];
export const BIG_UNITS = [
  [1e303, 'Ce', 'centillion'],
  ...TENS.flatMap(([t, ten], i) => ONES.map(([o, one], j) => (
    [Number(`1e${63 + 30 * i + 3 * j}`), o ? o + t.toLowerCase() : t, one + ten]))).reverse(),
  [1e60, 'Nod', 'novemdecillion'], [1e57, 'Ocd', 'octodecillion'], [1e54, 'Spd', 'septendecillion'],
  [1e51, 'Sxd', 'sexdecillion'], [1e48, 'Qid', 'quindecillion'], [1e45, 'Qad', 'quattuordecillion'],
  [1e42, 'Td', 'tredecillion'], [1e39, 'Dd', 'duodecillion'], [1e36, 'Ud', 'undecillion'], [1e33, 'Dc', 'decillion'],
  [1e30, 'No', 'nonillion'], [1e27, 'Oc', 'octillion'], [1e24, 'Sp', 'septillion'], [1e21, 'Sx', 'sextillion'],
  [1e18, 'Qi', 'quintillion'], [1e15, 'Qa', 'quadrillion'],
];
/** 2.5k, 9.08M, 21.1Qi, 453Ud, 1.23e310: any amount in at most 3 digits and a unit (for the balance once it's 31 digits
 * or more, where the full number no longer fits the header; the tooltip keeps it) */
export function shortBig(v) {
  if (huge(v)) return huge(v);   // the digits, not the number: past 1e308 that's Infinity
  const n = num(v);
  for (const [d, u] of [...BIG_UNITS, [1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) {
    if (n >= d) { const x = n / d; return `${+x.toFixed(x < 10 ? 2 : x < 100 ? 1 : 0)}${u}`; }
  }
  return fmt(v);
}
/** from 1e306 on even the biggest unit runs out: 1.23e310 (null below that) */
export function huge(n) {
  if (!(num(n) >= 1e306)) return null;
  if (Number.isFinite(num(n))) {
    const [m, e] = num(n).toExponential(2).split('e');
    return `${+m}e${+e}`;
  }
  // past 1e308 a JavaScript number is Infinity: read it off the digits instead
  let d;
  try { d = big(n).toString(); } catch { return '∞'; }
  return `${+`${d[0]}.${d.slice(1, 3)}`}e${d.length - 1}`;
}

/** The next table size (d: 1 up, -1 down) in the "open a table" form, among those the player can open. It goes round:
 * down from the lowest is the highest they can afford (their balance covers `rounds` times it), up from the highest is
 * the lowest. */
export function stepTable(list, now, d, balance, rounds = 1) {
  const open = list.filter((v) => v <= num(balance));
  if (!open.length) return list[0];
  const top = open.filter((v) => v * rounds <= num(balance)).pop() ?? open[0];
  const i = open.indexOf(now);
  if (i < 0) return d < 0 ? top : open[0];   // the balance dropped below the one picked
  if (d < 0) return i ? open[i - 1] : top;
  return open[i + 1] ?? open[0];
}

/** Why a broke player can't restart yet, from the server's "restart" answer (offset: how far this clock runs behind). */
export function restartNote(m, offset = 0) {
  const at = new Date(m.until - offset).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return {
    in_game: 'You still have credits in an unfinished game in this server. Finish it first.',
    elsewhere: 'You still have credits outside your balance. Get those back first.',
    paid: `Restarts are locked until ${at} because you sent credits with /pay recently.`,
    lost_to_player: `Restarts are locked until ${at} because you lost credits to another player since your last one.`,
  }[m.status] || '';
}
