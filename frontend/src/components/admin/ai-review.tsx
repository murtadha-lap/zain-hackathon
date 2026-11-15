"use client"

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Bot, Check, CircleAlert, CircleDollarSign, Loader2, PencilLine, Ruler } from "lucide-react"
import { useId, useState } from "react"
import { toast } from "sonner"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Progress } from "@/components/ui/progress"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { isBatchActive, LoadingButton, StatCard } from "@/components/admin/common"
import { ModelSelect, ModelWarning, useModelChoice } from "@/components/admin/model-select"
import { api, errorMessage } from "@/lib/api"
import { compact, percent, usd } from "@/lib/format"
import { qk } from "@/lib/hooks"
import type { AiReview, Batch } from "@/lib/types"
import { cn } from "@/lib/utils"

export function isReviewActive(b: { ai_review: Pick<AiReview, "status"> } | undefined | null) {
  return b?.ai_review.status === "queued" || b?.ai_review.status === "running"
}

const STATUS_LABEL: Record<NonNullable<AiReview["status"]>, string> = {
  queued: "Waiting for the batch",
  running: "Reviewing",
  completed: "Done",
  failed: "Failed",
}

/** Hand the open routed tickets of a finished batch to the AI team member. */
export function ReviewBatchDialog({ batch }: { batch: Batch }) {
  const ids = useId()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const choice = useModelChoice()
  const busy = isBatchActive(batch) || isReviewActive(batch)

  const start = useMutation({
    mutationFn: () => api.post<Batch>(`/batches/${batch.id}/review`, { model_config_id: choice.value }),
    onSuccess: (b) => {
      qc.setQueryData(qk.batch(String(batch.id)), b)
      qc.invalidateQueries({ queryKey: qk.batch(String(batch.id)) })
      qc.invalidateQueries({ queryKey: qk.batches })
      qc.invalidateQueries({ queryKey: ["tickets"] })
      toast.success("The AI team member is reviewing", {
        description: `${b.ai_review.total.toLocaleString()} routed tickets with ${b.ai_review.model_name}`,
      })
      setOpen(false)
    },
    onError: (err) => toast.error("Couldn't start the review", { description: errorMessage(err) }),
  })

  const trigger = (
    <Button variant="outline" disabled={busy}>
      <Bot className="size-4" /> Review with AI
    </Button>
  )

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      {busy ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span tabIndex={0}>{trigger}</span>
          </TooltipTrigger>
          <TooltipContent>
            {isBatchActive(batch) ? "Wait for the batch to finish" : "The AI team member is already reviewing this batch"}
          </TooltipContent>
        </Tooltip>
      ) : (
        <DialogTrigger asChild>{trigger}</DialogTrigger>
      )}
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Review with the AI team member</DialogTitle>
          <DialogDescription>
            A model works the open routed tickets of this batch like a team member: it reads the customer&apos;s message and the
            draft, sends the draft as it is or corrects it, and approves. The batch then shows how many of {batch.model_name}
            &apos;s drafts needed an edit.
          </DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-5"
          onSubmit={(e) => {
            e.preventDefault()
            if (choice.value !== null) start.mutate()
          }}
        >
          <div className="grid gap-2">
            <Label htmlFor={`${ids}-reviewer`}>Reviewer model</Label>
            <ModelSelect
              id={`${ids}-reviewer`}
              models={choice.models}
              value={choice.value}
              onChange={choice.setValue}
              isLoading={choice.isLoading}
            />
            <ModelWarning model={choice.selected} liveTickets={false} />
          </div>
          <p className="text-muted-foreground text-sm">
            Routed tickets that team members still hold are taken from them. Only this batch&apos;s test tickets are reviewed;
            the AI team member never answers a real customer.
          </p>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <LoadingButton type="submit" loading={start.isPending} disabled={choice.value === null} icon={Bot}>
              Start review
            </LoadingButton>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** The AI team member on one batch: progress, and how many drafts it had to edit. */
export function AiReviewSection({ batch }: { batch: Batch }) {
  const r = batch.ai_review
  const running = isReviewActive(batch)
  const pct = r.total ? Math.round((r.done / r.total) * 100) : 0
  const edits = [
    { label: "Small", hint: "under 15% changed", value: r.small_edits, className: "bg-chart-2" },
    { label: "Medium", hint: "15–50% changed", value: r.medium_edits, className: "bg-warning" },
    { label: "Large", hint: "50% or more: mostly rewritten", value: r.large_edits, className: "bg-destructive" },
  ]

  return (
    <section className="space-y-3" aria-labelledby="ai-review">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 id="ai-review" className="inline-flex items-center gap-2 text-lg font-semibold tracking-tight">
            <Bot className="size-5" /> AI team member
            {r.status ? (
              <Badge variant="outline" className="font-normal">
                {running ? <Loader2 className="size-3 animate-spin" /> : null}
                {STATUS_LABEL[r.status]}
              </Badge>
            ) : null}
          </h2>
          <p className="text-muted-foreground text-sm">
            {r.status
              ? `${r.model_name ?? "A model"} reviewed the routed tickets like a team member: how many of ${batch.model_name}'s drafts it had to edit, and how much.`
              : "No AI review yet. Use “Review with AI” to let a model work the routed tickets and count how many drafts need an edit."}
          </p>
        </div>
        {r.status ? (
          <span className="text-muted-foreground text-sm tabular-nums">
            {r.done.toLocaleString()} of {r.total.toLocaleString()} reviewed
          </span>
        ) : null}
      </div>

      {r.status ? (
        <>
          <Progress
            value={pct}
            aria-label="AI review progress"
            className={cn("h-2", running && "[&>[data-slot=progress-indicator]]:animate-pulse")}
          />
          {r.error ? (
            <Alert variant="destructive">
              <CircleAlert />
              <AlertTitle>
                {r.failed.toLocaleString()} ticket{r.failed === 1 ? "" : "s"} could not be reviewed and went to the team
              </AlertTitle>
              <AlertDescription>
                <p className="font-mono text-xs break-words whitespace-pre-wrap">{r.error}</p>
              </AlertDescription>
            </Alert>
          ) : null}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              icon={PencilLine}
              label="Drafts that needed an edit"
              tone="warning"
              value={r.reviewed ? `${r.edited.toLocaleString()} / ${r.reviewed.toLocaleString()}` : "—"}
              helper={r.edit_rate !== null ? `${percent(r.edit_rate, 1)} of the reviewed replies` : "Nothing reviewed yet"}
              info="Replies the AI team member changed before approving. Compare this across batches to see which model's drafts need the least work."
            />
            <StatCard
              icon={Check}
              label="Sent as is"
              tone="success"
              value={r.reviewed ? r.sent_as_is.toLocaleString() : "—"}
              helper={r.edit_rate !== null ? `${percent(1 - r.edit_rate, 1)} of the reviewed replies` : undefined}
            />
            <StatCard
              icon={Ruler}
              label="Avg edit size"
              tone="primary"
              value={percent(r.avg_edit_ratio_edited, 1)}
              helper={r.avg_edit_ratio !== null ? `${percent(r.avg_edit_ratio, 1)} over every reviewed reply` : undefined}
              info="How much of the draft changed, among the edited replies: 0% = nothing, 100% = rewritten."
            >
              {r.edited ? (
                <div className="space-y-1.5">
                  <div className="flex h-1.5 overflow-hidden rounded-full" aria-hidden>
                    {edits.map((e) => (
                      <div key={e.label} className={e.className} style={{ width: `${(e.value / r.edited) * 100}%` }} />
                    ))}
                  </div>
                  <div className="text-muted-foreground flex flex-wrap gap-x-3 text-xs tabular-nums">
                    {edits.map((e) => (
                      <Tooltip key={e.label}>
                        <TooltipTrigger asChild>
                          <span className="inline-flex items-center gap-1" tabIndex={0}>
                            <span className={cn("size-2 rounded-full", e.className)} /> {e.label} {e.value}
                          </span>
                        </TooltipTrigger>
                        <TooltipContent>{e.hint}</TooltipContent>
                      </Tooltip>
                    ))}
                  </div>
                </div>
              ) : null}
            </StatCard>
            <StatCard
              icon={CircleDollarSign}
              label="Review cost"
              tone="default"
              value={r.cost_usd !== null ? usd(r.cost_usd) : running ? "…" : "—"}
              helper={r.tokens_in !== null ? `${compact(r.tokens_in)} input · ${compact(r.tokens_out)} output tokens` : undefined}
              info="Tokens the reviewer model used × its price per 1M tokens. Local models cost nothing per token."
            />
          </div>
        </>
      ) : (
        <Card className="gap-0 border-dashed py-0">
          <CardContent className="text-muted-foreground flex items-center gap-3 p-5 text-sm">
            <Bot className="size-5 shrink-0" />
            Routed tickets of this batch are with the team members. The AI team member can take the open ones and review them.
          </CardContent>
        </Card>
      )}
    </section>
  )
}

/** Batches list: how many drafts the AI team member edited. */
export function AiReviewCell({ batch }: { batch: Batch }) {
  const r = batch.ai_review
  if (!r.status) return <span className="text-muted-foreground">—</span>
  if (isReviewActive(batch) && !r.reviewed) {
    return (
      <span className="text-muted-foreground inline-flex items-center gap-1.5 text-xs">
        <Loader2 className="size-3 animate-spin" /> {STATUS_LABEL[r.status]}
      </span>
    )
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="tabular-nums" tabIndex={0}>
          <div className="font-medium">
            {r.edited.toLocaleString()} / {r.reviewed.toLocaleString()} edited
          </div>
          <div className="text-muted-foreground text-xs">
            {percent(r.edit_rate)} · avg size {percent(r.avg_edit_ratio_edited)}
          </div>
        </div>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">
        Reviewed by {r.model_name}: {r.sent_as_is} sent as is, {r.edited} edited ({r.small_edits} small, {r.medium_edits} medium,{" "}
        {r.large_edits} large).
      </TooltipContent>
    </Tooltip>
  )
}
