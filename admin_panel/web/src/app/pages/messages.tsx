import * as React from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowClockwiseIcon, PaperPlaneTiltIcon } from "@phosphor-icons/react"

import { api, ApiError, type GameMessages, type Guild, type MessageStyle } from "@/app/api"
import { ago } from "@/app/format"
import { PlayerAvatar } from "@/app/player-avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { cn } from "@/lib/utils"

const MAX = 300
const ALL = "all"
const ON = "flex-1 data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
const STYLES: Record<MessageStyle, { label: string; icon: string; card: string }> = {
  info: { label: "Info", icon: "📣", card: "border-sky-400/50 bg-gradient-to-br from-[#1b2c52] to-[#121b33]" },
  warning: { label: "Warning", icon: "⚠️", card: "border-amber-400/70 bg-gradient-to-br from-[#5a3a0c] to-[#2e1d06]" },
  celebrate: { label: "Party", icon: "🎉", card: "border-pink-400/70 bg-gradient-to-br from-[#5b1d6e] to-[#2a0f45]" },
}
const DURATIONS = [5, 8, 15, 30, 60]

/** A message on top of the casino (the Activity) for players who have a game open right now. */
export function MessagesPage({ guild }: { guild: Guild }) {
  const qc = useQueryClient()
  const key = ["messages", guild.id]
  const q = useQuery({
    queryKey: key,
    queryFn: () => api.get<GameMessages>(`/api/messages?guild=${guild.id}`),
    refetchInterval: 5000,
  })
  const [text, setText] = React.useState("")
  const [game, setGame] = React.useState(ALL)
  const [user, setUser] = React.useState(ALL)
  const [style, setStyle] = React.useState<MessageStyle>("info")
  const [seconds, setSeconds] = React.useState(8)
  const [result, setResult] = React.useState<string | null>(null)

  const games = q.data?.games ?? {}
  const online = q.data?.online ?? []
  // one entry per player (someone can have two games open); in the chosen game only, when one is chosen
  const players = React.useMemo(() => {
    const seen = new Map<string, { id: string; name: string; avatar: string | null; games: string[] }>()
    for (const p of online) {
      if (game !== ALL && p.game !== game) continue
      const e = seen.get(p.id) ?? { id: p.id, name: p.name, avatar: p.avatar ?? null, games: [] }
      e.games.push(p.game)
      seen.set(p.id, e)
    }
    return [...seen.values()].sort((a, b) => a.name.localeCompare(b.name))
  }, [online, game])
  const perGame = React.useMemo(() => {
    const n: Record<string, Set<string>> = {}
    for (const p of online) (n[p.game] ??= new Set()).add(p.id)
    return n
  }, [online])
  const everyone = new Set(online.map((p) => p.id)).size
  // a chosen player who closed the game (or isn't in the chosen game) falls back to everyone
  React.useEffect(() => {
    if (user !== ALL && !players.some((p) => p.id === user)) setUser(ALL)
  }, [players, user])

  const send = useMutation({
    mutationFn: () =>
      api.post<{ reached: number }>("/api/messages", {
        guild: guild.id,
        text,
        game: game === ALL ? null : game,
        user: user === ALL ? null : user,
        style,
        seconds,
      }),
    onSuccess: (res) => {
      setResult(res.reached ? `Sent to ${res.reached} player${res.reached === 1 ? "" : "s"}.` : "Sent, but nobody got it: no one has that open right now.")
      setText("")
      qc.invalidateQueries({ queryKey: key })
    },
    onError: () => setResult(null),
  })

  const target = user !== ALL ? 1 : game !== ALL ? (perGame[game]?.size ?? 0) : everyone

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 p-4 md:p-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold">Messages</h1>
            <p className="text-muted-foreground text-sm">
              A message on top of the casino for players in {guild.name} who have a game open right now.
            </p>
          </div>
          <Button variant="outline" size="icon-sm" aria-label="Refresh" onClick={() => q.refetch()}>
            <ArrowClockwiseIcon className={cn("size-4", q.isFetching && "animate-spin")} />
          </Button>
        </div>

        {q.isLoading ? (
          <Skeleton className="h-72" />
        ) : q.isError ? (
          <p className="text-destructive text-sm">Couldn't load: {String(q.error)}</p>
        ) : !q.data?.available ? (
          <p className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm">
            The casino isn't running here, so there's nobody to send a message to.
          </p>
        ) : (
          <>
            <Card>
              <CardHeader>
                <CardTitle>New message</CardTitle>
                <CardDescription>
                  Shows at the top of the game for {seconds} seconds; players can tap it away. Only players who have a
                  game open now see it.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <form
                  className="flex flex-col gap-4"
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (text.trim() && !send.isPending) send.mutate()
                  }}
                >
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="msg-text">Message</Label>
                    <Textarea
                      id="msg-text"
                      rows={3}
                      maxLength={MAX}
                      placeholder="The bot restarts in 5 minutes: finish your round!"
                      value={text}
                      onChange={(e) => setText(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) e.currentTarget.form?.requestSubmit()
                      }}
                    />
                    <span className="text-muted-foreground self-end text-xs tabular-nums">
                      {text.length}/{MAX}
                    </span>
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="flex flex-col gap-2">
                      <Label>Game</Label>
                      <Select value={game} onValueChange={setGame}>
                        <SelectTrigger className="w-full" aria-label="Game">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value={ALL}>All games ({everyone})</SelectItem>
                          {Object.entries(games).map(([k, label]) => (
                            <SelectItem key={k} value={k}>
                              {label} ({perGame[k]?.size ?? 0})
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="flex flex-col gap-2">
                      <Label>Player</Label>
                      <Select value={user} onValueChange={setUser}>
                        <SelectTrigger className="w-full" aria-label="Player">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value={ALL}>Everyone{game !== ALL ? ` in ${games[game]}` : ""}</SelectItem>
                          {players.map((p) => (
                            <SelectItem key={p.id} value={p.id}>
                              {p.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
                    <div className="flex flex-col gap-2">
                      <Label>Style</Label>
                      <ToggleGroup
                        type="single"
                        variant="outline"
                        value={style}
                        onValueChange={(v) => v && setStyle(v as MessageStyle)}
                        className="w-full"
                      >
                        {(Object.keys(STYLES) as MessageStyle[]).map((k) => (
                          <ToggleGroupItem key={k} value={k} className={ON}>
                            {STYLES[k].icon} {STYLES[k].label}
                          </ToggleGroupItem>
                        ))}
                      </ToggleGroup>
                    </div>
                    <div className="flex flex-col gap-2">
                      <Label>Shows for</Label>
                      <Select value={String(seconds)} onValueChange={(v) => setSeconds(Number(v))}>
                        <SelectTrigger className="w-full sm:w-32" aria-label="Shows for">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {DURATIONS.map((s) => (
                            <SelectItem key={s} value={String(s)}>
                              {s} seconds
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  <div className="flex flex-col gap-2">
                    <Label>Preview</Label>
                    <Preview text={text} style={style} />
                  </div>

                  <div className="flex flex-wrap items-center justify-end gap-3">
                    {send.isError ? (
                      <span className="text-destructive text-sm">
                        {send.error instanceof ApiError ? send.error.message : String(send.error)}
                      </span>
                    ) : result ? (
                      <span className="text-muted-foreground text-sm">{result}</span>
                    ) : null}
                    <Button type="submit" disabled={!text.trim() || send.isPending}>
                      <PaperPlaneTiltIcon />
                      Send to {target} player{target === 1 ? "" : "s"}
                    </Button>
                  </div>
                </form>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Playing now</CardTitle>
                <CardDescription>Who has a casino game open in this server. Click someone to message only them.</CardDescription>
              </CardHeader>
              <CardContent>
                {online.length === 0 ? (
                  <p className="text-muted-foreground text-sm">Nobody has a game open right now.</p>
                ) : (
                  <ul className="flex flex-col gap-1">
                    {online.map((p) => (
                      <li key={`${p.id}-${p.game}`}>
                        <button
                          type="button"
                          onClick={() => {
                            setGame(p.game)
                            setUser(p.id)
                          }}
                          className="hover:bg-muted flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm"
                        >
                          <PlayerAvatar name={p.name} avatar={p.avatar ?? null} size={22} />
                          <span className="min-w-0 flex-1 truncate">{p.name}</span>
                          <Badge variant="secondary">{games[p.game] ?? p.game}</Badge>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Sent</CardTitle>
                <CardDescription>The latest messages sent from here (forgotten when the bot restarts).</CardDescription>
              </CardHeader>
              <CardContent>
                {!q.data.sent.length ? (
                  <p className="text-muted-foreground text-sm">Nothing sent yet.</p>
                ) : (
                  <ul className="divide-border flex flex-col divide-y">
                    {q.data.sent.map((m) => (
                      <li key={`${m.at}-${m.text}`} className="flex gap-3 py-2 text-sm">
                        <span className="text-lg leading-none">{STYLES[m.style]?.icon ?? "📣"}</span>
                        <div className="min-w-0 flex-1">
                          <p className="break-words">{m.text}</p>
                          <p className="text-muted-foreground text-xs">
                            {ago(m.at)} · to {m.user_name ?? "everyone"}
                            {m.game ? ` in ${games[m.game] ?? m.game}` : ""}
                            {m.table != null ? `, table ${m.table}` : ""} · reached {m.reached}
                          </p>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </>
        )}
      </div>
    </div>
  )
}

/** Roughly how the message looks in the game (activity/static/crux.js). */
function Preview({ text, style }: { text: string; style: MessageStyle }) {
  const s = STYLES[style]
  return (
    <div className={cn("flex max-w-[460px] items-start gap-3 rounded-xl border px-3.5 py-3 text-[#f3f6ff] shadow-lg", s.card)}>
      <span className="text-2xl leading-none">{s.icon}</span>
      <div className="min-w-0 flex-1">
        <div className="text-[10px] font-extrabold tracking-[0.12em] uppercase opacity-70">Message from the casino</div>
        <div className="mt-0.5 text-[15px] font-bold break-words whitespace-pre-wrap">
          {text.trim() || <span className="opacity-50">Your message</span>}
        </div>
      </div>
      <span className="text-sm opacity-60">✕</span>
    </div>
  )
}
