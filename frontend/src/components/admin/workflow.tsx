"use client"

import { Bot, CheckCircle2, ChevronDown, ChevronRight, Headset, Send, Users } from "lucide-react"
import Link from "next/link"
import type { Workflow } from "@/lib/types"
import { cn } from "@/lib/utils"

type Tone = "primary" | "info" | "success" | "warning" | "muted"

const TONE: Record<Tone, string> = {
  primary: "bg-primary/10 text-primary",
  info: "bg-info/10 text-info",
  success: "bg-success/10 text-success",
  warning: "bg-warning/10 text-warning",
  muted: "bg-muted text-muted-foreground",
}

function Step({
  icon: Icon,
  label,
  value,
  hint,
  href,
  tone,
}: {
  icon: React.ComponentType<{ className?: string }>
  label: string
  value: number
  hint: string
  href: string
  tone: Tone
}) {
  return (
    <Link
      href={href}
      className="hover:border-primary/40 hover:bg-accent/40 flex items-center gap-3 rounded-lg border p-3 transition-colors"
    >
      <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-lg", TONE[tone])}>
        <Icon className="size-4" />
      </span>
      <span className="grid min-w-0 leading-tight">
        <span className="text-muted-foreground truncate text-xs">{label}</span>
        <span className="text-lg font-semibold tabular-nums">{value.toLocaleString()}</span>
        <span className="text-muted-foreground truncate text-[11px]">{hint}</span>
      </span>
    </Link>
  )
}

function Column({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 flex-1 space-y-2">
      <p className="text-muted-foreground text-[11px] font-medium tracking-wide uppercase">{title}</p>
      {children}
    </div>
  )
}

function Arrow() {
  return (
    <div className="text-muted-foreground flex shrink-0 items-center justify-center lg:pt-6" aria-hidden>
      <ChevronDown className="size-4 lg:hidden" />
      <ChevronRight className="hidden size-4 lg:block" />
    </div>
  )
}

/** Telegram → AI triage → team (AI sure) or agent (AI unsure) → answered. Live tickets only. */
export function WorkflowFlow({ w }: { w: Workflow }) {
  return (
    <div className="flex flex-col gap-2 lg:flex-row lg:items-start">
      <Column title="1 · Request">
        <Step icon={Send} label="From Telegram" value={w.received} hint="Messages to the bot" href="/app/tickets" tone="primary" />
      </Column>
      <Arrow />
      <Column title="2 · AI triage">
        <Step icon={Bot} label="Waiting for AI" value={w.waiting_for_ai} hint="New or processing" href="/app/tickets?status=new,processing" tone="muted" />
        <Step icon={Users} label="AI sure → team" value={w.ai_routed} hint="Routed straight to a team" href="/app/tickets?status=routed,resolved" tone="success" />
        <Step icon={Headset} label="AI unsure → agent" value={w.ai_escalated} hint="Failed a check" href="/app/tickets?status=escalated" tone="warning" />
      </Column>
      <Arrow />
      <Column title="3 · People decide">
        <Step icon={Headset} label="With agents" value={w.with_agents} hint="Agent picks the team or answers" href="/app/tickets?status=escalated" tone="warning" />
        <Step icon={Users} label="With teams" value={w.with_teams} hint="Team edits and approves the reply" href="/app/tickets?status=routed" tone="info" />
      </Column>
      <Arrow />
      <Column title="4 · Done">
        <Step icon={CheckCircle2} label="Answered" value={w.answered} hint="Reply sent to the Telegram chat" href="/app/tickets?status=resolved" tone="success" />
        <Step icon={CheckCircle2} label="Closed" value={w.closed} hint="No reply needed" href="/app/tickets?status=closed" tone="muted" />
      </Column>
    </div>
  )
}
