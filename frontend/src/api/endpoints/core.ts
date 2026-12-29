import { createRequestId, type Client } from "../client"
import type {
  AdaptersResponse,
  DoctorResponse,
  EvidenceRef,
  JobRecord,
  ProviderRecord,
  RunFull,
} from "../types"

export function createCoreApi(client: Client) {
  return {
    doctor: (
      params: { includeDb?: boolean; includeProviders?: boolean } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (params.includeDb !== undefined) {
        q.set("include_db", String(params.includeDb))
      }
      if (params.includeProviders !== undefined) {
        q.set("include_providers", String(params.includeProviders))
      }
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<DoctorResponse>(`/api/doctor${suffix}`, signal)
    },

    runConformance: (params: {
      adapter?: "pi" | "opencode" | "all"
      include_db?: boolean
      request_id?: string
    }) =>
      client.post<{ job: JobRecord }>("/api/doctor/conformance", {
        request_id: params.request_id ?? createRequestId("conformance"),
        adapter: params.adapter ?? "all",
        include_db: params.include_db ?? true,
      }),

    adapters: (preferred?: "pi" | "opencode", signal?: AbortSignal) => {
      const q = preferred ? `?preferred=${encodeURIComponent(preferred)}` : ""
      return client.get<AdaptersResponse>(`/api/adapters${q}`, signal)
    },

    freeModels: (
      provider:
        | "local_discovery"
        | "openrouter_free"
        | "opencode_zen_free" = "opencode_zen_free",
      signal?: AbortSignal
    ) =>
      client.get<{
        provider_id?: string
        models: Array<Record<string, unknown>>
        [key: string]: unknown
      }>(`/api/models/free?provider=${encodeURIComponent(provider)}`, signal),

    listProviders: (signal?: AbortSignal) =>
      client.get<{ providers: ProviderRecord[]; vault_status: string }>(
        "/api/settings/providers",
        signal
      ),

    configureProvider: (providerId: string, body: Record<string, unknown>) =>
      client.put<{ provider: ProviderRecord }>(
        `/api/settings/providers/${encodeURIComponent(providerId)}`,
        body
      ),

    deleteProvider: (providerId: string) =>
      client.del<Record<string, unknown>>(
        `/api/settings/providers/${encodeURIComponent(providerId)}`,
        {}
      ),

    testProvider: (providerId: string, model?: string) =>
      client.post<Record<string, unknown>>(
        `/api/settings/providers/${encodeURIComponent(providerId)}/test`,
        model ? { model } : {}
      ),

    createRun: (params: {
      spec_id: string
      spec_version: string
      ticket_id?: string | null
      mode?: "FAST" | "STANDARD" | "DEEP" | null
      request_id?: string
    }) =>
      client.post<{ run: RunFull }>("/api/runs", {
        spec_id: params.spec_id,
        spec_version: params.spec_version,
        request_id: params.request_id ?? createRequestId("create-run"),
        ...(params.ticket_id ? { ticket_id: params.ticket_id } : {}),
        ...(params.mode ? { mode: params.mode } : {}),
      }),

    startRun: (runId: string, expectedRevision: number, requestId?: string) =>
      client.post<Record<string, unknown>>(`/api/runs/${runId}/start`, {
        expected_revision: expectedRevision,
        request_id: requestId ?? createRequestId("start"),
      }),

    blockRun: (
      runId: string,
      params: {
        expected_revision: number
        reason: string
        category?: "POLICY_VIOLATION" | "FUNCTIONAL_FAILURE" | "ADMIN_PAUSE"
        reason_code?: string
        next_action?: string
        request_id?: string
      }
    ) =>
      client.post<Record<string, unknown>>(`/api/runs/${runId}/block`, {
        expected_revision: params.expected_revision,
        request_id: params.request_id ?? createRequestId("block"),
        reason: params.reason,
        category: params.category ?? "ADMIN_PAUSE",
        reason_code: params.reason_code ?? "USER_PAUSED",
        next_action:
          params.next_action ?? "Revise o motivo e retome quando pronto.",
      }),

    unblockRun: (
      runId: string,
      expectedRevision: number,
      reason: string,
      requestId?: string
    ) =>
      client.post<Record<string, unknown>>(`/api/runs/${runId}/unblock`, {
        expected_revision: expectedRevision,
        request_id: requestId ?? createRequestId("unblock"),
        reason,
      }),

    promoteRun: (
      runId: string,
      params: {
        stack_profile?: string
        commit_sha?: string
        request_id?: string
      } = {}
    ) =>
      client.post<{
        artifact_manifest: Record<string, unknown>
        evidence: EvidenceRef
        report: Record<string, unknown>
      }>(
        `/api/runs/${runId}/promote`,
        {
          request_id: params.request_id ?? createRequestId("promote"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
          ...(params.commit_sha ? { commit_sha: params.commit_sha } : {}),
        },
        undefined,
        60_000
      ),

    verifyRun: (
      runId: string,
      params: {
        async?: boolean
        artifact_digest?: string
        at_version?: string
        request_id?: string
      } = {}
    ) =>
      client.post<Record<string, unknown>>(
        `/api/runs/${runId}/verify`,
        {
          request_id: params.request_id ?? createRequestId("verify"),
          async: params.async ?? true,
          ...(params.artifact_digest
            ? { artifact_digest: params.artifact_digest }
            : {}),
          ...(params.at_version ? { at_version: params.at_version } : {}),
        },
        undefined,
        params.async === false ? 90_000 : 15_000
      ),

    smokeRun: (
      runId: string,
      params: {
        async?: boolean
        artifact_digest?: string
        request_id?: string
      } = {}
    ) =>
      client.post<Record<string, unknown>>(
        `/api/runs/${runId}/smoke`,
        {
          request_id: params.request_id ?? createRequestId("smoke"),
          async: params.async ?? true,
          ...(params.artifact_digest
            ? { artifact_digest: params.artifact_digest }
            : {}),
        },
        undefined,
        params.async === false ? 90_000 : 15_000
      ),

    recordCheckpoint: (
      runId: string,
      params: {
        expected_revision: number
        last_confirmed_step: string
        base_commit_sha?: string
        head_commit_sha?: string
        worktree_snapshot_sha256?: string
        request_id?: string
      }
    ) =>
      client.post<{ checkpoint: Record<string, unknown> }>(
        `/api/runs/${runId}/checkpoints`,
        {
          expected_revision: params.expected_revision,
          request_id: params.request_id ?? createRequestId("checkpoint"),
          last_confirmed_step: params.last_confirmed_step,
          ...(params.base_commit_sha
            ? { base_commit_sha: params.base_commit_sha }
            : {}),
          ...(params.head_commit_sha
            ? { head_commit_sha: params.head_commit_sha }
            : {}),
          ...(params.worktree_snapshot_sha256
            ? { worktree_snapshot_sha256: params.worktree_snapshot_sha256 }
            : {}),
        }
      ),

    completeRun: (
      runId: string,
      expectedRevision: number,
      evidenceId: string,
      requestId?: string
    ) =>
      client.post<{ completion: Record<string, unknown>; run: RunFull }>(
        `/api/runs/${runId}/complete`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("complete"),
          evidence_id: evidenceId,
        }
      ),

    deliverRun: (runId: string, expectedRevision: number, requestId?: string) =>
      client.post<{
        completion: Record<string, unknown>
        delivery: Record<string, unknown>
      }>(`/api/runs/${runId}/deliver`, {
        expected_revision: expectedRevision,
        request_id: requestId ?? createRequestId("deliver"),
      }),

    runPolicy: (
      runId: string,
      action:
        | "READ_RUN"
        | "TRANSITION_RUN"
        | "EXECUTE_AGENT"
        | "ACCEPT_ARTIFACT"
        | "DELIVER_ARTIFACT",
      adapter: "pi" | "opencode" = "pi",
      signal?: AbortSignal
    ) =>
      client.get<{ policy: Record<string, unknown> }>(
        `/api/runs/${runId}/policy?action=${encodeURIComponent(action)}&adapter=${encodeURIComponent(adapter)}`,
        signal
      ),

    runEvidence: (runId: string, evidenceId: string, signal?: AbortSignal) =>
      client.get<{
        evidence_ref: EvidenceRef
        payload: Record<string, unknown>
      }>(`/api/runs/${runId}/evidence/${evidenceId}`, signal),
  }
}
