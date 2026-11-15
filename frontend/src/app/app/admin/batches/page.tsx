"use client"

import type { ColumnDef } from "@tanstack/react-table"
import { AlertTriangle, CheckCircle2, Plus, Route, Workflow, XCircle } from "lucide-react"
import { useRouter } from "next/navigation"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { DataTable } from "@/components/shared/data-table"
import { PageHeader } from "@/components/shared/page"
import { AiReviewCell } from "@/components/admin/ai-review"
import { NewBatchDialog } from "@/components/admin/batch-dialogs"
import { BatchProgress, BatchStatusBadge, DatasetBadge, isBatchActive, QueryError } from "@/components/admin/common"
import { ChartCard } from "@/components/admin/charts"
import { ModelCompareTable } from "@/components/admin/model-compare"
import { useBatches, useOverview } from "@/components/admin/queries"
import { Skeleton } from "@/components/ui/skeleton"
import { dateTime, percent, timeAgo, usd } from "@/lib/format"
import type { Batch } from "@/lib/types"

function Count({ icon: Icon, value, label, className }: { icon: React.ElementType; value: number; label: string; className: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={`inline-flex items-center gap-1 text-sm tabular-nums ${value ? className : "text-muted-foreground/60"}`}>
          <Icon className="size-3.5" aria-hidden />
          {value.toLocaleString()}
          <span className="sr-only">{label}</span>
        </span>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}

const columns: ColumnDef<Batch, unknown>[] = [
  {
    accessorKey: "name",
    header: "Batch",
    cell: ({ row }) => (
      <div className="max-w-56 min-w-36">
        <div className="truncate font-medium" title={row.original.name}>
          {row.original.name}
        </div>
        <div className="text-muted-foreground truncate text-xs">
          #{row.original.id} · {row.original.model_name}
        </div>
      </div>
    ),
  },
  { accessorKey: "dataset", header: "Data", cell: ({ row }) => <DatasetBadge dataset={row.original.dataset} /> },
  {
    accessorKey: "status",
    header: "Status",
    cell: ({ row }) => (
      <div className="space-y-1">
        <BatchStatusBadge status={row.original.status} />
        {row.original.error ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <p className="text-destructive max-w-40 truncate text-xs">{row.original.error}</p>
            </TooltipTrigger>
            <TooltipContent className="max-w-80">{row.original.error}</TooltipContent>
          </Tooltip>
        ) : null}
      </div>
    ),
  },
  { id: "progress", header: "Progress", cell: ({ row }) => <BatchProgress batch={row.original} /> },
  {
    id: "results",
    header: "Results",
    cell: ({ row }) => (
      <div className="flex items-center gap-3">
        <Count icon={Route} value={row.original.routed} label="Routed to a team" className="text-success" />
        <Count icon={AlertTriangle} value={row.original.escalated} label="Escalated to a human" className="text-warning-foreground dark:text-warning" />
        <Count icon={XCircle} value={row.original.failed} label="Failed (model error)" className="text-destructive" />
      </div>
    ),
  },
  {
    id: "accuracy",
    header: "Accuracy",
    cell: ({ row }) => {
      const ev = row.original.eval
      return ev ? (
        <div className="tabular-nums">
          <div className="font-medium">{percent(ev.category_accuracy, 1)}</div>
          <div className="text-muted-foreground text-xs">F1 {ev.macro_f1.toFixed(2)}</div>
        </div>
      ) : (
        <span className="text-muted-foreground">—</span>
      )
    },
  },
  {
    id: "review",
    header: "Reviewed",
    cell: ({ row }) => {
      const h = row.original.human
      return (
        <div className="tabular-nums">
          <div className="font-medium">
            {h.handled.toLocaleString()} / {h.tickets.toLocaleString()}
          </div>
          <div className="text-muted-foreground text-xs">avg edit {percent(h.avg_edit_ratio)}</div>
        </div>
      )
    },
  },
  { id: "ai_review", header: "AI edits", cell: ({ row }) => <AiReviewCell batch={row.original} /> },
  {
    id: "cost",
    header: "Cost",
    cell: ({ row }) => {
      const b = row.original
      if (b.is_free) return <span className="text-success text-sm">Free</span>
      return (
        <div className="tabular-nums">
          <div className="font-medium">{b.cost_usd !== null ? usd(b.cost_usd) : "—"}</div>
          {b.est_cost_usd !== null ? <div className="text-muted-foreground text-xs">est. {usd(b.est_cost_usd)}</div> : null}
        </div>
      )
    },
  },
  {
    accessorKey: "created_by_name",
    header: "Created by",
    cell: ({ row }) => <span className="text-sm">{row.original.created_by_name}</span>,
  },
  {
    accessorKey: "created_at",
    header: "Created",
    cell: ({ row }) => (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="text-muted-foreground text-sm whitespace-nowrap">{timeAgo(row.original.created_at)}</span>
        </TooltipTrigger>
        <TooltipContent>{dateTime(row.original.created_at)}</TooltipContent>
      </Tooltip>
    ),
  },
]

export default function BatchesPage() {
  const router = useRouter()
  const batches = useBatches()
  const allBatches = useOverview("batch")
  const active = batches.data?.filter(isBatchActive).length ?? 0
  const completed = batches.data?.filter((b) => b.status === "completed").length ?? 0

  return (
    <div className="space-y-6">
      <PageHeader
        title="Batches"
        description={
          batches.data?.length ? (
            <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
              <span>One model on the test split. Its tickets go into the real queues (tagged with the batch) so people can finish them.</span>
              {active ? (
                <span className="text-primary inline-flex items-center gap-1 font-medium">
                  <span className="bg-primary size-1.5 animate-pulse rounded-full" /> {active} running
                </span>
              ) : (
                <span className="inline-flex items-center gap-1">
                  <CheckCircle2 className="text-success size-3.5" /> {completed} completed
                </span>
              )}
            </span>
          ) : (
            "One model on the test split. Its tickets go into the real queues (tagged with the batch) so people can finish them."
          )
        }
        actions={
          <NewBatchDialog
            trigger={
              <Button>
                <Plus className="size-4" /> New batch
              </Button>
            }
          />
        }
      />

      <ChartCard
        title="Compare models across all batches"
        description="Accuracy is on each batch's page; here: how much people had to edit each model's drafts"
      >
        {allBatches.data ? <ModelCompareTable rows={allBatches.data.models} /> : <Skeleton className="h-32 w-full" />}
      </ChartCard>

      {batches.isError ? (
        <QueryError error={batches.error} onRetry={() => batches.refetch()} title="Couldn't load batches" />
      ) : (
        <DataTable
          columns={columns}
          data={batches.data}
          loading={batches.isLoading}
          onRowClick={(b) => router.push(`/app/admin/batches/${b.id}`)}
          empty={{
            icon: Workflow,
            title: "No batches yet",
            description: "Pick a model and run it over the test split to compare models on gold labels, speed and cost.",
            action: (
              <NewBatchDialog
                trigger={
                  <Button size="sm">
                    <Plus className="size-4" /> New batch
                  </Button>
                }
              />
            ),
          }}
        />
      )}
    </div>
  )
}
