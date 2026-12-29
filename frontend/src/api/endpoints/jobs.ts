import { createRequestId, requireUuid, type Client } from "../client"
import type { JobEventRecord, JobRecord } from "../types"

export function createJobsApi(client: Client) {
  return {
    listJobs: (
      params: {
        status?: string
        kind?: string
        run_id?: string
        limit?: number
        offset?: number
      } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (params.status) q.set("status", params.status)
      if (params.kind) q.set("kind", params.kind)
      if (params.run_id) q.set("run_id", params.run_id)
      if (params.limit !== undefined) q.set("limit", String(params.limit))
      if (params.offset !== undefined) q.set("offset", String(params.offset))
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<{
        jobs: JobRecord[]
        total: number
        limit: number
        offset: number
        has_more: boolean
      }>(`/api/jobs${suffix}`, signal)
    },

    createJob: (params: {
      kind: string
      run_id?: string | null
      payload?: Record<string, unknown>
      request_id?: string
    }) =>
      client.post<{ job: JobRecord }>("/api/jobs", {
        kind: params.kind,
        request_id: params.request_id ?? createRequestId("job"),
        ...(params.run_id
          ? { run_id: requireUuid(params.run_id, "run_id") }
          : {}),
        ...(params.payload ? { payload: params.payload } : {}),
      }),

    getJob: (jobId: string, signal?: AbortSignal) => {
      const safeId = requireUuid(jobId, "job_id")
      return client.get<{ job: JobRecord }>(`/api/jobs/${safeId}`, signal)
    },

    cancelJob: (jobId: string) => {
      const safeId = requireUuid(jobId, "job_id")
      return client.post<{ job: JobRecord }>(`/api/jobs/${safeId}/cancel`, {})
    },

    listEvents: (
      params: { since_seq?: number; limit?: number } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (params.since_seq !== undefined)
        q.set("since_seq", String(params.since_seq))
      if (params.limit !== undefined) q.set("limit", String(params.limit))
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<{
        events: JobEventRecord[]
        latest_seq: number
        oldest_seq: number | null
        has_more: boolean
        truncated: boolean
      }>(`/api/events${suffix}`, signal)
    },
  }
}
