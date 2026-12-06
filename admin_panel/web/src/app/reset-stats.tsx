import * as React from "react"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { api, ApiError, type Player } from "@/app/api"
import { ago } from "@/app/format"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

/** 0: closed, 1-2: the two "are you sure" steps */
type Step = 0 | 1 | 2

const WORD = "RESET"

/**
 * Starts a player's own stats over (like their /resetstats): games, wins, wagered, net, best win and winstreaks go
 * to 0, and /stats and this player page count from now on. Their balance, time played and the server's stats don't change. Asks
 * twice; the second step needs RESET typed, and the server only accepts the request with its confirm phrase.
 */
export function ResetStats({ guildId, player }: { guildId: string; player: Player }) {
  const qc = useQueryClient()
  const [step, setStep] = React.useState<Step>(0)
  const [typed, setTyped] = React.useState("")
  const name = player.name ?? player.id
  const close = () => {
    setStep(0)
    setTyped("")
    reset.reset()
  }
  const reset = useMutation({
    mutationFn: () =>
      api.post(`/api/players/${player.id}/stats/reset`, { guild: guildId, confirm: `${WORD} ${player.id}` }),
    onSuccess: () => {
      close()
      toast.success(`${name}'s stats were reset`)
      return qc.invalidateQueries()
    },
  })
  const wordOk = typed.trim().toUpperCase() === WORD

  return (
    <div className="flex items-center justify-between gap-3 rounded-md border px-3 py-2.5">
      <div className="min-w-0 text-xs">
        <div className="font-medium">♻️ Reset stats</div>
        <div className="text-muted-foreground">
          {player.stats_reset ? `Last reset ${ago(player.stats_reset)}.` : "Start their stats over from zero."} Their
          balance and time played stay.
        </div>
      </div>
      <Button size="sm" variant="outline" className="text-destructive shrink-0" onClick={() => setStep(1)}>
        Reset stats
      </Button>

      <Dialog open={step > 0} onOpenChange={(o) => !o && !reset.isPending && close()}>
        <DialogContent className="sm:max-w-md">
          {step === 1 ? (
            <>
              <DialogHeader>
                <DialogTitle>Reset {name}'s stats?</DialogTitle>
                <DialogDescription>Step 1 of 2.</DialogDescription>
              </DialogHeader>
              <ul className="flex list-disc flex-col gap-1 pl-5 text-sm">
                <li>Games, wins, wagered, net, best win and best winstreaks go back to 0.</li>
                <li>Their /stats and this player page count only what happens from now on.</li>
                <li>
                  Their <b>balance and time played stay</b>, and the server's stats (/serverstats, overview, insights)
                  don't change.
                </li>
              </ul>
              <DialogFooter>
                <Button variant="ghost" onClick={close}>
                  Cancel
                </Button>
                <Button variant="destructive" onClick={() => setStep(2)}>
                  Yes, continue
                </Button>
              </DialogFooter>
            </>
          ) : (
            <form
              className="flex flex-col gap-4"
              onSubmit={(e) => {
                e.preventDefault()
                if (wordOk && !reset.isPending) reset.mutate()
              }}
            >
              <DialogHeader>
                <DialogTitle>Are you really sure?</DialogTitle>
                <DialogDescription>
                  Step 2 of 2. There's no undo: {name}'s stats can't be brought back. They aren't told in Discord.
                </DialogDescription>
              </DialogHeader>
              <div className="flex flex-col gap-2">
                <Label htmlFor="reset-stats-word">
                  Type <b className="text-foreground">{WORD}</b> to confirm
                </Label>
                <Input
                  id="reset-stats-word"
                  autoComplete="off"
                  autoFocus
                  value={typed}
                  onChange={(e) => setTyped(e.target.value)}
                  placeholder={WORD}
                />
              </div>
              {reset.isError ? (
                <p className="text-destructive text-xs">
                  {reset.error instanceof ApiError ? reset.error.message : String(reset.error)}
                </p>
              ) : null}
              <DialogFooter>
                <Button type="button" variant="ghost" onClick={close} disabled={reset.isPending}>
                  Cancel
                </Button>
                <Button type="submit" variant="destructive" disabled={!wordOk || reset.isPending}>
                  {reset.isPending ? "Resetting…" : "Reset stats"}
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
