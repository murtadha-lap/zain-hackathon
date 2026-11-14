"use client"

import {
  Activity,
  CircleDollarSign,
  FlaskConical,
  KeyRound,
  ListOrdered,
  MoreHorizontal,
  Pencil,
  ShieldOff,
  Trash2,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { needsKey, ProviderIcon } from "@/components/admin/model-select"
import { useLabel } from "@/lib/hooks"
import type { ModelConfig } from "@/lib/types"
import { cn } from "@/lib/utils"

export interface ModelCardActions {
  onEdit: (m: ModelConfig) => void
  onTest: (m: ModelConfig) => void
  onDelete: (m: ModelConfig) => void
  onToggle: (m: ModelConfig, enabled: boolean) => void
}

/** "$4 in / $20 out per 1M tokens", "Free (local)", or "Price not set". */
export function priceLabel(m: Pick<ModelConfig, "is_free" | "effective_price_in" | "effective_price_out">) {
  if (m.is_free) return "Free (local)"
  if (m.effective_price_in === null || m.effective_price_out === null) return "Price not set"
  const usd = (v: number) => `$${v < 1 ? v.toFixed(2) : v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`
  return `${usd(m.effective_price_in)} in / ${usd(m.effective_price_out)} out per 1M tokens`
}

function Pill({ tone, icon: Icon, children, tip }: { tone: string; icon: React.ElementType; children: React.ReactNode; tip: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" className={cn("cursor-default gap-1 font-normal", tone)} tabIndex={0}>
          <Icon className="size-3" /> {children}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{tip}</TooltipContent>
    </Tooltip>
  )
}

export function ModelCard({ model: m, actions }: { model: ModelConfig; actions: ModelCardActions }) {
  const label = useLabel()
  const live = m.enabled && m.live_priority !== null
  const switchId = `model-enabled-${m.id}`
  const params = [
    m.temperature !== null ? `temp ${m.temperature}` : null,
    `${m.max_tokens.toLocaleString()} max tokens`,
    `${m.timeout_s}s timeout`,
    m.effort ? `effort ${m.effort}` : null,
    m.provider === "anthropic" ? (m.use_fallbacks ? "fallbacks on" : "fallbacks off") : null,
  ].filter(Boolean)

  return (
    <Card className={cn("gap-4 transition-colors", live && "border-primary/40 ring-primary/15 ring-1", !m.enabled && "bg-muted/30")}>
      <CardHeader>
        <CardTitle className="flex min-w-0 items-center gap-2 text-base">
          <div
            className={cn(
              "flex size-8 shrink-0 items-center justify-center rounded-lg",
              m.is_cloud ? "bg-info/10 text-info" : "bg-primary/10 text-primary",
            )}
          >
            <ProviderIcon provider={m.provider} />
          </div>
          <span className={cn("truncate", !m.enabled && "text-muted-foreground")} title={m.name}>
            {m.name}
          </span>
        </CardTitle>
        <CardAction>
          <DropdownMenu>
            <Tooltip>
              <TooltipTrigger asChild>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon-sm" aria-label={`Actions for ${m.name}`}>
                    <MoreHorizontal className="size-4" />
                  </Button>
                </DropdownMenuTrigger>
              </TooltipTrigger>
              <TooltipContent>Actions</TooltipContent>
            </Tooltip>
            <DropdownMenuContent align="end" className="w-52">
              <DropdownMenuItem onSelect={() => actions.onEdit(m)}>
                <Pencil className="size-4" /> Edit
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => actions.onTest(m)}>
                <FlaskConical className="size-4" /> Test
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onSelect={() => actions.onDelete(m)}>
                <Trash2 className="size-4" /> Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </CardAction>
      </CardHeader>

      <CardContent className="flex-1 space-y-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="secondary" className="font-normal">
            {label("providers", m.provider)}
          </Badge>
          {live ? (
            <Pill
              tone="border-primary/40 bg-primary/10 text-primary"
              icon={ListOrdered}
              tip={m.live_priority === 1 ? "Tried first for live tickets." : `Runs for live tickets when model ${(m.live_priority ?? 1) - 1} fails.`}
            >
              Live #{m.live_priority}
            </Pill>
          ) : null}
          {m.supports_logprobs ? (
            <Pill tone="border-success/30 bg-success/10 text-success" icon={Activity} tip="Token logprobs give a real confidence score for the category.">
              Logprobs
            </Pill>
          ) : (
            <Pill tone="text-muted-foreground" icon={ShieldOff} tip="No logprobs: confidence is empty. Tickets escalate when 'Escalate without confidence' is on.">
              No logprobs
            </Pill>
          )}
          {m.has_api_key ? (
            <Pill
              tone="border-success/30 bg-success/10 text-success"
              icon={KeyRound}
              tip={
                m.api_key_source === "stored"
                  ? "The API key saved on this model, stored encrypted."
                  : `The API key comes from ${m.api_key_env ?? "an environment variable"} on the server. Edit the model to save one here instead.`
              }
            >
              {m.api_key_source === "stored" ? "Key saved" : "Key from env"}
            </Pill>
          ) : needsKey(m) ? (
            <Pill tone="border-destructive/30 bg-destructive/5 text-destructive" icon={KeyRound} tip="No API key yet. Add it with Edit; calls fail until then.">
              Key missing
            </Pill>
          ) : null}
        </div>

        <dl className="space-y-2 text-sm">
          <div>
            <dt className="text-muted-foreground text-xs">Model id</dt>
            <dd className="bg-muted/60 mt-0.5 truncate rounded-md px-2 py-1 font-mono text-xs" title={m.model_id}>
              {m.model_id}
            </dd>
          </div>
          {m.base_url ? (
            <div>
              <dt className="text-muted-foreground text-xs">Base URL</dt>
              <dd className="truncate font-mono text-xs" title={m.base_url}>
                {m.base_url}
              </dd>
            </div>
          ) : null}
          {m.api_key_source ? (
            <div>
              <dt className="text-muted-foreground text-xs">API key</dt>
              <dd className="truncate font-mono text-xs">
                {m.api_key_source === "stored" ? `••••••••${m.api_key_hint ?? ""}` : `from ${m.api_key_env ?? "the environment"}`}
              </dd>
            </div>
          ) : null}
        </dl>
        <p className="text-muted-foreground text-xs tabular-nums">{params.join(" · ")}</p>
        <p className={cn("flex items-center gap-1.5 text-xs", m.is_free ? "text-success" : "text-muted-foreground")}>
          <CircleDollarSign className="size-3.5" /> {priceLabel(m)}
        </p>
        {m.notes ? <p className="text-muted-foreground line-clamp-2 text-xs italic">{m.notes}</p> : null}
      </CardContent>

      <CardFooter className="justify-between gap-2 border-t pt-4 [.border-t]:pt-4">
        <div className="flex items-center gap-2">
          <Switch id={switchId} checked={m.enabled} onCheckedChange={(v) => actions.onToggle(m, v)} />
          <Label htmlFor={switchId} className="text-sm font-normal">
            {m.enabled ? "Enabled" : "Disabled"}
          </Label>
        </div>
        <Button variant="outline" size="sm" onClick={() => actions.onTest(m)}>
          <FlaskConical className="size-3.5" /> Test
        </Button>
      </CardFooter>
    </Card>
  )
}

export function ModelCardSkeleton() {
  return (
    <Card className="gap-4">
      <CardHeader>
        <div className="flex items-center gap-2">
          <Skeleton className="size-8 rounded-lg" />
          <Skeleton className="h-5 w-40" />
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex gap-1.5">
          <Skeleton className="h-5 w-20 rounded-full" />
          <Skeleton className="h-5 w-16 rounded-full" />
        </div>
        <Skeleton className="h-7 w-full" />
        <Skeleton className="h-4 w-3/4" />
      </CardContent>
      <CardFooter className="justify-between border-t pt-4 [.border-t]:pt-4">
        <Skeleton className="h-5 w-24" />
        <Skeleton className="h-8 w-16" />
      </CardFooter>
    </Card>
  )
}
