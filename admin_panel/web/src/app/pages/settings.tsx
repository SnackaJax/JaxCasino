import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { api, ApiError, type GameSettings, type Guild } from "@/app/api"
import { EconomyReset } from "@/app/economy-reset"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { compact, credits, gameName, parseAmount } from "@/app/format"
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
                  Blackjack: double side bets
                  {settings.data?.bj_double_side ? <Badge className="bg-pink-600 text-white">2× on</Badge> : null}
                </CardTitle>
                <CardDescription>
                  Perfect Pairs and 21+3 wins in the Activity's blackjack are paid out as usual and then doubled: 100
                  on a mixed pair (6:1) comes back as 1,400 instead of 700. Players see a neon “2× SIDE BETS” sign in
                  the blackjack lobby and on the tables. It starts or stops from the next deal; a round that's already
                  dealt pays the way it was dealt.
                </CardDescription>
              </div>
              <Switch
                label="Blackjack double side bets"
                on={!!settings.data?.bj_double_side}
                busy={change.isPending}
                onChange={(value) => change.mutate({ key: "bj_double_side", value })}
              />
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
                <b>The house loses on side bets while this is on.</b> Doubled, Perfect Pairs pays back about 188% and
                21+3 about 191% of what's bet on them (normally 94% and 95.5%), so every 100 on a side bet costs the
                house about 90 on average. Use it for short promotions and switch it off afterwards.
              </p>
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
              Now {credits(max)}: a straight up takes up to {compact(Math.floor(max / 35))}, a split{" "}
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
