"use client"

// Live updates. The backend tells this browser which data changed (GET /api/events, Server-Sent Events,
// see backend/app/services/live.py) and the queries that show that data are loaded again. No page needs a
// refresh button, and nothing is polled while the stream is connected.

import { type QueryClient, type QueryKey, useQueryClient } from "@tanstack/react-query"
import { useEffect, useSyncExternalStore } from "react"

interface Change {
  topics: string[]
  // ids of the changed tickets; null = too many to list, reload every ticket
  tickets?: number[] | null
}

// Which queries show the data of a topic (prefixes of the keys in lib/hooks.ts).
const TOPIC_KEYS: Record<string, QueryKey[]> = {
  tickets: [["tickets"], ["stats"]],
  batches: [["batches"], ["batch"], ["batch-names"], ["stats"]],
  users: [["users"], ["me"], ["teams"]],
  teams: [["teams"], ["me"]],
  routing: [["routing"]],
  models: [["models"], ["batch-estimate"]],
  settings: [["settings"], ["stats"]],
  telegram: [["telegram"]],
}
const ALL_KEYS: QueryKey[] = [...new Set(Object.values(TOPIC_KEYS).flat().map((k) => String(k[0])))].map((k) => [k])

const SILENCE_MS = 40_000 // the server sends a ping every 15 s: this long without one means the stream is stuck
const GRACE_MS = 8_000 // a dropped stream usually reconnects within seconds: wait before calling it offline
const HIDDEN_CLOSE_MS = 60_000 // a background tab gives its connection back (browsers allow six per site)
const RETRY_MAX_MS = 30_000

// ---- connection state, shared with the pages (fallback polling, the "Live" badge)

export type LiveStatus = "connecting" | "live" | "offline"

let status: LiveStatus = "connecting"
const listeners = new Set<() => void>()

function setStatus(value: LiveStatus) {
  if (status === value) return
  status = value
  listeners.forEach((l) => l())
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** "live" while the event stream is connected, "offline" while it stays down. */
export function useLiveStatus(): LiveStatus {
  return useSyncExternalStore(
    subscribe,
    () => status,
    () => "connecting",
  )
}

/** `refetchInterval` for a query the stream keeps fresh: off while connected, polling as the fallback. */
export function usePollUnlessLive(ms: number): number | false {
  return useLiveStatus() === "live" ? false : ms
}

function apply(qc: QueryClient, change: Change) {
  const keys = new Map<string, QueryKey>()
  for (const topic of change.topics) {
    for (const key of TOPIC_KEYS[topic] ?? []) keys.set(JSON.stringify(key), key)
  }
  if (change.topics.includes("tickets")) {
    if (change.tickets) for (const id of change.tickets) keys.set(`ticket:${id}`, ["ticket", String(id)])
    else keys.set("ticket:*", ["ticket"])
  }
  for (const queryKey of keys.values()) void qc.invalidateQueries({ queryKey })
}

function refreshAll(qc: QueryClient) {
  for (const queryKey of [...ALL_KEYS, ["ticket"]]) void qc.invalidateQueries({ queryKey })
}

/** Keeps the event stream open while a signed-in page is shown. Mounted once, in the app layout. */
export function useLiveUpdates(enabled: boolean) {
  const qc = useQueryClient()

  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") return

    let source: EventSource | null = null
    let stopped = false
    let wasConnected = false
    let failures = 0
    let openedAt = 0
    let silence: ReturnType<typeof setTimeout> | undefined
    let grace: ReturnType<typeof setTimeout> | undefined
    let retry: ReturnType<typeof setTimeout> | undefined
    let hide: ReturnType<typeof setTimeout> | undefined

    const close = () => {
      clearTimeout(silence)
      clearTimeout(retry)
      source?.close()
      source = null
    }

    const reconnectLater = () => {
      close()
      failures += 1
      retry = setTimeout(open, Math.min(1000 * 2 ** failures, RETRY_MAX_MS))
    }

    // Offline only when the stream stays down: a reconnect within seconds changes nothing on screen.
    const offlineSoon = () => {
      if (grace === undefined) {
        grace = setTimeout(() => {
          grace = undefined
          setStatus("offline")
        }, GRACE_MS)
      }
    }

    const heard = () => {
      clearTimeout(silence)
      silence = setTimeout(() => {
        offlineSoon()
        reconnectLater() // connected but silent: something between us and the server holds the events back
      }, SILENCE_MS)
    }

    function open() {
      if (stopped || source || document.visibilityState === "hidden") return
      openedAt = Date.now()
      const es = new EventSource("/api/events") // same origin: the session cookie goes with it
      source = es
      es.addEventListener("ready", () => {
        clearTimeout(grace)
        grace = undefined
        failures = 0
        // Whatever changed while nothing was listening was missed: load it again. Not right after the page
        // itself loaded (its data is that fresh), unless connecting took a while.
        if (wasConnected || Date.now() - openedAt > 2000) refreshAll(qc)
        wasConnected = true
        setStatus("live")
        heard()
      })
      es.addEventListener("ping", heard)
      es.addEventListener("change", (e) => {
        heard()
        try {
          apply(qc, JSON.parse((e as MessageEvent<string>).data) as Change)
        } catch {
          refreshAll(qc)
        }
      })
      es.onerror = () => {
        offlineSoon()
        // After a dropped connection the browser reconnects by itself. After an HTTP error (signed out,
        // the server is restarting) it gives up: try again here. The fallback polling runs meanwhile,
        // and a 401 on one of its requests sends the person to the login page.
        if (es.readyState === EventSource.CLOSED) reconnectLater()
      }
    }

    const onVisibility = () => {
      clearTimeout(hide)
      if (document.visibilityState === "hidden") {
        hide = setTimeout(() => {
          close()
          clearTimeout(grace)
          grace = undefined
          setStatus("connecting") // not a failure: it reconnects, and reloads the data, when the tab is shown again
        }, HIDDEN_CLOSE_MS)
      } else if (!source) {
        clearTimeout(retry)
        failures = 0
        open()
      }
    }

    open()
    document.addEventListener("visibilitychange", onVisibility)
    return () => {
      stopped = true
      document.removeEventListener("visibilitychange", onVisibility)
      clearTimeout(grace)
      clearTimeout(hide)
      close()
      setStatus("connecting")
    }
  }, [enabled, qc])
}
