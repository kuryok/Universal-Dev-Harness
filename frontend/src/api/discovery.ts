import { ApiError, createTransport, natural, record } from "./client"

export const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/
const HASH = /^[a-f0-9]{64}$/
const CHANGE_ID = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
export type DiscoveryStatus = "DISCOVERY" | "DRAFT" | "SPEC_READY"
export type Gap = {
  id: string
  impact: string
  reason: string
  question: string
  answer: string | null
  confirmed_answer_sha256: string | null
}
export type Draft = {
  proposal: string
  tasks: string
  specs: Record<string, string>
  design?: string
}
export type Session = {
  session_id: string
  change_id: string
  revision: number
  status: DiscoveryStatus
  rounds: number
  discovery_attempts: number
  draft_attempts: number
  ready_for_document_review: boolean
  snapshot_sha256: string | null
  open_gaps: Gap[]
  draft: Draft | null
  approval: { ref: string; revision: string; sha256: string } | null
  handoff: {
    request_id: string
    requested_revision: number
    snapshot_sha256: string
    cli_version: string | null
  } | null
}
export type SessionSummary = Pick<
  Session,
  | "session_id"
  | "change_id"
  | "revision"
  | "status"
  | "rounds"
  | "ready_for_document_review"
> & {
  discovery_attempts: number
  draft_attempts: number
  snapshot_sha256: string | null
  open_gaps_count: number
  has_draft: boolean
  has_approval: boolean
  has_handoff: boolean
}
export type SessionPage = {
  sessions: SessionSummary[]
  total: number
  limit: number
  offset: number
  has_more: boolean
}
export type Action = "discover" | "draft" | "handoff"
export const KINDS = {
  discover: "DISCOVERY_ROUND",
  draft: "DISCOVERY_DRAFT",
  handoff: "DISCOVERY_HANDOFF",
} as const

function requireValue(valid: unknown): asserts valid {
  if (!valid) throw new ApiError(null)
}
function hash(value: unknown) {
  return typeof value === "string" && HASH.test(value)
}
function nullableHash(value: unknown) {
  return value === null || hash(value)
}
function text(value: unknown): value is string {
  return typeof value === "string"
}
function summary(value: unknown): value is SessionSummary {
  return (
    record(value) &&
    text(value.session_id) &&
    UUID.test(value.session_id) &&
    text(value.change_id) &&
    value.change_id.length <= 64 &&
    CHANGE_ID.test(value.change_id) &&
    natural(value.revision) &&
    ["DISCOVERY", "DRAFT", "SPEC_READY"].includes(String(value.status)) &&
    natural(value.rounds) &&
    value.rounds <= 3 &&
    natural(value.discovery_attempts) &&
    value.discovery_attempts <= 3 &&
    natural(value.draft_attempts) &&
    value.draft_attempts <= 1 &&
    typeof value.ready_for_document_review === "boolean" &&
    nullableHash(value.snapshot_sha256)
  )
}
export function parseSession(value: unknown): Session {
  if (
    record(value) &&
    typeof value.revision === "number" &&
    !natural(value.revision)
  )
    throw new ApiError(null, {
      what_happened:
        "A revisão recebida não pode ser representada com segurança nesta interface. Não é possível alterar esta sessão; verifique a compatibilidade com o Core.",
    })
  requireValue(summary(value) && record(value))
  const s = value as unknown as Record<string, unknown>
  requireValue(
    Array.isArray(s.open_gaps) &&
      s.open_gaps.every(
        (g) =>
          record(g) &&
          text(g.id) &&
          g.id.length > 0 &&
          g.id.length <= 64 &&
          ["behavior", "data", "delivery", "cosmetic"].includes(
            String(g.impact)
          ) &&
          text(g.reason) &&
          text(g.question) &&
          (g.answer === null ||
            (text(g.answer) && Array.from(g.answer).length <= 1024)) &&
          nullableHash(g.confirmed_answer_sha256)
      )
  )
  requireValue(
    s.draft === null ||
      (record(s.draft) &&
        text(s.draft.proposal) &&
        text(s.draft.tasks) &&
        record(s.draft.specs) &&
        Object.keys(s.draft.specs).length > 0 &&
        Object.keys(s.draft.specs).length <= 16 &&
        Object.entries(s.draft.specs).every(
          ([k, v]) => CHANGE_ID.test(k) && k.length <= 64 && text(v)
        ) &&
        (s.draft.design === undefined || text(s.draft.design)))
  )
  requireValue(
    s.approval === null ||
      (record(s.approval) &&
        text(s.approval.ref) &&
        text(s.approval.revision) &&
        hash(s.approval.sha256))
  )
  requireValue(
    s.handoff === null ||
      (record(s.handoff) &&
        text(s.handoff.request_id) &&
        natural(s.handoff.requested_revision) &&
        hash(s.handoff.snapshot_sha256) &&
        (s.handoff.cli_version === null || text(s.handoff.cli_version)))
  )
  return value as unknown as Session
}
export function parseSessionResponse(value: unknown): Session {
  requireValue(record(value))
  return parseSession(value.session)
}
export async function answerDigest(answer: string) {
  const bytes = new TextEncoder().encode(answer)
  return Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
    (b) => b.toString(16).padStart(2, "0")
  ).join("")
}
export function requestIdentity(id: string, action: Action) {
  requireValue(UUID.test(id))
  return `discovery:${id}:${action}:${crypto.randomUUID()}`
}
export function createDiscoveryClient(token: string, onRefused?: () => void) {
  const transport = createTransport(token, onRefused)
  function path(id: string, suffix = "") {
    requireValue(UUID.test(id))
    return `/api/discovery/sessions/${id}${suffix}`
  }
  async function write(
    id: string,
    suffix: string,
    revision: number,
    body: object,
    signal: AbortSignal
  ) {
    requireValue(natural(revision))
    const result = parseSessionResponse(
      await transport.request(path(id, suffix), signal, {
        expected_revision: revision,
        ...body,
      })
    )
    requireValue(result.session_id === id)
    return result
  }
  return {
    redact: transport.redact,
    async list(offset: number, signal: AbortSignal): Promise<SessionPage> {
      requireValue(natural(offset))
      const v = await transport.request(
        `/api/discovery/sessions?limit=10&offset=${offset}`,
        signal
      )
      requireValue(
        record(v) &&
          Array.isArray(v.sessions) &&
          v.sessions.every(
            (s) =>
              summary(s) &&
              record(s) &&
              natural(s.open_gaps_count) &&
              [s.has_draft, s.has_approval, s.has_handoff].every(
                (b) => typeof b === "boolean"
              )
          ) &&
          natural(v.total) &&
          v.limit === 10 &&
          v.offset === offset &&
          typeof v.has_more === "boolean"
      )
      return v as unknown as SessionPage
    },
    async create(
      body: { change_id: string; idea: string; context?: string },
      signal: AbortSignal
    ) {
      requireValue(
        CHANGE_ID.test(body.change_id) &&
          body.change_id.length <= 64 &&
          body.idea.trim()
      )
      return parseSessionResponse(
        await transport.request("/api/discovery/sessions", signal, body)
      )
    },
    async get(id: string, signal: AbortSignal) {
      const s = parseSessionResponse(await transport.request(path(id), signal))
      requireValue(s.session_id === id)
      return s
    },
    answer(
      id: string,
      revision: number,
      gap: string,
      answer: string,
      signal: AbortSignal
    ) {
      requireValue(
        gap.length > 0 &&
          gap.length <= 64 &&
          answer.length > 0 &&
          Array.from(answer).length <= 1024
      )
      return write(id, "/answers", revision, { gap_id: gap, answer }, signal)
    },
    confirm(
      id: string,
      revision: number,
      gap: string,
      digest: string,
      signal: AbortSignal
    ) {
      requireValue(hash(digest))
      return write(
        id,
        "/confirm",
        revision,
        { gap_id: gap, answer_sha256: digest },
        signal
      )
    },
    approve(
      id: string,
      revision: number,
      digest: string,
      ref: string,
      signal: AbortSignal
    ) {
      requireValue(hash(digest) && ref.trim() && Array.from(ref).length <= 256)
      return write(
        id,
        "/approve",
        revision,
        { snapshot_sha256: digest, approval_ref: ref },
        signal
      )
    },
    async start(
      id: string,
      revision: number,
      action: Action,
      identity: string,
      signal: AbortSignal
    ): Promise<unknown> {
      requireValue(
        natural(revision) && identity.startsWith(`discovery:${id}:${action}:`)
      )
      return transport.request(path(id, `/${action}`), signal, {
        expected_revision: revision,
        request_id: identity,
      })
    },
  }
}
export type DiscoveryClient = ReturnType<typeof createDiscoveryClient>
