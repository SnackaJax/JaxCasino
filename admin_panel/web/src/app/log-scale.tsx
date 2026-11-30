import { compact } from "@/app/format"
import { Toggle } from "@/components/ui/toggle"
import { useLocalStorage } from "@/hooks/use-local-storage"

/**
 * Log scales for charts where one spike flattens the rest (the same rule as the bot's /serverstats image).
 * A chart picks one by itself when it needs it; the "Log" toggle overrides that, remembered per chart in this browser.
 */
export const LOG_RATIO = 20 // log scale when the peak is more than this many times the median value

export function needsLog(values: number[]): boolean {
  const nz = values.filter((v) => v > 0).sort((a, b) => a - b)
  return nz.length >= 2 && nz[nz.length - 1] > LOG_RATIO * nz[Math.floor(nz.length / 2)]
}

export type LogAxis = {
  domain: [number, number]
  ticks: number[]
  /** where a value is plotted: its log10, with zero (or less) on the bottom line */
  y: (v: number) => number
  tick: (t: number) => string
}

/**
 * The values are plotted as their log10 on a plain number axis (sturdier than recharts' own log scale, which can't
 * take a zero). Gridlines fall on whole powers of ten, every few decades when the range is wide, counted down from
 * the top so any spare room goes under the data.
 */
export function logAxis(values: number[], maxTicks = 5): LogAxis | null {
  let min = Infinity
  let max = 0
  for (const v of values) {
    if (v > 0 && v < min) min = v
    if (v > max) max = v
  }
  if (!(max > 0)) return null
  const top = Math.max(Math.ceil(Math.log10(max)), Math.floor(Math.log10(min)) + 1)
  const span = top - Math.floor(Math.log10(min))
  const every = Math.max(1, Math.ceil(span / maxTicks))
  const lo = top - every * Math.ceil(span / every)
  const ticks: number[] = []
  for (let e = lo; e <= top; e += every) ticks.push(e)
  return {
    domain: [lo, top],
    ticks,
    y: (v) => (v > 0 ? Math.max(Math.log10(v), lo) : lo),
    tick: (t) => compact(10 ** t),
  }
}

/** Whether a chart shows a log scale: the toggle's saved choice, or else whatever the data needs. */
export function useLogScale(key: string, values: number[]) {
  const auto = needsLog(values)
  const [choice, setChoice] = useLocalStorage<boolean | null>(`log-scale:${key}`, null)
  return {
    on: choice ?? auto,
    manual: choice !== null,
    // switching back to what the chart would pick by itself forgets the choice, so it goes on choosing again
    set: (v: boolean) => setChoice(v === auto ? null : v),
  }
}

export function LogToggle({ log }: { log: ReturnType<typeof useLogScale> }) {
  const how = log.manual ? "your choice" : "picked automatically"
  return (
    <Toggle
      size="sm"
      variant="outline"
      pressed={log.on}
      onPressedChange={log.set}
      aria-label="Log scale"
      title={
        log.on
          ? `Log scale (${how}): gridlines at 1, 10, 100, ... so small values stay visible next to a spike. Click for a normal scale.`
          : `Normal scale (${how}). Click for a log scale.`
      }
      className="h-6 min-w-0 px-2 text-[11px]"
    >
      Log
    </Toggle>
  )
}
