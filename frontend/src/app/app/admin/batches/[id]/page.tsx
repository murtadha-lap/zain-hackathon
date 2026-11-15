"use client"

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import type { ColumnDef } from "@tanstack/react-table"
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Bot,
  Check,
  CircleAlert,
  CircleDollarSign,
  Coins,
  Gauge,
  Inbox,
  Route,
  SearchX,
  Timer,
  Trash2,
  ExternalLink,
  ListChecks,
  PencilLine,
  Tags,
  X,
  XCircle,
  Zap,
} from "lucide-react"
import Link from "next/link"
import { useParams, useRouter } from "next/navigation"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { CategoryBadge, EscalationBadge, StatusBadge } from "@/components/shared/badges"
import { ConfidenceMeter } from "@/components/shared/confidence-meter"
import { DataTable } from "@/components/shared/data-table"
import { EmptyState, PageHeader } from "@/components/shared/page"
import { AiReviewSection, isReviewActive, ReviewBatchDialog } from "@/components/admin/ai-review"
import { EscalationReasons, EvalSection } from "@/components/admin/batch-eval"
import { ChartCard, ChartCardSkeleton, TeamBars } from "@/components/admin/charts"
import {
  batchPercent,
  BatchStatusBadge,
  ConfirmDialog,
  isBatchActive,
  DatasetBadge,
  QueryError,
  StatCard,
  StatCardSkeleton,
} from "@/components/admin/common"
import { useSettings } from "@/components/admin/queries"
import { rememberSource, useSourceFilter } from "@/components/tickets/source-filter"
import { useTeams } from "@/lib/hooks"
import { api, ApiError, errorMessage } from "@/lib/api"
import { compact, dateTime, duration, ms, percent, seconds, timeAgo, usd } from "@/lib/format"
import { qk } from "@/lib/hooks"
import type { Batch, BatchTicket, BatchTicketFilter, Page } from "@/lib/types"
import { cn } from "@/lib/utils"

const PAGE_SIZE = 25

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [active])
  return now
}

function LiveProgress({ batch }: { batch: Batch }) {
  const active = isBatchActive(batch)
  const now = useNow(active)
  const pct = batchPercent(batch)
  const started = batch.started_at ? new Date(batch.started_at).getTime() : null
  const elapsed = batch.duration_s ?? (started ? Math.max(0, (now - started) / 1000) : null)
  const rate = elapsed && batch.processed ? batch.processed / elapsed : null
  const eta = active && rate ? (batch.total - batch.processed) / rate : null

  return (
    <Card className="gap-0 py-0">
      <CardContent className="space-y-3 p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <div className="flex items-baseline gap-2">
            <span className="text-3xl font-semibold tracking-tight tabular-nums">{pct}%</span>
            <span className="text-muted-foreground text-sm tabular-nums">
              {batch.processed.toLocaleString()} of {batch.total.toLocaleString()} tickets processed
            </span>
          </div>
          <div className="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums">
            {batch.status === "queued" ? <span>Waiting for a worker…</span> : null}
            {elapsed !== null ? <span>Elapsed {seconds(elapsed)}</span> : null}
            {rate ? <span>{rate >= 1 ? `${rate.toFixed(1)} tickets/s` : `${(60 * rate).toFixed(1)} tickets/min`}</span> : null}
            {eta !== null ? <span className="text-foreground font-medium">≈ {duration(eta)} left</span> : null}
            {batch.finished_at ? <span>Finished {dateTime(batch.finished_at)}</span> : null}
          </div>
        </div>
        <Progress
          value={pct}
          aria-label="Batch progress"
          className={cn(
            "h-2.5",
            batch.status === "completed" && "bg-success/20 [&>[data-slot=progress-indicator]]:bg-success",
            batch.status === "failed" && "bg-destructive/20 [&>[data-slot=progress-indicator]]:bg-destructive",
            active && "[&>[data-slot=progress-indicator]]:animate-pulse",
          )}
        />
        {batch.total > 0 ? (
          <div className="flex h-1.5 overflow-hidden rounded-full" aria-hidden>
            <div className="bg-success" style={{ width: `${(batch.routed / batch.total) * 100}%` }} />
            <div className="bg-warning" style={{ width: `${(batch.escalated / batch.total) * 100}%` }} />
            <div className="bg-destructive" style={{ width: `${(batch.failed / batch.total) * 100}%` }} />
          </div>
        ) : null}
        <div className="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <span className="inline-flex items-center gap-1.5">
            <span className="bg-success size-2 rounded-full" /> Routed
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="bg-warning size-2 rounded-full" /> Escalated
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="bg-destructive size-2 rounded-full" /> Failed
          </span>
        </div>
      </CardContent>
    </Card>
  )
}

function HumanCell({ t }: { t: BatchTicket }) {
  const fixed = t.final_category && t.category && t.final_category !== t.category
  return (
    <div className="space-y-1 text-xs whitespace-nowrap">
      {t.edit_ratio !== null ? (
        t.edit_ratio === 0 ? (
          <span className="text-success font-medium">Sent as is</span>
        ) : (
          <span className="text-warning-foreground dark:text-warning font-medium tabular-nums">Edited {percent(t.edit_ratio)}</span>
        )
      ) : (
        <StatusBadge status={t.status} />
      )}
      {t.approved_by_ai ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <div className="text-muted-foreground inline-flex items-center gap-1" tabIndex={0}>
              <Bot className="size-3" /> by {t.approved_by}
            </div>
          </TooltipTrigger>
          <TooltipContent className="max-w-72 whitespace-normal">{t.review_note || "No reason given"}</TooltipContent>
        </Tooltip>
      ) : t.approved_by ? (
        <div className="text-muted-foreground">by {t.approved_by}</div>
      ) : null}
      {fixed ? (
        <div className="text-muted-foreground flex items-center gap-1">
          label fixed <ArrowRight className="size-3" /> <CategoryBadge category={t.final_category} />
        </div>
      ) : null}
    </div>
  )
}

function ticketColumns(threshold: number | undefined, teamName: (key: string | null) => string): ColumnDef<BatchTicket, unknown>[] {
  return [
    {
      accessorKey: "text",
      header: "Message",
      cell: ({ row }) => (
        <div className="max-w-80 min-w-48">
          <span className="font-mono text-[11px] font-medium">{row.original.ref}</span>
          <p dir="auto" className="line-clamp-2 text-sm" title={row.original.text}>
            {row.original.text}
          </p>
        </div>
      ),
    },
    {
      id: "category",
      header: "Gold → model",
      cell: ({ row }) => {
        const t = row.original
        if (t.decision === null) return <span className="text-muted-foreground text-sm">Waiting…</span>
        return (
          <div className="flex flex-wrap items-center gap-1.5">
            <CategoryBadge category={t.gold_category} />
            <ArrowRight className="text-muted-foreground size-3.5 shrink-0" aria-label="model said" />
            <CategoryBadge category={t.category} />
            {t.correct === true ? (
              <Check className="text-success size-4" aria-label="Correct" />
            ) : t.correct === false ? (
              <X className="text-destructive size-4" aria-label="Wrong" />
            ) : null}
          </div>
        )
      },
    },
    {
      accessorKey: "confidence",
      header: "Confidence",
      cell: ({ row }) => <ConfidenceMeter value={row.original.confidence} threshold={threshold} />,
    },
    {
      id: "outcome",
      header: "Went to",
      cell: ({ row }) => {
        const t = row.original
        if (t.error)
          return (
            <span className="text-destructive line-clamp-2 max-w-48 text-xs" title={t.error}>
              {t.error}
            </span>
          )
        if (t.decision === "escalated") return <EscalationBadge reason={t.escalation_reason} />
        if (t.decision === "routed") return <span className="text-sm whitespace-nowrap">{teamName(t.team_key)}</span>
        return <span className="text-muted-foreground">—</span>
      },
    },
    {
      id: "gold_escalate",
      header: "Should escalate",
      cell: ({ row }) =>
        row.original.gold_escalate === null ? (
          <span className="text-muted-foreground">—</span>
        ) : (
          <span className="text-sm">{row.original.gold_escalate ? "Yes" : "No"}</span>
        ),
    },
    { id: "human", header: "People", cell: ({ row }) => <HumanCell t={row.original} /> },
    {
      id: "speed",
      header: "Latency · cost",
      cell: ({ row }) => (
        <div className="text-xs whitespace-nowrap tabular-nums">
          <div>{ms(row.original.latency_ms)}</div>
          <div className="text-muted-foreground">{row.original.cost_usd === null ? "—" : usd(row.original.cost_usd)}</div>
        </div>
      ),
    },
  ]
}

const TICKET_FILTERS: { value: BatchTicketFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "open", label: "Still open" },
  { value: "edited", label: "Edited" },
  { value: "wrong", label: "Wrong category" },
  { value: "escalated", label: "Escalated" },
  { value: "failed", label: "Failed" },
]

function DetailSkeleton() {
  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-7 w-64" />
        <Skeleton className="h-4 w-80" />
      </div>
      <Skeleton className="h-36 rounded-xl" />
      <div className="grid gap-4 sm:grid-cols-3 xl:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <StatCardSkeleton key={i} />
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCardSkeleton height={200} />
        <ChartCardSkeleton height={200} />
      </div>
    </div>
  )
}

export default function BatchDetailPage() {
  const { id } = useParams<{ id: string }>()
  const qc = useQueryClient()
  const [page, setPage] = useState(1)
  const [filter, setFilter] = useState<BatchTicketFilter>("all")
  const router = useRouter()
  const settings = useSettings()
  const { data: teams } = useTeams()

  const batchQ = useQuery({
    queryKey: qk.batch(id),
    queryFn: () => api.get<Batch>(`/batches/${id}`),
    refetchInterval: (q) => (q.state.data && !isBatchActive(q.state.data) && !isReviewActive(q.state.data) ? false : 2_000),
  })
  const batch = batchQ.data
  const active = isBatchActive(batch)
  const reviewing = isReviewActive(batch)
  const busy = active || reviewing
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [source, setSource] = useSourceFilter()

  const remove = useMutation({
    mutationFn: () => api.delete(`/batches/${id}`),
    onSuccess: () => {
      toast.success("Batch deleted", { description: batch?.name })
      if (source === `batch:${id}`) setSource("all")
      qc.invalidateQueries({ queryKey: qk.batches })
      qc.invalidateQueries({ queryKey: qk.overview })
      qc.invalidateQueries({ queryKey: ["tickets"] })
      qc.invalidateQueries({ queryKey: ["batch-names"] })
      router.push("/app/admin/batches")
    },
    onError: (err) => toast.error("Couldn't delete the batch", { description: errorMessage(err) }),
  })

  const itemsQ = useQuery({
    queryKey: qk.batchItems(id, { page, filter }),
    queryFn: () => api.get<Page<BatchTicket>>(`/batches/${id}/tickets`, { page, page_size: PAGE_SIZE, filter }),
    placeholderData: keepPreviousData,
    enabled: Boolean(batch),
    // keep following the queues: people keep approving batch tickets after the model run ends
    refetchInterval: busy ? 4_000 : 30_000,
  })

  // When a run finishes, refresh everything that depends on its results.
  const prevActive = useRef(busy)
  useEffect(() => {
    if (prevActive.current && batch && !busy) {
      qc.invalidateQueries({ queryKey: qk.batches })
      qc.invalidateQueries({ queryKey: qk.overview })
      qc.invalidateQueries({ queryKey: qk.batch(id) })
    }
    prevActive.current = busy
  }, [busy, batch, id, qc])

  if (batchQ.isLoading) return <DetailSkeleton />

  if (batchQ.isError || !batch) {
    const notFound = batchQ.error instanceof ApiError && batchQ.error.status === 404
    return notFound ? (
      <EmptyState
        icon={SearchX}
        title="Batch not found"
        description={`There is no batch #${id}. It may have been removed.`}
        action={
          <Button variant="outline" asChild>
            <Link href="/app/admin/batches">
              <ArrowLeft className="size-4" /> All batches
            </Link>
          </Button>
        }
      />
    ) : (
      <QueryError error={batchQ.error} onRetry={() => batchQ.refetch()} title="Couldn't load this batch" />
    )
  }

  const threshold = settings.data?.confidence_threshold
  const ofProcessed = (n: number) => (batch.processed ? `${percent(n / batch.processed, 1)} of processed` : "—")
  const teamName = (key: string | null) => teams?.find((t) => t.key === key)?.name ?? key ?? "—"
  const done = batch.processed - batch.failed
  const costHelper = batch.provider === null
    ? "The model of this batch was removed"
    : batch.is_free
    ? "Local model: no per-token cost"
    : batch.est_cost_usd !== null
      ? `Estimated ${usd(batch.est_cost_usd)} before the run`
      : "Set the model's prices to see the cost"

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Button variant="ghost" size="sm" className="text-muted-foreground -ml-2" asChild>
          <Link href="/app/admin/batches">
            <ArrowLeft className="size-4" /> All batches
          </Link>
        </Button>
        <PageHeader
          title={
            <span className="flex flex-wrap items-center gap-2">
              <span className="break-all">{batch.name}</span>
              <BatchStatusBadge status={batch.status} />
              <DatasetBadge dataset={batch.dataset} />
            </span>
          }
          description={
            <>
              Batch #{batch.id} · model <span className="text-foreground font-medium">{batch.model_name}</span> · started by{" "}
              {batch.created_by_name} {timeAgo(batch.created_at)}. Its tickets are in the real queues, tagged Batch #{batch.id}.
            </>
          }
          actions={
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                onClick={() => {
                  rememberSource(`batch:${batch.id}`)
                  router.push("/app/tickets")
                }}
              >
                <ExternalLink className="size-4" /> Open in tickets
              </Button>
              <ReviewBatchDialog batch={batch} />
              <Button
                variant="outline"
                className="text-destructive hover:text-destructive"
                disabled={busy}
                title={busy ? "Wait for the run to finish before deleting" : undefined}
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 className="size-4" /> Delete
              </Button>
            </div>
          }
        />
      </div>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete ${batch.name}?`}
        description={
          <p>
            The batch and its {batch.total.toLocaleString()} test tickets are removed from every queue, with their triages, replies
            and review history. Its numbers leave the dashboard and the model comparison. Real customer tickets are not touched. This
            can&apos;t be undone.
          </p>
        }
        confirmLabel="Delete batch"
        icon={Trash2}
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
      />

      {batch.error ? (
        <Alert variant="destructive">
          <CircleAlert />
          <AlertTitle>{batch.status === "failed" ? "The batch failed" : "The model failed on some tickets"}</AlertTitle>
          <AlertDescription>
            <p className="font-mono text-xs break-words whitespace-pre-wrap">{batch.error}</p>
          </AlertDescription>
        </Alert>
      ) : null}

      <LiveProgress batch={batch} />

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard icon={Route} label="Routed to teams" tone="success" value={batch.routed.toLocaleString()} helper={ofProcessed(batch.routed)} info="Passed every check and went straight to a team queue." />
        <StatCard icon={AlertTriangle} label="Escalated to agents" tone="warning" value={batch.escalated.toLocaleString()} helper={ofProcessed(batch.escalated)} info="Failed at least one check and went to the agents' review queue." />
        <StatCard
          icon={XCircle}
          label="Model failures"
          tone={batch.failed ? "destructive" : "default"}
          value={batch.failed.toLocaleString()}
          valueClassName={batch.failed ? "text-destructive" : undefined}
          helper={batch.failed ? "No usable answer after retries" : "Every call returned an answer"}
          info="The call errored (server down, timeout, refusal) or the output was invalid after the configured retries. In live use the next model in the order would run."
        />
        <StatCard icon={Gauge} label="Avg confidence" tone="info" value={percent(batch.avg_confidence, 1)} helper={threshold !== undefined ? `Threshold ${threshold.toFixed(2)}` : undefined} info="Mean category-token probability. Empty when the model gives no logprobs." />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          icon={CircleDollarSign}
          label="Cost"
          tone={batch.is_free ? "success" : "primary"}
          value={batch.is_free ? "Free" : batch.cost_usd !== null ? usd(batch.cost_usd) : active ? "…" : "—"}
          helper={costHelper}
          info="Token usage reported by the API × the model's price per 1M tokens. Local (vLLM) models cost nothing per token."
        />
        <StatCard
          icon={Coins}
          label="Cost per 1,000 tickets"
          tone="default"
          value={batch.is_free ? "Free" : batch.cost_usd !== null && done > 0 ? usd((batch.cost_usd / done) * 1000) : "—"}
          helper={batch.tokens_in !== null ? `${compact(batch.tokens_in)} input · ${compact(batch.tokens_out)} output tokens` : undefined}
          info="What live traffic would cost with this model, from this batch's average per answered ticket."
        />
        <StatCard
          icon={Zap}
          label="Latency"
          tone="info"
          value={ms(batch.latency_p50_ms)}
          helper={batch.latency_p95_ms !== null ? `p50 · p95 ${ms(batch.latency_p95_ms)}` : "Median per ticket"}
          info="Time for one ticket, including retries. p95: 95% of tickets were faster than this."
        />
        <StatCard
          icon={Timer}
          label="Duration"
          tone="default"
          value={seconds(batch.duration_s)}
          helper={`${batch.total.toLocaleString()} tickets${active ? " · still running" : ""}`}
          info="Wall-clock time of the whole batch, with the configured batch concurrency."
        />
      </div>

      <section className="space-y-3" aria-labelledby="human-review">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 id="human-review" className="text-lg font-semibold tracking-tight">
              Human review
            </h2>
            <p className="text-muted-foreground text-sm">
              How much agents and team members changed this model&apos;s work while finishing the batch in the queues. Replies the
              AI team member approved are counted below, not here.
            </p>
          </div>
          <span className="text-muted-foreground text-sm tabular-nums">
            {batch.human.handled.toLocaleString()} of {batch.human.tickets.toLocaleString()} done
          </span>
        </div>
        <Progress value={batch.human.tickets ? (batch.human.handled / batch.human.tickets) * 100 : 0} aria-label="Reviewed by people" className="h-2" />
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard
            icon={PencilLine}
            label="Avg edit per reply"
            tone="primary"
            value={percent(batch.human.avg_edit_ratio, 1)}
            helper={batch.human.replies ? `${batch.human.replies.toLocaleString()} replies approved` : "No reply approved yet"}
            info="How much of the AI draft people changed before sending: 0% = sent as is, 100% = rewritten. Lower is better; compare it across models."
          />
          <StatCard
            icon={Check}
            label="Sent as is"
            tone="success"
            value={percent(batch.human.unedited_rate, 1)}
            helper="Replies approved without any change"
          />
          <StatCard
            icon={Tags}
            label="Label fixes"
            tone="warning"
            value={percent(batch.human.relabel_rate, 1)}
            helper="Replied tickets whose category, priority or fields were corrected"
          />
          <StatCard
            icon={ListChecks}
            label="Handling time"
            tone="default"
            value={duration(batch.human.median_handle_s)}
            helper={`${batch.human.open.toLocaleString()} still open in the queues`}
            info="Median time from the AI triage to the approved reply."
          />
        </div>
      </section>

      <AiReviewSection batch={batch} />

      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard title="Routed per team" description="Team queues the tickets that passed every check went to">
          <TeamBars byTeam={batch.per_team} emptyText={batch.processed ? "Nothing was routed" : "Nothing processed yet"} />
        </ChartCard>
        <ChartCard title="Escalation reasons" description="First failing check for each escalated ticket">
          <EscalationReasons batch={batch} />
        </ChartCard>
      </div>

      {batch.eval ? <EvalSection ev={batch.eval} /> : null}

      <section className="space-y-3" aria-labelledby="batch-items">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="batch-items" className="text-lg font-semibold tracking-tight">
              Results per ticket
            </h2>
            <p className="text-muted-foreground text-sm">The gold label, the model&apos;s answer, where the ticket went and what people did. Open a row to work on it.</p>
          </div>
          <Tabs
            value={filter}
            onValueChange={(v) => {
              setFilter(v as BatchTicketFilter)
              setPage(1)
            }}
          >
            <TabsList>
              {TICKET_FILTERS.map((f) => (
                <TabsTrigger key={f.value} value={f.value}>
                  {f.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </div>
        {itemsQ.isError ? (
          <QueryError error={itemsQ.error} onRetry={() => itemsQ.refetch()} title="Couldn't load the results" />
        ) : (
          <DataTable
            columns={ticketColumns(threshold, teamName)}
            onRowClick={(t) => router.push(`/app/tickets/${t.id}`)}
            data={itemsQ.data?.items}
            loading={itemsQ.isLoading}
            empty={{
              icon: Inbox,
              title: filter === "all" ? "No tickets in this batch" : filter === "open" ? "Every ticket is done" : "Nothing here",
              description: active ? "Results appear here as the batch runs." : filter === "wrong" ? "The model got every category right." : undefined,
            }}
            pagination={itemsQ.data ? { page, pageSize: PAGE_SIZE, total: itemsQ.data.total, onPageChange: setPage } : undefined}
          />
        )}
      </section>
    </div>
  )
}
