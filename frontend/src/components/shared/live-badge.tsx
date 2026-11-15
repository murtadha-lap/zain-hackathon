"use client"

import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { useLiveStatus } from "@/lib/live"
import { cn } from "@/lib/utils"

// Where a refresh button used to be: says that the page updates by itself (lib/live.ts).
export function LiveBadge({ className }: { className?: string }) {
  const status = useLiveStatus()
  if (status === "connecting") return null
  const live = status === "live"
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge
          variant="outline"
          role="status"
          className={cn(
            "h-7 gap-1.5 px-2.5 font-medium",
            live ? "border-success/30 bg-success/10 text-success" : "text-muted-foreground",
            className,
          )}
        >
          <span className="relative flex size-2" aria-hidden>
            {live ? <span className="bg-success absolute inline-flex size-full animate-ping rounded-full opacity-60" /> : null}
            <span className={cn("relative inline-flex size-2 rounded-full", live ? "bg-success" : "bg-muted-foreground/50")} />
          </span>
          {live ? "Live" : "Reconnecting…"}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">
        {live
          ? "This page updates by itself when a ticket arrives or changes."
          : "Live updates are reconnecting. Until then the page checks for changes every few seconds."}
      </TooltipContent>
    </Tooltip>
  )
}
