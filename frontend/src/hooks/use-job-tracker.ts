import { useCallback, useEffect, useRef, useState } from "react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { JobEventRecord, JobRecord } from "@/api/types"

const TERMINAL_STATES = new Set(["SUCCEEDED", "FAILED", "CANCELLED"])

function isTerminal(job: JobRecord) {
  return TERMINAL_STATES.has(job.status)
}

export function useJobTracker(
  api: UdhApi | null,
  onJobSettled?: (job: JobRecord) => void,
  scopeKey?: string
) {
  const [prevApi, setPrevApi] = useState(api)
  const [prevScopeKey, setPrevScopeKey] = useState(scopeKey)
  const [jobs, setJobs] = useState<JobRecord[]>([])
  const [events, setEvents] = useState<JobEventRecord[]>([])
  const [pollError, setPollError] = useState<ApiError | null>(null)
  const [pollStopped, setPollStopped] = useState(false)
  const [unknownJobIds, setUnknownJobIds] = useState<string[]>([])
  const [trackerNotice, setTrackerNotice] = useState<string | null>(null)

  if (prevApi !== api || prevScopeKey !== scopeKey) {
    setPrevApi(api)
    setPrevScopeKey(scopeKey)
    setJobs([])
    setEvents([])
    setPollError(null)
    setPollStopped(false)
    setUnknownJobIds([])
    setTrackerNotice(null)
  }

  const settledRef = useRef<Set<string>>(new Set())
  const activeSeenRef = useRef<Set<string>>(new Set())
  const localUpdatesRef = useRef(new Map<string, JobRecord>())
  const syncedOnceRef = useRef(false)
  const seqRef = useRef(0)
  const initialEventSeqRef = useRef(0)
  const inFlightRef = useRef<Promise<void> | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const pollStoppedRef = useRef(false)
  const apiRef = useRef(api)
  const scopeKeyRef = useRef(scopeKey)
  const onSettledRef = useRef(onJobSettled)

  useEffect(() => {
    onSettledRef.current = onJobSettled
  }, [onJobSettled])

  // Reset tracker refs whenever the API client instance or project scope changes
  useEffect(() => {
    apiRef.current = api
    scopeKeyRef.current = scopeKey
    abortRef.current?.abort()
    abortRef.current = null
    inFlightRef.current = null
    settledRef.current = new Set()
    activeSeenRef.current = new Set()
    localUpdatesRef.current.clear()
    syncedOnceRef.current = false
    seqRef.current = 0
    initialEventSeqRef.current = 0
    pollStoppedRef.current = false
  }, [api, scopeKey])

  const trackJob = useCallback((job: JobRecord) => {
    localUpdatesRef.current.set(job.job_id, { ...job })
    if (isTerminal(job)) {
      activeSeenRef.current.delete(job.job_id)
      if (!settledRef.current.has(job.job_id)) {
        settledRef.current.add(job.job_id)
        onSettledRef.current?.(job)
      }
    } else {
      activeSeenRef.current.add(job.job_id)
    }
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
    const currentScopeKey = scopeKey
    const isStale = () =>
      controller.signal.aborted ||
      apiRef.current !== currentApi ||
      scopeKeyRef.current !== currentScopeKey
    const activeAtStart = [...activeSeenRef.current]
    const updatesAtStart = new Map(localUpdatesRef.current)
    const isNewLocalUpdate = (id: string) =>
      localUpdatesRef.current.get(id) !== updatesAtStart.get(id)
    const listEvents = (since: number) =>
      currentApi.jobs.listEvents(
        { since_seq: since, limit: 100 },
        controller.signal
      )

    let runPromise: Promise<void> | null = null
    const run = (async () => {
      try {
        const [jobsRes, eventsRes] = await Promise.all([
          currentApi.jobs.listJobs({ limit: 30, offset: 0 }, controller.signal),
          listEvents(seqRef.current),
        ])

        if (isStale()) return

        const firstSync = !syncedOnceRef.current
        const initialEventBoundary = firstSync
          ? eventsRes.latest_seq
          : initialEventSeqRef.current
        const jobsById = new Map(jobsRes.jobs.map((job) => [job.job_id, job]))
        if (jobsRes.has_more) {
          // O limite da API cobre toda a fila ativa. Consultar QUEUED antes de
          // RUNNING permite observar um job que inicie entre as duas leituras.
          for (const status of ["QUEUED", "RUNNING"]) {
            const page = await currentApi.jobs.listJobs(
              { status, limit: 200 },
              controller.signal
            )
            if (isStale()) return
            for (const job of page.jobs) jobsById.set(job.job_id, job)
          }
        }
        const polledEvents = [...eventsRes.events]
        let cursor = Math.max(
          seqRef.current,
          ...polledEvents.map((event) => event.seq)
        )
        async function readNextEvents() {
          const page = await listEvents(cursor)
          const next = page.events.filter((event) => event.seq > cursor)
          polledEvents.push(...next)
          cursor = Math.max(cursor, ...next.map((event) => event.seq))
          return page
        }

        // Um resultado terminal pode ter sido publicado entre a leitura dos
        // eventos e a da fila. Confirme os terminais ainda desconhecidos no feed.
        const hasUnconfirmedTerminal = [...jobsById.values()].some(
          (job) =>
            isTerminal(job) &&
            !settledRef.current.has(job.job_id) &&
            !activeSeenRef.current.has(job.job_id) &&
            !polledEvents.some(
              (event) =>
                event.job_id === job.job_id &&
                TERMINAL_STATES.has(event.job_status)
            )
        )
        let eventPage = hasUnconfirmedTerminal
          ? await readNextEvents()
          : eventsRes
        // Drene até o limite observado nesta leitura, sem perseguir produtores.
        const eventHorizon = eventPage.latest_seq
        while (
          eventPage.has_more &&
          cursor < eventHorizon &&
          !controller.signal.aborted
        ) {
          const previousCursor = cursor
          eventPage = await readNextEvents()
          if (cursor === previousCursor) break
        }
        if (isStale()) return

        const newTerminalIds = new Set(
          polledEvents
            .filter(
              (event) =>
                event.seq > initialEventBoundary &&
                TERMINAL_STATES.has(event.job_status)
            )
            .map((event) => event.job_id)
        )
        const idsToVerify = new Set(
          activeAtStart.filter(
            (id) => !jobsById.has(id) && !isNewLocalUpdate(id)
          )
        )
        for (const id of newTerminalIds) {
          const listedJob = jobsById.get(id)
          if (!isNewLocalUpdate(id) && (!listedJob || !isTerminal(listedJob)))
            idsToVerify.add(id)
        }
        const offPageJobs = await Promise.all(
          [...idsToVerify].map(async (id) => {
            try {
              const { job } = await currentApi.jobs.getJob(
                id,
                controller.signal
              )
              return { id, job }
            } catch (err) {
              if (err instanceof ApiError && err.status === 404) {
                return { id, job: null }
              }
              throw err
            }
          })
        )
        if (isStale()) return

        if (firstSync) initialEventSeqRef.current = initialEventBoundary
        syncedOnceRef.current = true
        pollStoppedRef.current = false
        setPollStopped(false)
        setPollError(null)

        const vanished: string[] = []
        for (const { id, job } of offPageJobs) {
          if (isNewLocalUpdate(id)) continue
          if (job) {
            jobsById.set(id, job)
          } else {
            jobsById.delete(id)
            if (activeSeenRef.current.delete(id)) vanished.push(id)
          }
        }
        const confirmedJobs = [...jobsById.values()].filter(
          (job) => !isNewLocalUpdate(job.job_id) || isTerminal(job)
        )
        for (const id of updatesAtStart.keys()) {
          if (!isNewLocalUpdate(id)) localUpdatesRef.current.delete(id)
        }
        for (const job of confirmedJobs) {
          if (isTerminal(job)) localUpdatesRef.current.delete(job.job_id)
        }
        if (vanished.length > 0) {
          setUnknownJobIds((prev) =>
            Array.from(new Set([...prev, ...vanished]))
          )
          setTrackerNotice(
            `Job(s) ${vanished.map((id) => id.slice(0, 8)).join(", ")} não encontrado(s) na fila do Core (possível reinício). Resultado desconhecido — atualize o estado do domínio antes de repetir.`
          )
        }

        setJobs(
          [...localUpdatesRef.current.values()].reverse().concat(confirmedJobs)
        )

        // A página vem dos jobs mais recentes para os mais antigos; os jobs fora da página vêm por último.
        for (const job of [...confirmedJobs].reverse()) {
          if (job.status === "QUEUED" || job.status === "RUNNING") {
            activeSeenRef.current.add(job.job_id)
            continue
          }
          if (isTerminal(job)) {
            const wasActive = activeSeenRef.current.delete(job.job_id)
            const observedCompletion =
              wasActive || newTerminalIds.has(job.job_id)
            if (
              settledRef.current.has(job.job_id) ||
              (!firstSync && !observedCompletion)
            )
              continue
            settledRef.current.add(job.job_id)
            if (observedCompletion) {
              onSettledRef.current?.(job)
            }
          }
        }

        if (polledEvents.length > 0) {
          seqRef.current = cursor
          const incoming = polledEvents.reverse()
          setEvents((prev) => {
            const seen = new Set(prev.map((e) => e.seq))
            const uniqueIncoming = incoming.filter((e) => !seen.has(e.seq))
            return [...uniqueIncoming, ...prev].slice(0, 120)
          })
        }
      } catch (err) {
        if (isStale() || (err instanceof ApiError && err.isAbort)) {
          return
        }
        controller.abort()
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
  }, [api, scopeKey])

  // Sync active jobs on mount (and whenever api or project scope changes)
  useEffect(() => {
    if (!api) return
    void refreshJobs()
    return () => {
      abortRef.current?.abort()
      abortRef.current = null
    }
  }, [api, scopeKey, refreshJobs])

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
      const currentScopeKey = scopeKey
      const res = await api.jobs.cancelJob(jobId)
      if (apiRef.current === api && scopeKeyRef.current === currentScopeKey) {
        trackJob(res.job)
      }
    },
    [api, scopeKey, trackJob]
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
