import {
  assertSafeRevision,
  createRequestId,
  requireSafeSegment,
  requireUuid,
  SAFE_ID_RE,
  type Client,
} from "../client"
import type {
  JobRecord,
  PlanGitStatus,
  PlanHead,
  PlanSnapshot,
  RunFull,
  TicketPlan,
} from "../types"

export type PlanRef = {
  spec_version: string
  spec_sha256: string
}

export type PlanGeneration = PlanRef & {
  approval_revision: number
  plan_sha256: string
}

export function planGenerationKey(
  changeId: string,
  generation: PlanGeneration
) {
  return JSON.stringify([
    changeId,
    generation.spec_version,
    generation.spec_sha256,
    generation.approval_revision,
    generation.plan_sha256,
  ])
}

export function createPlansApi(client: Client) {
  function refQuery(ref: Partial<PlanGeneration>) {
    const q = new URLSearchParams()
    if (ref.spec_version) q.set("spec_version", ref.spec_version)
    if (ref.spec_sha256) q.set("spec_sha256", ref.spec_sha256)
    if (ref.approval_revision !== undefined) {
      q.set("approval_revision", String(ref.approval_revision))
    }
    if (ref.plan_sha256) q.set("plan_sha256", ref.plan_sha256)
    const s = q.toString()
    return s ? `?${s}` : ""
  }

  return {
    approveInput: (params: {
      session_id: string
      tasks: Record<string, string[]>
      task_details: Record<string, unknown>
      expected?: { spec_version: string; spec_sha256: string; revision: number }
    }) => {
      const safeSessionId = requireUuid(params.session_id, "session_id")
      return client.post<{ head: PlanHead }>("/api/plans/approve-input", {
        ...params,
        session_id: safeSessionId,
      })
    },

    listPlans: (
      params: { limit?: number; after_change_id?: string } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (params.limit !== undefined) q.set("limit", String(params.limit))
      if (params.after_change_id)
        q.set("after_change_id", params.after_change_id)
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<{
        plans: PlanHead[]
        next_after_change_id: string | null
      }>(`/api/plans${suffix}`, signal)
    },

    getHead: (changeId: string, signal?: AbortSignal) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      return client.get<{ head: PlanHead }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/head`,
        signal
      )
    },

    getPlan: (changeId: string, ref?: PlanRef, signal?: AbortSignal) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      const suffix = ref ? refQuery(ref) : ""
      return client.get<{ plan: TicketPlan; plan_sha256: string }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}${suffix}`,
        signal
      )
    },

    getSnapshot: (
      changeId: string,
      gen: PlanGeneration,
      signal?: AbortSignal
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      const suffix = refQuery(gen)
      return client.get<{ snapshot: PlanSnapshot }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/snapshot${suffix}`,
        signal
      )
    },

    getIntegrationRun: (
      changeId: string,
      params: PlanRef & { approval_revision: number },
      signal?: AbortSignal
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      const suffix = refQuery(params)
      return client.get<{
        integration: ({ run: RunFull } & Record<string, unknown>) | null
      }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/integration-run${suffix}`,
        signal
      )
    },

    materialize: (
      changeId: string,
      params: PlanRef & {
        expected_revision: number
        proposal?: Record<string, unknown>
      }
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      assertSafeRevision(params.expected_revision)
      return client.post<{ plan: TicketPlan; plan_sha256: string }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/materialize`,
        params
      )
    },

    reconcile: (
      changeId: string,
      params: PlanRef & { expected_revision: number; plan_sha256: string }
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      assertSafeRevision(params.expected_revision)
      return client.post<{ head: PlanHead }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/reconcile`,
        params
      )
    },

    createTicketRun: (
      changeId: string,
      ticketId: string,
      params: PlanGeneration & {
        mode: "FAST" | "STANDARD" | "DEEP"
        request_id?: string
      }
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      const safeTicketId = requireSafeSegment(ticketId, "ticket_id", SAFE_ID_RE)
      return client.post<{ run: RunFull }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/tickets/${encodeURIComponent(safeTicketId)}/runs`,
        {
          spec_version: params.spec_version,
          spec_sha256: params.spec_sha256,
          approval_revision: params.approval_revision,
          plan_sha256: params.plan_sha256,
          mode: params.mode,
          request_id: params.request_id ?? createRequestId("ticket-run"),
        }
      )
    },

    runNext: (
      changeId: string,
      params: PlanGeneration & { request_id?: string }
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      return client.post<{ job: JobRecord }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/run-next`,
        {
          spec_version: params.spec_version,
          spec_sha256: params.spec_sha256,
          approval_revision: params.approval_revision,
          plan_sha256: params.plan_sha256,
          request_id: params.request_id ?? createRequestId("run-next"),
        }
      )
    },

    getGitStatus: (
      changeId: string,
      gen: PlanGeneration,
      signal?: AbortSignal
    ) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      const suffix = refQuery(gen)
      return client.get<{ git_status: PlanGitStatus }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/git${suffix}`,
        signal
      )
    },

    promoteGit: (changeId: string, gen: PlanGeneration) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      return client.post<{ promotion: Record<string, unknown> }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/git/promote`,
        gen
      )
    },

    abandonGit: (changeId: string, gen: PlanGeneration) => {
      const safeChangeId = requireSafeSegment(changeId, "change_id", SAFE_ID_RE)
      return client.post<{ abandonment: Record<string, unknown> }>(
        `/api/plans/${encodeURIComponent(safeChangeId)}/git/abandon`,
        gen
      )
    },

    getRunContract: (runId: string, signal?: AbortSignal) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.get<{
        contract: Record<string, unknown> | null
        contract_sha256: string | null
      }>(`/api/runs/${safeRunId}/contract`, signal)
    },

    registerRunContract: (
      runId: string,
      expectedRevision: number,
      contract: Record<string, unknown>
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(expectedRevision)
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/contract`,
        {
          expected_revision: expectedRevision,
          contract,
        }
      )
    },

    getRunHandoffContext: (runId: string, signal?: AbortSignal) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.get<{ context: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/handoff-context`,
        signal
      )
    },

    getRunAttempts: (
      runId: string,
      runRevision?: number,
      signal?: AbortSignal
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      const q = runRevision !== undefined ? `?run_revision=${runRevision}` : ""
      return client.get<{ attempts: Array<Record<string, unknown>> }>(
        `/api/runs/${safeRunId}/attempts${q}`,
        signal
      )
    },

    readReviewContext: (
      runId: string,
      params: {
        stack_profile?: string
        queries?: Array<Record<string, unknown>>
      } = {}
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<{ context: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/review-context`,
        params
      )
    },

    recordReview: (
      runId: string,
      params: {
        expected_revision: number
        at_evidence_id: string
        independent_context: boolean
        review_context_ref: string
        confirmation_ref: string
        findings: unknown[]
        request_id?: string
      }
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(params.expected_revision)
      const safeAtId = requireUuid(params.at_evidence_id, "at_evidence_id")
      return client.post<{ review: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/reviews`,
        {
          ...params,
          at_evidence_id: safeAtId,
          request_id: params.request_id ?? createRequestId("review"),
        }
      )
    },

    acceptTicket: (
      runId: string,
      params: {
        expected_revision: number
        at_evidence_id: string
        review_evidence_id: string
        request_id?: string
      }
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(params.expected_revision)
      const safeAtId = requireUuid(params.at_evidence_id, "at_evidence_id")
      const safeRevId = requireUuid(
        params.review_evidence_id,
        "review_evidence_id"
      )
      return client.post<{ acceptance: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/accept`,
        {
          ...params,
          at_evidence_id: safeAtId,
          review_evidence_id: safeRevId,
          request_id: params.request_id ?? createRequestId("accept"),
        }
      )
    },
  }
}
