import { createRequestId, type Client } from "../client"
import type {
  JobRecord,
  ModalityDeliveryRecord,
  PreviewSession,
  ProtectedAppRecord,
} from "../types"

export function createDeliveryApi(client: Client) {
  return {
    startPreview: (
      runId: string,
      params: {
        embed_mode?: "tab" | "iframe"
        artifact_digest?: string
        async?: boolean
        request_id?: string
      } = {}
    ) =>
      client.post<PreviewSession | { job: JobRecord }>(
        `/api/runs/${runId}/preview/start`,
        {
          embed_mode: params.embed_mode ?? "tab",
          ...(params.artifact_digest
            ? { artifact_digest: params.artifact_digest }
            : {}),
          ...(params.async
            ? {
                async: true,
                request_id: params.request_id ?? createRequestId("preview"),
              }
            : {}),
        },
        undefined,
        params.async ? 15_000 : 30_000
      ),

    issuePreviewGrant: (previewId: string) =>
      client.post<{
        preview_id: string
        hostname: string
        grant: string
        data_label: string
        embed_mode: string
        launch_url: string
      }>(`/api/previews/${previewId}/grant`, {}),

    stopPreview: (previewId: string) =>
      client.post<{
        preview_id: string
        stopped: boolean
        cleanup_verified: boolean
      }>(`/api/previews/${previewId}/stop`, {}),

    listProtectedApps: (signal?: AbortSignal) =>
      client.get<{ apps: ProtectedAppRecord[] }>("/api/protected-apps", signal),

    installProtectedApp: (params: {
      app_id: string
      run_id: string
      artifact_digest: string
      stack_profile?: string
      request_id?: string
    }) =>
      client.post<{ app: ProtectedAppRecord }>(
        "/api/protected-apps",
        {
          app_id: params.app_id,
          run_id: params.run_id,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("install-app"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      ),

    getProtectedApp: (appId: string, signal?: AbortSignal) =>
      client.get<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}`,
        signal
      ),

    listProtectedAppEvents: (appId: string, signal?: AbortSignal) =>
      client.get<{ events: Array<Record<string, unknown>> }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/events`,
        signal
      ),

    startProtectedApp: (
      appId: string,
      options: { async?: boolean; request_id?: string } = {}
    ) =>
      client.post<{ app?: ProtectedAppRecord; job?: JobRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/start`,
        options.async
          ? {
              async: true,
              request_id: options.request_id ?? createRequestId("app-start"),
            }
          : {},
        undefined,
        options.async ? 15_000 : 45_000
      ),

    restartProtectedApp: (
      appId: string,
      options: { async?: boolean; request_id?: string } = {}
    ) =>
      client.post<{ app?: ProtectedAppRecord; job?: JobRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/restart`,
        options.async
          ? {
              async: true,
              request_id: options.request_id ?? createRequestId("app-restart"),
            }
          : {},
        undefined,
        options.async ? 15_000 : 45_000
      ),

    stopProtectedApp: (appId: string) =>
      client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/stop`,
        {}
      ),

    updateProtectedApp: (
      appId: string,
      params: {
        expected_revision: number
        run_id: string
        artifact_digest: string
        stack_profile?: string
        request_id?: string
      }
    ) =>
      client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/update`,
        {
          expected_revision: params.expected_revision,
          run_id: params.run_id,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("app-update"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      ),

    reinstallProtectedApp: (
      appId: string,
      params: {
        expected_revision: number
        run_id: string
        artifact_digest: string
        stack_profile?: string
        request_id?: string
      }
    ) =>
      client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/reinstall`,
        {
          expected_revision: params.expected_revision,
          run_id: params.run_id,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("app-reinstall"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      ),

    removeProtectedApp: (
      appId: string,
      expectedRevision: number,
      requestId?: string
    ) =>
      client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/remove`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("app-remove"),
        }
      ),

    issuePurgeConfirmation: (appId: string) =>
      client.post<{
        confirmation: {
          confirmation_phrase: string
          confirmation_sha256: string
          [key: string]: unknown
        }
      }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/purge-confirmation`,
        {}
      ),

    purgeAppData: (
      appId: string,
      params: {
        expected_revision: number
        confirmation_phrase: string
        confirmation_sha256: string
        request_id?: string
      }
    ) =>
      client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(appId)}/purge-data`,
        {
          expected_revision: params.expected_revision,
          confirmation_phrase: params.confirmation_phrase,
          confirmation_sha256: params.confirmation_sha256,
          request_id: params.request_id ?? createRequestId("app-purge"),
        }
      ),

    issueProtectedAccessGrant: (appId: string) =>
      client.post<{
        app_id: string
        access_url: string
        expires_in_seconds: number
      }>(`/api/protected-apps/${encodeURIComponent(appId)}/access-grant`, {}),

    listDeliveries: (
      filters: {
        run_id?: string
        modality?: string
        protected_app_id?: string
        status?: string
      } = {},
      signal?: AbortSignal
    ) => {
      const q = new URLSearchParams()
      if (filters.run_id) q.set("run_id", filters.run_id)
      if (filters.modality) q.set("modality", filters.modality)
      if (filters.protected_app_id)
        q.set("protected_app_id", filters.protected_app_id)
      if (filters.status) q.set("status", filters.status)
      const suffix = q.toString() ? `?${q.toString()}` : ""
      return client.get<{ deliveries: ModalityDeliveryRecord[] }>(
        `/api/deliveries${suffix}`,
        signal
      )
    },

    getDelivery: (deliveryId: string, signal?: AbortSignal) =>
      client.get<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${deliveryId}`,
        signal
      ),

    getDeliveryEvents: (deliveryId: string, signal?: AbortSignal) =>
      client.get<{ events: Array<Record<string, unknown>> }>(
        `/api/deliveries/${deliveryId}/events`,
        signal
      ),

    getDeliveryGuide: (deliveryId: string, signal?: AbortSignal) =>
      client.get<{
        delivery_id: string
        guide_sha256: string
        content: string
        trust_level: string
      }>(`/api/deliveries/${deliveryId}/guide`, signal),

    recordProtectedDelivery: (
      runId: string,
      appId: string,
      requestId?: string
    ) =>
      client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/runs/${runId}/deliveries/protected`,
        {
          app_id: appId,
          request_id: requestId ?? createRequestId("deliv-prot"),
        }
      ),

    exportDelivery: (
      runId: string,
      artifactDigest: string,
      requestId?: string
    ) =>
      client.post<{ job: JobRecord }>(`/api/runs/${runId}/deliveries/export`, {
        artifact_digest: artifactDigest,
        request_id: requestId ?? createRequestId("deliv-export"),
      }),

    markDeliveryStale: (
      deliveryId: string,
      params: {
        expected_revision: number
        reason_code: string
        detail: string
        request_id?: string
      }
    ) =>
      client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${deliveryId}/mark-stale`,
        {
          expected_revision: params.expected_revision,
          reason_code: params.reason_code,
          detail: params.detail,
          request_id: params.request_id ?? createRequestId("mark-stale"),
        }
      ),

    reconcileDeliveryStaleness: (deliveryId: string, requestId?: string) =>
      client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${deliveryId}/reconcile-staleness`,
        {
          request_id: requestId ?? createRequestId("reconcile-stale"),
        }
      ),
  }
}
