import { useCallback, useEffect, useRef, useState } from "react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { JobEventRecord, JobRecord } from "@/api/types"

export function useJobTracker(
  api: UdhApi | null,
  onJobSettled?: (job: JobRecord) => void
) {
  const [prevApi, setPrevApi] = useState(api)
  const [jobs, setJobs] = useState<JobRecord[]>([])
  const [events, setEvents] = useState<JobEventRecord[]>([])
  const [pollError, setPollError] = useState<ApiError | null>(null)
  const [pollStopped, setPollStopped] = useState(false)
  const [unknownJobIds, setUnknownJobIds] = useState<string[]>([])
  const [trackerNotice, setTrackerNotice] = useState<string | null>(null)

  if (prevApi !== api) {
    setPrevApi(api)
    setJobs([])
    setEvents([])
    setPollError(null)
    setPollStopped(false)
    setUnknownJobIds([])
    setTrackerNotice(null)
  }

  const settledRef = useRef<Set<string>>(new Set())
  const activeSeenRef = useRef<Set<string>>(new Set())
  const syncedOnceRef = useRef(false)
  const seqRef = useRef(0)
  const inFlightRef = useRef<Promise<void> | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const pollStoppedRef = useRef(false)
  const apiRef = useRef(api)
  const onSettledRef = useRef(onJobSettled)

  useEffect(() => {
    onSettledRef.current = onJobSettled
  }, [onJobSettled])

  // Reset tracker refs whenever the API client instance changes
  useEffect(() => {
    apiRef.current = api
    abortRef.current?.abort()
    abortRef.current = null
    inFlightRef.current = null
    settledRef.current = new Set()
    activeSeenRef.current = new Set()
    syncedOnceRef.current = false
    seqRef.current = 0
    pollStoppedRef.current = false
  }, [api])

  const trackJob = useCallback((job: JobRecord) => {
    activeSeenRef.current.add(job.job_id)
    pollStoppedRef.current = false
    setPollStopped(false)
    setPollError(null)
    setUnknownJobIds((prev) => prev.filter((id) => id !== job.job_id))
    setJobs((prev) => {
      const idx = prev.findIndex((item) => item.job_id === job.job_id)
      if (idx >= 0) {
        const next = [...prev]
        next[idx] = job
        return next
      }
      return [job, ...prev]
    })
  }, [])

  const refreshJobs = useCallback(async () => {
    if (!api) return
    if (inFlightRef.current) {
      return inFlightRef.current
    }

    const controller = new AbortController()
    abortRef.current = controller
    const currentApi = api

    let runPromise: Promise<void> | null = null
    const run = (async () => {
      try {
        const [jobsRes, eventsRes] = await Promise.all([
          currentApi.jobs.listJobs({ limit: 30, offset: 0 }, controller.signal),
          currentApi.jobs.listEvents(
            { since_seq: seqRef.current, limit: 100 },
            controller.signal
          ),
        ])

        if (controller.signal.aborted || apiRef.current !== currentApi) return

        const firstSync = !syncedOnceRef.current
        syncedOnceRef.current = true
        pollStoppedRef.current = false
        setPollStopped(false)
        setPollError(null)

        const returnedIds = new Set(jobsRes.jobs.map((j) => j.job_id))
        const vanished: string[] = []
        for (const trackedId of Array.from(activeSeenRef.current)) {
          if (
            !returnedIds.has(trackedId) &&
            !settledRef.current.has(trackedId)
          ) {
            vanished.push(trackedId)
            activeSeenRef.current.delete(trackedId)
          }
        }
        if (vanished.length > 0) {
          setUnknownJobIds((prev) =>
            Array.from(new Set([...prev, ...vanished]))
          )
          setTrackerNotice(
            `Job(s) ${vanished.map((id) => id.slice(0, 8)).join(", ")} não encontrado(s) na fila do Core (possível reinício). Resultado desconhecido — atualize o estado do domínio antes de repetir.`
          )
        }

        setJobs(jobsRes.jobs)

        // API returns newest jobs first; iterate oldest -> newest so the latest settled job wins
        for (const job of [...jobsRes.jobs].reverse()) {
          if (job.status === "QUEUED" || job.status === "RUNNING") {
            activeSeenRef.current.add(job.job_id)
            continue
          }
          if (
            (job.status === "SUCCEEDED" ||
              job.status === "FAILED" ||
              job.status === "CANCELLED") &&
            !settledRef.current.has(job.job_id)
          ) {
            settledRef.current.add(job.job_id)
            const wasActive = activeSeenRef.current.delete(job.job_id)
            if (!firstSync || wasActive) {
              onSettledRef.current?.(job)
            }
          }
        }

        if (eventsRes.events.length > 0) {
          const maxSeq = Math.max(...eventsRes.events.map((e) => e.seq))
          seqRef.current = Math.max(seqRef.current, maxSeq)
          const incoming = [...eventsRes.events].reverse()
          setEvents((prev) => {
            const seen = new Set(prev.map((e) => e.seq))
            const uniqueIncoming = incoming.filter((e) => !seen.has(e.seq))
            return [...uniqueIncoming, ...prev].slice(0, 120)
          })
        }
      } catch (err) {
        if (
          controller.signal.aborted ||
          apiRef.current !== currentApi ||
          (err instanceof ApiError && err.isAbort)
        ) {
          return
        }
        const apiErr = err instanceof ApiError ? err : new ApiError(null)
        setPollError(apiErr)
        if (apiErr.status === 401 || apiErr.status === 403) {
          pollStoppedRef.current = true
          setPollStopped(true)
        }
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null
        }
        if (inFlightRef.current === runPromise) {
          inFlightRef.current = null
        }
      }
    })()

    runPromise = run
    inFlightRef.current = run
    return run
  }, [api])

  // Sync active jobs on mount (and whenever api changes)
  useEffect(() => {
    if (!api) return
    void refreshJobs()
    return () => {
      abortRef.current?.abort()
      abortRef.current = null
    }
  }, [api, refreshJobs])

  // Re-sync when tab regains visibility
  useEffect(() => {
    if (!api) return
    function onVisibilityChange() {
      if (document.visibilityState === "visible" && !pollStoppedRef.current) {
        void refreshJobs()
      }
    }
    document.addEventListener("visibilitychange", onVisibilityChange)
    return () => {
      document.removeEventListener("visibilitychange", onVisibilityChange)
    }
  }, [api, refreshJobs])

  const hasActive = jobs.some(
    (j) => j.status === "QUEUED" || j.status === "RUNNING"
  )

  useEffect(() => {
    if (!api || !hasActive || pollStopped) return
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden" && !pollStoppedRef.current) {
        void refreshJobs()
      }
    }, 1500)
    return () => {
      window.clearInterval(timer)
    }
  }, [api, hasActive, pollStopped, refreshJobs])

  const cancelJob = useCallback(
    async (jobId: string) => {
      if (!api) return
      const res = await api.jobs.cancelJob(jobId)
      trackJob(res.job)
    },
    [api, trackJob]
  )

  return {
    jobs,
    events,
    hasActive,
    polling: Boolean(api && hasActive && !pollStopped),
    pollError,
    unknownJobIds,
    trackerNotice,
    trackJob,
    refreshJobs,
    cancelJob,
  }
}
