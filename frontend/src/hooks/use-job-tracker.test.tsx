import { act, renderHook, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ApiError, createClient } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import type { JobRecord } from "@/api/types"
import { useJobTracker } from "@/hooks/use-job-tracker"

const token1 = "a".repeat(64)
const token2 = "b".repeat(64)
const jobA = "00000000-0000-4000-8000-000000000301"
const jobB = "00000000-0000-4000-8000-000000000302"

function ok(body: unknown, status = 200) {
  return Response.json(body, { status })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function makeJob(
  jobId: string,
  status: JobRecord["status"],
  kind = "VERIFY_RUN"
): JobRecord {
  return {
    job_id: jobId,
    kind,
    status,
    request_id: `req-${jobId.slice(-4)}`,
    run_id: null,
    created_at: "2026-12-29T12:00:00Z",
  }
}

function setVisibilityState(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: state,
  })
}

async function flushMicrotasks(turns = 6) {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve()
  }
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  setVisibilityState("visible")
})

describe("useJobTracker", () => {
  it.each(["feed paginado", "evento após a primeira consulta"])(
    "anuncia a conclusão de um job externo na mesma atualização: %s",
    async (scenario) => {
      const external = makeJob(jobA, "FAILED")
      const recentEvents = deferred<void>()
      const firstEventsRead = deferred<void>()
      const onSettled = vi.fn()
      let startedRefresh = false
      let finished = false
      const historySize = scenario === "feed paginado" ? 210 : 0
      const event = (seq: number, job: JobRecord) => ({
        seq,
        event_type: `JOB_${job.status}`,
        job_id: job.job_id,
        job_kind: job.kind,
        job_status: job.status,
        created_at: job.created_at,
        run_id: job.run_id,
        reason_code: null,
        summary: job.status,
      })
      const history = Array.from({ length: historySize }, (_, index) =>
        event(index + 1, makeJob(jobB, "SUCCEEDED"))
      )
      vi.stubGlobal(
        "fetch",
        vi.fn<typeof fetch>(async (input) => {
          const url = String(input)
          if (url.startsWith("/api/events?")) {
            const since = Number(
              new URLSearchParams(url.split("?")[1]).get("since_seq")
            )
            const events = startedRefresh
              ? [
                  ...history,
                  ...(finished ? [event(historySize + 1, external)] : []),
                ]
              : []
            const page = events.filter((item) => item.seq > since).slice(0, 100)
            if (startedRefresh) firstEventsRead.resolve()
            return ok({
              events: page,
              latest_seq: events.length,
              has_more: since + page.length < events.length,
            })
          }
          if (startedRefresh && scenario !== "feed paginado")
            await recentEvents.promise
          return ok({ jobs: finished ? [external] : [], has_more: false })
        })
      )
      const api = createUdhApi(createClient(token1))
      const { result } = renderHook(() => useJobTracker(api, onSettled))
      await act(async () => result.current.refreshJobs())

      startedRefresh = true
      finished = scenario === "feed paginado"
      await act(async () => {
        const refresh = result.current.refreshJobs()
        await firstEventsRead.promise
        finished = true
        recentEvents.resolve()
        await refresh
      })
      expect(result.current.jobs).toEqual([external])
      expect(result.current.polling).toBe(false)
      expect(onSettled).toHaveBeenCalledExactlyOnceWith(external)
    }
  )

  it.each([0, 210])(
    "notifica na montagem a conclusão posterior ao primeiro snapshot de %i eventos",
    async (historySize) => {
      let eventReads = 0
      const onSettled = vi.fn()
      const external = makeJob(jobA, "SUCCEEDED")
      const events = Array.from({ length: historySize + 1 }, (_, index) => ({
        seq: index + 1,
        event_type: "JOB_SUCCEEDED",
        job_id: index < historySize ? jobB : jobA,
        job_kind: external.kind,
        job_status: external.status,
        created_at: external.created_at,
        run_id: null,
        reason_code: null,
        summary: "Concluído",
      }))
      vi.stubGlobal(
        "fetch",
        vi.fn<typeof fetch>((input) => {
          const url = String(input)
          if (!url.startsWith("/api/events?")) {
            return Promise.resolve(ok({ jobs: [external], has_more: false }))
          }
          const since = Number(
            new URLSearchParams(url.split("?")[1]).get("since_seq")
          )
          const latest = eventReads++ === 0 ? historySize : historySize + 1
          const page = events
            .filter(({ seq }) => seq > since && seq <= latest)
            .slice(0, 100)
          const last = page.at(-1)?.seq ?? since
          return Promise.resolve(
            ok({ events: page, latest_seq: latest, has_more: last < latest })
          )
        })
      )
      const api = createUdhApi(createClient(token1))
      const { result } = renderHook(() => useJobTracker(api, onSettled))
      await act(async () => result.current.refreshJobs())
      expect(onSettled).toHaveBeenCalledExactlyOnceWith(external)
    }
  )

  it("não anuncia como recém-concluído um job histórico que reaparece na primeira página", async () => {
    const onSettled = vi.fn()
    let firstSync = true
    const historical = Array.from({ length: 30 }, (_, index) =>
      makeJob(
        `00000000-0000-4000-8000-${String(index + 1000).padStart(12, "0")}`,
        "SUCCEEDED"
      )
    )
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>((input) => {
        const url = String(input)
        if (url.includes("status=RUNNING")) {
          return Promise.resolve(
            ok({
              jobs: firstSync ? [makeJob(jobA, "RUNNING")] : [],
              has_more: false,
            })
          )
        }
        if (url.includes("status=QUEUED"))
          return Promise.resolve(ok({ jobs: [], has_more: false }))
        if (url.startsWith("/api/jobs?")) {
          return Promise.resolve(
            ok({
              jobs: firstSync
                ? historical
                : [...historical.slice(1), makeJob(jobB, "SUCCEEDED")],
              has_more: true,
            })
          )
        }
        if (url === `/api/jobs/${jobA}`) {
          return Promise.resolve(ok({ job: makeJob(jobA, "SUCCEEDED") }))
        }
        return Promise.resolve(ok({ events: [], latest_seq: 0 }))
      })
    )
    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api, onSettled))
    await waitFor(() => expect(result.current.hasActive).toBe(true))

    firstSync = false
    await act(async () => result.current.refreshJobs())
    expect(result.current.hasActive).toBe(false)
    expect(onSettled).toHaveBeenCalledExactlyOnceWith(
      makeJob(jobA, "SUCCEEDED")
    )
  })

  it("descobre um job ativo que sai do limite da página durante a sincronização inicial", async () => {
    const historical = Array.from({ length: 30 }, (_, index) =>
      makeJob(
        `00000000-0000-4000-8000-${String(index + 1000).padStart(12, "0")}`,
        "SUCCEEDED"
      )
    )
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>((input) => {
        const url = String(input)
        if (url.includes("status=QUEUED")) {
          return Promise.resolve(
            ok({ jobs: [makeJob(jobA, "QUEUED")], has_more: false })
          )
        }
        if (url.includes("status=RUNNING")) {
          return Promise.resolve(
            ok({ jobs: [makeJob(jobA, "RUNNING")], has_more: false })
          )
        }
        if (url.includes("offset=30")) {
          return Promise.resolve(ok({ jobs: [], has_more: false }))
        }
        if (url.startsWith("/api/jobs?")) {
          return Promise.resolve(ok({ jobs: historical, has_more: true }))
        }
        return Promise.resolve(ok({ events: [] }))
      })
    )
    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api))

    await waitFor(() => expect(result.current.polling).toBe(true))
    expect(result.current.jobs).toContainEqual(makeJob(jobA, "RUNNING"))
  })

  it("propaga o cancelamento terminal antes de a última consulta em andamento terminar", async () => {
    const held = deferred<Response>()
    const onSettled = vi.fn()
    let reads = 0
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>((input) => {
        const url = String(input)
        if (url === `/api/jobs/${jobA}/cancel`) {
          return Promise.resolve(ok({ job: makeJob(jobA, "CANCELLED") }))
        }
        if (url.startsWith("/api/jobs?")) {
          reads += 1
          return reads === 1
            ? Promise.resolve(
                ok({ jobs: [makeJob(jobA, "QUEUED")], has_more: false })
              )
            : held.promise
        }
        return Promise.resolve(ok({ events: [] }))
      })
    )
    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api, onSettled))

    await waitFor(() => expect(result.current.hasActive).toBe(true))
    act(() => {
      void result.current.refreshJobs()
    })
    await act(async () => result.current.cancelJob(jobA))
    expect(onSettled).toHaveBeenCalledExactlyOnceWith(
      makeJob(jobA, "CANCELLED")
    )
    await act(async () => {
      held.resolve(ok({ jobs: [makeJob(jobA, "QUEUED")], has_more: false }))
      await result.current.refreshJobs()
    })
    expect(result.current.jobs).toEqual([makeJob(jobA, "CANCELLED")])
    expect(onSettled).toHaveBeenCalledTimes(1)
  })

  it("aborta a consulta ainda pendente quando a sincronização falha", async () => {
    const poll = vi.fn<typeof fetch>((input, init) => {
      if (String(input).startsWith("/api/events?")) {
        return new Promise<Response>((_, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"))
          })
        })
      }
      return Promise.resolve(ok({ error: "Serviço indisponível." }, 503))
    })
    vi.stubGlobal("fetch", poll)
    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api))

    await waitFor(() => expect(result.current.pollError?.status).toBe(503))
    const eventsRequest = poll.mock.calls.find(([url]) =>
      String(url).startsWith("/api/events?")
    )
    expect(eventsRequest?.[1]?.signal?.aborted).toBe(true)
  })

  it("preserva jobs iniciados durante a consulta e verifica por ID os ausentes da página", async () => {
    const firstPage = deferred<Response>()
    const onSettled = vi.fn()
    const fetchMock = vi.fn<typeof fetch>((input) => {
      const url = String(input)
      if (url.startsWith("/api/jobs?"))
        return firstPage.promise.then((res) => res.clone())
      if (url === `/api/jobs/${jobA}`) {
        return Promise.resolve(ok({ job: makeJob(jobA, "SUCCEEDED") }))
      }
      return Promise.resolve(ok({ events: [] }))
    })
    vi.stubGlobal("fetch", fetchMock)
    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api, onSettled))

    act(() => result.current.trackJob(makeJob(jobA, "QUEUED")))
    await act(async () => {
      firstPage.resolve(ok({ jobs: [], has_more: true }))
      await result.current.refreshJobs()
    })
    expect(result.current.jobs).toEqual([makeJob(jobA, "QUEUED")])
    expect(result.current.unknownJobIds).toEqual([])
    expect(fetchMock).not.toHaveBeenCalledWith(
      `/api/jobs/${jobA}`,
      expect.anything()
    )

    await act(async () => result.current.refreshJobs())
    expect(result.current.jobs).toEqual([makeJob(jobA, "SUCCEEDED")])
    expect(result.current.unknownJobIds).toEqual([])
    expect(onSettled).toHaveBeenCalledExactlyOnceWith(
      makeJob(jobA, "SUCCEEDED")
    )
  })

  it("syncs on mount, polls active jobs without overlapping in-flight requests, and re-syncs on visibilitychange", async () => {
    vi.useFakeTimers()
    setVisibilityState("visible")

    let listJobsCalls = 0
    const slowPoll = deferred<Response>()
    let phase: "running-1" | "slow-poll" | "running-2" | "done" = "running-1"

    const fetchMock = vi.fn<typeof fetch>((input) => {
      const url = String(input)
      if (url.startsWith("/api/jobs?")) {
        listJobsCalls += 1
        if (phase === "running-1") {
          phase = "slow-poll"
          return Promise.resolve(
            ok({
              jobs: [makeJob(jobA, "RUNNING")],
              total: 1,
              limit: 30,
              offset: 0,
              has_more: false,
            })
          )
        }
        if (phase === "slow-poll") {
          return slowPoll.promise
        }
        if (phase === "running-2") {
          return Promise.resolve(
            ok({
              jobs: [makeJob(jobA, "RUNNING")],
              total: 1,
              limit: 30,
              offset: 0,
              has_more: false,
            })
          )
        }
        return Promise.resolve(
          ok({
            jobs: [makeJob(jobA, "SUCCEEDED")],
            total: 1,
            limit: 30,
            offset: 0,
            has_more: false,
          })
        )
      }
      if (url.startsWith("/api/events?")) {
        return Promise.resolve(
          ok({
            events: [],
            latest_seq: 0,
            oldest_seq: null,
            has_more: false,
            truncated: false,
          })
        )
      }
      return Promise.resolve(ok({}))
    })
    vi.stubGlobal("fetch", fetchMock)

    const api = createUdhApi(createClient(token1))
    const settled: string[] = []
    const { result } = renderHook(() =>
      useJobTracker(api, (job) => settled.push(job.job_id))
    )

    // Initial sync on mount
    await act(async () => {
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(1)
    expect(result.current.hasActive).toBe(true)
    expect(result.current.polling).toBe(true)

    // First interval tick triggers slowPoll; subsequent ticks MUST NOT overlap
    await act(async () => {
      vi.advanceTimersByTime(1500)
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(2)

    await act(async () => {
      vi.advanceTimersByTime(4500)
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(2)

    // Resolve slowPoll
    phase = "running-2"
    await act(async () => {
      slowPoll.resolve(
        ok({
          jobs: [makeJob(jobA, "RUNNING")],
          total: 1,
          limit: 30,
          offset: 0,
          has_more: false,
        })
      )
      await flushMicrotasks()
    })

    // Hidden tab skips polling ticks
    setVisibilityState("hidden")
    await act(async () => {
      vi.advanceTimersByTime(3000)
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(2)

    // Becoming visible immediately triggers a re-sync and settles jobA
    phase = "done"
    setVisibilityState("visible")
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"))
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(3)
    expect(settled).toEqual([jobA])
    expect(result.current.hasActive).toBe(false)
    expect(result.current.polling).toBe(false)

    // No further polling after job settles
    await act(async () => {
      vi.advanceTimersByTime(6000)
      await flushMicrotasks()
    })
    expect(listJobsCalls).toBe(3)
  })

  it.each([
    [401, "TOKEN_REQUIRED"],
    [403, "TOKEN_INVALID"],
  ])(
    "stops polling immediately on HTTP %i (%s) and propagates pollError",
    async (status, reasonCode) => {
      vi.useFakeTimers()
      let listJobsCalls = 0
      const fetchMock = vi.fn<typeof fetch>((input) => {
        const url = String(input)
        if (url.startsWith("/api/jobs?")) {
          listJobsCalls += 1
          if (listJobsCalls === 1) {
            return Promise.resolve(
              ok({
                jobs: [makeJob(jobA, "RUNNING")],
                total: 1,
                limit: 30,
                offset: 0,
                has_more: false,
              })
            )
          }
          return Promise.resolve(
            ok({ error: "Sessão recusada.", reason_code: reasonCode }, status)
          )
        }
        return Promise.resolve(
          ok({
            events: [],
            latest_seq: 0,
            oldest_seq: null,
            has_more: false,
            truncated: false,
          })
        )
      })
      vi.stubGlobal("fetch", fetchMock)

      const api = createUdhApi(createClient(token1))
      const { result } = renderHook(() => useJobTracker(api))

      await act(async () => {
        await flushMicrotasks()
      })
      expect(result.current.polling).toBe(true)
      expect(listJobsCalls).toBe(1)

      // Next interval hits 401/403 and must stop polling immediately
      await act(async () => {
        vi.advanceTimersByTime(1500)
        await flushMicrotasks()
      })
      expect(listJobsCalls).toBe(2)
      expect(result.current.polling).toBe(false)
      expect(result.current.pollError).toBeInstanceOf(ApiError)
      expect(result.current.pollError?.status).toBe(status)
      expect(result.current.pollError?.reasonCode).toBe(reasonCode)

      // Further timer ticks and visibilitychange MUST NOT poll again
      await act(async () => {
        vi.advanceTimersByTime(10_000)
        document.dispatchEvent(new Event("visibilitychange"))
        await flushMicrotasks()
      })
      expect(listJobsCalls).toBe(2)
    }
  )

  it("detects disappearance of an active job (restart/eviction) and populates unknownJobIds and trackerNotice", async () => {
    let callNum = 0
    const fetchMock = vi.fn<typeof fetch>((input) => {
      const url = String(input)
      if (url === `/api/jobs/${jobA}`) {
        return Promise.resolve(ok({ reason_code: "JOB_NOT_FOUND" }, 404))
      }
      if (url.startsWith("/api/jobs?")) {
        callNum += 1
        if (callNum === 1) {
          return Promise.resolve(
            ok({
              jobs: [makeJob(jobA, "RUNNING")],
              total: 1,
              limit: 30,
              offset: 0,
              has_more: false,
            })
          )
        }
        return Promise.resolve(
          ok({
            jobs: [],
            total: 0,
            limit: 30,
            offset: 0,
            has_more: false,
          })
        )
      }
      return Promise.resolve(
        ok({
          events: [],
          latest_seq: 0,
          oldest_seq: null,
          has_more: false,
          truncated: false,
        })
      )
    })
    vi.stubGlobal("fetch", fetchMock)

    const api = createUdhApi(createClient(token1))
    const { result } = renderHook(() => useJobTracker(api))

    await waitFor(() => expect(result.current.jobs).toHaveLength(1))
    expect(result.current.unknownJobIds).toEqual([])
    expect(result.current.trackerNotice).toBeNull()

    await act(async () => {
      await result.current.refreshJobs()
    })

    expect(result.current.unknownJobIds).toEqual([jobA])
    expect(result.current.trackerNotice).toMatch(/não encontrado\(s\)/i)
    expect(result.current.trackerNotice).toMatch(/Resultado desconhecido/i)
    expect(result.current.trackerNotice).toContain(jobA.slice(0, 8))
  })

  it("resets refs and state when api changes and keeps in-flight guard intact for the new api", async () => {
    let api1PendingAborted = false
    const api2MountJobs = deferred<Response>()
    let api1JobCalls = 0
    let api2JobCalls = 0
    const api2EventUrls: string[] = []

    const fetchMock = vi.fn<typeof fetch>((input, init) => {
      const url = String(input)
      const hdrs = init?.headers as Record<string, string> | undefined
      const tok = hdrs?.["X-UDH-Token"]

      if (tok === token1) {
        if (url.startsWith("/api/jobs?")) {
          api1JobCalls += 1
          if (api1JobCalls === 1) {
            return Promise.resolve(
              ok({
                jobs: [makeJob(jobA, "RUNNING")],
                total: 1,
                limit: 30,
                offset: 0,
                has_more: false,
              })
            )
          }
          return new Promise<Response>((_res, rej) => {
            init?.signal?.addEventListener("abort", () => {
              api1PendingAborted = true
              rej(new DOMException("Aborted", "AbortError"))
            })
          })
        }
        return Promise.resolve(
          ok({
            events: [
              {
                seq: 10,
                event_type: "JOB_RUNNING",
                created_at: "2026-12-29T12:00:00Z",
                job_id: jobA,
                job_kind: "VERIFY_RUN",
                job_status: "RUNNING",
                run_id: null,
                reason_code: null,
                summary: "em curso",
              },
            ],
            latest_seq: 10,
            oldest_seq: 10,
            has_more: false,
            truncated: false,
          })
        )
      }

      // token2 (new api instance)
      if (url.startsWith("/api/jobs?")) {
        api2JobCalls += 1
        return api2MountJobs.promise
      }
      if (url.startsWith("/api/events?")) {
        api2EventUrls.push(url)
        return Promise.resolve(
          ok({
            events: [],
            latest_seq: 0,
            oldest_seq: null,
            has_more: false,
            truncated: false,
          })
        )
      }
      return Promise.resolve(ok({}))
    })
    vi.stubGlobal("fetch", fetchMock)

    const api1 = createUdhApi(createClient(token1))
    const api2 = createUdhApi(createClient(token2))

    const { result, rerender } = renderHook(({ api }) => useJobTracker(api), {
      initialProps: { api: api1 },
    })

    await waitFor(() => expect(result.current.events).toHaveLength(1))
    expect(result.current.jobs.map((j) => j.job_id)).toEqual([jobA])

    // Start an in-flight refresh on api1 that will still be pending when api switches
    act(() => {
      void result.current.refreshJobs()
    })
    expect(api1JobCalls).toBe(2)

    // Switch to api2: state resets immediately, api1 request aborts, api2 sync starts with since_seq=0
    rerender({ api: api2 })
    await act(async () => {
      await flushMicrotasks()
    })

    expect(api1PendingAborted).toBe(true)
    expect(result.current.jobs).toEqual([])
    expect(result.current.events).toEqual([])
    expect(api2JobCalls).toBe(1)
    expect(api2EventUrls[0]).toContain("since_seq=0")

    // Triggering visibilitychange while api2 mount sync is still in-flight MUST NOT overlap
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"))
      await flushMicrotasks()
    })
    expect(api2JobCalls).toBe(1)

    // Complete api2 mount sync -> only api2 jobs appear, no vanished notice from api1's jobA
    await act(async () => {
      api2MountJobs.resolve(
        ok({
          jobs: [makeJob(jobB, "SUCCEEDED", "DOCTOR_CONFORMANCE")],
          total: 1,
          limit: 30,
          offset: 0,
          has_more: false,
        })
      )
      await flushMicrotasks()
    })

    expect(result.current.jobs.map((j) => j.job_id)).toEqual([jobB])
    expect(result.current.unknownJobIds).toEqual([])
    expect(result.current.trackerNotice).toBeNull()
  })
})
