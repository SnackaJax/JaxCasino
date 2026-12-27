// The time ranges a player's page can look back over (the balance chart and the win/loss table).
const HOUR = 3600
export const DAY = 24 * HOUR
export const RANGES = [
  { value: "1h", label: "1 hour", seconds: HOUR },
  { value: "8h", label: "8 hours", seconds: 8 * HOUR },
  { value: "24h", label: "24 hours", seconds: DAY },
  { value: "3d", label: "3 days", seconds: 3 * DAY },
  { value: "1w", label: "Week", seconds: 7 * DAY },
  { value: "1m", label: "Month", seconds: 30 * DAY },
  { value: "1y", label: "Year", seconds: 365 * DAY },
  { value: "all", label: "All time", seconds: 0 },
] as const
export type Range = (typeof RANGES)[number]["value"]

/** Both open on the last 24 hours. */
export const DEFAULT_RANGE: Range = "24h"
