"use client"

import { useMutation } from "@tanstack/react-query"
import { Check, Copy, FlaskConical, Lock } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { FlagBadge } from "@/components/shared/badges"
import { UserAvatar } from "@/components/shell/user-menu"
import { copyText, useTicketInvalidation } from "@/components/tickets/lib"
import { api, errorMessage } from "@/lib/api"
import { dateTime, timeAgo } from "@/lib/format"
import { useLabel } from "@/lib/hooks"
import type { Flag, TicketDetail } from "@/lib/types"
import { cn } from "@/lib/utils"

export function FlagList({ flags, max = 2 }: { flags: Flag[]; max?: number }) {
  const label = useLabel()
  if (!flags.length) return null
  const shown = flags.slice(0, max)
  const rest = flags.slice(max)
  return (
    <>
      {shown.map((f) => (
        <FlagBadge key={f} flag={f} />
      ))}
      {rest.length ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <Badge variant="outline" className="cursor-default font-normal tabular-nums" tabIndex={0}>
              +{rest.length}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>
            <ul className="space-y-0.5">
              {rest.map((f) => (
                <li key={f}>{label("flags", f)}</li>
              ))}
            </ul>
          </TooltipContent>
        </Tooltip>
      ) : null}
    </>
  )
}

export function TimeAgo({ value, className }: { value: string | null | undefined; className?: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <time dateTime={value ?? undefined} className={cn("text-muted-foreground text-xs whitespace-nowrap tabular-nums", className)}>
          {timeAgo(value)}
        </time>
      </TooltipTrigger>
      <TooltipContent>{dateTime(value)}</TooltipContent>
    </Tooltip>
  )
}

export function SyntheticBadge({ className }: { className?: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" className={cn("text-muted-foreground gap-1 font-normal", className)}>
          <FlaskConical className="size-3" /> Synthetic
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">Uploaded or generated test ticket, not from a real customer.</TooltipContent>
    </Tooltip>
  )
}

export function CopyButton({ text, label, className }: { text: string; label: string; className?: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon-xs"
          className={cn("text-muted-foreground", className)}
          aria-label={label}
          onClick={async (e) => {
            e.stopPropagation()
            if (await copyText(text)) {
              setCopied(true)
              setTimeout(() => setCopied(false), 1500)
            } else {
              toast.error("Could not copy to the clipboard")
            }
          }}
        >
          {copied ? <Check className="text-success" /> : <Copy />}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{copied ? "Copied" : label}</TooltipContent>
    </Tooltip>
  )
}

export function useAssign(ticketId: number) {
  const invalidate = useTicketInvalidation()
  return useMutation({
    mutationFn: (userId: number | null) => api.post<TicketDetail>(`/tickets/${ticketId}/assign`, { user_id: userId }),
    onSuccess: (data, userId) => {
      invalidate(ticketId, data)
      toast.success(
        userId === null
          ? data.assignee_name
            ? `${data.ref} went to ${data.assignee_name}`
            : `Released ${data.ref}`
          : `${data.ref} is assigned to you`,
      )
    },
    onError: (err) => toast.error("Could not change the assignee", { description: errorMessage(err) }),
  })
}

// Who holds a ticket, for list rows: avatar, a lock when it is someone else's, or "Unassigned".
export function AssigneeCell({
  ticket,
  meId,
  locked,
}: {
  ticket: { assignee_id: number | null; assignee_name: string | null; status: string }
  meId: number | undefined
  locked: boolean
}) {
  if (ticket.assignee_name) {
    return (
      <span className="inline-flex items-center gap-1.5">
        {locked ? <Lock className="text-muted-foreground size-3.5" aria-hidden /> : null}
        <AssigneeAvatar name={ticket.assignee_name} isMe={ticket.assignee_id === meId} locked={locked} />
      </span>
    )
  }
  if (ticket.status === "resolved" || ticket.status === "closed") {
    return <span className="text-muted-foreground text-xs">—</span>
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="text-muted-foreground text-xs whitespace-nowrap" tabIndex={0}>
          Unassigned
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-60">The first person who opens it takes it.</TooltipContent>
    </Tooltip>
  )
}

export function AssigneeAvatar({ name, isMe, locked }: { name: string; isMe?: boolean; locked?: boolean }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex" tabIndex={0} aria-label={`Assigned to ${name}`}>
          <UserAvatar name={name} className={cn("size-7", isMe && "ring-primary/50 ring-2")} />
        </span>
      </TooltipTrigger>
      <TooltipContent>
        {locked ? `${name} is working on it. Only they can open it.` : `Assigned to ${isMe ? `you (${name})` : name}`}
      </TooltipContent>
    </Tooltip>
  )
}
