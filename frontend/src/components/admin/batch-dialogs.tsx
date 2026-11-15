"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Bot, CircleDollarSign, Database, Loader2, Play } from "lucide-react"
import { useRouter } from "next/navigation"
import { useId, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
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
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { LoadingButton } from "@/components/admin/common"
import { ModelSelect, ModelWarning, useModelChoice } from "@/components/admin/model-select"
import { api, errorMessage } from "@/lib/api"
import { compact, usd } from "@/lib/format"
import { qk } from "@/lib/hooks"
import type { Batch, BatchEstimate } from "@/lib/types"

/**
 * New batch: one model over the dataset's locked test split (no live fallback order). Its tickets go into the
 * real queues, tagged with the batch, so people finish them and their edits can be compared across models.
 */
export function NewBatchDialog({ trigger }: { trigger: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New batch</DialogTitle>
          <DialogDescription>
            Run one model over the test split. Each row becomes a ticket in the real queues, tagged with this batch, so agents and
            team members can finish it. Nothing is sent to anyone; filter by the batch to keep it apart.
          </DialogDescription>
        </DialogHeader>
        <NewBatchForm onDone={() => setOpen(false)} />
      </DialogContent>
    </Dialog>
  )
}

function NewBatchForm({ onDone }: { onDone: () => void }) {
  const ids = useId()
  const qc = useQueryClient()
  const router = useRouter()
  const choice = useModelChoice()
  const reviewer = useModelChoice()
  const [withReviewer, setWithReviewer] = useState(false)
  const [name, setName] = useState("")

  const estimate = useQuery({
    queryKey: qk.batchEstimate(choice.value),
    queryFn: () => api.get<BatchEstimate>(`/batches/estimate?model_config_id=${choice.value}`),
    enabled: choice.value !== null,
    staleTime: 60_000,
  })

  const create = useMutation({
    mutationFn: () =>
      api.post<Batch>("/batches", {
        name: name.trim() || undefined,
        model_config_id: choice.value,
        reviewer_model_config_id: withReviewer ? reviewer.value : undefined,
      }),
    onSuccess: (batch) => {
      qc.invalidateQueries({ queryKey: qk.batches })
      qc.invalidateQueries({ queryKey: qk.overview })
      toast.success("Batch started", {
        description: `${batch.name} · ${batch.total.toLocaleString()} tickets`,
        action: { label: "View", onClick: () => router.push(`/app/admin/batches/${batch.id}`) },
      })
      onDone()
    },
    onError: (err) => toast.error("Couldn't start the batch", { description: errorMessage(err) }),
  })

  const canSubmit = choice.value !== null && !create.isPending && !estimate.isError && (!withReviewer || reviewer.value !== null)

  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault()
        if (canSubmit) create.mutate()
      }}
    >
      <div className="grid gap-2">
        <Label htmlFor={`${ids}-model`}>Model</Label>
        <ModelSelect id={`${ids}-model`} models={choice.models} value={choice.value} onChange={choice.setValue} isLoading={choice.isLoading} />
        <ModelWarning model={choice.selected} liveTickets={false} />
      </div>

      <div className="grid gap-3 rounded-lg border p-3">
        <div className="flex items-start gap-3">
          <Database className="text-muted-foreground mt-0.5 size-4 shrink-0" />
          <div className="text-sm">
            <p className="font-medium">
              Test split{estimate.data ? ` · ${estimate.data.items.toLocaleString()} tickets` : ""}
            </p>
            <p className="text-muted-foreground text-xs">
              The locked test split of the dataset (<code className="font-mono">backend/app/seed_data/test.jsonl</code>,
              shipped with the app and checked against its checksum), with gold labels for scoring.
            </p>
          </div>
        </div>
        <div className="flex items-start gap-3">
          <CircleDollarSign className="text-muted-foreground mt-0.5 size-4 shrink-0" />
          <div className="text-sm">
            {choice.value === null ? (
              <p className="text-muted-foreground">Pick a model to see the cost.</p>
            ) : estimate.isLoading ? (
              <p className="text-muted-foreground inline-flex items-center gap-1.5">
                <Loader2 className="size-3.5 animate-spin" /> Estimating…
              </p>
            ) : estimate.isError ? (
              <p className="text-destructive">{errorMessage(estimate.error)}</p>
            ) : estimate.data ? (
              <EstimateText e={estimate.data} />
            ) : null}
          </div>
        </div>
      </div>

      <div className="grid gap-3 rounded-lg border p-3">
        <div className="flex items-start gap-3">
          <Bot className="text-muted-foreground mt-0.5 size-4 shrink-0" />
          <div className="grid flex-1 gap-1 text-sm">
            <Label htmlFor={`${ids}-ai`} className="font-medium">
              AI team member reviews the routed tickets
            </Label>
            <p className="text-muted-foreground text-xs">
              Instead of the people in the teams, a model reviews each routed ticket: it sends the draft as it is or edits it, and
              approves. The batch then shows how many drafts needed an edit. Escalated tickets still go to the agents.
            </p>
          </div>
          <Switch id={`${ids}-ai`} checked={withReviewer} onCheckedChange={setWithReviewer} />
        </div>
        {withReviewer ? (
          <div className="grid gap-2">
            <Label htmlFor={`${ids}-reviewer`}>Reviewer model</Label>
            <ModelSelect
              id={`${ids}-reviewer`}
              models={reviewer.models}
              value={reviewer.value}
              onChange={reviewer.setValue}
              isLoading={reviewer.isLoading}
            />
            <ModelWarning model={reviewer.selected} liveTickets={false} />
          </div>
        ) : null}
      </div>

      <div className="grid gap-2">
        <Label htmlFor={`${ids}-name`}>
          Name <span className="text-muted-foreground font-normal">(optional)</span>
        </Label>
        <Input id={`${ids}-name`} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. LoRA round 2" maxLength={120} />
      </div>

      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <LoadingButton type="submit" loading={create.isPending} disabled={!canSubmit} icon={Play}>
          Start batch
        </LoadingButton>
      </DialogFooter>
    </form>
  )
}

function EstimateText({ e }: { e: BatchEstimate }) {
  if (e.is_free) {
    return (
      <>
        <p className="text-success font-medium">Free: local model</p>
        <p className="text-muted-foreground text-xs">Runs on your own server; no per-token cost.</p>
      </>
    )
  }
  const tokens = `~${compact(e.tokens_in_per_item * e.items)} input + ~${compact(e.tokens_out_per_item * e.items)} output tokens`
  return (
    <>
      <p className="font-medium">
        {e.est_cost_usd === null ? "Cost unknown" : `About ${usd(e.est_cost_usd)}`}{" "}
        <span className="text-muted-foreground font-normal">estimated</span>
      </p>
      <p className="text-muted-foreground text-xs">
        {tokens}
        {e.price_in_per_mtok !== null && e.price_out_per_mtok !== null
          ? ` at $${e.price_in_per_mtok} / $${e.price_out_per_mtok} per 1M tokens`
          : ". Set the model's prices to estimate the cost"}
        . {e.basis === "history" ? "Based on this model's past calls." : "Rough guess from text length; the real cost is shown after the run."}
      </p>
    </>
  )
}
