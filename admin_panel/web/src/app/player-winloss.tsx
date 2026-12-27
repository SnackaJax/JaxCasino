// A player's won and lost rounds per game over a time range (GET /api/players/{id}/results).
import * as React from "react"
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { api, ApiError, type PlayerResults } from "@/app/api"
import { credits, gameColor, gameName, pct, signed, signedCompact } from "@/app/format"
import { DEFAULT_RANGE, RANGES, type Range } from "@/app/time-ranges"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"

type Results = Omit<PlayerResults["games"][number], "game">

/** A unix time as a datetime-local input's value (this browser's time), and back. */
const toInput = (ts: number) => {
  const d = new Date(ts * 1000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}
const fromInput = (v: string) => new Date(v).getTime() / 1000 // NaN while it's empty

const NUMBER = "tabular py-[3px] pl-1.5 text-right sm:pl-2.5 whitespace-nowrap"

/**
 * Won and lost rounds, win rate, win/loss ratio and net result per game. The dropdown has the balance chart's time
 * ranges plus a custom one, from one date and time to another.
 */
export function PlayerWinLoss({ guildId, playerId, statsReset }: { guildId: string; playerId: string; statsReset: number | null }) {
  const [range, setRange] = React.useState<Range | "custom">(DEFAULT_RANGE)
  const [custom, setCustom] = React.useState({ from: "", to: "" })
  const preset = RANGES.find((r) => r.value === range)

  const from = fromInput(custom.from)
  const to = fromInput(custom.to) + 59.999 // the last minute counts in full
  const problem =
    preset ? null
    : Number.isNaN(from) || Number.isNaN(to) ? "Pick a start and an end."
    : from >= to ? "The end must be after the start."
    : null

  const results = useQuery({
    queryKey: ["player-results", guildId, playerId, preset ? range : `${from}-${to}`],
    queryFn: () => {
      // "now" moves on with every refetch of a preset range
      const now = Date.now() / 1000
      const start = preset ? (preset.seconds ? now - preset.seconds : 0) : from
      return api.get<PlayerResults>(
        `/api/players/${playerId}/results?guild=${guildId}&from=${start.toFixed(3)}&to=${(preset ? now : to).toFixed(3)}`
      )
    },
    enabled: !problem,
    placeholderData: keepPreviousData,
  })

  const pick = (v: string) => {
    if (v === "custom" && !custom.from) {
      const now = Date.now() / 1000
      setCustom({ from: toInput(now - (preset?.seconds || 7 * 86400)), to: toInput(now) })
    }
    setRange(v as Range | "custom")
  }

  const games = results.data?.games ?? []
  const total = games.reduce<Results>(
    (a, g) => ({
      plays: a.plays + g.plays,
      wins: a.wins + g.wins,
      losses: a.losses + g.losses,
      even: a.even + g.even,
      wagered: a.wagered + g.wagered,
      paid: a.paid + g.paid,
      net: a.net + g.net,
    }),
    { plays: 0, wins: 0, losses: 0, even: 0, wagered: 0, paid: 0, net: 0 }
  )

  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-muted-foreground text-xs">Wins and losses per game</h3>
        <Select value={range} onValueChange={pick}>
          <SelectTrigger size="sm" className="h-7 min-w-28" aria-label="Win/loss time range">
            <SelectValue />
          </SelectTrigger>
          <SelectContent align="end">
            {RANGES.map((r) => (
              <SelectItem key={r.value} value={r.value}>
                {r.label}
              </SelectItem>
            ))}
            <SelectItem value="custom">Custom range</SelectItem>
          </SelectContent>
        </Select>
      </div>

      {!preset ? (
        <div className="mb-2 grid gap-2 sm:grid-cols-2">
          {(["from", "to"] as const).map((k) => (
            <label key={k} className="text-muted-foreground flex min-w-0 flex-col gap-1 text-[11px]">
              {k === "from" ? "From" : "To"}
              <Input
                type="datetime-local"
                className="text-foreground"
                value={custom[k]}
                onChange={(e) => setCustom((c) => ({ ...c, [k]: e.target.value }))}
              />
            </label>
          ))}
        </div>
      ) : null}

      {problem ? (
        <p className="text-muted-foreground text-xs">{problem}</p>
      ) : results.isLoading ? (
        <Skeleton className="h-32 w-full" />
      ) : results.isError ? (
        <p className="text-destructive text-xs">
          {results.error instanceof ApiError && results.error.status === 400 ? "The start is in the future." : results.error.message}
        </p>
      ) : games.length ? (
        <table className={cn("w-full text-xs", results.isPlaceholderData && "opacity-60")}>
          <thead className="text-muted-foreground text-[10px]">
            <tr>
              <th className="text-left font-normal">Game</th>
              <th className={cn(NUMBER, "font-normal")}>Won – lost</th>
              <th className={cn(NUMBER, "font-normal")} title="Rounds won out of all rounds">Win %</th>
              <th className={cn(NUMBER, "font-normal")} title="Rounds won for every round lost">W/L</th>
              <th className={cn(NUMBER, "font-normal")}>Net</th>
            </tr>
          </thead>
          <tbody>
            {games.map((g) => (
              <Row key={g.game} r={g}>
                <span className="size-2 shrink-0 rounded-full" style={{ background: gameColor(g.game) }} />
                <span className="truncate">{gameName(g.game)}</span>
              </Row>
            ))}
            {games.length > 1 ? (
              <Row r={total} className="border-t font-medium">
                All
              </Row>
            ) : null}
          </tbody>
        </table>
      ) : (
        <p className="text-muted-foreground text-xs">No games in this period.</p>
      )}

      {statsReset && !problem && results.data && results.data.from < statsReset ? (
        <p className="text-muted-foreground mt-1.5 text-[11px]">
          Counted from their stats reset on {new Date(statsReset * 1000).toLocaleString()}.
        </p>
      ) : null}
    </section>
  )
}

function Row({ r, className, children }: { r: Results; className?: string; children: React.ReactNode }) {
  const title = [
    `${credits(r.wins)} won, ${credits(r.losses)} lost${r.even ? `, ${credits(r.even)} even` : ""}`,
    `${credits(r.wagered)} wagered, ${credits(r.paid)} paid back`,
    `Net ${signed(r.net)}`,
  ].join("\n")
  return (
    <tr className={className} title={title}>
      {/* takes the room the numbers leave, and cuts a long name short */}
      <td className="w-full max-w-0">
        <span className="flex min-w-0 items-center gap-1.5">{children}</span>
      </td>
      <td className={NUMBER}>
        <span className="text-success">{credits(r.wins)}</span>
        <span className="text-muted-foreground sm:mx-1">–</span>
        <span className="text-error">{credits(r.losses)}</span>
      </td>
      <td className={NUMBER}>{pct(r.wins, r.wins + r.losses + r.even, 0)}</td>
      <td className={NUMBER}>{r.losses ? (r.wins / r.losses).toFixed(2) : r.wins ? "∞" : "—"}</td>
      <td className={cn(NUMBER, r.net > 0 ? "text-success" : r.net < 0 ? "text-error" : "text-muted-foreground")}>
        {signedCompact(r.net)}
      </td>
    </tr>
  )
}
