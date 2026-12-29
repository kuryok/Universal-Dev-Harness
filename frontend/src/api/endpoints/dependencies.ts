import { createRequestId, type Client } from "../client"
import type { DependencyView, JobRecord } from "../types"

export function createDependenciesApi(client: Client) {
  return {
    get: (runId: string, signal?: AbortSignal) =>
      client.get<{ dependencies: DependencyView }>(
        `/api/runs/${runId}/dependencies`,
        signal
      ),

    registerContract: (
      runId: string,
      params: {
        expected_revision: number
        target_commit_sha: string
        requirements_path: string
        build_entrypoint: string
        artifact_entrypoint: string
        stack_profile: string
        user_mode: "beginner" | "advanced"
        developer_adapter: string
        request_id?: string
      }
    ) =>
      client.post<{ contract: Record<string, unknown> }>(
        `/api/runs/${runId}/dependencies/contract`,
        {
          ...params,
          request_id: params.request_id ?? createRequestId("dep-contract"),
        }
      ),

    recordScriptApproval: (
      runId: string,
      params: {
        expected_revision: number
        name: string
        version: string
        sha256: string
        reason: string
        request_id?: string
      }
    ) =>
      client.post<{ approval: Record<string, unknown> }>(
        `/api/runs/${runId}/dependencies/script-approvals`,
        {
          ...params,
          request_id: params.request_id ?? createRequestId("dep-script"),
        }
      ),

    prepare: (
      runId: string,
      expectedRevision: number,
      retryOfAttemptId?: string | null,
      requestId?: string
    ) =>
      client.post<{ job: JobRecord }>(
        `/api/runs/${runId}/dependencies/prepare`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("dep-prepare"),
          retry_of_attempt_id: retryOfAttemptId ?? null,
        }
      ),

    build: (runId: string, expectedRevision: number, requestId?: string) =>
      client.post<{ job: JobRecord }>(`/api/runs/${runId}/dependencies/build`, {
        expected_revision: expectedRevision,
        request_id: requestId ?? createRequestId("dep-build"),
      }),

    runArtifact: (
      runId: string,
      expectedRevision: number,
      artifactDigest: string,
      requestId?: string
    ) =>
      client.post<{ job: JobRecord }>(
        `/api/runs/${runId}/dependencies/run-artifact`,
        {
          expected_revision: expectedRevision,
          artifact_digest: artifactDigest,
          request_id: requestId ?? createRequestId("dep-run"),
        }
      ),

    reconcile: (
      runId: string,
      params: {
        expected_revision: number
        attempt_id: string
        reconciliation_key: string
        request_id?: string
      }
    ) =>
      client.post<{ replayed: boolean; operation: Record<string, unknown> }>(
        `/api/runs/${runId}/dependencies/reconcile`,
        {
          ...params,
          request_id: params.request_id ?? createRequestId("dep-reconcile"),
        }
      ),
  }
}
