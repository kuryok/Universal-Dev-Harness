import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError } from "@/api/client"
import {
  activePlanJob,
  type PlanJob,
  type PlanJobsClient,
} from "@/api/plan-jobs"
import type { PlanGeneration } from "@/api/plans"

function isVisible() {
  return document.visibilityState !== "hidden"
}

export function generationKeyOf(gen: PlanGeneration | null): string | null {
  if (!gen) return null
  return `${gen.change_id}:${gen.spec_version}:${gen.spec_sha256}:${gen.approval_revision}:${gen.plan_sha256}`
}

export function usePlanJob(
  api: PlanJobsClient,
  generation: PlanGeneration | null,
  onSettled: () => void,
  enabled = true
) {
  const known = useRef<PlanJob[]>([])
  const lastGenKey = useRef<string | null>(null)
  const [cycle, setCycle] = useState(0)
  const [state, setState] = useState<{
    genKey: string | null
    jobs: PlanJob[]
    checking: boolean
    error: ApiError | null
    unknownOutcome: boolean
  }>({
    genKey: null,
    jobs: [],
    checking: false,
    error: null,
    unknownOutcome: false,
  })

  const changeId = generation?.change_id ?? null
  const specVersion = generation?.spec_version ?? null
  const specSha256 = generation?.spec_sha256 ?? null
  const approvalRevision = generation?.approval_revision ?? null
  const planSha256 = generation?.plan_sha256 ?? null
  const activeGenKey = generationKeyOf(generation)
  const hasGeneration =
    changeId !== null &&
    specVersion !== null &&
    specSha256 !== null &&
    approvalRevision !== null &&
    planSha256 !== null
  const activeRun = enabled && hasGeneration

  const refresh = useCallback(() => {
    if (!activeRun) return
    setState((prev) => ({
      ...prev,
      genKey: activeGenKey,
      checking: true,
      error: null,
      unknownOutcome: false,
    }))
    setCycle((v) => v + 1)
  }, [activeRun, activeGenKey])

  const track = useCallback(
    (job: PlanJob) => {
      if (!activeRun) return
      known.current = [
        ...known.current.filter((j) => j.job_id !== job.job_id),
        job,
      ]
      const stillActive = activePlanJob(job)
      setState({
        genKey: activeGenKey,
        jobs: known.current,
        checking: stillActive,
        error: null,
        unknownOutcome: false,
      })
      if (!stillActive) {
        onSettled()
      } else {
        setCycle((v) => v + 1)
      }
    },
    [activeRun, activeGenKey, onSettled]
  )

  useEffect(() => {
    if (
      changeId === null ||
      specVersion === null ||
      specSha256 === null ||
      approvalRevision === null ||
      planSha256 === null
    ) {
      known.current = []
      lastGenKey.current = null
      return
    }
    if (!enabled) {
      return
    }
    if (lastGenKey.current !== activeGenKey) {
      known.current = []
      lastGenKey.current = activeGenKey
    }
    const targetGeneration: PlanGeneration = {
      change_id: changeId,
      spec_version: specVersion,
      spec_sha256: specSha256,
      approval_revision: approvalRevision,
      plan_sha256: planSha256,
    }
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
          ? await api.recover(targetGeneration, controller.signal)
          : await Promise.all(
              previous.map((j) =>
                activePlanJob(j)
                  ? api.get(j, targetGeneration, controller.signal)
                  : j
              )
            )
        if (closed || controller.signal.aborted) return
        first = false
        known.current = jobs
        setState({
          genKey: activeGenKey,
          jobs,
          checking: false,
          error: null,
          unknownOutcome: false,
        })
        if (
          jobs.some(
            (j) =>
              !activePlanJob(j) &&
              previous.some((p) => p.job_id === j.job_id && activePlanJob(p))
          )
        ) {
          onSettled()
        }
        if (jobs.some(activePlanJob)) {
          timer = setTimeout(() => void tick(), 2000)
        }
      } catch (error) {
        if (!closed && !controller.signal.aborted) {
          stopped = true
          const failure = error instanceof ApiError ? error : new ApiError(null)
          const refused = failure.status === 401 || failure.status === 403
          const unknownOutcome =
            !refused && (failure.status === 404 || failure.status === null)
          if (!refused) onSettled()
          setState({
            genKey: activeGenKey,
            jobs: known.current,
            checking: false,
            error: failure,
            unknownOutcome,
          })
        }
      } finally {
        running = false
        if (!closed && !stopped && controller.signal.aborted && isVisible()) {
          void tick()
        }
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
  }, [
    api,
    activeGenKey,
    changeId,
    specVersion,
    specSha256,
    approvalRevision,
    planSha256,
    onSettled,
    cycle,
    enabled,
  ])

  if (!hasGeneration || state.genKey !== activeGenKey) {
    return {
      jobs: [] as PlanJob[],
      checking: false,
      error: null as ApiError | null,
      unknownOutcome: false,
      active: false,
      refresh,
      track,
    }
  }

  if (!enabled) {
    return {
      jobs: state.jobs,
      checking: false,
      error: state.error,
      unknownOutcome: state.unknownOutcome,
      active: false,
      refresh,
      track,
    }
  }

  return {
    jobs: state.jobs,
    checking: state.checking,
    error: state.error,
    unknownOutcome: state.unknownOutcome,
    active: state.checking || state.jobs.some(activePlanJob),
    refresh,
    track,
  }
}
