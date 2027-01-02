// Numbers, names and times the way the panel shows them.
import { exactDigits } from "@/app/api"

const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 })
const compactFmt = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 })
const oneDecimal = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 })

/** 1,234,567: in full, to the credit even past 2^53 when the amount came from the server as it is */
export const credits = (n: number) => {
  let digits: string | undefined
  if (Math.abs(n) > Number.MAX_SAFE_INTEGER) {
    const neg = exactDigits(-n) // signed() shows -n
    digits = exactDigits(n) ?? (neg === undefined ? undefined : neg.startsWith("-") ? neg.slice(1) : `-${neg}`)
  }
  // a numeric string is formatted exactly (Intl.NumberFormat v3)
  return digits ? whole.format(digits as unknown as number) : whole.format(n)
}
// short forms past a trillion: quadrillion, quintillion, sextillion, septillion, octillion, nonillion, decillion,
// then undecillion (Ud) up to vigintillion (Vg). Past that, every ten names there's a new one (Tg = 1e93) and the nine
// after it put a 1 to 9 in front of it: Uvg (1e66), Dvg ... up to centillion (Ce, 1e303). Same list as utils/bignum.py.
const ONES = ["", "U", "D", "T", "Qa", "Qi", "Sx", "Sp", "Oc", "No"]
const PAST_NOD: [number, string][] = [ // [zeros, unit], smallest first
  ...["Vg", "Tg", "Qag", "Qig", "Sxg", "Spg", "Ocg", "Nog"].flatMap((t, i) =>
    ONES.map((o, j): [number, string] => [63 + 30 * i + 3 * j, o ? o + t.toLowerCase() : t])),
  [303, "Ce"],
]
const BIG_UNITS: [number, string][] = [
  ...PAST_NOD.map(([e, u]): [number, string] => [Number(`1e${e}`), u]).reverse(),
  [1e60, "Nod"], [1e57, "Ocd"], [1e54, "Spd"], [1e51, "Sxd"], [1e48, "Qid"], [1e45, "Qad"], [1e42, "Td"],
  [1e39, "Dd"], [1e36, "Ud"], [1e33, "Dc"], [1e30, "No"], [1e27, "Oc"], [1e24, "Sp"], [1e21, "Sx"], [1e18, "Qi"], [1e15, "Qa"],
]
/** 1.2K, 3.4M, 5.6B, 7.8T, then 1.2Qa, 3.4Qi ... 453Ud, 5Uvg and 1.2e307 */
export const compact = (n: number): string => {
  const a = Math.abs(n)
  if (a < 1e15 || !Number.isFinite(n)) return compactFmt.format(n)
  const sign = n < 0 ? "-" : ""
  if (a >= 1e306) {
    const [m, e] = a.toExponential(1).split("e")
    return `${sign}${+m}e${+e}`
  }
  for (const [d, u] of BIG_UNITS) {
    if (a >= d) {
      const x = a / d
      return x >= 999.95 && u !== "Ce" ? compact(Math.sign(n) * d * 1000) : `${sign}${oneDecimal.format(x)}${u}`
    }
  }
  return compactFmt.format(n)
}
/** In full up to 999 trillion, short from there on (1.7Sx) */
export const creditsUpTo999T = (n: number) => (Math.abs(n) >= 999e12 ? compact(n) : credits(n))
/** An amount as a BigInt, exact when it came from the server as it is (see api.ts) */
export const toBig = (n: number): bigint => {
  const d = Math.abs(n) > Number.MAX_SAFE_INTEGER ? exactDigits(n) : undefined
  return BigInt(d ?? Math.round(n))
}
/** credits() and signed() for a BigInt (exact at any size) */
export const creditsBig = (b: bigint) => whole.format(b)
export const signedBig = (b: bigint) => (b > 0 ? `+${whole.format(b)}` : b < 0 ? `−${whole.format(-b)}` : "0")
export const signed = (n: number) => (n > 0 ? `+${credits(n)}` : n < 0 ? `−${credits(-n)}` : "0")
/** signed(), short from 999 trillion on */
export const signedUpTo999T = (n: number) => (n > 0 ? `+${creditsUpTo999T(n)}` : n < 0 ? `−${creditsUpTo999T(-n)}` : "0")
/** +1.2M / −340K: a signed amount, short */
export const signedCompact = (n: number) => (n > 0 ? `+${compact(n)}` : n < 0 ? `−${compact(-n)}` : "0")
export const pct = (part: number, whole: number, digits = 1) =>
  whole ? `${((part / whole) * 100).toFixed(digits)}%` : "—"

export function ago(ts: number | null | undefined): string {
  if (!ts) return "never"
  const s = Date.now() / 1000 - ts
  if (s < 60) return "just now"
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 86400 * 30) return `${Math.floor(s / 86400)}d ago`
  return new Date(ts * 1000).toLocaleDateString()
}

export const dateTime = (ts: number) =>
  new Date(ts * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  })

export const GAME_NAMES: Record<string, string> = {
  coinflip: "Coinflip",
  dice: "Dice",
  slots: "Slots",
  roulette: "Roulette",
  wheel: "Wheel",
  blackjack: "Blackjack",
  holdem: "Easy Hold'em",
  higherlower: "Higher/Lower",
  mines: "Mines",
  crash: "Crash",
  tower: "Tower",
  videopoker: "Video poker",
  duel: "Duels",
  horserace: "Horse racing",
  lottery: "Lottery",
  poker: "Poker",
  cockfight: "Cockfight",
  bangerbash: "Banger Bash",
  reefrush: "Reef Rush",
  raccoonheist: "Raccoon Heist",
  spinfrenzy: "Spin Frenzy",
  lightning: "Storm Roulette",
}
// Names set in the bot's .env (LIGHTNING_ROULETTE_NAME), from GET /api/session. They're remembered for the next load,
// because some lists (the activity page's filters) are made when the page loads.
try {
  Object.assign(GAME_NAMES, JSON.parse(localStorage.getItem("game-names") || "{}"))
} catch {
  /* storage blocked */
}
export function setGameNames(names: Record<string, string> | undefined) {
  if (!names) return
  Object.assign(GAME_NAMES, names)
  try {
    localStorage.setItem("game-names", JSON.stringify(names))
  } catch {
    /* storage blocked */
  }
}
export const gameName = (key: string | null | undefined) => (key ? GAME_NAMES[key] ?? key.charAt(0).toUpperCase() + key.slice(1) : "Unknown")

export const MONEY_NAMES: Record<string, string> = {
  claim: "Daily claim",
  restart: "Restart",
  admin: "Admin change",
  pay: "Payment",
  shop: "Shop",
  giveall: "Give all",
  removeall: "Remove all",
}
export const moneyName = (key: string | null | undefined) => (key ? MONEY_NAMES[key] ?? key.charAt(0).toUpperCase() + key.slice(1) : "Other")

export const displayName = (p: { name: string | null }, id?: string | null) =>
  p.name ?? (id ? `Unknown (${id})` : "Unknown")

const SUFFIX_EXP: Record<string, number> = {
  "": 0, k: 3, m: 6, b: 9, t: 12, qa: 15, qi: 18, sx: 21, sp: 24, oc: 27, no: 30, dc: 33,
  ud: 36, dd: 39, td: 42, qad: 45, qid: 48, sxd: 51, spd: 54, ocd: 57, nod: 60,
  ...Object.fromEntries(PAST_NOD.map(([e, u]) => [u.toLowerCase(), e])),
}

/** "1,500", "2.5k", "3m", "1.2b", "3.4t", "5qa", "2.1qi" ... as the exact digits of a whole number of credits
 * (any size, no rounding); null when it isn't one. */
export function parseAmountExact(raw: string): string | null {
  let s = raw.trim().toLowerCase().replace(/[_\s]/g, "")
  // commas between groups of three digits are thousands separators; one other comma is a decimal comma ("2,5m")
  if (/^\d{1,3}(,\d{3})+(?![\d,])/.test(s)) s = s.replace(/,/g, "")
  else if (!s.includes(".")) s = s.replace(",", ".")
  const m = /^(\d+)(?:\.(\d+))?([a-z]{0,5})$/.exec(s)
  if (!m || !(m[3] in SUFFIX_EXP) || s.length > 400) return null
  const exp = SUFFIX_EXP[m[3]]
  const frac = m[2] ?? ""
  if (frac.length > exp && /[^0]/.test(frac.slice(exp))) return null // not a whole number of credits
  const digits = (m[1] + frac.slice(0, exp).padEnd(exp, "0")).replace(/^0+(?=\d)/, "")
  return digits
}

/** parseAmountExact as a number (inexact past 2^53: for showing and comparing; send the exact digits). */
export function parseAmount(raw: string): number | null {
  const digits = parseAmountExact(raw)
  return digits === null ? null : Number(digits)
}

/** A stable chart colour for each game, so a game looks the same everywhere. */
export function gameColor(key: string): string {
  const keys = Object.keys(GAME_NAMES)
  const i = keys.indexOf(key)
  const n = i >= 0 ? i : [...key].reduce((a, c) => a + c.charCodeAt(0), 0)
  return `var(--chart-${(n % 9) + 1})`
}

/** Every column can be dragged wider or narrower (the little status/result dots stay as they are). */
export function resizable<T>(columns: T[], fixed: string[] = []): T[] {
  return columns.map((c) => {
    const col = c as { id?: string; accessorKey?: string }
    const id = col.id ?? col.accessorKey ?? ""
    // a column that wasn't resizable has its min and max pinned to its size: open them up
    return fixed.includes(id) ? c : ({ ...c, enableResizing: true, minSize: 56, maxSize: 1200 } as T)
  })
}

/** 45s, 34m, 5h 12m, 3d 4h */
export function duration(secs: number) {
  const s = Math.max(0, Math.round(secs))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ${String(m % 60).padStart(2, "0")}m`
  return `${Math.floor(h / 24)}d ${h % 24}h`
}
