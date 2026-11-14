"use client"

import { useQuery } from "@tanstack/react-query"
import { Database, FlaskConical, Layers, Send } from "lucide-react"
import Link from "next/link"
import { useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectSeparator, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { api } from "@/lib/api"
import type { BatchName } from "@/lib/types"
import { cn } from "@/lib/utils"

/**
 * Where tickets come from: real customers (Telegram), any batch, or one batch.
 * "batch:<id>" is one batch. The choice is remembered per browser, so a window kept on "Batch 3" stays there.
 */
export type SourceValue = "all" | "live" | "batch" | `batch:${number}`

const STORAGE_KEY = "zsp_source_filter"

function isSource(v: unknown): v is SourceValue {
  return typeof v === "string" && (v === "all" || v === "live" || v === "batch" || /^batch:\d+$/.test(v))
}

function readStored(): SourceValue {
  try {
    const v = typeof window === "undefined" ? null : window.localStorage.getItem(STORAGE_KEY)
    return isSource(v) ? v : "all"
  } catch {
    return "all"
  }
}

/** Remember a source for the next queue page (e.g. "Open in queues" from a batch). */
export function rememberSource(v: SourceValue) {
  try {
    window.localStorage.setItem(STORAGE_KEY, v)
  } catch {
    /* private mode / blocked storage: the filter just isn't remembered */
  }
}

export function useSourceFilter() {
  const [value, setValue] = useState<SourceValue>(readStored)
  const set = (v: SourceValue) => {
    setValue(v)
    rememberSource(v)
  }
  return [value, set] as const
}

/** Query params for GET /api/tickets and /api/stats/overview. */
export function sourceQuery(v: SourceValue): { source?: "live" | "batch"; batch_id?: number } {
  if (v === "live" || v === "batch") return { source: v }
  if (v.startsWith("batch:")) return { batch_id: Number(v.slice(6)) }
  return {}
}

export function useBatchNames() {
  return useQuery({
    queryKey: ["batch-names"],
    queryFn: () => api.get<BatchName[]>("/batches/names"),
    staleTime: 30_000,
  })
}

export function SourceFilter({
  value,
  onChange,
  className,
  allLabel = "All tickets",
}: {
  value: SourceValue
  onChange: (v: SourceValue) => void
  className?: string
  allLabel?: string
}) {
  const { data: batches } = useBatchNames()
  return (
    <Select value={value} onValueChange={(v) => onChange(v as SourceValue)}>
      <SelectTrigger className={cn("h-9 w-full sm:w-64", value !== "all" && "border-primary/40 bg-primary/5", className)} aria-label="Ticket source">
        <SelectValue />
      </SelectTrigger>
      <SelectContent position="popper" className="max-h-80">
        <SelectItem value="all">
          <Layers className="text-muted-foreground" /> {allLabel}
        </SelectItem>
        <SelectItem value="live">
          <Send className="text-muted-foreground" /> Real customers (Telegram)
        </SelectItem>
        <SelectItem value="batch">
          <Database className="text-muted-foreground" /> All batches
        </SelectItem>
        {batches?.length ? (
          <>
            <SelectSeparator />
            <SelectGroup>
              <SelectLabel>Batches</SelectLabel>
              {batches.map((b) => (
                <SelectItem key={b.id} value={`batch:${b.id}`}>
                  <FlaskConical className="text-muted-foreground" />
                  <span className="truncate">
                    #{b.id} · {b.name}
                  </span>
                </SelectItem>
              ))}
            </SelectGroup>
          </>
        ) : null}
      </SelectContent>
    </Select>
  )
}

/** Marks a ticket that came from a batch (test data, no customer behind it). */
export function BatchBadge({ id, name, className, link = false }: { id: number; name: string | null; className?: string; link?: boolean }) {
  const badge = (
    <Badge variant="outline" className={cn("border-info/30 bg-info/10 text-info max-w-52 gap-1 font-normal", className)}>
      <FlaskConical className="size-3 shrink-0" />
      <span className="truncate">Batch #{id}</span>
    </Badge>
  )
  return (
    <Tooltip>
      <TooltipTrigger asChild>{link ? <Link href={`/app/admin/batches/${id}`}>{badge}</Link> : <span tabIndex={0}>{badge}</span>}</TooltipTrigger>
      <TooltipContent className="max-w-72">
        Test ticket from batch #{id}
        {name ? ` · ${name}` : ""}. No customer behind it: approving sends nothing. Your edits are measured to compare models.
      </TooltipContent>
    </Tooltip>
  )
}
