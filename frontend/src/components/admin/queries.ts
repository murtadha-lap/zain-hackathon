"use client"

import { useQuery } from "@tanstack/react-query"
import { api } from "@/lib/api"
import { qk } from "@/lib/hooks"
import { useLiveStatus } from "@/lib/live"
import type { Batch, ModelConfig, Overview, RoutingRule, Settings } from "@/lib/types"
import { isBatchActive } from "@/components/admin/common"
import { sourceQuery, type SourceValue } from "@/components/tickets/source-filter"

export function useModels() {
  return useQuery({
    queryKey: qk.models,
    queryFn: () => api.get<ModelConfig[]>("/models"),
    staleTime: 30_000,
  })
}

export function useSettings() {
  return useQuery({
    queryKey: qk.settings,
    queryFn: () => api.get<Settings>("/settings"),
    staleTime: 30_000,
  })
}

/** Dashboard numbers; scope = all data, real customers, all batches, or one batch. */
export function useOverview(scope: SourceValue = "all") {
  const live = useLiveStatus() === "live" // live updates reload it; polling only while the stream is down
  return useQuery({
    queryKey: [...qk.overview, scope],
    queryFn: () => api.get<Overview>("/stats/overview", sourceQuery(scope)),
    refetchInterval: (q) => (live ? false : q.state.data?.recent_batches.some(isBatchActive) ? 5_000 : 60_000),
  })
}

export function useRouting() {
  return useQuery({
    queryKey: qk.routing,
    queryFn: () => api.get<RoutingRule[]>("/routing"),
  })
}

export function useBatches() {
  return useQuery({
    queryKey: qk.batches,
    queryFn: () => api.get<Batch[]>("/batches"),
    refetchInterval: (q) => (q.state.data?.some(isBatchActive) ? 2_000 : false),
  })
}
