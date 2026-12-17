export const RUN_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export const EXPLANATION_FIELDS = [
  "what_happened",
  "why_it_matters",
  "what_was_verified",
  "safe_next_action",
] as const
export const REASON_CODE = /^[A-Z][A-Z0-9_]{0,95}$/
const PATH_SEGMENT = /^[a-zA-Z0-9][a-zA-Z0-9._-]*$/
const QUERY_STRING = /^[a-zA-Z0-9._=&-]+$/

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
  readonly reasonCode: string | null

  constructor(
    status: number | null,
    explanation: Explanation = {},
    reasonCode: string | null = null
  ) {
    super("Falha na consulta ao UDH.")
    this.status = status
    this.explanation = explanation
    this.reasonCode =
      reasonCode !== null && REASON_CODE.test(reasonCode) ? reasonCode : null
  }
}

export function isSafeApiPath(path: string): boolean {
  if (!path.startsWith("/api/") || path.includes("//")) return false
  const parts = path.split("?")
  if (parts.length > 2) return false
  const [pathname, query] = parts
  if (
    query !== undefined &&
    (!QUERY_STRING.test(query) || query.includes(".."))
  ) {
    return false
  }
  const rest = pathname.slice("/api/".length)
  if (!rest) return false
  const segments = rest.split("/")
  return segments.every(
    (segment) => PATH_SEGMENT.test(segment) && !segment.includes("..")
  )
}

export function parseExplanation(
  value: unknown,
  redact: (text: string) => string
): Explanation {
  const result: Explanation = {}
  if (!record(value)) return result
  for (const field of EXPLANATION_FIELDS) {
    const text = value[field]
    if (typeof text === "string" && text.trim()) {
      result[field] = redact(text)
    }
  }
  return result
}

export function parseReasonCode(value: unknown, token = ""): string | null {
  if (typeof value !== "string" || !REASON_CODE.test(value)) return null
  if (token && value.includes(token)) return null
  return value
}

export function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

export function natural(value: unknown): value is number {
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

export function createTransport(token: string, onRefused?: () => void) {
  const redact = (value: string) =>
    token ? value.replaceAll(token, "[oculto]") : value

  async function request(
    path: string,
    signal: AbortSignal,
    body?: object
  ): Promise<unknown> {
    if (!isSafeApiPath(path)) throw new ApiError(null)
    let response: Response
    try {
      response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        mode: "same-origin",
        credentials: "omit",
        redirect: "error",
        cache: "no-store",
        referrerPolicy: body === undefined ? "no-referrer" : "same-origin",
        signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
        headers: {
          Accept: "application/json",
          "X-UDH-Token": token,
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      })
    } catch {
      throw new ApiError(null)
    }

    const data: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      if (response.status === 401 || response.status === 403) onRefused?.()
      throw new ApiError(
        response.status,
        parseExplanation(record(data) ? data.explanation : null, redact),
        parseReasonCode(record(data) ? data.reason_code : null, token)
      )
    }
    if (data === null) throw new ApiError(null)
    return data
  }
  return {
    request,
    redact,
  }
}

export function createClient(token: string) {
  const { request: get } = createTransport(token)
  function explanation(value: unknown): Explanation {
    const result: Explanation = {}
    if (record(value))
      for (const key of EXPLANATION_FIELDS) {
        if (typeof value[key] === "string")
          result[key] = value[key].replaceAll(token, "[oculto]")
      }
    return result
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
