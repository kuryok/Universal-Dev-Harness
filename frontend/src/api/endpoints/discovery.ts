import {
  assertSafeRevision,
  createRequestId,
  requireUuid,
  type Client,
} from "../client"
import type { DiscoverySessionRecord, JobRecord } from "../types"

export function createDiscoveryApi(client: Client) {
  return {
    listSessions: (
      params: {
        change_id?: string
        status?: string
        limit?: number
        offset?: number
      } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (params.change_id) q.set("change_id", params.change_id)
      if (params.status) q.set("status", params.status)
      if (params.limit !== undefined) q.set("limit", String(params.limit))
      if (params.offset !== undefined) q.set("offset", String(params.offset))
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<{
        sessions: DiscoverySessionRecord[]
        total?: number
        limit?: number
        offset?: number
        has_more?: boolean
      }>(`/api/discovery/sessions${suffix}`, signal)
    },

    createSession: (params: {
      change_id: string
      idea: string
      context?: string
    }) =>
      client.post<{ session: DiscoverySessionRecord }>(
        "/api/discovery/sessions",
        {
          change_id: params.change_id,
          idea: params.idea,
          ...(params.context ? { context: params.context } : {}),
        }
      ),

    getSession: (sessionId: string, signal?: AbortSignal) => {
      const safeId = requireUuid(sessionId, "session_id")
      return client.get<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}`,
        signal
      )
    },

    startRound: (
      sessionId: string,
      expectedRevision: number,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ job: JobRecord }>(
        `/api/discovery/sessions/${safeId}/discover`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("disc-round"),
        }
      )
    },

    answerGap: (
      sessionId: string,
      expectedRevision: number,
      gapId: string,
      answer: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}/answers`,
        {
          expected_revision: expectedRevision,
          gap_id: gapId,
          answer,
        }
      )
    },

    confirmGap: (
      sessionId: string,
      expectedRevision: number,
      gapId: string,
      answerSha256: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}/confirm`,
        {
          expected_revision: expectedRevision,
          gap_id: gapId,
          answer_sha256: answerSha256,
        }
      )
    },

    startDraft: (
      sessionId: string,
      expectedRevision: number,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ job: JobRecord }>(
        `/api/discovery/sessions/${safeId}/draft`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("disc-draft"),
        }
      )
    },

    approveDraft: (
      sessionId: string,
      expectedRevision: number,
      snapshotSha256: string,
      approvalRef: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}/approve`,
        {
          expected_revision: expectedRevision,
          snapshot_sha256: snapshotSha256,
          approval_ref: approvalRef,
        }
      )
    },

    createChangeRequest: (
      sessionId: string,
      expectedRevision: number,
      snapshotSha256: string,
      reason: string,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}/change-requests`,
        {
          request_id: requestId ?? createRequestId("disc-cr"),
          expected_revision: expectedRevision,
          snapshot_sha256: snapshotSha256,
          reason,
        }
      )
    },

    withdrawChangeRequest: (
      sessionId: string,
      expectedRevision: number,
      snapshotSha256: string,
      changeRequestId: string,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      const safeCrId = requireUuid(changeRequestId, "change_request_id")
      return client.post<{ session: DiscoverySessionRecord }>(
        `/api/discovery/sessions/${safeId}/change-requests/withdraw`,
        {
          request_id: requestId ?? createRequestId("disc-cr-wd"),
          expected_revision: expectedRevision,
          snapshot_sha256: snapshotSha256,
          change_request_id: safeCrId,
        }
      )
    },

    startDraftRevision: (
      sessionId: string,
      expectedRevision: number,
      snapshotSha256: string,
      changeRequestId: string,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      const safeCrId = requireUuid(changeRequestId, "change_request_id")
      return client.post<{ job: JobRecord }>(
        `/api/discovery/sessions/${safeId}/change-requests/revise`,
        {
          request_id: requestId ?? createRequestId("disc-cr-rev"),
          expected_revision: expectedRevision,
          snapshot_sha256: snapshotSha256,
          change_request_id: safeCrId,
        }
      )
    },

    startHandoff: (
      sessionId: string,
      expectedRevision: number,
      requestId?: string
    ) => {
      const safeId = requireUuid(sessionId, "session_id")
      assertSafeRevision(expectedRevision)
      return client.post<{ job: JobRecord }>(
        `/api/discovery/sessions/${safeId}/handoff`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("disc-handoff"),
        }
      )
    },

    validateSpec: (params: {
      change_id: string
      revision: string
      expected_snapshot_sha256: string
      artifacts: {
        proposal: string
        tasks: string
        specs: Record<string, string>
        design?: string
      }
      request_id?: string
    }) =>
      client.post<{ job: JobRecord }>("/api/specs/validate", {
        request_id: params.request_id ?? createRequestId("spec-val"),
        change_id: params.change_id,
        revision: params.revision,
        expected_snapshot_sha256: params.expected_snapshot_sha256,
        artifacts: params.artifacts,
      }),
  }
}
