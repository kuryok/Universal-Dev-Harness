import { act, renderHook } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import { ApiError } from "@/api/client"
import type { PlanJob, PlanJobsClient } from "@/api/plan-jobs"
import { usePlanJob } from "./use-plan-job"

const specSha = "b".repeat(64)
const planSha = "c".repeat(64)
const generation = {
  change_id: "A.legacy",
  spec_version: "1.0.0",
  spec_sha256: specSha,
  approval_revision: 1,
  plan_sha256: planSha,
}

const job = (status: PlanJob["status"] = "RUNNING"): PlanJob => ({
  job_id: "j1",
  kind: "PLAN_RUN_NEXT",
  status,
  request_id: `plan:A.legacy:1:${planSha}:00000000-0000-4000-8000-000000000002`,
  created_at: "2026-12-16T10:00:00Z",
  result: null,
  error: null,
})

const flush = async () => {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
}

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it("polls without overlap, pauses when hidden, and settles when finished", async () => {
  vi.useFakeTimers()
  let hidden = false
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() =>
    hidden ? "hidden" : "visible"
  )
  let finish: (j: PlanJob) => void = () => undefined
  const api = {
    recover: vi.fn().mockResolvedValue([job()]),
    get: vi.fn().mockImplementation(
      () =>
        new Promise<PlanJob>((resolve) => {
          finish = resolve
        })
    ),
  } as unknown as PlanJobsClient
  const settled = vi.fn()
  const { result, unmount } = renderHook(() =>
    usePlanJob(api, generation, settled)
  )

  await flush()
  expect(result.current.active).toBe(true)

  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(api.get).toHaveBeenCalledTimes(1)

  await act(async () => {
    await vi.advanceTimersByTimeAsync(6000)
  })
  expect(api.get).toHaveBeenCalledTimes(1)

  hidden = true
  act(() => document.dispatchEvent(new Event("visibilitychange")))
  await act(async () => finish(job("SUCCEEDED")))
  expect(settled).not.toHaveBeenCalled()

  hidden = false
  act(() => document.dispatchEvent(new Event("visibilitychange")))
  await flush()
  await act(async () => finish(job("SUCCEEDED")))
  await flush()
  expect(settled).toHaveBeenCalledTimes(1)

  unmount()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(4000)
  })
  expect(api.get).toHaveBeenCalledTimes(2)
})

it.each([401, 403])(
  "stops polling immediately after authorization error %i",
  async (status) => {
    vi.useFakeTimers()
    const api = {
      recover: vi.fn().mockRejectedValue(new ApiError(status)),
      get: vi.fn(),
    } as unknown as PlanJobsClient
    const settled = vi.fn()
    const { result } = renderHook(() => usePlanJob(api, generation, settled))
    await flush()
    expect(result.current.error?.status).toBe(status)
    expect(settled).not.toHaveBeenCalled()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000)
    })
    expect(api.recover).toHaveBeenCalledTimes(1)
    expect(api.get).not.toHaveBeenCalled()
  }
)

it("signals unknownOutcome and reconciles when job disappears (404) without retrying", async () => {
  vi.useFakeTimers()
  const api = {
    recover: vi.fn().mockResolvedValue([job()]),
    get: vi.fn().mockRejectedValue(new ApiError(404)),
  } as unknown as PlanJobsClient
  const settled = vi.fn()
  const { result } = renderHook(() => usePlanJob(api, generation, settled))
  await flush()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(result.current.error?.status).toBe(404)
  expect(result.current.unknownOutcome).toBe(true)
  expect(settled).toHaveBeenCalledTimes(1)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(6000)
  })
  expect(api.get).toHaveBeenCalledTimes(1)
})

it("does not poll when generation is null", async () => {
  const api = {
    recover: vi.fn(),
    get: vi.fn(),
  } as unknown as PlanJobsClient
  const { result } = renderHook(() => usePlanJob(api, null, vi.fn()))
  await flush()
  expect(result.current.active).toBe(false)
  expect(api.recover).not.toHaveBeenCalled()
})

it.each([401, 403])(
  "preserves authorization error %i when caller disables polling on refusal",
  async (status) => {
    vi.useFakeTimers()
    const api = {
      recover: vi.fn().mockResolvedValue([job("RUNNING")]),
      get: vi.fn().mockRejectedValue(new ApiError(status)),
    } as unknown as PlanJobsClient
    const settled = vi.fn()
    const { result, rerender } = renderHook(
      ({ enabled }) => usePlanJob(api, generation, settled, enabled),
      { initialProps: { enabled: true } }
    )

    await flush()
    expect(result.current.active).toBe(true)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
    })
    await flush()
    expect(result.current.error?.status).toBe(status)
    expect(settled).not.toHaveBeenCalled()

    rerender({ enabled: false })
    expect(result.current.error?.status).toBe(status)
    expect(result.current.active).toBe(false)
    expect(result.current.checking).toBe(false)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000)
    })
    expect(api.recover).toHaveBeenCalledTimes(1)
    expect(api.get).toHaveBeenCalledTimes(1)
  }
)
