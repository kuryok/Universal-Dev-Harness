import { createRequestId, type Client } from "../client"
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
    }) => client.post<{ head: PlanHead }>("/api/plans/approve-input", params),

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

    getHead: (changeId: string, signal?: AbortSignal) =>
      client.get<{ head: PlanHead }>(
        `/api/plans/${encodeURIComponent(changeId)}/head`,
        signal
      ),

    getPlan: (changeId: string, ref?: PlanRef, signal?: AbortSignal) =>
      client.get<{ plan: TicketPlan; plan_sha256: string }>(
        `/api/plans/${encodeURIComponent(changeId)}${ref ? refQuery(ref) : ""}`,
        signal
      ),

    getSnapshot: (
      changeId: string,
      gen: PlanGeneration,
      signal?: AbortSignal
    ) =>
      client.get<{ snapshot: PlanSnapshot }>(
        `/api/plans/${encodeURIComponent(changeId)}/snapshot${refQuery(gen)}`,
        signal
      ),

    getIntegrationRun: (
      changeId: string,
      params: PlanRef & { approval_revision: number },
      signal?: AbortSignal
    ) =>
      client.get<{
        integration: ({ run: RunFull } & Record<string, unknown>) | null
      }>(
        `/api/plans/${encodeURIComponent(changeId)}/integration-run${refQuery(params)}`,
        signal
      ),

    materialize: (
      changeId: string,
      params: PlanRef & {
        expected_revision: number
        proposal?: Record<string, unknown>
      }
    ) =>
      client.post<{ plan: TicketPlan; plan_sha256: string }>(
        `/api/plans/${encodeURIComponent(changeId)}/materialize`,
        params
      ),

    reconcile: (
      changeId: string,
      params: PlanRef & { expected_revision: number; plan_sha256: string }
    ) =>
      client.post<{ head: PlanHead }>(
        `/api/plans/${encodeURIComponent(changeId)}/reconcile`,
        params
      ),

    createTicketRun: (
      changeId: string,
      ticketId: string,
      params: PlanGeneration & {
        mode: "FAST" | "STANDARD" | "DEEP"
        request_id?: string
      }
    ) =>
      client.post<{ run: RunFull }>(
        `/api/plans/${encodeURIComponent(changeId)}/tickets/${encodeURIComponent(ticketId)}/runs`,
        {
          spec_version: params.spec_version,
          spec_sha256: params.spec_sha256,
          approval_revision: params.approval_revision,
          plan_sha256: params.plan_sha256,
          mode: params.mode,
          request_id: params.request_id ?? createRequestId("ticket-run"),
        }
      ),

    runNext: (
      changeId: string,
      params: PlanGeneration & { request_id?: string }
    ) =>
      client.post<{ job: JobRecord }>(
        `/api/plans/${encodeURIComponent(changeId)}/run-next`,
        {
          spec_version: params.spec_version,
          spec_sha256: params.spec_sha256,
          approval_revision: params.approval_revision,
          plan_sha256: params.plan_sha256,
          request_id: params.request_id ?? createRequestId("run-next"),
        }
      ),

    getGitStatus: (
      changeId: string,
      gen: PlanGeneration,
      signal?: AbortSignal
    ) =>
      client.get<{ git_status: PlanGitStatus }>(
        `/api/plans/${encodeURIComponent(changeId)}/git${refQuery(gen)}`,
        signal
      ),

    promoteGit: (changeId: string, gen: PlanGeneration) =>
      client.post<{ promotion: Record<string, unknown> }>(
        `/api/plans/${encodeURIComponent(changeId)}/git/promote`,
        gen
      ),

    abandonGit: (changeId: string, gen: PlanGeneration) =>
      client.post<{ abandonment: Record<string, unknown> }>(
        `/api/plans/${encodeURIComponent(changeId)}/git/abandon`,
        gen
      ),

    getRunContract: (runId: string, signal?: AbortSignal) =>
      client.get<{
        contract: Record<string, unknown> | null
        contract_sha256: string | null
      }>(`/api/runs/${runId}/contract`, signal),

    registerRunContract: (
      runId: string,
      expectedRevision: number,
      contract: Record<string, unknown>
    ) =>
      client.post<Record<string, unknown>>(`/api/runs/${runId}/contract`, {
        expected_revision: expectedRevision,
        contract,
      }),

    getRunHandoffContext: (runId: string, signal?: AbortSignal) =>
      client.get<{ context: Record<string, unknown> }>(
        `/api/runs/${runId}/handoff-context`,
        signal
      ),

    getRunAttempts: (
      runId: string,
      runRevision?: number,
      signal?: AbortSignal
    ) => {
      const q = runRevision !== undefined ? `?run_revision=${runRevision}` : ""
      return client.get<{ attempts: Array<Record<string, unknown>> }>(
        `/api/runs/${runId}/attempts${q}`,
        signal
      )
    },

    readReviewContext: (
      runId: string,
      params: {
        stack_profile?: string
        queries?: Array<Record<string, unknown>>
      } = {}
    ) =>
      client.post<{ context: Record<string, unknown> }>(
        `/api/runs/${runId}/review-context`,
        params
      ),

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
    ) =>
      client.post<{ review: Record<string, unknown> }>(
        `/api/runs/${runId}/reviews`,
        {
          ...params,
          request_id: params.request_id ?? createRequestId("review"),
        }
      ),

    acceptTicket: (
      runId: string,
      params: {
        expected_revision: number
        at_evidence_id: string
        review_evidence_id: string
        request_id?: string
      }
    ) =>
      client.post<{ acceptance: Record<string, unknown> }>(
        `/api/runs/${runId}/accept`,
        {
          ...params,
          request_id: params.request_id ?? createRequestId("accept"),
        }
      ),
  }
}
