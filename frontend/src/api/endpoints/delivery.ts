import {
  APP_ID_RE,
  assertSafeRevision,
  createRequestId,
  requireHex24,
  requireSafeSegment,
  requireUuid,
  type Client,
} from "../client"
import type {
  JobRecord,
  ModalityDeliveryRecord,
  PreviewSession,
  ProtectedAppRecord,
  PurgeConfirmation,
} from "../types"

const PREVIEW_HOST_RE = /^p-[0-9a-f]{24}\.localhost$/
const PROTECTED_HOST_RE = /^a-[0-9a-f]{24}\.localhost$/
const GRANT_TOKEN_RE = /^[A-Za-z0-9_-]{16,128}$/
const LOOPBACK_PORT_ORIGIN_RE = /^http:\/\/127\.0\.0\.1:(\d{1,5})$/

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

export type IsolatedUrlValidationResult =
  { ok: true; url: string } | { ok: false; error: string }

export type IsolatedUrlValidationOptions = {
  expectedOrigin?: string
  containsSecret?: (value: string) => boolean
  forbiddenSecrets?: ReadonlyArray<string | null | undefined>
}

function validateIsolatedAuthUrl(
  rawUrl: string | null | undefined,
  config: {
    label: string
    hostPattern: RegExp
    expectedHostDesc: string
    expectedPath: string
  },
  options: IsolatedUrlValidationOptions = {}
): IsolatedUrlValidationResult {
  if (typeof rawUrl !== "string" || !rawUrl || rawUrl !== rawUrl.trim()) {
    return {
      ok: false,
      error: `URL de ${config.label} ausente ou malformada.`,
    }
  }
  if (hasControlChars(rawUrl)) {
    return {
      ok: false,
      error: `URL de ${config.label} contém caracteres inválidos.`,
    }
  }
  if (rawUrl.includes("#") || rawUrl.includes("\\")) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: fragmento ou barra invertida não permitidos.`,
    }
  }

  const authorityPrefix = rawUrl.split("?")[0] ?? ""
  if (authorityPrefix.includes("@")) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: credenciais na URL não permitidas.`,
    }
  }

  const secrets = (options.forbiddenSecrets ?? [])
    .filter((item): item is string => typeof item === "string")
    .map((item) => item.trim())
    .filter((item) => item.length >= 8)

  if (options.containsSecret?.(rawUrl)) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada por conter dado sensível da sessão.`,
    }
  }
  for (const secret of secrets) {
    if (
      rawUrl.includes(secret) ||
      rawUrl.includes(encodeURIComponent(secret))
    ) {
      return {
        ok: false,
        error: `URL de ${config.label} recusada por conter dado sensível da sessão.`,
      }
    }
  }

  let parsed: URL
  try {
    parsed = new URL(rawUrl)
  } catch {
    return {
      ok: false,
      error: `URL de ${config.label} inválida.`,
    }
  }

  if (
    parsed.protocol !== "http:" ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.hash !== "" ||
    !config.hostPattern.test(parsed.hostname)
  ) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: esperado http://${config.expectedHostDesc}:<porta>${config.expectedPath}.`,
    }
  }

  if (!/^\d{1,5}$/.test(parsed.port)) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: porta local explícita obrigatória.`,
    }
  }
  const portNum = Number(parsed.port)
  if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: porta local inválida.`,
    }
  }

  if (options.expectedOrigin) {
    const originMatch = LOOPBACK_PORT_ORIGIN_RE.exec(options.expectedOrigin)
    if (originMatch && parsed.port !== originMatch[1]) {
      return {
        ok: false,
        error: `URL de ${config.label} recusada: porta diverge da origem loopback atual do UDH.`,
      }
    }
  }

  if (parsed.pathname !== config.expectedPath) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: caminho esperado ${config.expectedPath}.`,
    }
  }

  const entries = Array.from(parsed.searchParams.entries())
  const grants = parsed.searchParams.getAll("grant")
  if (entries.length !== 1 || grants.length !== 1) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: esperado exatamente o parâmetro grant.`,
    }
  }

  const grant = grants[0]
  if (!GRANT_TOKEN_RE.test(grant) || parsed.search !== `?grant=${grant}`) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada: grant malformado ou parâmetros extras.`,
    }
  }

  if (options.containsSecret?.(grant)) {
    return {
      ok: false,
      error: `URL de ${config.label} recusada por conter dado sensível da sessão.`,
    }
  }
  for (const secret of secrets) {
    if (grant.includes(secret)) {
      return {
        ok: false,
        error: `URL de ${config.label} recusada por conter dado sensível da sessão.`,
      }
    }
  }

  return { ok: true, url: parsed.toString() }
}

export function validatePreviewLaunchUrl(
  rawUrl: string | null | undefined,
  options: IsolatedUrlValidationOptions = {}
): IsolatedUrlValidationResult {
  return validateIsolatedAuthUrl(
    rawUrl,
    {
      label: "prévia isolada",
      hostPattern: PREVIEW_HOST_RE,
      expectedHostDesc: "p-<24hex>.localhost",
      expectedPath: "/_udh_preview_auth",
    },
    options
  )
}

export function validateProtectedAccessUrl(
  rawUrl: string | null | undefined,
  options: IsolatedUrlValidationOptions = {}
): IsolatedUrlValidationResult {
  return validateIsolatedAuthUrl(
    rawUrl,
    {
      label: "aplicativo protegido",
      hostPattern: PROTECTED_HOST_RE,
      expectedHostDesc: "a-<24hex>.localhost",
      expectedPath: "/_udh/auth",
    },
    options
  )
}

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
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<PreviewSession | { job: JobRecord }>(
        `/api/runs/${safeRunId}/preview/start`,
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
      )
    },

    issuePreviewGrant: (previewId: string) => {
      const safePreviewId = requireHex24(previewId, "preview_id")
      return client.post<{
        preview_id: string
        hostname: string
        grant: string
        data_label: string
        embed_mode: string
        launch_url: string
      }>(`/api/previews/${safePreviewId}/grant`, {})
    },

    stopPreview: (previewId: string) => {
      const safePreviewId = requireHex24(previewId, "preview_id")
      return client.post<{
        preview_id: string
        stopped: boolean
        cleanup_verified: boolean
      }>(`/api/previews/${safePreviewId}/stop`, {})
    },

    listProtectedApps: (signal?: AbortSignal) =>
      client.get<{ apps: ProtectedAppRecord[] }>("/api/protected-apps", signal),

    installProtectedApp: (params: {
      app_id: string
      run_id: string
      artifact_digest: string
      stack_profile?: string
      request_id?: string
    }) => {
      const safeAppId = requireSafeSegment(params.app_id, "app_id", APP_ID_RE)
      const safeRunId = requireUuid(params.run_id, "run_id")
      return client.post<{ app: ProtectedAppRecord }>(
        "/api/protected-apps",
        {
          app_id: safeAppId,
          run_id: safeRunId,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("install-app"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      )
    },

    getProtectedApp: (appId: string, signal?: AbortSignal) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.get<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}`,
        signal
      )
    },

    listProtectedAppEvents: (appId: string, signal?: AbortSignal) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.get<{ events: Array<Record<string, unknown>> }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/events`,
        signal
      )
    },

    startProtectedApp: (
      appId: string,
      options: { async?: boolean; request_id?: string } = {}
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{ app?: ProtectedAppRecord; job?: JobRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/start`,
        options.async
          ? {
              async: true,
              request_id: options.request_id ?? createRequestId("app-start"),
            }
          : {},
        undefined,
        options.async ? 15_000 : 45_000
      )
    },

    restartProtectedApp: (
      appId: string,
      options: { async?: boolean; request_id?: string } = {}
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{ app?: ProtectedAppRecord; job?: JobRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/restart`,
        options.async
          ? {
              async: true,
              request_id: options.request_id ?? createRequestId("app-restart"),
            }
          : {},
        undefined,
        options.async ? 15_000 : 45_000
      )
    },

    stopProtectedApp: (appId: string) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/stop`,
        {}
      )
    },

    updateProtectedApp: (
      appId: string,
      params: {
        expected_revision: number
        run_id: string
        artifact_digest: string
        stack_profile?: string
        request_id?: string
      }
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      assertSafeRevision(params.expected_revision)
      const safeRunId = requireUuid(params.run_id, "run_id")
      return client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/update`,
        {
          expected_revision: params.expected_revision,
          run_id: safeRunId,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("app-update"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      )
    },

    reinstallProtectedApp: (
      appId: string,
      params: {
        expected_revision: number
        run_id: string
        artifact_digest: string
        stack_profile?: string
        request_id?: string
      }
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      assertSafeRevision(params.expected_revision)
      const safeRunId = requireUuid(params.run_id, "run_id")
      return client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/reinstall`,
        {
          expected_revision: params.expected_revision,
          run_id: safeRunId,
          artifact_digest: params.artifact_digest,
          request_id: params.request_id ?? createRequestId("app-reinstall"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
        },
        undefined,
        45_000
      )
    },

    removeProtectedApp: (
      appId: string,
      expectedRevision: number,
      requestId?: string
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      assertSafeRevision(expectedRevision)
      return client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/remove`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("app-remove"),
        }
      )
    },

    issuePurgeConfirmation: (appId: string) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{ confirmation: PurgeConfirmation }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/purge-confirmation`,
        {}
      )
    },

    purgeAppData: (
      appId: string,
      params: {
        expected_revision: number
        confirmation_phrase: string
        confirmation_sha256: string
        request_id?: string
      }
    ) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      assertSafeRevision(params.expected_revision)
      return client.post<{ app: ProtectedAppRecord }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/purge-data`,
        {
          expected_revision: params.expected_revision,
          confirmation_phrase: params.confirmation_phrase,
          confirmation_sha256: params.confirmation_sha256,
          request_id: params.request_id ?? createRequestId("app-purge"),
        }
      )
    },

    issueProtectedAccessGrant: (appId: string) => {
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{
        app_id: string
        access_url: string
        expires_in_seconds: number
      }>(
        `/api/protected-apps/${encodeURIComponent(safeAppId)}/access-grant`,
        {}
      )
    },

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

    getDelivery: (deliveryId: string, signal?: AbortSignal) => {
      const safeId = requireUuid(deliveryId, "delivery_id")
      return client.get<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${safeId}`,
        signal
      )
    },

    getDeliveryEvents: (deliveryId: string, signal?: AbortSignal) => {
      const safeId = requireUuid(deliveryId, "delivery_id")
      return client.get<{ events: Array<Record<string, unknown>> }>(
        `/api/deliveries/${safeId}/events`,
        signal
      )
    },

    getDeliveryGuide: (deliveryId: string, signal?: AbortSignal) => {
      const safeId = requireUuid(deliveryId, "delivery_id")
      return client.get<{
        delivery_id: string
        guide_sha256: string
        content: string
        trust_level: string
      }>(`/api/deliveries/${safeId}/guide`, signal)
    },

    recordProtectedDelivery: (
      runId: string,
      appId: string,
      requestId?: string
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      const safeAppId = requireSafeSegment(appId, "app_id", APP_ID_RE)
      return client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/runs/${safeRunId}/deliveries/protected`,
        {
          app_id: safeAppId,
          request_id: requestId ?? createRequestId("deliv-prot"),
        }
      )
    },

    exportDelivery: (
      runId: string,
      artifactDigest: string,
      requestId?: string
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<{ job: JobRecord }>(
        `/api/runs/${safeRunId}/deliveries/export`,
        {
          artifact_digest: artifactDigest,
          request_id: requestId ?? createRequestId("deliv-export"),
        }
      )
    },

    markDeliveryStale: (
      deliveryId: string,
      params: {
        expected_revision: number
        reason_code: string
        detail: string
        request_id?: string
      }
    ) => {
      const safeId = requireUuid(deliveryId, "delivery_id")
      assertSafeRevision(params.expected_revision)
      return client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${safeId}/mark-stale`,
        {
          expected_revision: params.expected_revision,
          reason_code: params.reason_code,
          detail: params.detail,
          request_id: params.request_id ?? createRequestId("mark-stale"),
        }
      )
    },

    reconcileDeliveryStaleness: (deliveryId: string, requestId?: string) => {
      const safeId = requireUuid(deliveryId, "delivery_id")
      return client.post<{ delivery: ModalityDeliveryRecord }>(
        `/api/deliveries/${safeId}/reconcile-staleness`,
        {
          request_id: requestId ?? createRequestId("reconcile-stale"),
        }
      )
    },
  }
}
