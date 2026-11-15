import { format, formatDistanceToNowStrict, isValid, parseISO } from "date-fns"

function toDate(value: string | Date | null | undefined) {
  if (!value) return null
  const d = typeof value === "string" ? parseISO(value) : value
  return isValid(d) ? d : null
}

export function timeAgo(value: string | null | undefined) {
  const d = toDate(value)
  return d ? `${formatDistanceToNowStrict(d)} ago` : "—"
}

export function dateTime(value: string | null | undefined) {
  const d = toDate(value)
  return d ? format(d, "d MMM yyyy, HH:mm") : "—"
}

export function shortDate(value: string | null | undefined) {
  const d = toDate(value)
  return d ? format(d, "d MMM") : "—"
}

export function percent(value: number | null | undefined, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—"
  return `${(value * 100).toFixed(digits)}%`
}

export function iqd(value: number | null | undefined) {
  if (value === null || value === undefined) return "—"
  return `${new Intl.NumberFormat("en-US").format(value)} IQD`
}

/** USD with enough precision for small API bills: $0.0042, $1.23, $1,240. */
export function usd(value: number | null | undefined) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—"
  if (value === 0) return "$0"
  if (value < 0.01) return `$${value.toFixed(4)}`
  if (value < 100) return `$${value.toFixed(2)}`
  return `$${Math.round(value).toLocaleString("en-US")}`
}

/** 12.3K, 4.5M */
export function compact(value: number | null | undefined) {
  if (value === null || value === undefined) return "—"
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(value)
}

export function ms(value: number | null | undefined) {
  if (value === null || value === undefined) return "—"
  return value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`
}

export function duration(seconds: number | null | undefined) {
  if (seconds === null || seconds === undefined) return "—"
  if (seconds < 60) return `${Math.round(seconds)}s`
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`
  return `${(seconds / 86400).toFixed(1)}d`
}

// Exact whole seconds ("136 s"), where the rounded minutes of duration() hide too much.
export function seconds(value: number | null | undefined) {
  if (value === null || value === undefined) return "—"
  return `${Math.round(value).toLocaleString()} s`
}

export function initials(name: string | null | undefined) {
  if (!name) return "?"
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase())
    .join("")
}

// True when the string is mostly Arabic script, used to pick dir="rtl".
export function isArabic(text: string | null | undefined) {
  if (!text) return false
  const arabic = text.match(/[؀-ۿ]/g)?.length ?? 0
  const latin = text.match(/[A-Za-z]/g)?.length ?? 0
  return arabic > latin
}
