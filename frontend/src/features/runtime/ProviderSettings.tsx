import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  AlertTriangle,
  ExternalLink,
  KeyRound,
  Link2,
  ListFilter,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import {
  isFreeProvider,
  isOAuthProvider,
  isPaidProvider,
  PROVIDER_IDS,
  validateOpenRouterAuthorizeUrl,
} from "@/api/endpoints/core"
import type {
  ConfigureLocalDiscoveryRequest,
  ConfigureNonMeteredPaidRequest,
  ConfigureOpenCodeZenFreeRequest,
  ConfigureOpenRouterFreeRequest,
  ConfigureOpenRouterPaidRequest,
  ConfigureProviderRequest,
  FreeModelsResponse,
  ModelsResponse,
  OAuthProviderId,
  ProviderId,
  ProviderMode,
  ProviderOAuthSessionResponse,
  ProviderRecord,
  ProviderTestResponse,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  EmptyNotice,
  ExplanationFields,
  ModalDialog,
  ReadError,
  StateBadge,
} from "@/components/udh/shared"
import { cn } from "@/lib/utils"

type ProviderMeta = {
  id: ProviderId
  label: string
  mode: ProviderMode
  host: string
}

const PROVIDER_META: Record<ProviderId, ProviderMeta> = {
  local_discovery: {
    id: "local_discovery",
    label: "Descoberta Local (Ollama loopback)",
    mode: "local",
    host: "127.0.0.1",
  },
  openrouter_free: {
    id: "openrouter_free",
    label: "OpenRouter Free",
    mode: "cloud_free",
    host: "openrouter.ai",
  },
  opencode_zen_free: {
    id: "opencode_zen_free",
    label: "OpenCode Zen Free",
    mode: "cloud_free",
    host: "opencode.ai",
  },
  openrouter: {
    id: "openrouter",
    label: "OpenRouter",
    mode: "cloud_paid",
    host: "openrouter.ai",
  },
  openai: {
    id: "openai",
    label: "OpenAI",
    mode: "cloud_paid",
    host: "api.openai.com",
  },
  anthropic: {
    id: "anthropic",
    label: "Anthropic",
    mode: "cloud_paid",
    host: "api.anthropic.com",
  },
  gemini: {
    id: "gemini",
    label: "Google Gemini",
    mode: "cloud_paid",
    host: "generativelanguage.googleapis.com",
  },
}

const MODE_LABELS: Record<ProviderMode, string> = {
  local: "local",
  cloud_free: "cloud_free",
  cloud_paid: "cloud_paid",
}

const AUTH_MODE_LABELS: Record<string, string> = {
  none: "none",
  public: "public",
  api_key: "api_key",
  oauth_pkce: "oauth_pkce",
}

const DEFAULT_PORT = 11434
const DEFAULT_MAX_CALLS = 16
const DEFAULT_MAX_OUTPUT_TOKENS = 4096
const DEFAULT_MAX_TOTAL_TOKENS = 200000
const DEFAULT_OPENROUTER_MAX_COST_USD = 1
const DEFAULT_OAUTH_POLL_MS = 1500

const MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/
const SECRET_RE = /^[A-Za-z0-9._~+/-]{8,1024}=*$/
const INTEGER_RE = /^\d+$/
const DECIMAL_RE = /^\d+(?:[.,]\d+)?$/

type FormValues = {
  port: string
  api_key: string
  default_model: string
  use_public_token: boolean
  allow_paid_usage: boolean
  max_calls_per_run: string
  max_output_tokens: string
  max_total_tokens_per_run: string
  max_cost_usd_per_run: string
}

type FormDraft = Partial<FormValues>

type FieldErrorKey =
  | "port"
  | "api_key"
  | "default_model"
  | "max_calls_per_run"
  | "max_output_tokens"
  | "max_total_tokens_per_run"
  | "max_cost_usd_per_run"

type FieldErrors = Partial<Record<FieldErrorKey, string>>

type CatalogState = {
  source: "all" | "free"
  response: ModelsResponse | FreeModelsResponse
}

export type ProviderSettingsProps = {
  api: UdhApi
  providers?: ProviderRecord[]
  vaultStatus?: string
  onProvidersUpdated?: (providers: ProviderRecord[]) => void
  onRefresh?: () => Promise<void>
  pollIntervalMs?: number
}

function getBaseFormValues(
  providerId: ProviderId,
  record: ProviderRecord | undefined
): FormValues {
  const isZenApiKey =
    providerId === "opencode_zen_free" &&
    Boolean(record?.configured) &&
    record?.auth_mode === "api_key"

  const openRouterDefaultCost =
    providerId === "openrouter"
      ? record?.budget
        ? record.budget.max_cost_usd_per_run !== null
          ? String(record.budget.max_cost_usd_per_run)
          : ""
        : String(DEFAULT_OPENROUTER_MAX_COST_USD)
      : ""

  return {
    port: String(record?.port ?? DEFAULT_PORT),
    api_key: "",
    default_model: record?.default_model ?? "",
    use_public_token: providerId === "opencode_zen_free" ? !isZenApiKey : false,
    allow_paid_usage: isPaidProvider(providerId)
      ? Boolean(record?.allow_paid_usage)
      : false,
    max_calls_per_run: String(
      record?.budget?.max_calls_per_run ?? DEFAULT_MAX_CALLS
    ),
    max_output_tokens: String(
      record?.budget?.max_output_tokens ?? DEFAULT_MAX_OUTPUT_TOKENS
    ),
    max_total_tokens_per_run: String(
      record?.budget?.max_total_tokens_per_run ?? DEFAULT_MAX_TOTAL_TOKENS
    ),
    max_cost_usd_per_run: openRouterDefaultCost,
  }
}

function mergeProviderRecord(
  current: ProviderRecord[],
  updated: ProviderRecord
): ProviderRecord[] {
  const idx = current.findIndex((p) => p.provider_id === updated.provider_id)
  if (idx === -1) return [...current, updated]
  return current.map((p, i) => (i === idx ? updated : p))
}

function parseStrictInt(raw: string, min: number, max: number): number | null {
  const trimmed = raw.trim()
  if (!INTEGER_RE.test(trimmed)) return null
  const value = Number(trimmed)
  if (!Number.isSafeInteger(value) || value < min || value > max) return null
  return value
}

function parseOptionalUsdCost(
  raw: string
): { valid: true; value: number | null } | { valid: false } {
  const trimmed = raw.trim()
  if (!trimmed) return { valid: true, value: null }
  if (!DECIMAL_RE.test(trimmed)) return { valid: false }
  const normalized = Number(trimmed.replace(",", "."))
  if (!Number.isFinite(normalized) || normalized < 0.01 || normalized > 25) {
    return { valid: false }
  }
  return { valid: true, value: normalized }
}

function formatBudgetSummary(provider: ProviderRecord): string | null {
  if (!provider.budget) return null
  const {
    max_calls_per_run,
    max_output_tokens,
    max_total_tokens_per_run,
    max_cost_usd_per_run,
  } = provider.budget
  const costText =
    max_cost_usd_per_run !== null
      ? `USD ${max_cost_usd_per_run}`
      : "sem teto USD"
  return `${max_calls_per_run} chamadas · ${max_output_tokens} saída · ${max_total_tokens_per_run} total · ${costText}`
}

function getOAuthBadgeProps(status: ProviderOAuthSessionResponse["status"]): {
  value: string
  label: string
} {
  switch (status) {
    case "PENDING":
      return { value: "IN_PROGRESS", label: "PENDING" }
    case "COMPLETED":
      return { value: "AVAILABLE", label: "COMPLETED" }
    case "FAILED":
      return { value: "FAILED", label: "FAILED" }
    case "EXPIRED":
      return { value: "STALE", label: "EXPIRED" }
  }
}

export function ProviderSettings({
  api,
  providers: controlledProviders,
  vaultStatus: controlledVaultStatus,
  onProvidersUpdated,
  onRefresh,
  pollIntervalMs = DEFAULT_OAUTH_POLL_MS,
}: ProviderSettingsProps) {
  const isControlled = controlledProviders !== undefined
  const [internalProviders, setInternalProviders] = useState<ProviderRecord[]>(
    []
  )
  const [internalVaultStatus, setInternalVaultStatus] = useState<string>("")
  const providers = isControlled ? controlledProviders : internalProviders
  const vaultStatus = controlledVaultStatus ?? internalVaultStatus

  const [selectedProviderId, setSelectedProviderId] =
    useState<ProviderId>("openrouter_free")
  const selectedProviderIdRef = useRef<ProviderId>("openrouter_free")

  const [draft, setDraft] = useState<FormDraft>({})
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [saving, setSaving] = useState(false)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [actionError, setActionError] = useState<ApiError | null>(null)

  const [deleteTarget, setDeleteTarget] = useState<ProviderRecord | null>(null)
  const [deleting, setDeleting] = useState(false)

  const [testLoading, setTestLoading] = useState(false)
  const [testResult, setTestResult] = useState<ProviderTestResponse | null>(
    null
  )
  const testAbortRef = useRef<AbortController | null>(null)
  const testReqSeqRef = useRef(0)

  const [catalogLoading, setCatalogLoading] = useState(false)
  const [catalogState, setCatalogState] = useState<CatalogState | null>(null)
  const [catalogError, setCatalogError] = useState<ApiError | null>(null)
  const [modelHint, setModelHint] = useState<string | null>(null)
  const catalogAbortRef = useRef<AbortController | null>(null)
  const catalogReqSeqRef = useRef(0)

  const [oauthConfirmPaid, setOauthConfirmPaid] = useState(false)
  const [oauthStarting, setOauthStarting] = useState(false)
  const [oauthSession, setOauthSession] =
    useState<ProviderOAuthSessionResponse | null>(null)
  const [validatedAuthorizeUrl, setValidatedAuthorizeUrl] = useState<
    string | null
  >(null)
  const [oauthValidationError, setOauthValidationError] = useState<
    string | null
  >(null)
  const [oauthApiError, setOauthApiError] = useState<ApiError | null>(null)
  const oauthAbortRef = useRef<AbortController | null>(null)
  const oauthTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const oauthGenRef = useRef(0)

  const providersById = useMemo(() => {
    const map = new Map<ProviderId, ProviderRecord>()
    for (const item of providers) {
      map.set(item.provider_id, item)
    }
    return map
  }, [providers])

  const providersRef = useRef(providers)
  useEffect(() => {
    providersRef.current = providers
  }, [providers])

  const selectedProvider = providersById.get(selectedProviderId)
  const selectedMeta = PROVIDER_META[selectedProviderId]
  const baseValues = useMemo(
    () => getBaseFormValues(selectedProviderId, selectedProvider),
    [selectedProviderId, selectedProvider]
  )
  const form: FormValues = {
    port: draft.port ?? baseValues.port,
    api_key: draft.api_key ?? baseValues.api_key,
    default_model: draft.default_model ?? baseValues.default_model,
    use_public_token: draft.use_public_token ?? baseValues.use_public_token,
    allow_paid_usage: draft.allow_paid_usage ?? baseValues.allow_paid_usage,
    max_calls_per_run: draft.max_calls_per_run ?? baseValues.max_calls_per_run,
    max_output_tokens: draft.max_output_tokens ?? baseValues.max_output_tokens,
    max_total_tokens_per_run:
      draft.max_total_tokens_per_run ?? baseValues.max_total_tokens_per_run,
    max_cost_usd_per_run:
      draft.max_cost_usd_per_run ?? baseValues.max_cost_usd_per_run,
  }

  const isSelectedPaid = isPaidProvider(selectedProviderId)
  const isSelectedFree = isFreeProvider(selectedProviderId)
  const isSelectedOpenRouterPaid = selectedProviderId === "openrouter"
  const hasLegacyUsdCap =
    isSelectedPaid &&
    !isSelectedOpenRouterPaid &&
    selectedProvider?.budget?.max_cost_usd_per_run != null
  const showOAuthSection =
    isOAuthProvider(selectedProviderId) &&
    selectedProvider?.oauth_supported === true

  const applyProviderUpdate = useCallback(
    (updated: ProviderRecord) => {
      if (isControlled) {
        onProvidersUpdated?.(mergeProviderRecord(providersRef.current, updated))
      } else {
        setInternalProviders((prev) => mergeProviderRecord(prev, updated))
      }
    },
    [isControlled, onProvidersUpdated]
  )

  const refreshProviders = useCallback(async () => {
    if (onRefresh) {
      await onRefresh()
      return
    }
    try {
      const res = await api.core.listProviders()
      setInternalVaultStatus(res.vault_status)
      if (isControlled) {
        onProvidersUpdated?.(res.providers)
      } else {
        setInternalProviders(res.providers)
      }
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError(null))
    }
  }, [api, isControlled, onProvidersUpdated, onRefresh])

  const stopOAuthLocal = useCallback(() => {
    oauthGenRef.current += 1
    if (oauthTimerRef.current !== null) {
      clearTimeout(oauthTimerRef.current)
      oauthTimerRef.current = null
    }
    oauthAbortRef.current?.abort()
    oauthAbortRef.current = null
  }, [])

  const stopCatalogRequests = useCallback(() => {
    catalogReqSeqRef.current += 1
    catalogAbortRef.current?.abort()
    catalogAbortRef.current = null
  }, [])

  const stopTestRequests = useCallback(() => {
    testReqSeqRef.current += 1
    testAbortRef.current?.abort()
    testAbortRef.current = null
  }, [])

  // Standalone initial load when providers prop is not supplied by parent
  useEffect(() => {
    if (isControlled) return
    const controller = new AbortController()
    void api.core
      .listProviders(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setInternalProviders(res.providers)
        setInternalVaultStatus(res.vault_status)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        setActionError(err instanceof ApiError ? err : new ApiError(null))
      })
    return () => {
      controller.abort()
    }
  }, [api, isControlled])

  // Keep ref synced with selected provider
  useEffect(() => {
    selectedProviderIdRef.current = selectedProviderId
  }, [selectedProviderId])

  // Abort all in-flight operations and polling on unmount
  useEffect(() => {
    return () => {
      stopOAuthLocal()
      stopCatalogRequests()
      stopTestRequests()
    }
  }, [stopCatalogRequests, stopOAuthLocal, stopTestRequests])

  function selectProvider(nextId: ProviderId) {
    if (nextId === selectedProviderId) return
    stopCatalogRequests()
    stopTestRequests()
    stopOAuthLocal()

    selectedProviderIdRef.current = nextId
    setSelectedProviderId(nextId)
    setDraft({})
    setFieldErrors({})
    setStatusMsg(null)
    setActionError(null)

    setTestLoading(false)
    setTestResult(null)

    setCatalogLoading(false)
    setCatalogState(null)
    setCatalogError(null)
    setModelHint(null)

    setOauthConfirmPaid(false)
    setOauthStarting(false)
    setOauthSession(null)
    setValidatedAuthorizeUrl(null)
    setOauthValidationError(null)
    setOauthApiError(null)
  }

  function updateField<K extends keyof FormValues>(
    field: K,
    value: FormValues[K]
  ) {
    setDraft((prev) => ({ ...prev, [field]: value }))
    if (field in fieldErrors) {
      setFieldErrors((prev) => {
        const next = { ...prev }
        delete next[field as FieldErrorKey]
        return next
      })
    }
  }

  function validateDefaultModel(): {
    valid: boolean
    value?: string | null
    error?: string
  } {
    const trimmed = form.default_model.trim()
    if (!trimmed) {
      if (selectedProvider?.default_model) {
        return { valid: true, value: null }
      }
      return { valid: true, value: undefined }
    }
    if (!MODEL_ID_RE.test(trimmed)) {
      return {
        valid: false,
        error:
          "Identificador de modelo inválido (use caracteres ASCII curtos sem espaços).",
      }
    }
    if (
      selectedProviderId === "openrouter_free" &&
      !trimmed.endsWith(":free")
    ) {
      return {
        valid: false,
        error: "OpenRouter Free exige modelo gratuito com sufixo :free.",
      }
    }
    if (
      selectedProviderId === "opencode_zen_free" &&
      !trimmed.endsWith("-free")
    ) {
      return {
        valid: false,
        error: "OpenCode Zen Free exige modelo gratuito com sufixo -free.",
      }
    }
    return { valid: true, value: trimmed }
  }

  async function handleSaveProvider(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setActionError(null)
    setStatusMsg(null)
    setModelHint(null)

    const errors: FieldErrors = {}
    const modelCheck = validateDefaultModel()
    if (!modelCheck.valid && modelCheck.error) {
      errors.default_model = modelCheck.error
    }

    const trimmedKey = form.api_key.trim()
    const hasExistingSecret = Boolean(selectedProvider?.has_secret)

    if (selectedProviderId === "local_discovery") {
      const parsedPort = parseStrictInt(form.port, 1, 65535)
      if (parsedPort === null) {
        errors.port = "Informe uma porta inteira entre 1 e 65535."
      }
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
        return
      }
      const body: ConfigureLocalDiscoveryRequest = {
        port: parsedPort!,
      }
      if (modelCheck.value !== undefined) {
        body.default_model = modelCheck.value
      }
      await submitConfiguration("local_discovery", body)
      return
    }

    if (selectedProviderId === "openrouter_free") {
      if (trimmedKey) {
        if (!SECRET_RE.test(trimmedKey)) {
          errors.api_key =
            "Chave de API em formato inválido (mínimo de 8 caracteres ASCII sem espaços)."
        }
      } else if (!hasExistingSecret) {
        errors.api_key =
          "Chave de API obrigatória na configuração inicial do OpenRouter Free."
      }
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
        return
      }
      const body: ConfigureOpenRouterFreeRequest = {}
      if (trimmedKey) body.api_key = trimmedKey
      if (modelCheck.value !== undefined) body.default_model = modelCheck.value
      await submitConfiguration("openrouter_free", body)
      return
    }

    if (selectedProviderId === "opencode_zen_free") {
      if (trimmedKey) {
        if (!SECRET_RE.test(trimmedKey)) {
          errors.api_key =
            "Chave de API em formato inválido (mínimo de 8 caracteres ASCII sem espaços)."
        }
      } else if (
        !form.use_public_token &&
        !(
          selectedProvider?.configured &&
          selectedProvider?.auth_mode === "api_key" &&
          hasExistingSecret
        )
      ) {
        errors.api_key =
          "Informe uma chave de API pessoal ou marque 'Usar token público gratuito'."
      }
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors)
        return
      }
      let body: ConfigureOpenCodeZenFreeRequest
      if (trimmedKey) {
        body = {
          api_key: trimmedKey,
          ...(modelCheck.value !== undefined
            ? { default_model: modelCheck.value }
            : {}),
        }
      } else if (form.use_public_token) {
        body = {
          use_public_token: true,
          ...(modelCheck.value !== undefined
            ? { default_model: modelCheck.value }
            : {}),
        }
      } else {
        body = {
          ...(modelCheck.value !== undefined
            ? { default_model: modelCheck.value }
            : {}),
        }
      }
      await submitConfiguration("opencode_zen_free", body)
      return
    }

    // Paid providers: openrouter, openai, anthropic, gemini
    if (trimmedKey) {
      if (!SECRET_RE.test(trimmedKey)) {
        errors.api_key =
          "Chave de API em formato inválido (mínimo de 8 caracteres ASCII sem espaços)."
      }
    } else if (!hasExistingSecret) {
      errors.api_key = `Chave de API obrigatória na configuração inicial de ${selectedMeta.label}.`
    }

    const parsedCalls = parseStrictInt(form.max_calls_per_run, 1, 64)
    if (parsedCalls === null) {
      errors.max_calls_per_run = "Informe um inteiro entre 1 e 64."
    }

    const parsedOutTokens = parseStrictInt(form.max_output_tokens, 64, 16384)
    if (parsedOutTokens === null) {
      errors.max_output_tokens = "Informe um inteiro entre 64 e 16384."
    }

    const parsedTotalTokens = parseStrictInt(
      form.max_total_tokens_per_run,
      1000,
      1000000
    )
    if (parsedTotalTokens === null) {
      errors.max_total_tokens_per_run =
        "Informe um inteiro entre 1000 e 1000000."
    }

    let parsedCost: number | null | undefined = undefined
    if (selectedProviderId === "openrouter") {
      const costCheck = parseOptionalUsdCost(form.max_cost_usd_per_run)
      if (!costCheck.valid) {
        errors.max_cost_usd_per_run =
          "Informe um valor entre 0,01 e 25 USD, ou deixe vazio para remover o teto."
      } else {
        parsedCost = costCheck.value
      }
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors)
      return
    }

    if (selectedProviderId === "openrouter") {
      const body: ConfigureOpenRouterPaidRequest = {
        allow_paid_usage: form.allow_paid_usage,
        max_calls_per_run: parsedCalls!,
        max_output_tokens: parsedOutTokens!,
        max_total_tokens_per_run: parsedTotalTokens!,
        max_cost_usd_per_run: parsedCost ?? null,
      }
      if (trimmedKey) body.api_key = trimmedKey
      if (modelCheck.value !== undefined) body.default_model = modelCheck.value
      await submitConfiguration("openrouter", body)
      return
    }

    const body: ConfigureNonMeteredPaidRequest = {
      allow_paid_usage: form.allow_paid_usage,
      max_calls_per_run: parsedCalls!,
      max_output_tokens: parsedOutTokens!,
      max_total_tokens_per_run: parsedTotalTokens!,
    }
    if (trimmedKey) body.api_key = trimmedKey
    if (modelCheck.value !== undefined) body.default_model = modelCheck.value
    await submitConfiguration(selectedProviderId, body)
  }

  async function submitConfiguration<P extends ProviderId>(
    providerId: P,
    body: ConfigureProviderRequest<P>
  ) {
    setFieldErrors({})
    setSaving(true)
    try {
      const res = await api.core.configureProvider(providerId, body)
      applyProviderUpdate(res.provider)
      if (selectedProviderIdRef.current === providerId) {
        setDraft({})
        setStatusMsg("Provedor configurado no cofre.")
      }
      await refreshProviders()
    } catch (err) {
      if (selectedProviderIdRef.current === providerId) {
        setActionError(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      setSaving(false)
    }
  }

  async function handleClearLegacyUsdLimit() {
    if (
      !isPaidProvider(selectedProviderId) ||
      selectedProviderId === "openrouter"
    ) {
      return
    }
    const providerId = selectedProviderId
    setActionError(null)
    setStatusMsg(null)
    setSaving(true)
    try {
      const res = await api.core.configureProvider(providerId, {
        max_cost_usd_per_run: null,
      })
      applyProviderUpdate(res.provider)
      if (selectedProviderIdRef.current === providerId) {
        setStatusMsg("Teto legado em USD removido com sucesso.")
      }
      await refreshProviders()
    } catch (err) {
      if (selectedProviderIdRef.current === providerId) {
        setActionError(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      setSaving(false)
    }
  }

  async function handleTestProvider(providerId: ProviderId) {
    stopTestRequests()
    const seq = testReqSeqRef.current
    const controller = new AbortController()
    testAbortRef.current = controller

    setActionError(null)
    setStatusMsg(null)
    setTestLoading(true)
    try {
      const res = await api.core.testProvider(
        providerId,
        undefined,
        controller.signal
      )
      if (controller.signal.aborted || seq !== testReqSeqRef.current) return
      setTestResult(res)
      applyProviderUpdate(res.provider)
      setStatusMsg(`Diagnóstico concluído para ${providerId}.`)
      await refreshProviders()
    } catch (err) {
      if (controller.signal.aborted || seq !== testReqSeqRef.current) return
      setActionError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      if (!controller.signal.aborted && seq === testReqSeqRef.current) {
        setTestLoading(false)
      }
    }
  }

  async function handleConfirmDelete() {
    if (!deleteTarget) return
    const targetId = deleteTarget.provider_id
    setDeleting(true)
    setActionError(null)
    setStatusMsg(null)
    try {
      const res = await api.core.deleteProvider(targetId)
      applyProviderUpdate(res.provider)
      if (testResult?.provider.provider_id === targetId) {
        setTestResult(null)
      }
      if (targetId === selectedProviderId) {
        stopCatalogRequests()
        stopTestRequests()
        stopOAuthLocal()
        setDraft({})
        setFieldErrors({})
        setCatalogState(null)
        setCatalogError(null)
        setModelHint(null)
        setTestResult(null)
        setOauthConfirmPaid(false)
        setOauthSession(null)
        setValidatedAuthorizeUrl(null)
        setOauthValidationError(null)
        setOauthApiError(null)
      }
      setDeleteTarget(null)
      setStatusMsg(
        res.deleted
          ? `Provedor ${targetId} removido do cofre.`
          : `Provedor ${targetId} já não estava configurado no cofre.`
      )
      await refreshProviders()
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError(null))
      setDeleteTarget(null)
    } finally {
      setDeleting(false)
    }
  }

  async function handleQueryCatalog(source: "all" | "free") {
    const providerId = selectedProviderId
    if (source === "free" && !isFreeProvider(providerId)) return

    stopCatalogRequests()
    const seq = catalogReqSeqRef.current
    const controller = new AbortController()
    catalogAbortRef.current = controller

    setCatalogLoading(true)
    setCatalogError(null)
    setCatalogState(null)
    setModelHint(null)

    try {
      const response =
        source === "free" && isFreeProvider(providerId)
          ? await api.core.freeModels(providerId, controller.signal)
          : await api.core.listModels(providerId, controller.signal)

      if (
        controller.signal.aborted ||
        seq !== catalogReqSeqRef.current ||
        selectedProviderIdRef.current !== providerId
      ) {
        return
      }
      setCatalogState({ source, response })
    } catch (err) {
      if (
        controller.signal.aborted ||
        seq !== catalogReqSeqRef.current ||
        selectedProviderIdRef.current !== providerId
      ) {
        return
      }
      setCatalogError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      if (
        !controller.signal.aborted &&
        seq === catalogReqSeqRef.current &&
        selectedProviderIdRef.current === providerId
      ) {
        setCatalogLoading(false)
      }
    }
  }

  function startOAuthPolling(
    providerId: OAuthProviderId,
    sessionId: string,
    gen: number
  ) {
    const scheduleNext = () => {
      if (oauthTimerRef.current !== null) {
        clearTimeout(oauthTimerRef.current)
      }
      oauthTimerRef.current = setTimeout(() => {
        oauthTimerRef.current = null
        if (
          gen !== oauthGenRef.current ||
          selectedProviderIdRef.current !== providerId
        ) {
          return
        }
        const controller = new AbortController()
        oauthAbortRef.current = controller

        void api.core
          .getProviderOAuthSession(providerId, sessionId, controller.signal)
          .then(async (next) => {
            if (
              controller.signal.aborted ||
              gen !== oauthGenRef.current ||
              selectedProviderIdRef.current !== providerId
            ) {
              return
            }
            setOauthSession(next)
            if (next.status === "PENDING") {
              scheduleNext()
              return
            }
            setValidatedAuthorizeUrl(null)
            applyProviderUpdate(next.provider)
            if (next.status === "COMPLETED") {
              setDraft({})
              setOauthConfirmPaid(false)
              setStatusMsg(
                `Conexão OAuth concluída para ${providerId}. Credencial salva no cofre.`
              )
              await refreshProviders()
            }
          })
          .catch((err: unknown) => {
            if (
              controller.signal.aborted ||
              gen !== oauthGenRef.current ||
              selectedProviderIdRef.current !== providerId
            ) {
              return
            }
            const apiErr = err instanceof ApiError ? err : new ApiError(null)
            setOauthApiError(apiErr)
            setOauthSession(null)
            setValidatedAuthorizeUrl(null)
          })
      }, pollIntervalMs)
    }
    scheduleNext()
  }

  async function handleStartOAuth() {
    if (!isOAuthProvider(selectedProviderId)) return
    const providerId: OAuthProviderId = selectedProviderId
    if (providerId === "openrouter" && !oauthConfirmPaid) return

    stopOAuthLocal()
    const gen = oauthGenRef.current
    const controller = new AbortController()
    oauthAbortRef.current = controller

    setOauthStarting(true)
    setOauthValidationError(null)
    setOauthApiError(null)
    setOauthSession(null)
    setValidatedAuthorizeUrl(null)

    const currentTypedKey = form.api_key

    try {
      const res = await api.core.startProviderOAuth(
        providerId,
        providerId === "openrouter" ? true : undefined,
        controller.signal
      )
      if (
        controller.signal.aborted ||
        gen !== oauthGenRef.current ||
        selectedProviderIdRef.current !== providerId
      ) {
        return
      }

      if (res.status === "PENDING") {
        const expectedOrigin =
          typeof window !== "undefined" ? window.location.origin : undefined
        const validation = validateOpenRouterAuthorizeUrl(res.authorize_url, {
          expectedOrigin,
          containsSecret: api.client.containsToken,
          forbiddenSecrets: [currentTypedKey],
        })
        if (!validation.ok) {
          setOauthValidationError(validation.error)
          return
        }
        setValidatedAuthorizeUrl(validation.url)
        setOauthSession(res)
        applyProviderUpdate(res.provider)
        startOAuthPolling(providerId, res.session_id, gen)
        return
      }

      setOauthSession(res)
      applyProviderUpdate(res.provider)
      if (res.status === "COMPLETED") {
        setDraft({})
        setOauthConfirmPaid(false)
        await refreshProviders()
      }
    } catch (err) {
      if (
        controller.signal.aborted ||
        gen !== oauthGenRef.current ||
        selectedProviderIdRef.current !== providerId
      ) {
        return
      }
      setOauthApiError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      if (
        !controller.signal.aborted &&
        gen === oauthGenRef.current &&
        selectedProviderIdRef.current === providerId
      ) {
        setOauthStarting(false)
      }
    }
  }

  return (
    <section className="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <KeyRound className="size-4" aria-hidden="true" />
            Cofre de Provedores (B1.5)
          </h3>
          <p className="text-muted-foreground">
            Segredos são gravados exclusivamente no cofre local (0700/0600) e
            nunca são exibidos pela API.
          </p>
        </div>
        {vaultStatus && <StateBadge value={vaultStatus} />}
      </div>

      {statusMsg && (
        <div
          role="status"
          className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}

      {actionError && (
        <ReadError
          error={actionError}
          onRetry={() => void refreshProviders()}
        />
      )}

      {/* Lista dos 7 provedores */}
      <div className="space-y-2">
        {providers.length === 0 ? (
          <p className="text-muted-foreground">
            Selecione um provedor abaixo para configurar no cofre local.
          </p>
        ) : (
          providers.map((p) => {
            const meta = PROVIDER_META[p.provider_id]
            const mode = (p.mode ?? meta?.mode ?? "cloud_free") as ProviderMode
            const isSelected = p.provider_id === selectedProviderId
            const budgetSummary = formatBudgetSummary(p)
            const hasRowLegacyUsd =
              isPaidProvider(p.provider_id) &&
              p.provider_id !== "openrouter" &&
              p.budget?.max_cost_usd_per_run != null

            return (
              <div
                key={p.provider_id}
                className={cn(
                  "flex flex-wrap items-start justify-between gap-2 rounded-lg border p-2.5 transition-colors",
                  isSelected && "border-primary bg-primary/5"
                )}
              >
                <button
                  type="button"
                  aria-pressed={isSelected}
                  onClick={() => selectProvider(p.provider_id)}
                  className="min-w-0 flex-1 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-semibold">
                      {p.label ?? meta?.label ?? p.provider_id}
                    </span>{" "}
                    <code className="rounded bg-muted px-1 py-0.5 text-[11px]">
                      {p.provider_id}
                    </code>{" "}
                    <span className="rounded border px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      {MODE_LABELS[mode] ?? mode}
                    </span>{" "}
                    <StateBadge value={p.availability} />
                    {hasRowLegacyUsd && (
                      <>
                        {" "}
                        <StateBadge value="STALE" label="Teto USD legado" />
                      </>
                    )}
                  </div>
                  <p className="mt-1 wrap-break-word text-muted-foreground">
                    Auth:{" "}
                    {AUTH_MODE_LABELS[p.auth_mode ?? "none"] ?? p.auth_mode} ·
                    Modelo: {p.default_model ?? "padrão"} · Chave:{" "}
                    {p.has_secret ? "Configurada" : "Não configurada"}
                    {p.provider_id === "local_discovery" && p.port
                      ? ` · Porta: ${p.port}`
                      : ""}
                  </p>
                  {mode === "cloud_paid" && (
                    <p className="mt-0.5 text-[11px] wrap-break-word text-muted-foreground">
                      Uso pago:{" "}
                      {p.allow_paid_usage
                        ? "Autorizado no cofre"
                        : "Desativado"}
                      {budgetSummary ? ` · Orçamento: ${budgetSummary}` : ""}
                    </p>
                  )}
                  {p.last_reason_code && (
                    <p className="mt-0.5 text-[11px] break-all text-muted-foreground">
                      Último diagnóstico: <code>{p.last_reason_code}</code>
                    </p>
                  )}
                </button>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    aria-label={`Testar ${p.provider_id}`}
                    disabled={testLoading}
                    onClick={() => void handleTestProvider(p.provider_id)}
                  >
                    <Play aria-hidden="true" />
                    Testar
                  </Button>
                  <Button
                    type="button"
                    size="xs"
                    variant="ghost"
                    aria-label={`Remover ${p.provider_id}`}
                    disabled={!p.configured || deleting}
                    onClick={() => setDeleteTarget(p)}
                  >
                    <Trash2 aria-hidden="true" />
                  </Button>
                </div>
              </div>
            )
          })
        )}
      </div>

      {/* Diagnóstico estruturado seguro (sem dump bruto ou segredos) */}
      {testResult && (
        <div
          role="region"
          aria-label="Resultado do diagnóstico"
          className="space-y-1.5 rounded-lg border bg-muted/20 p-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold">
              Diagnóstico de <code>{testResult.provider.provider_id}</code>:{" "}
              {testResult.ok
                ? "Conectividade verificada"
                : "Indisponível ou falha de validação"}
            </p>
            <div className="flex items-center gap-1.5">
              <StateBadge value={testResult.availability} />
              <code className="rounded bg-muted px-1.5 py-0.5 text-[11px]">
                {testResult.reason_code}
              </code>
            </div>
          </div>
          <p className="text-muted-foreground">
            Modelos verificados: {testResult.models_count}
            {testResult.checked_model
              ? ` · Modelo testado: ${testResult.checked_model}`
              : ""}
          </p>
          {testResult.sample_models.length > 0 && (
            <div>
              <p className="font-medium">Amostra de modelos:</p>
              <div className="mt-1 flex flex-wrap gap-1">
                {testResult.sample_models.slice(0, 10).map((mid) => (
                  <code
                    key={mid}
                    className="rounded border bg-background px-1.5 py-0.5 text-[11px]"
                  >
                    {mid}
                  </code>
                ))}
              </div>
            </div>
          )}
          <ExplanationFields explanation={testResult.explanation} />
        </div>
      )}

      {/* Formulário condicional por provedor */}
      <form
        noValidate
        className="space-y-3 rounded-lg border bg-muted/20 p-3"
        onSubmit={(e) => void handleSaveProvider(e)}
      >
        <div className="grid items-start gap-3 sm:grid-cols-2">
          <div className="grid min-w-0 gap-1">
            <label htmlFor="udh-provider-select" className="font-medium">
              Provedor
            </label>
            <select
              id="udh-provider-select"
              value={selectedProviderId}
              onChange={(e) => selectProvider(e.target.value as ProviderId)}
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            >
              {PROVIDER_IDS.map((id) => (
                <option key={id} value={id}>
                  {id} — {PROVIDER_META[id].label}
                </option>
              ))}
            </select>
          </div>

          {selectedProviderId === "local_discovery" ? (
            <div className="grid min-w-0 gap-1">
              <label htmlFor="udh-provider-port" className="font-medium">
                Porta local (1–65535)
              </label>
              <input
                id="udh-provider-port"
                type="number"
                min={1}
                max={65535}
                value={form.port}
                aria-invalid={Boolean(fieldErrors.port) || undefined}
                aria-describedby={
                  fieldErrors.port ? "udh-provider-port-error" : undefined
                }
                onChange={(e) => updateField("port", e.target.value)}
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
              {fieldErrors.port && (
                <p
                  id="udh-provider-port-error"
                  role="alert"
                  className="text-[11px] text-destructive"
                >
                  {fieldErrors.port}
                </p>
              )}
            </div>
          ) : (
            <div className="grid min-w-0 gap-1">
              <label htmlFor="udh-provider-api-key" className="font-medium">
                Chave de API
              </label>
              <input
                id="udh-provider-api-key"
                type="password"
                autoComplete="off"
                placeholder={
                  selectedProvider?.has_secret
                    ? "Chave já salva (deixe vazio para manter)"
                    : "Informe a chave (somente escrita)"
                }
                value={form.api_key}
                aria-invalid={Boolean(fieldErrors.api_key) || undefined}
                aria-describedby={
                  fieldErrors.api_key
                    ? "udh-provider-api-key-error"
                    : "udh-provider-api-key-help"
                }
                onChange={(e) => updateField("api_key", e.target.value)}
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
              {fieldErrors.api_key ? (
                <p
                  id="udh-provider-api-key-error"
                  role="alert"
                  className="text-[11px] text-destructive"
                >
                  {fieldErrors.api_key}
                </p>
              ) : (
                <p
                  id="udh-provider-api-key-help"
                  className="text-[11px] text-muted-foreground"
                >
                  {selectedProvider?.has_secret
                    ? "Chave existente preservada se este campo permanecer em branco."
                    : selectedProviderId === "opencode_zen_free"
                      ? "Opcional ao usar o token público gratuito."
                      : "Mantida apenas em memória até salvar; limpa automaticamente após gravar ou trocar."}
                </p>
              )}
            </div>
          )}
        </div>

        <div className="grid min-w-0 gap-1">
          <label htmlFor="udh-provider-default-model" className="font-medium">
            Modelo padrão
          </label>
          <input
            id="udh-provider-default-model"
            type="text"
            placeholder={
              selectedProviderId === "openrouter_free"
                ? "Ex.: meta-llama/llama-3.3-70b-instruct:free"
                : selectedProviderId === "opencode_zen_free"
                  ? "Ex.: big-pickle-free"
                  : "Opcional (deixe vazio para usar padrão ou limpar)"
            }
            value={form.default_model}
            aria-invalid={Boolean(fieldErrors.default_model) || undefined}
            aria-describedby={
              fieldErrors.default_model
                ? "udh-provider-default-model-error"
                : undefined
            }
            onChange={(e) => {
              setModelHint(null)
              updateField("default_model", e.target.value)
            }}
            className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
          />
          {fieldErrors.default_model && (
            <p
              id="udh-provider-default-model-error"
              role="alert"
              className="text-[11px] text-destructive"
            >
              {fieldErrors.default_model}
            </p>
          )}
          {modelHint && (
            <p role="status" className="text-[11px] text-muted-foreground">
              {modelHint}
            </p>
          )}
        </div>

        {selectedProviderId === "opencode_zen_free" && !form.api_key.trim() && (
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={form.use_public_token}
              onChange={(e) =>
                updateField("use_public_token", e.target.checked)
              }
            />
            Usar token público gratuito
          </label>
        )}

        {/* Consentimento local e orçamento (somente provedores pagos) */}
        {isSelectedPaid && (
          <div className="space-y-3 rounded-lg border bg-background p-3">
            <div className="space-y-1">
              <label className="flex items-center gap-2 font-medium">
                <input
                  type="checkbox"
                  checked={form.allow_paid_usage}
                  onChange={(e) =>
                    updateField("allow_paid_usage", e.target.checked)
                  }
                />
                Autorizar uso pago no cofre local
              </label>
              <p className="text-[11px] text-muted-foreground">
                Este consentimento local não substitui a opção de inicialização{" "}
                <code>--allow-paid-llm</code> do Core. A interface não infere se{" "}
                <code>--allow-paid-llm</code> está habilitada.
              </p>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-3">
              <div className="grid min-w-0 gap-1">
                <label htmlFor="udh-provider-max-calls" className="font-medium">
                  Máximo de chamadas por execução
                </label>
                <input
                  id="udh-provider-max-calls"
                  type="number"
                  min={1}
                  max={64}
                  value={form.max_calls_per_run}
                  aria-invalid={
                    Boolean(fieldErrors.max_calls_per_run) || undefined
                  }
                  aria-describedby={
                    fieldErrors.max_calls_per_run
                      ? "udh-provider-max-calls-error"
                      : undefined
                  }
                  onChange={(e) =>
                    updateField("max_calls_per_run", e.target.value)
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1 text-base sm:text-xs"
                />
                {fieldErrors.max_calls_per_run && (
                  <p
                    id="udh-provider-max-calls-error"
                    role="alert"
                    className="text-[11px] text-destructive"
                  >
                    {fieldErrors.max_calls_per_run}
                  </p>
                )}
              </div>

              <div className="grid min-w-0 gap-1">
                <label
                  htmlFor="udh-provider-max-output-tokens"
                  className="font-medium"
                >
                  Máximo de tokens de saída
                </label>
                <input
                  id="udh-provider-max-output-tokens"
                  type="number"
                  min={64}
                  max={16384}
                  value={form.max_output_tokens}
                  aria-invalid={
                    Boolean(fieldErrors.max_output_tokens) || undefined
                  }
                  aria-describedby={
                    fieldErrors.max_output_tokens
                      ? "udh-provider-max-output-tokens-error"
                      : undefined
                  }
                  onChange={(e) =>
                    updateField("max_output_tokens", e.target.value)
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1 text-base sm:text-xs"
                />
                {fieldErrors.max_output_tokens && (
                  <p
                    id="udh-provider-max-output-tokens-error"
                    role="alert"
                    className="text-[11px] text-destructive"
                  >
                    {fieldErrors.max_output_tokens}
                  </p>
                )}
              </div>

              <div className="grid min-w-0 gap-1">
                <label
                  htmlFor="udh-provider-max-total-tokens"
                  className="font-medium"
                >
                  Máximo de tokens totais por execução
                </label>
                <input
                  id="udh-provider-max-total-tokens"
                  type="number"
                  min={1000}
                  max={1000000}
                  value={form.max_total_tokens_per_run}
                  aria-invalid={
                    Boolean(fieldErrors.max_total_tokens_per_run) || undefined
                  }
                  aria-describedby={
                    fieldErrors.max_total_tokens_per_run
                      ? "udh-provider-max-total-tokens-error"
                      : undefined
                  }
                  onChange={(e) =>
                    updateField("max_total_tokens_per_run", e.target.value)
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1 text-base sm:text-xs"
                />
                {fieldErrors.max_total_tokens_per_run && (
                  <p
                    id="udh-provider-max-total-tokens-error"
                    role="alert"
                    className="text-[11px] text-destructive"
                  >
                    {fieldErrors.max_total_tokens_per_run}
                  </p>
                )}
              </div>
            </div>

            {isSelectedOpenRouterPaid ? (
              <div className="grid min-w-0 gap-1">
                <label
                  htmlFor="udh-provider-max-cost-usd"
                  className="font-medium"
                >
                  Teto acumulado em USD por execução
                </label>
                <input
                  id="udh-provider-max-cost-usd"
                  type="text"
                  inputMode="decimal"
                  placeholder="0.01 a 25 (ou vazio para remover teto)"
                  value={form.max_cost_usd_per_run}
                  aria-invalid={
                    Boolean(fieldErrors.max_cost_usd_per_run) || undefined
                  }
                  aria-describedby={
                    fieldErrors.max_cost_usd_per_run
                      ? "udh-provider-max-cost-usd-error"
                      : "udh-provider-max-cost-usd-help"
                  }
                  onChange={(e) =>
                    updateField("max_cost_usd_per_run", e.target.value)
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1 text-base sm:text-xs"
                />
                {fieldErrors.max_cost_usd_per_run ? (
                  <p
                    id="udh-provider-max-cost-usd-error"
                    role="alert"
                    className="text-[11px] text-destructive"
                  >
                    {fieldErrors.max_cost_usd_per_run}
                  </p>
                ) : (
                  <p
                    id="udh-provider-max-cost-usd-help"
                    className="text-[11px] text-muted-foreground"
                  >
                    O teto acumulado impede chamadas posteriores após atingir o
                    limite e não é uma estimativa prévia da cobrança.
                  </p>
                )}
              </div>
            ) : hasLegacyUsdCap ? (
              <div
                role="alert"
                className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs text-amber-900 dark:text-amber-200"
              >
                <p className="flex items-center gap-1.5 font-medium">
                  <AlertTriangle
                    className="size-4 shrink-0"
                    aria-hidden="true"
                  />
                  Teto legado em USD incompatível (
                  {selectedProvider?.budget?.max_cost_usd_per_run} USD)
                </p>
                <p>
                  Este provedor não possui medição verificável de custo em USD e
                  será recusado na execução até que o teto legado seja removido.
                </p>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  disabled={saving}
                  onClick={() => void handleClearLegacyUsdLimit()}
                >
                  Remover teto legado em USD
                </Button>
              </div>
            ) : (
              <p className="text-[11px] text-muted-foreground">
                Teto em USD não disponível para {selectedMeta.label}; apenas o
                OpenRouter pago possui medição verificável de custo em USD.
              </p>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" size="sm" disabled={saving}>
            {saving ? "Salvando…" : "Salvar provedor"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={testLoading}
            onClick={() => void handleTestProvider(selectedProviderId)}
          >
            <Play aria-hidden="true" />
            {testLoading ? "Testando…" : "Testar"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={!selectedProvider?.configured || deleting}
            onClick={() => {
              if (selectedProvider) setDeleteTarget(selectedProvider)
            }}
          >
            <Trash2 aria-hidden="true" />
            Remover
          </Button>
        </div>
      </form>

      {/* OpenRouter OAuth 2.0 PKCE (S256) */}
      {showOAuthSection && (
        <div
          role="region"
          aria-label="Conexão OpenRouter OAuth"
          className="space-y-2.5 rounded-lg border bg-muted/20 p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="flex items-center gap-1.5 text-xs font-semibold">
              <Link2 className="size-3.5" aria-hidden="true" />
              Conectar OpenRouter via OAuth 2.0 PKCE (S256)
            </h4>
            {oauthSession && (
              <StateBadge {...getOAuthBadgeProps(oauthSession.status)} />
            )}
          </div>

          {selectedProviderId === "openrouter" && (
            <div className="space-y-1">
              <label className="flex items-center gap-2 font-medium">
                <input
                  type="checkbox"
                  checked={oauthConfirmPaid}
                  onChange={(e) => setOauthConfirmPaid(e.target.checked)}
                />
                Confirmar uso pago para conectar via OAuth
              </label>
              <p className="text-[11px] text-muted-foreground">
                Exige confirmação explícita de uso pago antes de iniciar o OAuth
                no OpenRouter pago. Não substitui <code>--allow-paid-llm</code>.
              </p>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={
                oauthStarting ||
                (selectedProviderId === "openrouter" && !oauthConfirmPaid)
              }
              onClick={() => void handleStartOAuth()}
            >
              <Link2 aria-hidden="true" />
              {oauthStarting ? "Iniciando conexão…" : "Conectar OpenRouter"}
            </Button>
          </div>

          <p className="text-[11px] text-muted-foreground">
            Sair ou fechar este painel interrompe apenas o acompanhamento local,
            sem cancelar a sessão no Core.
          </p>

          {oauthValidationError && (
            <div
              role="alert"
              className="space-y-2 rounded-lg border border-destructive/40 bg-destructive/5 p-2.5 text-xs"
            >
              <p className="font-medium text-destructive">
                {oauthValidationError}
              </p>
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={
                  oauthStarting ||
                  (selectedProviderId === "openrouter" && !oauthConfirmPaid)
                }
                onClick={() => void handleStartOAuth()}
              >
                <RefreshCw aria-hidden="true" />
                Tentar novamente
              </Button>
            </div>
          )}

          {oauthApiError && (
            <div className="space-y-2">
              <ReadError error={oauthApiError} />
              {oauthApiError.status !== 401 && oauthApiError.status !== 403 && (
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  disabled={
                    oauthStarting ||
                    (selectedProviderId === "openrouter" && !oauthConfirmPaid)
                  }
                  onClick={() => void handleStartOAuth()}
                >
                  <RefreshCw aria-hidden="true" />
                  Tentar novamente
                </Button>
              )}
            </div>
          )}

          {oauthSession && (
            <div
              role="status"
              className="space-y-2 rounded-lg border bg-background p-2.5 text-xs"
            >
              {oauthSession.status === "PENDING" && (
                <>
                  <p className="font-medium">
                    Aguardando autorização no OpenRouter (PENDING)
                    {oauthSession.expires_in_seconds > 0
                      ? ` · expira em ~${oauthSession.expires_in_seconds}s`
                      : ""}
                  </p>
                  {validatedAuthorizeUrl && (
                    <a
                      href={validatedAuthorizeUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-md border border-primary bg-primary/10 px-3 py-1.5 font-medium text-primary hover:bg-primary/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                    >
                      Abrir autorização no OpenRouter
                      <ExternalLink className="size-3.5" aria-hidden="true" />
                    </a>
                  )}
                </>
              )}

              {oauthSession.status === "COMPLETED" && (
                <p className="font-medium text-emerald-700 dark:text-emerald-300">
                  Conexão concluída (COMPLETED). Credencial salva no cofre local
                  {oauthSession.reason_code
                    ? ` (${oauthSession.reason_code})`
                    : ""}
                  .
                </p>
              )}

              {oauthSession.status === "FAILED" && (
                <div className="space-y-2">
                  <p className="font-medium text-destructive">
                    Autorização falhou (FAILED)
                    {oauthSession.reason_code
                      ? ` · código: ${oauthSession.reason_code}`
                      : ""}
                    .
                  </p>
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    disabled={
                      oauthStarting ||
                      (selectedProviderId === "openrouter" && !oauthConfirmPaid)
                    }
                    onClick={() => void handleStartOAuth()}
                  >
                    <RefreshCw aria-hidden="true" />
                    Tentar novamente
                  </Button>
                </div>
              )}

              {oauthSession.status === "EXPIRED" && (
                <div className="space-y-2">
                  <p className="font-medium text-amber-800 dark:text-amber-300">
                    Sessão OAuth expirada (EXPIRED)
                    {oauthSession.reason_code
                      ? ` · código: ${oauthSession.reason_code}`
                      : ""}
                    . Inicie uma nova autorização.
                  </p>
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    disabled={
                      oauthStarting ||
                      (selectedProviderId === "openrouter" && !oauthConfirmPaid)
                    }
                    onClick={() => void handleStartOAuth()}
                  >
                    <RefreshCw aria-hidden="true" />
                    Tentar novamente
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Consulta explícita de catálogo de modelos */}
      <div className="space-y-2 border-t pt-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 font-semibold">
            <ListFilter className="size-3.5" aria-hidden="true" />
            Catálogo de modelos ({selectedProviderId})
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              type="button"
              size="xs"
              variant="outline"
              disabled={catalogLoading}
              onClick={() => void handleQueryCatalog("all")}
            >
              {catalogLoading ? "Consultando…" : "Consultar catálogo"}
            </Button>
            {isSelectedFree && (
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={catalogLoading}
                onClick={() => void handleQueryCatalog("free")}
              >
                Consultar modelos gratuitos
              </Button>
            )}
          </div>
        </div>

        {catalogError && <ReadError error={catalogError} />}

        {catalogState && (
          <div className="space-y-2 rounded-lg border bg-muted/20 p-2.5">
            {!catalogState.response.ok ? (
              <div role="status" className="space-y-1">
                <p className="font-medium text-destructive">
                  Catálogo indisponível para{" "}
                  <code>{catalogState.response.provider_id}</code> ·{" "}
                  <code>{catalogState.response.reason_code}</code>
                </p>
                <ExplanationFields
                  explanation={catalogState.response.explanation}
                />
              </div>
            ) : catalogState.response.models.length === 0 ? (
              <EmptyNotice
                title="Nenhum modelo encontrado"
                description={`O catálogo de ${catalogState.response.provider_id} não retornou modelos compatíveis.`}
              />
            ) : (
              <>
                <p className="text-muted-foreground">
                  {catalogState.source === "free"
                    ? "Modelos gratuitos"
                    : "Catálogo geral"}
                  : {catalogState.response.models_count} modelos. Selecione um
                  item para preencher o modelo padrão (requer salvar).
                </p>
                <ul
                  aria-label="Modelos disponíveis"
                  className="flex max-h-40 flex-wrap gap-1.5 overflow-auto"
                >
                  {catalogState.response.models.map((modelId) => {
                    const active = form.default_model.trim() === modelId
                    return (
                      <li key={modelId}>
                        <button
                          type="button"
                          aria-pressed={active}
                          onClick={() => {
                            updateField("default_model", modelId)
                            setModelHint(
                              `Modelo ${modelId} preenchido no formulário. Clique em "Salvar provedor" para aplicar.`
                            )
                          }}
                          className={cn(
                            "rounded border px-2 py-1 font-mono text-[11px] break-all transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                            active
                              ? "border-primary bg-primary/15 font-semibold text-foreground"
                              : "bg-background hover:bg-muted"
                          )}
                        >
                          {modelId}
                        </button>
                      </li>
                    )
                  })}
                </ul>
              </>
            )}
          </div>
        )}
      </div>

      {/* Confirmação explícita de remoção */}
      <ModalDialog
        open={deleteTarget !== null}
        title="Confirmar remoção de provedor"
        onClose={() => {
          if (!deleting) setDeleteTarget(null)
        }}
      >
        {deleteTarget && (
          <div className="space-y-4 text-xs">
            <p>
              Tem certeza de que deseja remover a configuração e a credencial de{" "}
              <strong>
                {deleteTarget.label ??
                  PROVIDER_META[deleteTarget.provider_id]?.label ??
                  deleteTarget.provider_id}
              </strong>{" "}
              (<code>{deleteTarget.provider_id}</code>) do cofre local?
            </p>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={deleting}
                onClick={() => setDeleteTarget(null)}
              >
                Cancelar
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={deleting}
                onClick={() => void handleConfirmDelete()}
              >
                {deleting ? "Removendo…" : "Confirmar remoção"}
              </Button>
            </div>
          </div>
        )}
      </ModalDialog>
    </section>
  )
}
