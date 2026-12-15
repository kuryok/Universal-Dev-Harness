import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError } from "@/api/client"
import { activeJob, type Job, type JobsClient } from "@/api/jobs"

function isVisible() {
  return document.visibilityState !== "hidden"
}

export function useDiscoveryJob(
  api: JobsClient,
  id: string,
  onSettled: () => void,
  enabled = true
) {
  const known = useRef<Job[]>([])
  const [cycle, setCycle] = useState(0)
  const [state, setState] = useState<{
    jobs: Job[]
    checking: boolean
    error: ApiError | null
  }>({ jobs: [], checking: true, error: null })
  const refresh = useCallback(() => {
    setState((v) => ({ ...v, checking: true }))
    setCycle((v) => v + 1)
  }, [])
  const track = useCallback((job: Job) => {
    known.current = [
      ...known.current.filter((j) => j.job_id !== job.job_id),
      job,
    ]
    setState({ jobs: known.current, checking: true, error: null })
    setCycle((v) => v + 1)
  }, [])
  useEffect(() => {
    if (!enabled) return
    let closed = false
    let stopped = false
    let running = false
    let first = true
    let timer: ReturnType<typeof setTimeout> | undefined
    let controller = new AbortController()
    async function tick() {
      if (closed || stopped || running || !isVisible()) return
      running = true
      controller = new AbortController()
      try {
        const previous = known.current
        const jobs = first
          ? await api.recover(id, controller.signal)
          : await Promise.all(
              previous.map((j) =>
                activeJob(j) ? api.get(j, id, controller.signal) : j
              )
            )
        if (closed || controller.signal.aborted) return
        first = false
        known.current = jobs
        setState({ jobs, checking: false, error: null })
        if (
          jobs.some(
            (j) =>
              !activeJob(j) &&
              (!previous.some((p) => p.job_id === j.job_id) ||
                previous.some((p) => p.job_id === j.job_id && activeJob(p)))
          )
        )
          onSettled()
        if (jobs.some(activeJob)) timer = setTimeout(() => void tick(), 2000)
      } catch (error) {
        if (!closed && !controller.signal.aborted) {
          stopped = true
          const failure = error instanceof ApiError ? error : new ApiError(null)
          if (failure.status !== 401 && failure.status !== 403) onSettled()
          setState({
            jobs: known.current,
            checking: false,
            error: error instanceof ApiError ? error : new ApiError(null),
          })
        }
      } finally {
        running = false
        if (!closed && !stopped && controller.signal.aborted && isVisible())
          void tick()
      }
    }
    function visibility() {
      clearTimeout(timer)
      if (!isVisible()) controller.abort()
      else void tick()
    }
    void tick()
    document.addEventListener("visibilitychange", visibility)
    return () => {
      closed = true
      controller.abort()
      clearTimeout(timer)
      document.removeEventListener("visibilitychange", visibility)
    }
  }, [api, id, onSettled, cycle, enabled])
  return {
    ...state,
    active: state.checking || state.jobs.some(activeJob),
    refresh,
    track,
  }
}
