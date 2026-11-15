"use client"

import { Trophy } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { InfoTip } from "@/components/admin/common"
import { percent } from "@/lib/format"
import type { ModelCompareRow } from "@/lib/types"
import { cn } from "@/lib/utils"

/** The model whose drafts needed the least editing, among models with enough approved replies. */
function bestModel(rows: ModelCompareRow[], minReplies: number) {
  const rated = rows.filter((r) => r.replies >= minReplies && r.avg_edit_ratio !== null)
  if (rated.length < 2) return null
  return rated.reduce((a, b) => ((b.avg_edit_ratio ?? 1) < (a.avg_edit_ratio ?? 1) ? b : a)).model_name
}

/**
 * One row per model: how many tickets it triaged and how much people had to change its work.
 * "Avg edit per reply" is the headline: 0% = drafts sent as is, 100% = rewritten.
 */
export function ModelCompareTable({ rows, minReplies = 5 }: { rows: ModelCompareRow[]; minReplies?: number }) {
  if (!rows.length) {
    return <p className="text-muted-foreground py-6 text-center text-sm">No triaged tickets in this view yet.</p>
  }
  const best = bestModel(rows, minReplies)
  const withAi = rows.some((r) => r.ai_reviewed > 0)
  return (
    <div className="-mx-6 overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="pl-6">Model</TableHead>
            <TableHead className="text-right">Tickets</TableHead>
            <TableHead className="text-right">Escalated</TableHead>
            <TableHead className="text-right">Avg conf.</TableHead>
            <TableHead className="text-right">Replies</TableHead>
            <TableHead className="text-right">
              <span className="inline-flex items-center gap-1">
                Avg edit
                <InfoTip label="About avg edit">How much of the AI draft people changed before sending, per reply. Lower is better.</InfoTip>
              </span>
            </TableHead>
            <TableHead className="text-right">Sent as is</TableHead>
            <TableHead className={cn("text-right", !withAi && "pr-6")}>Label fixes</TableHead>
            {withAi ? (
              <TableHead className="pr-6 text-right">
                <span className="inline-flex items-center gap-1">
                  AI edits
                  <InfoTip label="About AI edits">
                    Drafts the AI team member had to edit before approving, out of the ones it reviewed, and the mean edit size.
                  </InfoTip>
                </span>
              </TableHead>
            ) : null}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => (
            <TableRow key={r.model_name} className={cn(r.model_name === best && "bg-success/5")}>
              <TableCell className="max-w-64 pl-6">
                <span className="flex items-center gap-1.5">
                  <span className="truncate font-medium" title={r.model_name}>
                    {r.model_name}
                  </span>
                  {r.model_name === best ? (
                    <Badge variant="outline" className="border-success/30 bg-success/10 text-success h-5 gap-1 px-1.5 text-[10px] font-normal">
                      <Trophy className="size-3" /> Least editing
                    </Badge>
                  ) : null}
                </span>
              </TableCell>
              <TableCell className="text-right tabular-nums">{r.tickets.toLocaleString()}</TableCell>
              <TableCell className="text-right tabular-nums">{percent(r.escalation_rate)}</TableCell>
              <TableCell className="text-right tabular-nums">{percent(r.avg_confidence)}</TableCell>
              <TableCell className="text-right tabular-nums">{r.replies.toLocaleString()}</TableCell>
              <TableCell className="text-right font-medium tabular-nums">{percent(r.avg_edit_ratio, 1)}</TableCell>
              <TableCell className="text-right tabular-nums">{percent(r.unedited_rate)}</TableCell>
              <TableCell className={cn("text-right tabular-nums", !withAi && "pr-6")}>{percent(r.relabel_rate)}</TableCell>
              {withAi ? (
                <TableCell className="pr-6 text-right tabular-nums">
                  {r.ai_reviewed ? (
                    <>
                      <div className="font-medium">
                        {r.ai_edited.toLocaleString()} / {r.ai_reviewed.toLocaleString()} · {percent(r.ai_edit_rate)}
                      </div>
                      <div className="text-muted-foreground text-xs">avg {percent(r.ai_avg_edit_ratio, 1)}</div>
                    </>
                  ) : (
                    <span className="text-muted-foreground">—</span>
                  )}
                </TableCell>
              ) : null}
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <p className="text-muted-foreground px-6 pt-3 text-xs">
        Edits are credited to the model whose draft the person approved. &quot;Least editing&quot; needs at least {minReplies} approved
        replies per model.
      </p>
    </div>
  )
}
