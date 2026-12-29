import type {
  Detail,
  Explanation,
  Health,
  OverviewFull,
  Page,
  RunSummary,
} from "./types"

export type { Detail, Explanation, Health, OverviewFull, Page, RunSummary }

export const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export const HEX24_RE = /^[0-9a-f]{24}$/
export const SAFE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
export const APP_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/
export const SKILL_ID_RE = /^[a-z0-9][a-z0-9-]{0,63}$/
export const PROVIDER_ID_RE = /^[a-z0-9_-]{1,64}$/

const SAFE_PATH_SEGMENT_RE = /^[A-Za-z0-9._:@-]+$/
const REASON_CODE_RE = /^[A-Z][A-Z0-9_]{0,95}$/
const SESSION_REFUSED_403_CODES = new Set([
  "TOKEN_REQUIRED",
  "TOKEN_INVALID",
  "ORIGIN_DENIED",
  "CROSS_SITE_DENIED",
  "FORBIDDEN",
])

const EXPLANATION_FIELDS = [
  "what_happened",
  "why_it_matters",
  "what_was_verified",
  "safe_next_action",
] as const

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

export class ApiError extends Error {
  readonly status: number | null
  readonly reasonCode: string | null
  readonly explanation: Explanation
  readonly isAbort: boolean
  readonly isTimeout: boolean

  constructor(
    status: number | null,
    explanation: Explanation = {},
    message = "Falha na consulta ao UDH.",
    reasonCode: string | null = null,
    meta: { isAbort?: boolean; isTimeout?: boolean } = {}
  ) {
    super(message)
    this.status = status
    this.reasonCode = reasonCode
    this.explanation = explanation
    this.isAbort = Boolean(meta.isAbort)
    this.isTimeout = Boolean(meta.isTimeout)
  }
}

export function isSessionRefusalError(error: ApiError): boolean {
  if (error.status === 401) return true
  if (error.status === 403) {
    return (
      error.reasonCode === null ||
      SESSION_REFUSED_403_CODES.has(error.reasonCode)
    )
  }
  return false
}

export function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

export function natural(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
}

export function requireUuid(value: string, label = "identificador"): string {
  if (typeof value !== "string" || !UUID_RE.test(value)) {
    throw new ApiError(null, {}, `${label} inválido (UUID esperado).`)
  }
  return value
}

export function requireHex24(value: string, label = "identificador"): string {
  if (typeof value !== "string" || !HEX24_RE.test(value)) {
    throw new ApiError(
      null,
      {},
      `${label} inválido (24 dígitos hexadecimais esperados).`
    )
  }
  return value
}

export function requireSafeSegment(
  value: string,
  label = "identificador",
  pattern: RegExp = SAFE_ID_RE
): string {
  if (
    typeof value !== "string" ||
    !value ||
    hasControlChars(value) ||
    value.includes("..") ||
    value.includes("/") ||
    value.includes("\\") ||
    value.includes("%") ||
    !pattern.test(value)
  ) {
    throw new ApiError(null, {}, `${label} inválido.`)
  }
  return value
}

export function assertSafeRevision(value: number, label = "revisão"): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
    throw new ApiError(
      null,
      {},
      `${label} inválida (inteiro não negativo esperado).`
    )
  }
  return value
}

function isRun(value: unknown): value is RunSummary {
  return (
    record(value) &&
    typeof value.run_id === "string" &&
    UUID_RE.test(value.run_id) &&
    typeof value.spec_id === "string" &&
    typeof value.spec_version === "string" &&
    typeof value.created_at === "string" &&
    typeof value.state === "string" &&
    (value.ticket_id === undefined ||
      value.ticket_id === null ||
      typeof value.ticket_id === "string")
  )
}

export function createRequestId(prefix = "ui"): string {
  const bytes = new Uint8Array(8)
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes)
  } else {
    for (let i = 0; i < bytes.length; i++) {
      bytes[i] = Math.floor(Math.random() * 256)
    }
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")
  return `${prefix}-${hex}`
}

export function createClient(token: string) {
  const encodedToken = token ? encodeURIComponent(token) : ""

  function containsToken(value: string): boolean {
    if (!token || typeof value !== "string" || !value) return false
    return (
      value.includes(token) ||
      (encodedToken !== "" && value.includes(encodedToken))
    )
  }

  function redact(text: string): string {
    if (!token) return text
    let out = text.replaceAll(token, "[oculto]")
    if (encodedToken && encodedToken !== token) {
      out = out.replaceAll(encodedToken, "[oculto]")
    }
    return out
  }

  function sanitizeReasonCode(value: unknown): string | null {
    if (typeof value !== "string") return null
    const trimmed = value.trim()
    if (!REASON_CODE_RE.test(trimmed) || containsToken(trimmed)) {
      return null
    }
    return trimmed
  }

  function assertSafeApiPath(path: string): void {
    if (
      typeof path !== "string" ||
      !path.startsWith("/api/") ||
      path.includes("#") ||
      path.includes("\\") ||
      hasControlChars(path) ||
      containsToken(path)
    ) {
      throw new ApiError(null, {}, "Caminho de API inválido.")
    }

    const qIdx = path.indexOf("?")
    const pathname = qIdx === -1 ? path : path.slice(0, qIdx)

    if (
      pathname.includes("//") ||
      pathname.includes("%") ||
      pathname.endsWith("/")
    ) {
      throw new ApiError(null, {}, "Caminho de API inválido.")
    }

    const segments = pathname.slice("/api/".length).split("/")
    if (segments.length === 0) {
      throw new ApiError(null, {}, "Caminho de API inválido.")
    }

    for (const seg of segments) {
      if (
        !seg ||
        seg === "." ||
        seg === ".." ||
        seg.includes("..") ||
        !SAFE_PATH_SEGMENT_RE.test(seg)
      ) {
        throw new ApiError(null, {}, "Caminho de API inválido.")
      }
    }
  }

  function explanation(value: unknown): Explanation {
    const result: Explanation = {}
    if (!record(value)) return result
    for (const field of EXPLANATION_FIELDS) {
      const text = value[field]
      if (typeof text === "string" && text.trim()) {
        result[field] = redact(text)
      }
    }
    if (typeof value.category === "string" && value.category.trim()) {
      result.category = redact(value.category)
    }
    if (
      typeof value.category_label === "string" &&
      value.category_label.trim()
    ) {
      result.category_label = redact(value.category_label)
    }
    const safeCode = sanitizeReasonCode(value.reason_code)
    if (safeCode) {
      result.reason_code = safeCode
    }
    if (typeof value.severity === "string" && value.severity.trim()) {
      result.severity = redact(value.severity)
    }
    if (typeof value.allows_bypass === "boolean") {
      result.allows_bypass = value.allows_bypass
    }
    if (typeof value.unblock_note === "string" && value.unblock_note.trim()) {
      result.unblock_note = redact(value.unblock_note)
    }
    return result
  }

  async function request<T = unknown>(
    method: "GET" | "POST" | "PUT" | "DELETE",
    path: string,
    options: {
      body?: unknown
      signal?: AbortSignal
      timeoutMs?: number
    } = {}
  ): Promise<{ status: number; data: T }> {
    assertSafeApiPath(path)

    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-UDH-Token": token,
    }
    const init: RequestInit = {
      method,
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
      referrerPolicy: method === "GET" ? "no-referrer" : "same-origin",
      headers,
    }

    const timeoutSignal = AbortSignal.timeout(options.timeoutMs ?? 15_000)
    init.signal = options.signal
      ? AbortSignal.any([options.signal, timeoutSignal])
      : timeoutSignal

    if (method !== "GET" && options.body !== undefined) {
      headers["Content-Type"] = "application/json"
      init.body = JSON.stringify(options.body)
    }

    let response: Response
    try {
      response = await fetch(path, init)
    } catch (err) {
      const errName =
        err instanceof Error || err instanceof DOMException ? err.name : ""
      if (
        options.signal?.aborted ||
        (errName === "AbortError" && !timeoutSignal.aborted)
      ) {
        throw new ApiError(null, {}, "Operação cancelada.", "REQUEST_ABORTED", {
          isAbort: true,
        })
      }
      if (timeoutSignal.aborted || errName === "TimeoutError") {
        const timeoutMsg =
          method === "GET"
            ? "Tempo limite esgotado ao consultar o UDH. Tente novamente."
            : "Tempo limite esgotado durante a operação. O resultado no Core é desconhecido — atualize o estado antes de repetir."
        throw new ApiError(
          null,
          {},
          timeoutMsg,
          method === "GET" ? "REQUEST_TIMEOUT" : "MUTATION_TIMEOUT_UNKNOWN",
          { isTimeout: true }
        )
      }
      throw new ApiError(null)
    }

    const raw: unknown = await response.json().catch(() => null)
    if (!response.ok) {
      const errObj = record(raw) ? raw : null
      const msg =
        errObj && typeof errObj.error === "string"
          ? redact(errObj.error)
          : "Falha na consulta ao UDH."
      const code = errObj ? sanitizeReasonCode(errObj.reason_code) : null
      throw new ApiError(
        response.status,
        explanation(errObj ? errObj.explanation : null),
        msg,
        code
      )
    }
    return { status: response.status, data: raw as T }
  }

  async function get<T = unknown>(
    path: string,
    signal?: AbortSignal,
    timeoutMs?: number
  ): Promise<T> {
    const res = await request<T>("GET", path, { signal, timeoutMs })
    return res.data
  }

  async function post<T = unknown>(
    path: string,
    body: unknown = {},
    signal?: AbortSignal,
    timeoutMs?: number
  ): Promise<T> {
    const res = await request<T>("POST", path, { body, signal, timeoutMs })
    return res.data
  }

  async function put<T = unknown>(
    path: string,
    body: unknown = {},
    signal?: AbortSignal
  ): Promise<T> {
    const res = await request<T>("PUT", path, { body, signal })
    return res.data
  }

  async function del<T = unknown>(
    path: string,
    body: unknown = {},
    signal?: AbortSignal
  ): Promise<T> {
    const res = await request<T>("DELETE", path, { body, signal })
    return res.data
  }

  return {
    containsToken,
    redact,
    explanation,
    request,
    get,
    post,
    put,
    del,

    async overview(signal?: AbortSignal): Promise<Health> {
      const body = await get<unknown>("/api/overview", signal)
      const health = record(body) ? body.health : null
      if (
        !record(health) ||
        typeof health.status_label !== "string" ||
        !natural(health.checks_total) ||
        !natural(health.checks_ready) ||
        !Array.isArray(health.alerts)
      ) {
        throw new ApiError(null)
      }

      return {
        overall_status:
          typeof health.overall_status === "string"
            ? health.overall_status
            : undefined,
        status_label: health.status_label,
        checks_total: health.checks_total,
        checks_ready: health.checks_ready,
        alerts: health.alerts.map(explanation),
      }
    },

    async overviewFull(signal?: AbortSignal): Promise<OverviewFull> {
      const body = await get<unknown>("/api/overview", signal)
      const health = record(body) ? body.health : null
      if (
        !record(body) ||
        !record(health) ||
        typeof health.status_label !== "string" ||
        !natural(health.checks_total) ||
        !natural(health.checks_ready) ||
        !Array.isArray(health.alerts)
      ) {
        throw new ApiError(null)
      }

      const rawCounts = record(body.counts) ? body.counts : {}
      const counts: Record<string, number> = {}
      for (const [k, v] of Object.entries(rawCounts)) {
        if (typeof v === "number") counts[k] = v
      }

      return {
        health: {
          overall_status:
            typeof health.overall_status === "string"
              ? health.overall_status
              : undefined,
          status_label: health.status_label,
          checks_total: health.checks_total,
          checks_ready: health.checks_ready,
          alerts: health.alerts.map(explanation),
        },
        counts,
        runs: Array.isArray(body.runs) ? body.runs.filter(isRun) : [],
        has_default_at: Boolean(body.has_default_at),
        has_trusted_smoke_checks: Boolean(body.has_trusted_smoke_checks),
      }
    },

    async runs(
      limit: number,
      offset: number,
      signal?: AbortSignal,
      filters?: { state?: string; spec_id?: string; ticket_id?: string }
    ): Promise<Page> {
      if (!natural(limit) || limit < 1 || limit > 200 || !natural(offset)) {
        throw new ApiError(null)
      }
      const query = new URLSearchParams({
        limit: String(limit),
        offset: String(offset),
      })
      if (filters?.state) query.set("state", filters.state)
      if (filters?.spec_id) query.set("spec_id", filters.spec_id)
      if (filters?.ticket_id) query.set("ticket_id", filters.ticket_id)

      const body = await get<unknown>("/api/runs?" + query.toString(), signal)
      if (
        !record(body) ||
        !Array.isArray(body.runs) ||
        !body.runs.every(isRun) ||
        !natural(body.limit) ||
        body.limit === 0 ||
        !natural(body.offset) ||
        !natural(body.total) ||
        typeof body.has_more !== "boolean"
      ) {
        throw new ApiError(null)
      }

      return {
        runs: body.runs,
        limit: body.limit,
        offset: body.offset,
        total: body.total,
        has_more: body.has_more,
      }
    },

    async detail(id: string, signal?: AbortSignal): Promise<Detail> {
      const safeId = requireUuid(id, "run_id")
      const body = await get<unknown>("/api/runs/" + safeId, signal)
      if (
        !record(body) ||
        !isRun(body.run) ||
        body.run.run_id !== safeId ||
        !record(body.delivery) ||
        typeof body.delivery.delivery_stage !== "string"
      ) {
        throw new ApiError(null)
      }

      return {
        run: body.run as Detail["run"],
        delivery_stage: body.delivery.delivery_stage,
        delivery: body.delivery as Detail["delivery"],
        block_explanation: explanation(body.block_explanation),
        delivery_explanation: explanation(body.delivery_explanation),
        previews: Array.isArray(body.previews)
          ? (body.previews as Detail["previews"])
          : [],
      }
    },
  }
}

export type Client = ReturnType<typeof createClient>
