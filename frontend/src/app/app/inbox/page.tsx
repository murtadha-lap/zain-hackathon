"use client"

import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { ArrowRight, CheckCheck, Search, Send, X } from "lucide-react"
import Link from "next/link"
import { useMemo, useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { LiveBadge } from "@/components/shared/live-badge"
import { PageHeader, RoleGuard } from "@/components/shared/page"
import { cnChip, QueueList } from "@/components/tickets/queue-list"
import { SourceFilter, sourceQuery, type SourceValue, useSourceFilter } from "@/components/tickets/source-filter"
import { useDebounced, useThreshold } from "@/components/tickets/lib"
import { api } from "@/lib/api"
import { qk, useMeta } from "@/lib/hooks"
import { usePollUnlessLive } from "@/lib/live"
import type { Page, TicketListItem } from "@/lib/types"

const PAGE_SIZE = 25

export default function InboxPage() {
  return (
    <RoleGuard roles={["agent", "admin"]}>
      <ReviewQueue />
    </RoleGuard>
  )
}

interface StageCounts {
  total: number
  withTeams: number
  answered: number
  waiting: number
}

/**
 * Empty queue while a source is selected. The source's tickets usually exist: the model was sure about them,
 * so they went to the teams and never came here. Say that, with the numbers, instead of "no tickets match".
 */
function sourceEmpty(source: SourceValue, counts: StageCounts | undefined, showAll: () => void) {
  const live = source === "live"
  const name = live ? "real customers (Telegram)" : source === "batch" ? "the batches" : `batch #${source.slice(6)}`
  const allSources = (
    <Button variant="outline" size="sm" onClick={showAll}>
      Show all sources
    </Button>
  )
  if (counts && counts.total === 0) {
    return {
      icon: live ? Send : Search,
      title: live ? "No tickets from real customers yet" : `No tickets from ${name}`,
      description: live
        ? "Messages sent to the Telegram bot become tickets. The ones the model is not sure about appear here."
        : "Choose another source to see its escalated tickets.",
      action: allSources,
    }
  }
  const parts = counts
    ? [
        counts.withTeams ? `${counts.withTeams} with the teams` : "",
        counts.answered ? `${counts.answered} answered` : "",
        counts.waiting ? `${counts.waiting} waiting for triage` : "",
      ].filter(Boolean)
    : []
  return {
    icon: CheckCheck,
    title: live ? "No Telegram tickets need review" : `No tickets from ${name} need review`,
    description: counts
      ? `This queue only holds tickets the model was not sure about. None of the ${counts.total} from ${name} is waiting here: ${parts.join(", ")}.`
      : "This queue only holds tickets the model was not sure about.",
    action: (
      <div className="flex flex-wrap justify-center gap-2">
        {counts ? (
          <Button size="sm" asChild>
            {/* the source choice is remembered, so All tickets opens on the same source */}
            <Link href="/app/tickets">
              See {counts.total === 1 ? "it" : `all ${counts.total}`} in All tickets <ArrowRight />
            </Link>
          </Button>
        ) : null}
        {allSources}
      </div>
    ),
  }
}

function ReviewQueue() {
  const { data: meta } = useMeta()
  const threshold = useThreshold()
  const [reason, setReason] = useState<string>("all")
  const [onlyUnassigned, setOnlyUnassigned] = useState(false)
  const [search, setSearch] = useState("")
  const [page, setPage] = useState(1)
  const [source, setSource] = useSourceFilter()
  const q = useDebounced(search.trim(), 350)

  const query = useMemo(
    () => ({
      status: "escalated",
      sort: "-priority",
      escalation_reason: reason === "all" ? undefined : reason,
      assignee: onlyUnassigned ? "none" : undefined,
      q: q || undefined,
      ...sourceQuery(source),
      page,
      page_size: PAGE_SIZE,
    }),
    [reason, onlyUnassigned, q, source, page],
  )

  const poll = usePollUnlessLive(15_000) // live updates reload the queue; polling only while the stream is down
  const { data, isLoading } = useQuery({
    queryKey: qk.tickets(query),
    queryFn: () => api.get<Page<TicketListItem>>("/tickets", query),
    refetchInterval: poll,
    placeholderData: keepPreviousData,
  })

  const items = data?.items

  const filtered = reason !== "all" || !!q || onlyUnassigned || source !== "all"
  // Only the source is filtered and nothing of it is escalated: its tickets exist, just not in this queue
  // (the model was sure and routed them). Count where they are, so the empty state can say so.
  const onlySource = source !== "all" && reason === "all" && !q && !onlyUnassigned
  const elsewhere = useQuery({
    queryKey: qk.tickets({ ...sourceQuery(source), counts: "by-stage" }),
    queryFn: async () => {
      const count = (status?: string) =>
        api.get<Page<TicketListItem>>("/tickets", { ...sourceQuery(source), status, page_size: 1 }).then((p) => p.total)
      const [total, withTeams, answered] = await Promise.all([count(), count("routed"), count("resolved,closed")])
      return { total, withTeams, answered, waiting: total - withTeams - answered }
    },
    enabled: onlySource && data?.total === 0,
    refetchInterval: poll,
  })

  return (
    <div className="space-y-6">
      <PageHeader
        title={
          <span className="inline-flex items-center gap-2.5">
            Review queue
            {data ? (
              <Badge variant="secondary" className="h-6 px-2 text-sm tabular-nums">
                {data.total}
              </Badge>
            ) : null}
          </span>
        }
        description="Tickets the model was not sure about. Check the labels, fix the draft and approve. Nothing is sent automatically."
        actions={<LiveBadge />}
      />

      <div className="space-y-3">
        <div className="flex flex-col gap-3 md:flex-row md:items-center">
          <div className="relative md:w-80">
            <Search className="text-muted-foreground pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
            <Input
              value={search}
              onChange={(e) => {
                setSearch(e.target.value)
                setPage(1)
              }}
              placeholder="Search text or reference…"
              className="pr-8 pl-8"
              aria-label="Search the review queue"
            />
            {search ? (
              <Button
                variant="ghost"
                size="icon-xs"
                className="absolute top-1/2 right-1.5 -translate-y-1/2"
                onClick={() => setSearch("")}
                aria-label="Clear search"
              >
                <X />
              </Button>
            ) : null}
          </div>
          <SourceFilter
            value={source}
            onChange={(v) => {
              setSource(v)
              setPage(1)
            }}
          />
          <div className="flex items-center gap-2 md:ml-auto">
            <Switch
              id="only-unassigned"
              checked={onlyUnassigned}
              onCheckedChange={setOnlyUnassigned}
            />
            <Label htmlFor="only-unassigned" className="text-sm font-normal">
              Only unassigned
            </Label>
          </div>
        </div>

        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by escalation reason">
          <button
            type="button"
            className={cnChip(reason === "all")}
            aria-pressed={reason === "all"}
            onClick={() => {
              setReason("all")
              setPage(1)
            }}
          >
            All reasons
          </button>
          {(meta?.escalation_reasons ?? []).map((r) => (
            <Tooltip key={r.key}>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  className={cnChip(reason === r.key)}
                  aria-pressed={reason === r.key}
                  onClick={() => {
                    setReason(r.key)
                    setPage(1)
                  }}
                >
                  {r.label}
                </button>
              </TooltipTrigger>
              {r.description ? <TooltipContent className="max-w-64">{r.description}</TooltipContent> : null}
            </Tooltip>
          ))}
        </div>
      </div>

      <QueueList
        tickets={items}
        loading={isLoading}
        from="inbox"
        threshold={threshold}
        empty={
          onlySource
            ? sourceEmpty(source, elsewhere.data, () => {
                setSource("all")
                setPage(1)
              })
            : filtered
            ? {
                icon: Search,
                title: "No tickets match these filters",
                description: "Try another reason or clear the search.",
                action: (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setReason("all")
                      setSearch("")
                      setOnlyUnassigned(false)
                      setPage(1)
                    }}
                  >
                    Clear filters
                  </Button>
                ),
              }
            : {
                icon: CheckCheck,
                title: "Queue is clear",
                description: "Every escalated ticket has been handled. New ones appear here automatically.",
              }
        }
        pagination={data ? { page, pageSize: PAGE_SIZE, total: data.total, onPageChange: setPage } : undefined}
      />
    </div>
  )
}
