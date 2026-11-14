"use client"

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { ArrowDown, ArrowUp, ListOrdered, Plus, X } from "lucide-react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { ProviderIcon } from "@/components/admin/model-select"
import { api, errorMessage } from "@/lib/api"
import { qk } from "@/lib/hooks"
import type { ModelConfig, Settings } from "@/lib/types"
import { cn } from "@/lib/utils"

/** Models in the live fallback order, first to last. */
export function liveOrder(models: ModelConfig[]) {
  return models
    .filter((m) => m.enabled && m.live_priority !== null)
    .sort((a, b) => (a.live_priority ?? 0) - (b.live_priority ?? 0) || a.id - b.id)
}

/**
 * The live fallback order: real tickets try model 1; only if it fails (down, timeout, invalid answer) model 2,
 * then model 3. Batches don't use this list: they run the one model picked for the batch.
 */
export function LiveOrderCard({ models, settings }: { models: ModelConfig[]; settings?: Settings }) {
  const qc = useQueryClient()
  const order = liveOrder(models)
  const available = models.filter((m) => m.enabled && m.live_priority === null)

  const save = useMutation({
    mutationFn: (ids: number[]) => api.put<ModelConfig[]>("/models/live-order", { model_ids: ids }),
    onSuccess: (rows) => {
      qc.setQueryData(qk.models, rows)
      toast.success("Live order saved")
    },
    onError: (err) => toast.error("Couldn't save the live order", { description: errorMessage(err) }),
  })

  const ids = order.map((m) => m.id)
  const move = (i: number, d: -1 | 1) => {
    const next = [...ids]
    ;[next[i], next[i + d]] = [next[i + d], next[i]]
    save.mutate(next)
  }

  return (
    <Card className="gap-4">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <ListOrdered className="text-muted-foreground size-4" /> Live order
        </CardTitle>
        <CardDescription>
          Real Telegram tickets try model 1. Only when it fails (server down, timeout, invalid answer) the next one runs. A
          low-confidence answer is not a failure: it goes to an agent. Batches ignore this list and use the model you pick.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {order.length === 0 ? (
          <p className="border-warning/40 bg-warning/5 text-warning-foreground dark:text-warning rounded-lg border p-3 text-sm">
            No model in the live order: new tickets wait as New until you add one.
          </p>
        ) : (
          <ol className="space-y-2">
            {order.map((m, i) => {
              const skipped = m.is_cloud && settings && !settings.allow_cloud_for_live_tickets
              return (
                <li key={m.id} className={cn("flex items-center gap-3 rounded-lg border p-2.5", skipped && "bg-muted/40")}>
                  <span className="bg-primary/10 text-primary flex size-7 shrink-0 items-center justify-center rounded-full text-sm font-semibold tabular-nums">
                    {i + 1}
                  </span>
                  <ProviderIcon provider={m.provider} className="text-muted-foreground shrink-0" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{m.name}</span>
                    <span className="text-muted-foreground block truncate text-xs">
                      {i === 0 ? "Tried first" : `Runs if model ${i} fails`}
                      {skipped ? " · skipped: cloud models are off for live tickets (Settings)" : ""}
                    </span>
                  </span>
                  {m.is_free ? (
                    <Badge variant="outline" className="hidden font-normal sm:inline-flex">
                      Local · free
                    </Badge>
                  ) : null}
                  <div className="flex shrink-0 items-center">
                    <Button variant="ghost" size="icon-sm" aria-label={`Move ${m.name} up`} disabled={i === 0 || save.isPending} onClick={() => move(i, -1)}>
                      <ArrowUp className="size-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Move ${m.name} down`}
                      disabled={i === order.length - 1 || save.isPending}
                      onClick={() => move(i, 1)}
                    >
                      <ArrowDown className="size-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Remove ${m.name} from the live order`}
                      disabled={save.isPending}
                      onClick={() => save.mutate(ids.filter((x) => x !== m.id))}
                    >
                      <X className="size-4" />
                    </Button>
                  </div>
                </li>
              )
            })}
          </ol>
        )}
        {available.length ? (
          <Select value="" onValueChange={(v) => save.mutate([...ids, Number(v)])} disabled={save.isPending}>
            <SelectTrigger className="w-full sm:w-72" aria-label="Add a model to the live order">
              <Plus className="size-4" />
              <SelectValue placeholder="Add a model to the order" />
            </SelectTrigger>
            <SelectContent>
              {available.map((m) => (
                <SelectItem key={m.id} value={String(m.id)}>
                  {m.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : null}
      </CardContent>
    </Card>
  )
}
