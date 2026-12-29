import {
  assertSafeRevision,
  createRequestId,
  PROVIDER_ID_RE,
  requireSafeSegment,
  requireUuid,
  type Client,
} from "../client"
import type {
  AdaptersResponse,
  ConfigureProviderRequest,
  DeleteProviderResponse,
  DoctorResponse,
  EvidenceRef,
  FreeModelsResponse,
  FreeProviderId,
  JobRecord,
  ModelsResponse,
  OAuthProviderId,
  PaidProviderId,
  ProviderId,
  ProviderListResponse,
  ProviderOAuthSessionResponse,
  ProviderResponse,
  ProviderTestResponse,
  RunFull,
} from "../types"

export const FREE_PROVIDER_IDS: readonly FreeProviderId[] = [
  "local_discovery",
  "openrouter_free",
  "opencode_zen_free",
] as const

export const PAID_PROVIDER_IDS: readonly PaidProviderId[] = [
  "openrouter",
  "openai",
  "anthropic",
  "gemini",
] as const

export const PROVIDER_IDS: readonly ProviderId[] = [
  ...FREE_PROVIDER_IDS,
  ...PAID_PROVIDER_IDS,
] as const

export const OAUTH_PROVIDER_IDS: readonly OAuthProviderId[] = [
  "openrouter_free",
  "openrouter",
] as const

export function isFreeProvider(id: ProviderId): id is FreeProviderId {
  return (FREE_PROVIDER_IDS as readonly string[]).includes(id)
}

export function isPaidProvider(id: ProviderId): id is PaidProviderId {
  return (PAID_PROVIDER_IDS as readonly string[]).includes(id)
}

export function isOAuthProvider(id: ProviderId): id is OAuthProviderId {
  return (OAUTH_PROVIDER_IDS as readonly string[]).includes(id)
}

const OPENROUTER_AUTHORIZE_ORIGIN = "https://openrouter.ai"
const OPENROUTER_AUTHORIZE_PATH = "/auth"
const OAUTH_CODE_CHALLENGE_RE = /^[A-Za-z0-9_-]{43}$/
const OAUTH_CALLBACK_URL_RE =
  /^http:\/\/127\.0\.0\.1:(\d{1,5})\/auth\/openrouter\/callback\/([0-9a-f]{64})$/
const LOOPBACK_ORIGIN_RE = /^http:\/\/127\.0\.0\.1(?::\d{1,5})?$/

function hasControlChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

export type AuthorizeUrlValidationResult =
  { ok: true; url: string } | { ok: false; error: string }

export function validateOpenRouterAuthorizeUrl(
  rawUrl: string | null | undefined,
  options: {
    expectedOrigin?: string
    containsSecret?: (value: string) => boolean
    forbiddenSecrets?: ReadonlyArray<string | null | undefined>
  } = {}
): AuthorizeUrlValidationResult {
  if (typeof rawUrl !== "string" || !rawUrl || rawUrl !== rawUrl.trim()) {
    return {
      ok: false,
      error: "URL de autorização ausente ou malformada.",
    }
  }
  if (hasControlChars(rawUrl)) {
    return {
      ok: false,
      error: "URL de autorização contém caracteres inválidos.",
    }
  }
  if (rawUrl.includes("#")) {
    return {
      ok: false,
      error: "URL de autorização recusada: fragmento não permitido.",
    }
  }

  const authorityPrefix = rawUrl.split("?")[0] ?? ""
  if (authorityPrefix.includes("@")) {
    return {
      ok: false,
      error: "URL de autorização recusada: credenciais na URL não permitidas.",
    }
  }

  const secrets = (options.forbiddenSecrets ?? [])
    .filter((item): item is string => typeof item === "string")
    .map((item) => item.trim())
    .filter((item) => item.length >= 8)

  if (options.containsSecret?.(rawUrl)) {
    return {
      ok: false,
      error:
        "URL de autorização recusada por conter dado sensível da sessão ou chave.",
    }
  }

  for (const secret of secrets) {
    if (
      rawUrl.includes(secret) ||
      rawUrl.includes(encodeURIComponent(secret))
    ) {
      return {
        ok: false,
        error:
          "URL de autorização recusada por conter dado sensível da sessão ou chave.",
      }
    }
  }

  let parsed: URL
  try {
    parsed = new URL(rawUrl)
  } catch {
    return {
      ok: false,
      error: "URL de autorização inválida.",
    }
  }

  if (
    parsed.protocol !== "https:" ||
    parsed.origin !== OPENROUTER_AUTHORIZE_ORIGIN ||
    parsed.pathname !== OPENROUTER_AUTHORIZE_PATH ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.hash !== ""
  ) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: origem, caminho ou credenciais fora do permitido (esperado https://openrouter.ai/auth).",
    }
  }

  const entries = Array.from(parsed.searchParams.entries())
  if (entries.length !== 3) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: parâmetros divergentes do fluxo OAuth PKCE S256.",
    }
  }

  const callbackValues = parsed.searchParams.getAll("callback_url")
  const challengeValues = parsed.searchParams.getAll("code_challenge")
  const methodValues = parsed.searchParams.getAll("code_challenge_method")
  if (
    callbackValues.length !== 1 ||
    challengeValues.length !== 1 ||
    methodValues.length !== 1
  ) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: parâmetros obrigatórios ausentes, extras ou duplicados.",
    }
  }

  const callbackUrl = callbackValues[0]
  const codeChallenge = challengeValues[0]
  const method = methodValues[0]

  if (
    options.containsSecret?.(callbackUrl) ||
    options.containsSecret?.(codeChallenge)
  ) {
    return {
      ok: false,
      error:
        "URL de autorização recusada por conter dado sensível da sessão ou chave.",
    }
  }

  for (const secret of secrets) {
    if (callbackUrl.includes(secret) || codeChallenge.includes(secret)) {
      return {
        ok: false,
        error:
          "URL de autorização recusada por conter dado sensível da sessão ou chave.",
      }
    }
  }

  if (method !== "S256") {
    return {
      ok: false,
      error:
        "URL de autorização recusada: code_challenge_method deve ser S256.",
    }
  }

  if (!OAUTH_CODE_CHALLENGE_RE.test(codeChallenge)) {
    return {
      ok: false,
      error: "URL de autorização recusada: code_challenge inválido.",
    }
  }

  const cbMatch = OAUTH_CALLBACK_URL_RE.exec(callbackUrl)
  if (!cbMatch) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: callback_url deve apontar para o loopback local do UDH.",
    }
  }

  const cbPort = Number(cbMatch[1])
  if (!Number.isInteger(cbPort) || cbPort < 1 || cbPort > 65535) {
    return {
      ok: false,
      error: "URL de autorização recusada: porta de callback inválida.",
    }
  }

  let parsedCallback: URL
  try {
    parsedCallback = new URL(callbackUrl)
  } catch {
    return {
      ok: false,
      error: "URL de autorização recusada: callback_url malformada.",
    }
  }

  if (
    parsedCallback.protocol !== "http:" ||
    parsedCallback.hostname !== "127.0.0.1" ||
    parsedCallback.username !== "" ||
    parsedCallback.password !== "" ||
    parsedCallback.search !== "" ||
    parsedCallback.hash !== ""
  ) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: callback_url contém credenciais, query ou fragmento não permitidos.",
    }
  }

  if (
    options.expectedOrigin &&
    LOOPBACK_ORIGIN_RE.test(options.expectedOrigin) &&
    parsedCallback.origin !== options.expectedOrigin
  ) {
    return {
      ok: false,
      error:
        "URL de autorização recusada: origem do callback diverge da origem loopback atual do UDH.",
    }
  }

  return { ok: true, url: parsed.toString() }
}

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

    listModels: (
      provider: ProviderId = "opencode_zen_free",
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        provider,
        "provider_id",
        PROVIDER_ID_RE
      )
      return client.get<ModelsResponse>(
        `/api/models?provider=${encodeURIComponent(safeProvider)}`,
        signal
      )
    },

    freeModels: (
      provider: FreeProviderId = "opencode_zen_free",
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        provider,
        "provider_id",
        PROVIDER_ID_RE
      )
      return client.get<FreeModelsResponse>(
        `/api/models/free?provider=${encodeURIComponent(safeProvider)}`,
        signal
      )
    },

    listProviders: (signal?: AbortSignal) =>
      client.get<ProviderListResponse>("/api/settings/providers", signal),

    configureProvider: <P extends ProviderId>(
      providerId: P,
      body: ConfigureProviderRequest<P>,
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        providerId,
        "provider_id",
        PROVIDER_ID_RE
      )
      return client.put<ProviderResponse>(
        `/api/settings/providers/${encodeURIComponent(safeProvider)}`,
        body,
        signal
      )
    },

    deleteProvider: (providerId: ProviderId, signal?: AbortSignal) => {
      const safeProvider = requireSafeSegment(
        providerId,
        "provider_id",
        PROVIDER_ID_RE
      )
      return client.del<DeleteProviderResponse>(
        `/api/settings/providers/${encodeURIComponent(safeProvider)}`,
        {},
        signal
      )
    },

    testProvider: (
      providerId: ProviderId,
      model?: string,
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        providerId,
        "provider_id",
        PROVIDER_ID_RE
      )
      return client.post<ProviderTestResponse>(
        `/api/settings/providers/${encodeURIComponent(safeProvider)}/test`,
        model ? { model } : {},
        signal
      )
    },

    startProviderOAuth: (
      providerId: OAuthProviderId,
      confirmPaidUsage?: boolean,
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        providerId,
        "provider_id",
        PROVIDER_ID_RE
      )
      const body: { confirm_paid_usage?: true } =
        providerId === "openrouter" && confirmPaidUsage === true
          ? { confirm_paid_usage: true }
          : {}
      return client.post<ProviderOAuthSessionResponse>(
        `/api/settings/providers/${encodeURIComponent(safeProvider)}/oauth/start`,
        body,
        signal
      )
    },

    getProviderOAuthSession: (
      providerId: OAuthProviderId,
      sessionId: string,
      signal?: AbortSignal
    ) => {
      const safeProvider = requireSafeSegment(
        providerId,
        "provider_id",
        PROVIDER_ID_RE
      )
      const safeSession = requireUuid(sessionId, "session_id")
      return client.get<ProviderOAuthSessionResponse>(
        `/api/settings/providers/${encodeURIComponent(safeProvider)}/oauth/${encodeURIComponent(safeSession)}`,
        signal
      )
    },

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

    startRun: (runId: string, expectedRevision: number, requestId?: string) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(expectedRevision)
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/start`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("start"),
        }
      )
    },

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
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(params.expected_revision)
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/block`,
        {
          expected_revision: params.expected_revision,
          request_id: params.request_id ?? createRequestId("block"),
          reason: params.reason,
          category: params.category ?? "ADMIN_PAUSE",
          reason_code: params.reason_code ?? "USER_PAUSED",
          next_action:
            params.next_action ?? "Revise o motivo e retome quando pronto.",
        }
      )
    },

    unblockRun: (
      runId: string,
      expectedRevision: number,
      reason: string,
      requestId?: string
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(expectedRevision)
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/unblock`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("unblock"),
          reason,
        }
      )
    },

    promoteRun: (
      runId: string,
      params: {
        stack_profile?: string
        commit_sha?: string
        request_id?: string
      } = {}
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<{
        artifact_manifest: Record<string, unknown>
        evidence: EvidenceRef
        report: Record<string, unknown>
      }>(
        `/api/runs/${safeRunId}/promote`,
        {
          request_id: params.request_id ?? createRequestId("promote"),
          ...(params.stack_profile
            ? { stack_profile: params.stack_profile }
            : {}),
          ...(params.commit_sha ? { commit_sha: params.commit_sha } : {}),
        },
        undefined,
        60_000
      )
    },

    verifyRun: (
      runId: string,
      params: {
        async?: boolean
        artifact_digest?: string
        at_version?: string
        request_id?: string
      } = {}
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/verify`,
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
      )
    },

    smokeRun: (
      runId: string,
      params: {
        async?: boolean
        artifact_digest?: string
        request_id?: string
      } = {}
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.post<Record<string, unknown>>(
        `/api/runs/${safeRunId}/smoke`,
        {
          request_id: params.request_id ?? createRequestId("smoke"),
          async: params.async ?? true,
          ...(params.artifact_digest
            ? { artifact_digest: params.artifact_digest }
            : {}),
        },
        undefined,
        params.async === false ? 90_000 : 15_000
      )
    },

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
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(params.expected_revision)
      return client.post<{ checkpoint: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/checkpoints`,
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
      )
    },

    completeRun: (
      runId: string,
      expectedRevision: number,
      evidenceId: string,
      requestId?: string
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(expectedRevision)
      const safeEvidenceId = requireUuid(evidenceId, "evidence_id")
      return client.post<{ completion: Record<string, unknown>; run: RunFull }>(
        `/api/runs/${safeRunId}/complete`,
        {
          expected_revision: expectedRevision,
          request_id: requestId ?? createRequestId("complete"),
          evidence_id: safeEvidenceId,
        }
      )
    },

    deliverRun: (
      runId: string,
      expectedRevision: number,
      requestId?: string
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      assertSafeRevision(expectedRevision)
      return client.post<{
        completion: Record<string, unknown>
        delivery: Record<string, unknown>
      }>(`/api/runs/${safeRunId}/deliver`, {
        expected_revision: expectedRevision,
        request_id: requestId ?? createRequestId("deliver"),
      })
    },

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
    ) => {
      const safeRunId = requireUuid(runId, "run_id")
      return client.get<{ policy: Record<string, unknown> }>(
        `/api/runs/${safeRunId}/policy?action=${encodeURIComponent(action)}&adapter=${encodeURIComponent(adapter)}`,
        signal
      )
    },

    runEvidence: (runId: string, evidenceId: string, signal?: AbortSignal) => {
      const safeRunId = requireUuid(runId, "run_id")
      const safeEvidenceId = requireUuid(evidenceId, "evidence_id")
      return client.get<{
        evidence_ref: EvidenceRef
        payload: Record<string, unknown>
      }>(`/api/runs/${safeRunId}/evidence/${safeEvidenceId}`, signal)
    },
  }
}
