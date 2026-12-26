import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, ApiError, type GameSettings, type Guild } from "@/app/api"
import { EconomyReset } from "@/app/economy-reset"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Amount } from "@/app/amount"
import { compact, gameName, parseAmount } from "@/app/format"
import { cn } from "@/lib/utils"
import { useState } from "react"

/** Game switches for one server. A change is saved and passed to the running games straight away. */
export function SettingsPage({ guild }: { guild: Guild }) {
  const qc = useQueryClient()
  const key = ["settings", guild.id]
  const settings = useQuery({ queryKey: key, queryFn: () => api.get<GameSettings>(`/api/settings?guild=${guild.id}`) })
  const change = useMutation({
    mutationFn: (v: { key: keyof GameSettings; value: GameSettings[keyof GameSettings] }) =>
      api.post<{ key: string; value: unknown }>("/api/settings", { guild: guild.id, ...v }),
    onSuccess: (res) => qc.setQueryData<GameSettings>(key, (s) => (s ? { ...s, [res.key]: res.value } : s)),
  })

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 p-4 md:p-6">
        <div>
          <h1 className="text-lg font-semibold">Game settings</h1>
          <p className="text-muted-foreground text-sm">Switches for {guild.name}. Players see a change straight away.</p>
        </div>
        {settings.isLoading ? (
          <Skeleton className="h-40" />
        ) : settings.isError ? (
          <p className="text-destructive text-sm">Couldn't load the settings: {String(settings.error)}</p>
        ) : (
          <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4">
              <div className="flex flex-col gap-1.5">
                <CardTitle className="flex items-center gap-2">
                  Blackjack: side bet multiplier
                  {(settings.data?.bj_side_mult ?? 100) > 100 ? (
                    <Badge className="bg-pink-600 text-white">{multLabel(settings.data!.bj_side_mult)} on</Badge>
                  ) : null}
                </CardTitle>
                <CardDescription>
                  Perfect Pairs and 21+3 wins in the Activity's blackjack are paid out as usual and then multiplied: at
                  1.5×, 100 on a mixed pair (6:1) comes back as 1,050 instead of 700. Players see a neon sign with the
                  multiplier in the blackjack lobby and on the tables. A change counts from the next deal; a round
                  that's already dealt pays the way it was dealt.
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              <SideMultPicker
                value={settings.data?.bj_side_mult ?? 100}
                busy={change.isPending}
                onChange={(value) => change.mutate({ key: "bj_side_mult", value })}
              />
              <SideMultPayback pct={settings.data?.bj_side_mult ?? 100} />
              {change.isError ? (
                <p className="text-destructive text-xs">
                  {change.error instanceof ApiError ? change.error.message : String(change.error)}
                </p>
              ) : null}
            </CardContent>
          </Card>
        )}
        {settings.data ? (
          <RouletteCard
            data={settings.data}
            busy={change.isPending}
            onChange={(key, value) => change.mutate({ key, value })}
          />
        ) : null}
        {settings.data ? (
          <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4">
              <div className="flex flex-col gap-1.5">
                <CardTitle className="flex items-center gap-2">
                  {gameName("lightning")}: La Partage
                  {settings.data.lightning_la_partage ? <Badge className="bg-emerald-600 text-white">on</Badge> : null}
                </CardTitle>
                <CardDescription>
                  The same switch for lightning roulette: on zero, bets on red, black, odd, even, 1–18 and 19–36 get
                  half their stake back. Struck numbers and straight ups don't change. There's no limit on what a spot
                  can win here, so a 500x is always paid in full (the bot's maximum bet, if set, still limits each
                  spot). Its name comes from LIGHTNING_ROULETTE_NAME in the bot's .env.
                </CardDescription>
              </div>
              <Switch
                label={`${gameName("lightning")} La Partage`}
                on={!!settings.data.lightning_la_partage}
                busy={change.isPending}
                onChange={(value) => change.mutate({ key: "lightning_la_partage", value })}
              />
            </CardHeader>
          </Card>
        ) : null}
        {settings.data ? (
          <Card>
            <CardHeader className="flex flex-row items-start justify-between gap-4">
              <div className="flex flex-col gap-1.5">
                <CardTitle className="flex items-center gap-2">
                  Easy Hold'em: AA Bonus
                  {settings.data.holdem_aa_bonus ? null : <Badge variant="secondary">off</Badge>}
                </CardTitle>
                <CardDescription>
                  The side bet on a pair of aces or better in the player's two cards and the flop (7:1 up to 100:1 for a
                  royal flush), in /holdem and at the Activity's tables. It returns about 93.7% of what's bet on it.
                  Switched off, players can't put new AA Bonus bets down; bets already on the felt play this round.
                </CardDescription>
              </div>
              <Switch
                label="Easy Hold'em AA Bonus"
                on={!!settings.data.holdem_aa_bonus}
                busy={change.isPending}
                onChange={(value) => change.mutate({ key: "holdem_aa_bonus", value })}
              />
            </CardHeader>
            <CardHeader className="flex flex-row items-start justify-between gap-4 pt-0">
              <div className="flex flex-col gap-1.5">
                <CardTitle className="flex items-center gap-2">
                  Easy Hold'em: double side bets
                  {settings.data.holdem_double_side ? <Badge className="bg-pink-600 text-white">2× on</Badge> : null}
                </CardTitle>
                <CardDescription>
                  AA Bonus wins are paid out as usual and then doubled: 100 on a pair of aces (7:1) comes back as 1,600
                  instead of 800. That makes the side bet return about 187%, so it's meant for short promotions. It
                  starts or stops from the next deal.
                </CardDescription>
              </div>
              <Switch
                label="Easy Hold'em double side bets"
                on={!!settings.data.holdem_double_side}
                busy={change.isPending}
                onChange={(value) => change.mutate({ key: "holdem_double_side", value })}
              />
            </CardHeader>
          </Card>
        ) : null}
        <EconomyReset guild={guild} />
      </div>
    </div>
  )
}

/** The side bet multipliers on offer, in percent (utils/side_promo.py CHOICES) */
const SIDE_MULTS = [100, 110, 125, 150, 200]
/** What blackjack's side bets pay back normally (activity/blackjack.py) */
const PP_PAYBACK = 94
const T3_PAYBACK = 95.5

function multLabel(pct: number) {
  return `${pct / 100}×`
}

/** Off, 1.1×, 1.25×, 1.5× or 2× */
function SideMultPicker({ value, busy, onChange }: { value: number; busy: boolean; onChange: (pct: number) => void }) {
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      value={String(value)}
      disabled={busy}
      onValueChange={(v) => v && Number(v) !== value && onChange(Number(v))}
      className="w-full"
      aria-label="Blackjack side bet multiplier"
    >
      {SIDE_MULTS.map((pct) => (
        <ToggleGroupItem
          key={pct}
          value={String(pct)}
          className={cn(
            "flex-1",
            pct > 100
              ? "data-[state=on]:bg-pink-600 data-[state=on]:text-white"
              : "data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
          )}
        >
          {pct === 100 ? "Off" : multLabel(pct)}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}

/** What the side bets pay back at this multiplier, and what that costs the house */
function SideMultPayback({ pct }: { pct: number }) {
  const pp = (PP_PAYBACK * pct) / 100
  const t3 = (T3_PAYBACK * pct) / 100
  const fmt = (v: number) => `${Number(v.toFixed(1))}%`
  if (pct <= 100) {
    return (
      <p className="text-muted-foreground text-sm">
        Off: Perfect Pairs pays back about {fmt(PP_PAYBACK)} and 21+3 about {fmt(T3_PAYBACK)} of what's bet on them.
        At 1.1× they pay back about {fmt(PP_PAYBACK * 1.1)} and {fmt(T3_PAYBACK * 1.1)}, at 1.25× about{" "}
        {fmt(PP_PAYBACK * 1.25)} and {fmt(T3_PAYBACK * 1.25)}, at 1.5× about {fmt(PP_PAYBACK * 1.5)} and{" "}
        {fmt(T3_PAYBACK * 1.5)}, and at 2× about {fmt(PP_PAYBACK * 2)} and {fmt(T3_PAYBACK * 2)}.
      </p>
    )
  }
  const cost = Math.round((pp + t3) / 2 - 100)
  return (
    <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
      <b>The house loses on side bets at {multLabel(pct)}.</b> Perfect Pairs now pays back about {fmt(pp)} and 21+3
      about {fmt(t3)} of what's bet on them (normally {fmt(PP_PAYBACK)} and {fmt(T3_PAYBACK)}), so every 100 on a
      side bet costs the house about {cost} on average. Players can take many seats at a table, each with its own side
      bets, so the cost grows with how much they bet. Use it for promotions and set it back to Off afterwards.
    </p>
  )
}

function Switch({ label, on, busy, onChange }: { label: string; on: boolean; busy: boolean; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={busy}
      onClick={() => onChange(!on)}
      className={cn(
        "relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors",
        "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none disabled:opacity-60",
        on ? "bg-primary border-primary" : "bg-muted border-border"
      )}
    >
      <span
        className={cn("bg-background inline-block size-4 rounded-full shadow transition-transform", on ? "translate-x-6" : "translate-x-1")}
      />
    </button>
  )
}

/** Live roulette: La Partage, and the most one spot can win (which sets each spot's stake limit). */
function RouletteCard({ data, busy, onChange }: {
  data: GameSettings
  busy: boolean
  onChange: (key: "roulette_la_partage" | "roulette_max_win", value: boolean | number) => void
}) {
  const [raw, setRaw] = useState("")
  const parsed = raw.trim() === "" ? null : parseAmount(raw)
  const bad = raw.trim() !== "" && (parsed === null || parsed > Number.MAX_SAFE_INTEGER)
  const max = data.roulette_max_win
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="flex flex-col gap-1.5">
          <CardTitle className="flex items-center gap-2">
            Roulette: La Partage
            {data.roulette_la_partage ? <Badge className="bg-emerald-600 text-white">on</Badge> : null}
          </CardTitle>
          <CardDescription>
            When the ball lands on zero, bets on red, black, odd, even, 1–18 and 19–36 get half their stake back
            instead of losing it all. Those bets then pay back 98.6% instead of 97.3%; every other bet stays at 97.3%.
            It counts from the next spin, and players see it in the game's rules line.
          </CardDescription>
        </div>
        <Switch
          label="Roulette La Partage"
          on={!!data.roulette_la_partage}
          busy={busy}
          onChange={(value) => onChange("roulette_la_partage", value)}
        />
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <div className="text-sm font-medium">Most one spot can win</div>
        <p className="text-muted-foreground text-sm">
          {max ? (
            <>
              Now <Amount v={max} />: a straight up takes up to {compact(Math.floor(max / 35))}, a split{" "}
              {compact(Math.floor(max / 17))}, a dozen {compact(Math.floor(max / 2))} and red or black {compact(max)}.
            </>
          ) : (
            <>No limit: a spot takes as much as a player can afford.</>
          )}{" "}
          The bot's maximum bet, if set, also limits every spot.
        </p>
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (parsed === null || bad) return
            onChange("roulette_max_win", parsed)
            setRaw("")
          }}
        >
          <Input
            className="w-48"
            placeholder="35b, 500m, or 0"
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            aria-label="Most one roulette spot can win"
          />
          <Button type="submit" size="sm" disabled={busy || parsed === null || bad}>
            Save
          </Button>
          {bad ? <span className="text-destructive text-xs">Use a whole amount, like 35b or 500m.</span> : null}
        </form>
      </CardContent>
    </Card>
  )
}
