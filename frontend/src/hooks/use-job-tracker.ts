import { useCallback, useEffect, useRef, useState } from "react"

import type { UdhApi } from "@/api/endpoints"
import type { JobEventRecord, JobRecord } from "@/api/types"

export function useJobTracker(
  api: UdhApi | null,
  onJobSettled?: (job: JobRecord) => void
) {
  const [jobs, setJobs] = useState<JobRecord[]>([])
  const [events, setEvents] = useState<JobEventRecord[]>([])
  const settledRef = useRef<Set<string>>(new Set())
  const activeSeenRef = useRef<Set<string>>(new Set())
  const syncedOnceRef = useRef(false)
  const seqRef = useRef(0)
  const onSettledRef = useRef(onJobSettled)

  useEffect(() => {
    onSettledRef.current = onJobSettled
  }, [onJobSettled])

  const trackJob = useCallback((job: JobRecord) => {
    activeSeenRef.current.add(job.job_id)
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
    try {
      const [jobsRes, eventsRes] = await Promise.all([
        api.jobs.listJobs({ limit: 30, offset: 0 }),
        api.jobs.listEvents({ since_seq: seqRef.current, limit: 100 }),
      ])
      const firstSync = !syncedOnceRef.current
      syncedOnceRef.current = true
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
          if (!firstSync || activeSeenRef.current.has(job.job_id)) {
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
    } catch {
      /* Handled gracefully in explicit views */
    }
  }, [api])

  const hasActive = jobs.some(
    (j) => j.status === "QUEUED" || j.status === "RUNNING"
  )

  useEffect(() => {
    if (!api || !hasActive) return
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") {
        void refreshJobs()
      }
    }, 1500)
    return () => {
      window.clearInterval(timer)
    }
  }, [api, hasActive, refreshJobs])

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
    polling: Boolean(api && hasActive),
    trackJob,
    refreshJobs,
    cancelJob,
  }
}
