const RUN_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const EXPLANATION_FIELDS = [
  "what_happened",
  "why_it_matters",
  "what_was_verified",
  "safe_next_action",
] as const

export type Explanation = Partial<
  Record<(typeof EXPLANATION_FIELDS)[number], string>
>

type RunSummary = {
  run_id: string
  spec_id: string
  spec_version: string
  created_at: string
  state: string
  ticket_id?: string | null
}

export type Health = {
  status_label: string
  checks_total: number
  checks_ready: number
  alerts: Explanation[]
}

export type Page = {
  runs: RunSummary[]
  limit: number
  offset: number
  total: number
  has_more: boolean
}

export type Detail = {
  run: RunSummary
  delivery_stage: string
  block_explanation: Explanation
  delivery_explanation: Explanation
}

export class ApiError extends Error {
  readonly status: number | null
  readonly explanation: Explanation

  constructor(status: number | null, explanation: Explanation = {}) {
    super("Falha na consulta ao UDH.")
    this.status = status
    this.explanation = explanation
  }
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function natural(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
}

function isRun(value: unknown): value is RunSummary {
  return (
    record(value) &&
    typeof value.run_id === "string" &&
    RUN_ID.test(value.run_id) &&
    typeof value.spec_id === "string" &&
    typeof value.spec_version === "string" &&
    typeof value.created_at === "string" &&
    typeof value.state === "string" &&
    (value.ticket_id === undefined ||
      value.ticket_id === null ||
      typeof value.ticket_id === "string")
  )
}

export function createClient(token: string) {
  function explanation(value: unknown): Explanation {
    const result: Explanation = {}
    if (!record(value)) return result
    for (const field of EXPLANATION_FIELDS) {
      const text = value[field]
      if (typeof text === "string" && text.trim()) {
        result[field] = text.replaceAll(token, "[oculto]")
      }
    }
    return result
  }

  async function get(path: string, signal: AbortSignal): Promise<unknown> {
    let response: Response
    try {
      response = await fetch(path, {
        method: "GET",
        mode: "same-origin",
        credentials: "omit",
        redirect: "error",
        cache: "no-store",
        referrerPolicy: "no-referrer",
        signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
        headers: { Accept: "application/json", "X-UDH-Token": token },
      })
    } catch {
      throw new ApiError(null)
    }

    const body: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      throw new ApiError(
        response.status,
        explanation(record(body) ? body.explanation : null)
      )
    }
    return body
  }

  return {
    async overview(signal: AbortSignal): Promise<Health> {
      const body = await get("/api/overview", signal)
      const health = record(body) ? body.health : null
      if (
        !record(health) ||
        typeof health.status_label !== "string" ||
        !natural(health.checks_total) ||
        !natural(health.checks_ready) ||
        !Array.isArray(health.alerts)
      )
        throw new ApiError(null)

      return {
        status_label: health.status_label,
        checks_total: health.checks_total,
        checks_ready: health.checks_ready,
        alerts: health.alerts.map(explanation),
      }
    },
    async runs(
      limit: number,
      offset: number,
      signal: AbortSignal
    ): Promise<Page> {
      if (!natural(limit) || limit < 1 || limit > 100 || !natural(offset))
        throw new ApiError(null)
      const query = new URLSearchParams({
        limit: String(limit),
        offset: String(offset),
      })
      const body = await get("/api/runs?" + query.toString(), signal)
      if (
        !record(body) ||
        !Array.isArray(body.runs) ||
        !body.runs.every(isRun) ||
        !natural(body.limit) ||
        body.limit === 0 ||
        !natural(body.offset) ||
        !natural(body.total) ||
        typeof body.has_more !== "boolean"
      )
        throw new ApiError(null)

      return {
        runs: body.runs,
        limit: body.limit,
        offset: body.offset,
        total: body.total,
        has_more: body.has_more,
      }
    },
    async detail(id: string, signal: AbortSignal): Promise<Detail> {
      if (!RUN_ID.test(id)) throw new ApiError(null)
      const body = await get("/api/runs/" + id, signal)
      if (
        !record(body) ||
        !isRun(body.run) ||
        body.run.run_id !== id ||
        !record(body.delivery) ||
        typeof body.delivery.delivery_stage !== "string"
      )
        throw new ApiError(null)

      return {
        run: body.run,
        delivery_stage: body.delivery.delivery_stage,
        block_explanation: explanation(body.block_explanation),
        delivery_explanation: explanation(body.delivery_explanation),
      }
    },
  }
}

export type Client = ReturnType<typeof createClient>
