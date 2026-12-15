import {
  ApiError,
  createTransport,
  natural,
  record,
  type Explanation,
} from "./client"
import {
  KINDS,
  parseSessionResponse,
  UUID,
  type Action,
  type Session,
} from "./discovery"
export type JobStatus =
  "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED"
export type Job = {
  job_id: string
  kind: string
  status: JobStatus
  request_id: string
  created_at: string
  result: Session | null
  error: ApiError | null
}
export function activeJob(job: Job) {
  return job.status === "QUEUED" || job.status === "RUNNING"
}
function correlated(value: Record<string, unknown>, id: string) {
  return (Object.keys(KINDS) as Action[]).some((action) => {
    const prefix = `discovery:${id}:${action}:`
    return (
      value.kind === KINDS[action] &&
      typeof value.request_id === "string" &&
      value.request_id.startsWith(prefix) &&
      UUID.test(value.request_id.slice(prefix.length))
    )
  })
}
export function parseJobResponse(
  value: unknown,
  id: string,
  redact: (text: string) => string = (text) => text
): Job {
  const j = record(value) ? value.job : null
  if (
    !record(j) ||
    typeof j.job_id !== "string" ||
    !/^[a-zA-Z0-9_-]{1,256}$/.test(j.job_id) ||
    !correlated(j, id) ||
    !["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"].includes(
      String(j.status)
    ) ||
    j.run_id !== null ||
    typeof j.created_at !== "string"
  )
    throw new ApiError(null)
  const result =
    j.status === "SUCCEEDED" ? parseSessionResponse(j.result) : null
  if (result && result.session_id !== id) throw new ApiError(null)
  let error: ApiError | null = null
  if (j.error !== null && j.error !== undefined) {
    if (
      !record(j.error) ||
      typeof j.error.error !== "string" ||
      typeof j.error.reason_code !== "string" ||
      !record(j.error.explanation)
    )
      throw new ApiError(null)
    const explanation: Explanation = {}
    for (const key of [
      "what_happened",
      "why_it_matters",
      "what_was_verified",
      "safe_next_action",
    ] as const) {
      const text = j.error.explanation[key]
      if (text !== undefined && typeof text !== "string")
        throw new ApiError(null)
      if (typeof text === "string") explanation[key] = redact(text)
    }
    error = new ApiError(null, explanation)
  }
  return {
    job_id: j.job_id,
    kind: String(j.kind),
    status: j.status as JobStatus,
    request_id: String(j.request_id),
    created_at: j.created_at,
    result,
    error,
  }
}
export function createJobsClient(token: string, onRefused?: () => void) {
  const { request, redact } = createTransport(token, onRefused)
  return {
    async get(job: Job, id: string, signal: AbortSignal) {
      if (!UUID.test(id)) throw new ApiError(null)
      const result = parseJobResponse(
        await request(`/api/jobs/${job.job_id}`, signal),
        id,
        redact
      )
      if (result.job_id !== job.job_id || result.request_id !== job.request_id)
        throw new ApiError(null)
      return result
    },
    async recover(id: string, signal: AbortSignal) {
      if (!UUID.test(id)) throw new ApiError(null)
      const jobs: Job[] = []
      for (const kind of Object.values(KINDS)) {
        let offset = 0
        for (;;) {
          const page = await request(
            `/api/jobs?kind=${kind}&limit=50&offset=${offset}`,
            signal
          )
          if (
            !record(page) ||
            !Array.isArray(page.jobs) ||
            page.limit !== 50 ||
            page.offset !== offset ||
            !natural(page.total) ||
            typeof page.has_more !== "boolean"
          )
            throw new ApiError(null)
          for (const value of page.jobs)
            if (record(value) && correlated(value, id))
              jobs.push(parseJobResponse({ job: value }, id, redact))
          if (!page.has_more) break
          if (page.jobs.length === 0 || offset + 50 >= page.total)
            throw new ApiError(null)
          offset += 50
        }
      }
      return jobs.sort(
        (a, b) =>
          a.created_at.localeCompare(b.created_at) ||
          a.job_id.localeCompare(b.job_id)
      )
    },
  }
}
export type JobsClient = ReturnType<typeof createJobsClient>
