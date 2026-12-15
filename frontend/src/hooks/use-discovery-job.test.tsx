import { act, renderHook } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import { useDiscoveryJob } from "./use-discovery-job"
import type { JobsClient, Job } from "@/api/jobs"
import { ApiError } from "@/api/client"
const id = "00000000-0000-4000-8000-000000000001"
const job = (status = "RUNNING") =>
  ({
    job_id: "j1",
    status,
    kind: "DISCOVERY_ROUND",
    request_id: `discovery:${id}:discover:00000000-0000-4000-8000-000000000002`,
    created_at: "2026",
    result: null,
    error: null,
  }) as Job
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
it("polls without overlap, pauses hidden pages, and refreshes the session on terminal state", async () => {
  vi.useFakeTimers()
  let hidden = false
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() =>
    hidden ? "hidden" : "visible"
  )
  let finish: (j: Job) => void = () => undefined
  const api = {
    recover: vi.fn().mockResolvedValue([job()]),
    get: vi.fn().mockImplementation(
      () =>
        new Promise<Job>((r) => {
          finish = r
        })
    ),
  } as unknown as JobsClient
  const settled = vi.fn()
  const { result, unmount } = renderHook(() =>
    useDiscoveryJob(api, id, settled)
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
  await act(async () => finish(job("FAILED")))
  expect(settled).not.toHaveBeenCalled()
  hidden = false
  act(() => document.dispatchEvent(new Event("visibilitychange")))
  await flush()
  await act(async () => finish(job("FAILED")))
  await flush()
  expect(settled).toHaveBeenCalled()
  unmount()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(4000)
  })
  expect(api.get).toHaveBeenCalledTimes(2)
})
it.each([401, 403])(
  "stops polling after authorization failure %i",
  async (status) => {
    vi.useFakeTimers()
    const api = {
      recover: vi.fn().mockRejectedValue(new ApiError(status)),
      get: vi.fn(),
    } as unknown as JobsClient
    const settled = vi.fn()
    const { result } = renderHook(() => useDiscoveryJob(api, id, settled))
    await flush()
    expect(result.current.error?.status).toBe(status)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000)
    })
    expect(api.recover).toHaveBeenCalledTimes(1)
    expect(api.get).not.toHaveBeenCalled()
  }
)

it("reconciles the session after a missing job without repeating any operation", async () => {
  vi.useFakeTimers()
  const api = {
    recover: vi.fn().mockResolvedValue([job()]),
    get: vi.fn().mockRejectedValue(new ApiError(404)),
  } as unknown as JobsClient
  const settled = vi.fn()
  const { result } = renderHook(() => useDiscoveryJob(api, id, settled))
  await flush()
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000)
  })
  expect(result.current.error?.status).toBe(404)
  expect(settled).toHaveBeenCalledTimes(1)
  await act(async () => {
    await vi.advanceTimersByTimeAsync(6000)
  })
  expect(api.get).toHaveBeenCalledTimes(1)
})
