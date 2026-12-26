import * as React from "react"
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowClockwiseIcon } from "@phosphor-icons/react"
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ReferenceArea, XAxis, YAxis } from "recharts"

import { api, type BalanceWindow, type Guild, type Overview, type Period, type Player } from "@/app/api"
import { useDragZoom, ZOOM_HINT } from "@/app/drag-zoom"
import { EditBalanceDialog, type EditTarget } from "@/app/edit-balance"
import { Amount } from "@/app/amount"
import { ago, compact, credits, displayName, gameColor, gameName, moneyName, pct, creditsUpTo999T, signedUpTo999T } from "@/app/format"
import { LogToggle, logAxis, useLogScale } from "@/app/log-scale"
import { MoneyPie } from "@/app/money-pie"
import { OverviewExtras } from "@/app/overview-extras"
import { DEFAULT_PERIOD, PeriodToggle } from "@/app/stats-kit"
import { PlayerAvatar } from "@/app/player-avatar"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { ChartContainer, ChartTooltip, type ChartConfig } from "@/components/ui/chart"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ColGroup, ResizeHandle, useColumnWidths } from "@/app/resizable-table"
import { cn } from "@/lib/utils"

export function OverviewPage({ guild }: { guild: Guild }) {
  const [period, setPeriod] = React.useState<Period>(DEFAULT_PERIOD)
  const [editing, setEditing] = React.useState<EditTarget | null>(null)
  const qc = useQueryClient()
  const overview = useQuery({
    queryKey: ["overview", guild.id, period],
    queryFn: () => api.get<Overview>(`/api/overview?guild=${guild.id}&period=${period}`),
    refetchInterval: 30_000,
  })
  const players = useQuery({
    queryKey: ["players", guild.id],
    queryFn: () => api.get<Player[]>(`/api/players?guild=${guild.id}`),
    refetchInterval: 30_000,
  })
  const o = overview.data
  const gamesLog = useLogScale("overview-games", (o?.games ?? []).map((g) => g.wagered))
  const edit = (p: Player) => setEditing({ id: p.id, name: displayName(p, p.id), avatar: p.avatar, balance: p.balance })

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[2400px] flex-col gap-4 p-4 md:p-6 2xl:px-8">
        <header className="flex flex-wrap items-center justify-between gap-3 [&>*]:min-w-0">
          <div>
            <h1 className="text-lg font-semibold">{guild.name}</h1>
            <p className="text-muted-foreground text-xs">
              Overview · updated {overview.dataUpdatedAt ? ago(overview.dataUpdatedAt / 1000) : "…"}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <PeriodToggle value={period} onChange={setPeriod} />
            <Button
              variant="outline"
              size="icon-sm"
              aria-label="Refresh"
              onClick={() => {
                overview.refetch()
                players.refetch()
                qc.invalidateQueries({ queryKey: ["insights", guild.id] })
              }}
            >
              <ArrowClockwiseIcon className={cn("size-4", (overview.isFetching || players.isFetching) && "animate-spin")} />
            </Button>
          </div>
        </header>

        {overview.isError ? <p className="text-destructive text-sm">{String(overview.error.message)}</p> : null}

        <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
          <Kpi label="Credits held" value={o && compact(o.kpis.held)} hint={o && `${creditsUpTo999T(o.kpis.in_play)} in play right now`} />
          <Kpi
            label="Players"
            value={o && credits(o.kpis.accounts)}
            hint={o && `${o.kpis.active_day} today · ${o.kpis.active_week} this week`}
          />
          <Kpi label="Games played" value={o && compact(o.kpis.games)} hint={o && `${o.kpis.players} players took part`} />
          <Kpi label="Wagered" value={o && compact(o.kpis.wagered)} hint={o && `${compact(o.kpis.paid)} paid back`} />
          <Kpi
            label="House result"
            value={o && <Amount v={o.kpis.wagered - o.kpis.paid} sign />}
            tone={o ? (o.kpis.wagered - o.kpis.paid >= 0 ? "good" : "bad") : undefined}
            hint={o && `payback ${pct(o.kpis.paid, o.kpis.wagered)}`}
          />
          <Kpi
            label="Balance edits"
            value={o && credits(o.kpis.edits)}
            hint={o && `${signedUpTo999T(o.kpis.edits_net)} credits net`}
          />
        </section>

        <Card>
          <CardHeader>
            <CardTitle>Credits in circulation</CardTitle>
            <CardDescription>Everything players hold, over the period. {ZOOM_HINT}</CardDescription>
          </CardHeader>
          <CardContent>
            {o ? (
              <CirculationChart key={period} guildId={guild.id} points={o.circulation} />
            ) : (
              <Skeleton className="h-[320px] w-full" />
            )}
          </CardContent>
        </Card>

        <section className="grid gap-4 xl:grid-cols-[1.15fr_1fr]">
          <Card>
            <CardHeader>
              <CardTitle>Money distribution</CardTitle>
              <CardDescription>Who holds the credits right now. Click a player to edit their balance.</CardDescription>
            </CardHeader>
            <CardContent>
              {players.data ? (
                <MoneyPie players={players.data.filter((p) => !p.stats_excluded)} onPick={edit} />
              ) : (
                <Skeleton className="h-[280px] w-full" />
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Games per day</CardTitle>
              <CardDescription>Won, lost and even games, with the credits wagered each day.</CardDescription>
            </CardHeader>
            <CardContent>{o ? <DailyChart daily={o.daily} /> : <Skeleton className="h-[220px] w-full" />}</CardContent>
          </Card>
        </section>

        <OverviewExtras guild={guild} period={period} />

        <section className="grid items-start gap-4 xl:grid-cols-[1.4fr_1fr] 3xl:grid-cols-[1.6fr_1fr_1fr]">
          <Card className="xl:row-span-2 3xl:row-span-1">
            <CardHeader>
              <CardTitle>Games</CardTitle>
              <CardDescription>What was played in the period, by credits wagered.</CardDescription>
              <CardAction>
                <LogToggle log={gamesLog} />
              </CardAction>
            </CardHeader>
            <CardContent className="px-0">{o ? <GamesTable games={o.games} log={gamesLog.on} /> : <Skeleton className="mx-6 h-40" />}</CardContent>
          </Card>
            <Card>
              <CardHeader>
                <CardTitle>Credits outside games</CardTitle>
                <CardDescription>Claims, restarts, payments, the shop and admin changes.</CardDescription>
              </CardHeader>
              <CardContent className="px-0">{o ? <MoneyTable money={o.money} /> : <Skeleton className="mx-6 h-24" />}</CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Latest balance edits</CardTitle>
                <CardAction>
                  <a href="#/edits" className="text-muted-foreground hover:text-foreground text-xs">
                    All edits →
                  </a>
                </CardAction>
              </CardHeader>
              <CardContent>
                {o?.edits.length ? (
                  <ul className="flex flex-col gap-2.5">
                    {o.edits.map((e) => (
                      <li key={e.id} className="flex items-center gap-2.5 text-xs">
                        <PlayerAvatar name={e.name} avatar={e.avatar} size={20} />
                        <span className="min-w-0 flex-1 truncate">
                          {displayName(e, e.user_id)}
                          {e.note ? <span className="text-muted-foreground"> · {e.note}</span> : null}
                        </span>
                        <span className={cn("tabular", e.after > e.before ? "text-success" : "text-error")}>
                          <Amount v={e.after - e.before} sign />
                        </span>
                        <span className="text-muted-foreground w-16 text-right">{ago(e.ts)}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-muted-foreground text-xs">No edits yet.</p>
                )}
              </CardContent>
            </Card>
        </section>
      </div>
      <EditBalanceDialog guildId={guild.id} target={editing} onClose={() => setEditing(null)} />
    </div>
  )
}

function Kpi({
  label,
  value,
  hint,
  tone,
}: {
  label: string
  value?: React.ReactNode
  hint?: React.ReactNode
  tone?: "good" | "bad"
}) {
  return (
    <Card className="gap-1 py-4">
      <CardHeader className="px-4">
        <CardDescription className="text-xs">{label}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-1 px-4">
        {value === undefined ? (
          <Skeleton className="h-7 w-24" />
        ) : (
          <span
            className={cn(
              "tabular truncate text-xl font-semibold tracking-tight sm:text-2xl",
              tone === "good" && "text-success",
              tone === "bad" && "text-error"
            )}
          >
            {value}
          </span>
        )}
        <span className="text-muted-foreground line-clamp-2 text-[11px] sm:line-clamp-1">{hint ?? " "}</span>
      </CardContent>
    </Card>
  )
}

const circulationConfig = { total: { label: "Credits held", color: "var(--chart-1)" } } satisfies ChartConfig
const CIRC_Y_AXIS = 48       // px: the value axis on the left
const CIRC_RIGHT = 8         // px: room on the right of the line

/**
 * Everything players hold over the period. Drag across it to zoom into a stretch (loaded again in full detail),
 * double-click or "Back" to return to the whole period. Picking another period starts over (the page keys it).
 */
function CirculationChart({ guildId, points }: { guildId: string; points: [number, number][] }) {
  const [zoom, setZoom] = React.useState<{ from: number; to: number } | null>(null)
  const zoomed = useQuery({
    queryKey: ["circulation", guildId, zoom?.from, zoom?.to],
    queryFn: () =>
      api.get<BalanceWindow>(`/api/circulation?guild=${guildId}&from=${zoom!.from.toFixed(3)}&to=${zoom!.to.toFixed(3)}`),
    enabled: !!zoom,
    placeholderData: keepPreviousData,
  })
  const shown = zoom ? zoomed.data?.points ?? [] : points
  const log = useLogScale("circulation", shown.map(([, total]) => total))
  const axis = log.on ? logAxis(shown.map(([, total]) => total), 4) : null
  const data = shown.map(([ts, total]) => ({ ts: ts * 1000, total, y: axis ? axis.y(total) : total }))
  const { ref, drag, dragging, handlers } = useDragZoom({
    start: data[0]?.ts ?? 0,
    end: data[data.length - 1]?.ts ?? 0,
    left: CIRC_Y_AXIS,
    right: CIRC_RIGHT,
    onZoom: (from, to) => setZoom({ from: from / 1000, to: to / 1000 }),
    onReset: () => setZoom(null),
  })

  if (zoom && zoomed.isLoading) return <Skeleton className="h-[320px] w-full" />
  if (data.length < 2) {
    return <p className="text-muted-foreground py-16 text-center text-sm">Not enough history yet.</p>
  }
  const span = data[data.length - 1].ts - data[0].ts
  const tick = (ts: number) =>
    new Date(ts).toLocaleString(
      undefined,
      span < 2 * 86400_000 ? { hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric" }
    )
  return (
    <div className="select-none">
      <div ref={ref} className="touch-none" {...handlers}>
        <ChartContainer config={circulationConfig} className="aspect-auto h-[320px] w-full cursor-crosshair">
          <AreaChart data={data} margin={{ left: 0, right: CIRC_RIGHT, top: 8 }}>
            <defs>
              <linearGradient id="fillTotal" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--color-total)" stopOpacity={0.35} />
                <stop offset="100%" stopColor="var(--color-total)" stopOpacity={0.02} />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} strokeDasharray="3 3" />
            <XAxis dataKey="ts" type="number" scale="time" domain={["dataMin", "dataMax"]} tickFormatter={tick} tickLine={false} axisLine={false} minTickGap={40} fontSize={11} />
            {axis ? (
              <YAxis type="number" domain={axis.domain} ticks={axis.ticks} tickFormatter={axis.tick} allowDataOverflow tickLine={false} axisLine={false} width={CIRC_Y_AXIS} fontSize={11} />
            ) : (
              <YAxis tickFormatter={(v) => compact(v)} tickLine={false} axisLine={false} width={CIRC_Y_AXIS} fontSize={11} domain={["auto", "auto"]} />
            )}
            <ChartTooltip
              content={({ payload }) => {
                const p = payload?.[0]?.payload as { ts: number; total: number } | undefined
                if (!p || dragging) return null
                return (
                  <div className="bg-popover rounded-md border px-3 py-2 text-xs shadow-md">
                    <div className="text-muted-foreground">{new Date(p.ts).toLocaleString()}</div>
                    <div className="tabular font-medium"><Amount v={p.total} /> credits</div>
                  </div>
                )
              }}
            />
            <Area dataKey="y" type="stepAfter" stroke="var(--color-total)" strokeWidth={1.5} fill="url(#fillTotal)" baseValue={axis?.domain[0]} isAnimationActive={false} />
            {drag ? <ReferenceArea x1={drag.a} x2={drag.b} fill="var(--color-total)" fillOpacity={0.15} strokeOpacity={0} /> : null}
          </AreaChart>
        </ChartContainer>
      </div>
      <div className="text-muted-foreground mt-1 flex min-h-6 items-center justify-between gap-2 text-[11px]">
        <span>
          {zoom
            ? `${new Date(zoom.from * 1000).toLocaleString()} – ${new Date(zoom.to * 1000).toLocaleString()} · double-click to go back`
            : ZOOM_HINT}
        </span>
        <span className="flex items-center gap-1.5">
          {zoom ? (
            <Button variant="ghost" size="xs" onClick={() => setZoom(null)}>
              ← Back
            </Button>
          ) : null}
          <LogToggle log={log} />
        </span>
      </div>
    </div>
  )
}

const dailyConfig = {
  won: { label: "Won", color: "var(--success)" },
  even: { label: "Even", color: "var(--chart-other)" },
  lost: { label: "Lost", color: "var(--error)" },
} satisfies ChartConfig

function DailyChart({ daily }: { daily: Overview["daily"] }) {
  return (
    <ChartContainer config={dailyConfig} className="aspect-auto h-[220px] w-full">
      <BarChart data={daily} margin={{ left: 0, right: 8, top: 8 }}>
        <CartesianGrid vertical={false} strokeDasharray="3 3" />
        <XAxis
          dataKey="day"
          tickLine={false}
          axisLine={false}
          minTickGap={24}
          fontSize={11}
          tickFormatter={(d: string) => new Date(d + "T12:00").toLocaleDateString(undefined, { month: "short", day: "numeric" })}
        />
        <YAxis tickLine={false} axisLine={false} width={40} fontSize={11} tickFormatter={(v) => compact(v)} />
        <ChartTooltip
          cursor={{ fill: "var(--muted)", opacity: 0.4 }}
          content={({ payload }) => {
            const d = payload?.[0]?.payload as Overview["daily"][number] | undefined
            if (!d) return null
            const games = d.won + d.lost + d.even
            return (
              <div className="bg-popover grid min-w-44 gap-1 rounded-md border px-3 py-2 text-xs shadow-md">
                <div className="font-medium">
                  {new Date(d.day + "T12:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}
                </div>
                <Row color="var(--success)" label="Won" value={credits(d.won)} />
                <Row color="var(--chart-other)" label="Even" value={credits(d.even)} />
                <Row color="var(--error)" label="Lost" value={credits(d.lost)} />
                <div className="border-t pt-1" />
                <Row label="Games" value={credits(games)} />
                <Row label="Wagered" value={creditsUpTo999T(d.wagered)} />
                <Row label="House" value={signedUpTo999T(d.wagered - d.paid)} />
              </div>
            )
          }}
        />
        <Bar dataKey="won" stackId="a" fill="var(--color-won)" isAnimationActive={false} />
        <Bar dataKey="even" stackId="a" fill="var(--color-even)" isAnimationActive={false} />
        <Bar dataKey="lost" stackId="a" fill="var(--color-lost)" radius={[3, 3, 0, 0]} isAnimationActive={false} />
      </BarChart>
    </ChartContainer>
  )
}

function Row({ color, label, value }: { color?: string; label: string; value: string }) {
  return (
    <div className="flex items-center gap-2">
      {color ? <span className="size-2 rounded-[2px]" style={{ background: color }} /> : <span className="size-2" />}
      <span className="text-muted-foreground flex-1">{label}</span>
      <span className="tabular">{value}</span>
    </div>
  )
}

function GamesTable({ games, log }: { games: Overview["games"]; log: boolean }) {
  const cols = useColumnWidths("overview-games", [170, 80, 80, 260, 90, 130])
  const played = games.filter((g) => g.wagered > 0)
  const max = Math.max(1, ...played.map((g) => g.wagered))
  // on a log scale bars start one decade below the smallest game, so even that one gets a visible bar
  const lo = Math.floor(Math.log10(Math.min(...played.map((g) => g.wagered), max))) - 1
  const width = (w: number) =>
    log ? ((Math.log10(w) - lo) / (Math.log10(max) - lo)) * 100 : (w / max) * 100
  if (!played.length) return <p className="text-muted-foreground px-6 text-sm">No games in this period.</p>
  return (
    <Table ref={cols.tableRef} style={cols.tableStyle} className="[&_td]:overflow-hidden [&_td]:text-ellipsis [&_th]:overflow-hidden">
      <ColGroup widths={cols.widths} />
      <TableHeader>
        <TableRow>
          <TableHead className="relative pl-6">Game<ResizeHandle onPointerDown={cols.startResize(0)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative text-right">Plays<ResizeHandle onPointerDown={cols.startResize(1)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative text-right">Players<ResizeHandle onPointerDown={cols.startResize(2)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative">Wagered<ResizeHandle onPointerDown={cols.startResize(3)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative text-right">Payback<ResizeHandle onPointerDown={cols.startResize(4)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative pr-6 text-right">House<ResizeHandle onPointerDown={cols.startResize(5)} onReset={cols.reset} /></TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {played.map((g) => {
          const house = g.wagered - g.paid
          return (
            <TableRow key={g.game}>
              <TableCell className="pl-6">
                <span className="flex items-center gap-2">
                  <span className="size-2 rounded-[2px]" style={{ background: gameColor(g.game) }} />
                  {gameName(g.game)}
                </span>
              </TableCell>
              <TableCell className="tabular text-right">{credits(g.plays)}</TableCell>
              <TableCell className="tabular text-right">{g.players}</TableCell>
              <TableCell>
                <div className="flex items-center gap-2">
                  <div className="bg-muted h-1.5 flex-1 overflow-hidden rounded-full">
                    <div className="h-full rounded-full" style={{ width: `${width(g.wagered)}%`, background: gameColor(g.game) }} />
                  </div>
                  <span className="tabular w-14 text-right text-xs">{compact(g.wagered)}</span>
                </div>
              </TableCell>
              <TableCell className="tabular text-right">{pct(g.paid, g.wagered)}</TableCell>
              <TableCell className={cn("tabular pr-6 text-right", house >= 0 ? "text-success" : "text-error")}>
                <Amount v={house} sign />
              </TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

function MoneyTable({ money }: { money: Overview["money"] }) {
  const cols = useColumnWidths("overview-money", [150, 80, 150, 150])
  if (!money.length) return <p className="text-muted-foreground px-6 text-sm">Nothing in this period.</p>
  return (
    <Table ref={cols.tableRef} style={cols.tableStyle} className="[&_td]:overflow-hidden [&_td]:text-ellipsis [&_th]:overflow-hidden">
      <ColGroup widths={cols.widths} />
      <TableHeader>
        <TableRow>
          <TableHead className="relative pl-6">Kind<ResizeHandle onPointerDown={cols.startResize(0)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative text-right">Times<ResizeHandle onPointerDown={cols.startResize(1)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative text-right">Added<ResizeHandle onPointerDown={cols.startResize(2)} onReset={cols.reset} /></TableHead>
          <TableHead className="relative pr-6 text-right">Removed<ResizeHandle onPointerDown={cols.startResize(3)} onReset={cols.reset} /></TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {money.map((m) => (
          <TableRow key={m.kind}>
            <TableCell className="pl-6">{moneyName(m.kind)}</TableCell>
            <TableCell className="tabular text-right">{credits(m.n)}</TableCell>
            {m.kind === "pay" ? (
              // a payment moves credits between players: nothing enters or leaves the economy
              <TableCell colSpan={2} className="tabular text-muted-foreground pr-6 text-right">
                <Amount v={m.added} /> moved between players
              </TableCell>
            ) : (
              <>
                <TableCell className="tabular text-success text-right">{m.added ? `+${creditsUpTo999T(m.added)}` : "—"}</TableCell>
                <TableCell className="tabular text-error pr-6 text-right">{m.removed ? `−${creditsUpTo999T(m.removed)}` : "—"}</TableCell>
              </>
            )}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
