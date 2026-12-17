import {
  ApiError,
  createTransport,
  natural,
  parseExplanation,
  parseReasonCode,
  record,
} from "./client"
import {
  parsePlanRunNextResult,
  UUID,
  type PlanGeneration,
  type PlanRunNextResult,
} from "./plans"

export type PlanJobStatus =
  "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED"

export type PlanJob = {
  job_id: string
  kind: "PLAN_RUN_NEXT"
  status: PlanJobStatus
  request_id: string
  created_at: string
  result: PlanRunNextResult | null
  error: ApiError | null
}

const JOB_STATUSES = [
  "QUEUED",
  "RUNNING",
  "SUCCEEDED",
  "FAILED",
  "CANCELLED",
] as const

export function activePlanJob(job: PlanJob): boolean {
  return job.status === "QUEUED" || job.status === "RUNNING"
}

export function isCorrelatedPlanJob(
  value: Record<string, unknown>,
  gen: PlanGeneration
): boolean {
  const prefix = `plan:${gen.change_id}:${gen.approval_revision}:${gen.plan_sha256}:`
  return (
    value.kind === "PLAN_RUN_NEXT" &&
    value.run_id === null &&
    typeof value.request_id === "string" &&
    value.request_id.startsWith(prefix) &&
    UUID.test(value.request_id.slice(prefix.length))
  )
}

export function parsePlanJobResponse(
  value: unknown,
  gen: PlanGeneration,
  redact: (text: string) => string = (text) => text,
  token = ""
): PlanJob {
  const j = record(value) ? value.job : null
  if (
    !record(j) ||
    typeof j.job_id !== "string" ||
    !/^[a-zA-Z0-9_-]{1,256}$/.test(j.job_id) ||
    !isCorrelatedPlanJob(j, gen) ||
    typeof j.status !== "string" ||
    !(JOB_STATUSES as readonly string[]).includes(j.status) ||
    typeof j.created_at !== "string"
  ) {
    throw new ApiError(null)
  }

  const result =
    j.status === "SUCCEEDED"
      ? parsePlanRunNextResult(j.result, gen, redact)
      : null

  let error: ApiError | null = null
  if (j.error !== null && j.error !== undefined) {
    if (
      !record(j.error) ||
      typeof j.error.error !== "string" ||
      typeof j.error.reason_code !== "string" ||
      !record(j.error.explanation)
    ) {
      throw new ApiError(null)
    }
    const explanation = parseExplanation(j.error.explanation, redact)
    const reasonCode = parseReasonCode(j.error.reason_code, token)
    error = new ApiError(null, explanation, reasonCode)
  }

  return {
    job_id: j.job_id,
    kind: "PLAN_RUN_NEXT",
    status: j.status as PlanJobStatus,
    request_id: String(j.request_id),
    created_at: j.created_at,
    result,
    error,
  }
}

export function createPlanJobsClient(token: string, onRefused?: () => void) {
  const { request, redact } = createTransport(token, onRefused)

  return {
    async get(
      job: PlanJob,
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanJob> {
      const result = parsePlanJobResponse(
        await request(`/api/jobs/${job.job_id}`, signal),
        gen,
        redact,
        token
      )
      if (
        result.job_id !== job.job_id ||
        result.request_id !== job.request_id
      ) {
        throw new ApiError(null)
      }
      return result
    },

    async recover(
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanJob[]> {
      const jobs: PlanJob[] = []
      let offset = 0
      for (;;) {
        const page = await request(
          `/api/jobs?kind=PLAN_RUN_NEXT&limit=50&offset=${offset}`,
          signal
        )
        if (
          !record(page) ||
          !Array.isArray(page.jobs) ||
          page.limit !== 50 ||
          page.offset !== offset ||
          !natural(page.total) ||
          typeof page.has_more !== "boolean"
        ) {
          throw new ApiError(null)
        }
        for (const value of page.jobs) {
          if (record(value) && isCorrelatedPlanJob(value, gen)) {
            jobs.push(parsePlanJobResponse({ job: value }, gen, redact, token))
          }
        }
        if (!page.has_more) break
        if (page.jobs.length === 0 || offset + 50 >= page.total) {
          throw new ApiError(null)
        }
        offset += 50
      }
      return jobs.sort(
        (a, b) =>
          a.created_at.localeCompare(b.created_at) ||
          a.job_id.localeCompare(b.job_id)
      )
    },
  }
}

export type PlanJobsClient = ReturnType<typeof createPlanJobsClient>
