import { credits, creditsUpTo999T, signed, signedUpTo999T } from "@/app/format"

/** A credit amount: in full up to 999 trillion, short from there on (453Ud) with the exact number on hover. */
export function Amount({ v, sign = false }: { v: number; sign?: boolean }) {
  const full = sign ? signed(v) : credits(v)
  const text = sign ? signedUpTo999T(v) : creditsUpTo999T(v)
  return text === full ? <>{full}</> : <span title={full}>{text}</span>
}
