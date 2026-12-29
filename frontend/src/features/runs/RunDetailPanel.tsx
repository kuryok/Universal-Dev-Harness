import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  CheckCircle2,
  ExternalLink,
  Eye,
  FileCode2,
  GitCommitHorizontal,
  Layers,
  Lock,
  Package,
  Play,
  RefreshCw,
  ShieldCheck,
  Square,
  Unlock,
} from "lucide-react"

import { ApiError, type Detail } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import { validatePreviewLaunchUrl } from "@/api/endpoints/delivery"
import type {
  DependencyView,
  EvidenceRef,
  JobRecord,
  PreviewSession,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ExplanationFields,
  ReadError,
  StageStepper,
  StateBadge,
  UntrustedNotice,
} from "@/components/udh/shared"
import { RUN_STATES, STAGE_LABELS } from "@/components/udh/constants"

type DetailSubTab = "flow" | "preview" | "evidence" | "deps" | "ticket"

function getVerifiedCurrentAtEvidence(
  evidences: EvidenceRef[],
  delivery: Detail["delivery"]
): EvidenceRef | null {
  const latest = delivery?.latest_at
  const digest = delivery?.current_artifact_digest
  if (
    !digest ||
    delivery?.at_passed !== true ||
    !latest ||
    latest.artifact_digest !== digest ||
    latest.verified !== true ||
    latest.verdict !== "PASS" ||
    typeof latest.evidence_id !== "string"
  )
    return null

  return (
    evidences.find(
      (evidence) =>
        evidence.evidence_id === latest.evidence_id &&
        evidence.kind === "AT_RESULT" &&
        evidence.collector_route === "TRUSTED_EXECUTOR" &&
        evidence.artifact_digest === digest &&
        evidence.verdict === "PASS"
    ) ?? null
  )
}

export function RunDetailPanel({
  api,
  id,
  uiMode,
  jobs = [],
  onTrackJob,
  onMutated,
  settledTick = 0,
}: {
  api: UdhApi
  id: string
  uiMode: "guided" | "engineering"
  jobs?: JobRecord[]
  onTrackJob: (job: JobRecord) => void
  onMutated: () => void
  settledTick?: number
}) {
  const [result, setResult] = useState<
    { data: Detail; settledTick: number } | { error: ApiError } | null
  >(null)
  const detailRequestRef = useRef<AbortController | null>(null)
  const latestSettledTickRef = useRef(settledTick)
  const [subTab, setSubTab] = useState<DetailSubTab>("flow")
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const busyRef = useRef(false)
  const [actionMsg, setActionMsg] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<ApiError | null>(null)

  const tabRefs = useRef<
    Partial<Record<DetailSubTab, HTMLButtonElement | null>>
  >({})

  // Block / Unblock / Checkpoint inline forms (separate state for block vs unblock)
  const [blockReason, setBlockReason] = useState("")
  const [unblockReason, setUnblockReason] = useState("")
  const [blockCategory, setBlockCategory] = useState<
    "ADMIN_PAUSE" | "FUNCTIONAL_FAILURE" | "POLICY_VIOLATION"
  >("ADMIN_PAUSE")
  const [checkpointStep, setCheckpointStep] = useState("")
  const [showBlockForm, setShowBlockForm] = useState(false)
  const [showUnblockForm, setShowUnblockForm] = useState(false)
  const [showCheckpointForm, setShowCheckpointForm] = useState(false)

  // Preview state
  const [activePreview, setActivePreview] = useState<PreviewSession | null>(
    null
  )
  const [iframeUrl, setIframeUrl] = useState<string | null>(null)
  const [previewUrlError, setPreviewUrlError] = useState<string | null>(null)
  const [manualPreviewLink, setManualPreviewLink] = useState<{
    url: string
  } | null>(null)

  // Evidence / Policy
  const [evidencePayload, setEvidencePayload] = useState<{
    id: string
    data: unknown
  } | null>(null)
  const [policyAction, setPolicyAction] = useState<
    | "READ_RUN"
    | "TRANSITION_RUN"
    | "EXECUTE_AGENT"
    | "ACCEPT_ARTIFACT"
    | "DELIVER_ARTIFACT"
  >("TRANSITION_RUN")
  const [policyAdapter, setPolicyAdapter] = useState<"pi" | "opencode">("pi")
  const [policyRes, setPolicyRes] = useState<unknown>(null)

  // Dependencies
  const [deps, setDeps] = useState<DependencyView | null>(null)
  const [depsLoading, setDepsLoading] = useState(false)
  const [depForm, setDepForm] = useState({
    target_commit_sha: "",
    requirements_path: "requirements.txt",
    build_entrypoint: "build_app.py",
    artifact_entrypoint: "run_app.py",
    stack_profile: "python3-wheels-web-v1",
    user_mode: "beginner" as "beginner" | "advanced",
    developer_adapter: "pi" as "pi" | "opencode",
  })
  const [scriptForm, setScriptForm] = useState({
    name: "",
    version: "",
    sha256: "",
    reason: "",
  })
  const [reconcileForm, setReconcileForm] = useState({
    attempt_id: "",
    reconciliation_key: "",
  })

  // Ticket / Review
  const [attempts, setAttempts] = useState<Array<Record<string, unknown>>>([])
  const [contractData, setContractData] = useState<unknown>(null)
  const [handoffData, setHandoffData] = useState<unknown>(null)
  const [reviewContextData, setReviewContextData] = useState<unknown>(null)
  const [independentReviewAttested, setIndependentReviewAttested] =
    useState(false)
  const [reviewForm, setReviewForm] = useState({
    at_evidence_id: "",
    review_context_ref: "ctx-1",
    confirmation_ref: "human-review-1",
    findings_json: "[]",
  })
  const [contractForm, setContractForm] = useState({
    approval_ref: "aprovado-operador",
    at_version: "",
    at_manifest_sha256: "",
    coverage_json:
      '[{"task_id":"T1","criterion_id":"C1","test_ids":["test_sample.Example.test_ok"]}]',
  })
  const [acceptForm, setAcceptForm] = useState({
    at_evidence_id: "",
    review_evidence_id: "",
  })

  const effectiveSubTab: DetailSubTab =
    uiMode === "guided" && subTab === "ticket" ? "flow" : subTab
  const effectiveDepUserMode: "beginner" | "advanced" =
    uiMode === "guided" ? "beginner" : depForm.user_mode

  const loadDetail = useCallback(() => {
    detailRequestRef.current?.abort()
    const controller = new AbortController()
    detailRequestRef.current = controller
    const observedTick = latestSettledTickRef.current
    void api.client.detail(id, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted)
          setResult({ data, settledTick: observedTick })
      },
      (err: unknown) => {
        if (
          !controller.signal.aborted &&
          !(err instanceof ApiError && err.isAbort)
        ) {
          setResult({
            error: err instanceof ApiError ? err : new ApiError(null),
          })
        }
      }
    )
  }, [api, id])

  useEffect(() => {
    latestSettledTickRef.current = settledTick
    loadDetail()
    return () => detailRequestRef.current?.abort()
  }, [loadDetail, settledTick])

  const loadDependencies = useCallback(
    async (signal?: AbortSignal) => {
      setDepsLoading(true)
      setActionErr(null)
      try {
        const res = await api.dependencies.get(id, signal)
        if (!signal?.aborted) setDeps(res.dependencies)
      } catch (err) {
        if (signal?.aborted || (err instanceof ApiError && err.isAbort)) return
        setActionErr(err instanceof ApiError ? err : new ApiError(null))
      } finally {
        if (!signal?.aborted) setDepsLoading(false)
      }
    },
    [api, id]
  )

  const loadTicketExtras = useCallback(
    async (signal?: AbortSignal) => {
      setActionErr(null)
      const [att, ctr] = await Promise.allSettled([
        api.plans.getRunAttempts(id, undefined, signal),
        api.plans.getRunContract(id, signal),
      ])
      if (signal?.aborted) return
      let firstErr: ApiError | null = null
      if (att.status === "fulfilled") {
        setAttempts(att.value.attempts)
      } else if (att.reason instanceof ApiError && !att.reason.isAbort) {
        firstErr = att.reason
      }
      if (ctr.status === "fulfilled") {
        setContractData(ctr.value)
      } else if (ctr.reason instanceof ApiError && !ctr.reason.isAbort) {
        if (!firstErr) firstErr = ctr.reason
      }
      if (firstErr) setActionErr(firstErr)
    },
    [api, id]
  )

  // Keep active deps/ticket sub-tabs synced on switch and after background jobs settle
  useEffect(() => {
    if (effectiveSubTab !== "deps") return
    const controller = new AbortController()
    void api.dependencies.get(id, controller.signal).then(
      (res) => {
        if (!controller.signal.aborted) {
          setDeps(res.dependencies)
          setDepsLoading(false)
        }
      },
      (err: unknown) => {
        if (
          !controller.signal.aborted &&
          !(err instanceof ApiError && err.isAbort)
        ) {
          setActionErr(err instanceof ApiError ? err : new ApiError(null))
          setDepsLoading(false)
        }
      }
    )
    return () => controller.abort()
  }, [api, id, effectiveSubTab, settledTick])

  useEffect(() => {
    if (effectiveSubTab !== "ticket") return
    const controller = new AbortController()
    void Promise.allSettled([
      api.plans.getRunAttempts(id, undefined, controller.signal),
      api.plans.getRunContract(id, controller.signal),
    ]).then(([att, ctr]) => {
      if (controller.signal.aborted) return
      let firstErr: ApiError | null = null
      if (att.status === "fulfilled") {
        setAttempts(att.value.attempts)
      } else if (att.reason instanceof ApiError && !att.reason.isAbort) {
        firstErr = att.reason
      }
      if (ctr.status === "fulfilled") {
        setContractData(ctr.value)
      } else if (ctr.reason instanceof ApiError && !ctr.reason.isAbort) {
        if (!firstErr) firstErr = ctr.reason
      }
      if (firstErr) setActionErr(firstErr)
    })
    return () => controller.abort()
  }, [api, id, effectiveSubTab, settledTick])

  async function runAction<T>(
    label: string,
    fn: () => Promise<T>,
    onSuccess?: (res: T) => void
  ) {
    if (busyRef.current) return
    busyRef.current = true
    setBusyAction(label)
    setActionErr(null)
    setActionMsg(null)
    setPreviewUrlError(null)
    try {
      const res = await fn()
      onSuccess?.(res)
      loadDetail()
      onMutated()
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setActionErr(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      busyRef.current = false
      setBusyAction(null)
    }
  }

  async function runRead<T>(
    label: string,
    fn: () => Promise<T>,
    onSuccess?: (res: T) => void
  ) {
    setBusyAction(label)
    setActionErr(null)
    setPreviewUrlError(null)
    try {
      const res = await fn()
      onSuccess?.(res)
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setActionErr(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      setBusyAction(null)
    }
  }

  const visibleTabs = useMemo(() => {
    const previewsCount =
      result && "data" in result ? (result.data.previews?.length ?? 0) : 0
    const evidencesCount =
      result && "data" in result
        ? (result.data.run.evidence_refs?.length ?? 0)
        : 0
    const base: Array<{
      key: DetailSubTab
      label: string
      icon: typeof Play
    }> = [
      { key: "flow", label: "Fluxo & Ações", icon: Play },
      { key: "preview", label: `Prévia (${previewsCount})`, icon: Eye },
      {
        key: "evidence",
        label: `Evidências (${evidencesCount})`,
        icon: ShieldCheck,
      },
      { key: "deps", label: "Dependências", icon: Package },
    ]
    if (uiMode === "engineering") {
      base.push({ key: "ticket", label: "Ticket & Revisão", icon: Layers })
    }
    return base
  }, [result, uiMode])

  if (!result) {
    return <p role="status">Carregando detalhes…</p>
  }
  if ("error" in result) {
    return <ReadError error={result.error} onRetry={() => loadDetail()} />
  }

  const {
    run,
    delivery_stage,
    delivery,
    block_explanation,
    delivery_explanation,
    previews = [],
  } = result.data

  const isValidRev =
    typeof run.revision === "number" &&
    Number.isSafeInteger(run.revision) &&
    run.revision >= 0
  const rev = isValidRev ? run.revision! : 0
  const evidences = run.evidence_refs ?? []
  const checkpoints = run.checkpoints ?? []
  const events = run.events ?? []

  const bestPassingAtEvidence = getVerifiedCurrentAtEvidence(
    evidences,
    delivery
  )
  const verificationInProgress = jobs.some(
    (job) =>
      job.run_id === id &&
      job.kind === "VERIFY_RUN" &&
      (job.status === "QUEUED" || job.status === "RUNNING")
  )
  const awaitingUpdatedEvidence =
    verificationInProgress || result.settledTick !== settledTick

  const expectedOrigin =
    typeof window !== "undefined" ? window.location.origin : undefined

  function validatePreviewUrl(rawUrl: string | null | undefined) {
    return validatePreviewLaunchUrl(rawUrl, {
      expectedOrigin,
      containsSecret: api.client.containsToken,
    })
  }

  function handleTabListKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const idx = visibleTabs.findIndex((t) => t.key === effectiveSubTab)
    if (idx === -1) return
    let nextIdx: number | null = null
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % visibleTabs.length
    else if (e.key === "ArrowLeft")
      nextIdx = (idx - 1 + visibleTabs.length) % visibleTabs.length
    else if (e.key === "Home") nextIdx = 0
    else if (e.key === "End") nextIdx = visibleTabs.length - 1
    if (nextIdx === null) return
    e.preventDefault()
    const nextKey = visibleTabs[nextIdx].key
    setSubTab(nextKey)
    tabRefs.current[nextKey]?.focus()
  }

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold wrap-break-word">{run.spec_id}</p>
          <p className="text-xs break-all text-muted-foreground">
            ID: <code>{run.run_id}</code> · Revisão{" "}
            {isValidRev ? rev : "indisponível"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <StateBadge
            value={run.state}
            label={RUN_STATES[run.state] ?? run.state}
          />
          <StateBadge
            value={delivery_stage}
            label={STAGE_LABELS[delivery_stage] ?? delivery_stage}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            title="Atualizar detalhes"
            aria-label="Atualizar detalhes"
            onClick={() => loadDetail()}
          >
            <RefreshCw className="size-3.5" />
          </Button>
        </div>
      </div>

      <StageStepper stage={delivery_stage} />

      <div
        role="tablist"
        aria-label="Seções da execução"
        onKeyDown={handleTabListKeyDown}
        className="flex flex-wrap gap-1 border-b pb-2"
      >
        {visibleTabs.map(({ key, label, icon: Icon }) => (
          <Button
            key={key}
            ref={(el) => {
              tabRefs.current[key] = el
            }}
            id={`run-tab-${key}`}
            type="button"
            role="tab"
            size="sm"
            variant={effectiveSubTab === key ? "secondary" : "ghost"}
            aria-selected={effectiveSubTab === key}
            aria-controls={`run-tabpanel-${key}`}
            tabIndex={effectiveSubTab === key ? 0 : -1}
            onClick={() => setSubTab(key)}
          >
            <Icon className="size-3.5" aria-hidden="true" />
            {label}
          </Button>
        ))}
      </div>

      {actionMsg && (
        <div
          role="status"
          className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {actionMsg}
        </div>
      )}
      {previewUrlError && (
        <div
          role="alert"
          className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs font-medium text-destructive"
        >
          {previewUrlError}
        </div>
      )}
      {actionErr && (
        <ReadError error={actionErr} onRetry={() => loadDetail()} />
      )}

      <div
        role="tabpanel"
        id={`run-tabpanel-${effectiveSubTab}`}
        aria-labelledby={`run-tab-${effectiveSubTab}`}
        className="min-w-0"
      >
        {effectiveSubTab === "flow" && (
          <div className="space-y-4">
            <dl className="grid grid-cols-2 gap-3 rounded-lg border bg-muted/20 p-3 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-muted-foreground">Estado</dt>
                <dd className="font-medium">
                  {RUN_STATES[run.state] ?? run.state}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">
                  Etapa da entrega
                </dt>
                <dd className="font-medium">
                  {STAGE_LABELS[delivery_stage] ?? delivery_stage}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">
                  Versão da especificação
                </dt>
                <dd className="font-medium">{run.spec_version}</dd>
              </div>
              {run.ticket_id && (
                <div>
                  <dt className="text-xs text-muted-foreground">Ticket</dt>
                  <dd className="font-medium">{run.ticket_id}</dd>
                </div>
              )}
              {run.mode && (
                <div>
                  <dt className="text-xs text-muted-foreground">Modo</dt>
                  <dd className="font-medium">{run.mode}</dd>
                </div>
              )}
              <div>
                <dt className="text-xs text-muted-foreground">Criada em</dt>
                <dd className="font-medium">
                  <time dateTime={run.created_at}>{run.created_at}</time>
                </dd>
              </div>
            </dl>

            {delivery && (
              <div className="grid grid-cols-2 gap-2 rounded-lg border p-3 text-xs sm:grid-cols-4">
                <div>
                  <span className="text-muted-foreground">AT oficial:</span>{" "}
                  <strong>{delivery.at_passed ? "PASS" : "Pendente"}</strong>
                </div>
                <div>
                  <span className="text-muted-foreground">Smoke test:</span>{" "}
                  <strong>{delivery.smoke_passed ? "PASS" : "Pendente"}</strong>
                </div>
                <div>
                  <span className="text-muted-foreground">
                    Artefato íntegro:
                  </span>{" "}
                  <strong>{delivery.artifact_intact ? "Sim" : "Não"}</strong>
                </div>
                <div>
                  <span className="text-muted-foreground">Pode entregar:</span>{" "}
                  <strong>{delivery.can_deliver ? "Sim" : "Não"}</strong>
                </div>
              </div>
            )}

            <ExplanationFields explanation={block_explanation} />
            <ExplanationFields explanation={delivery_explanation} />

            <div className="flex flex-wrap gap-2">
              {run.state === "PENDING" && (
                <Button
                  type="button"
                  size="sm"
                  disabled={busyAction !== null || !isValidRev}
                  onClick={() =>
                    void runAction(
                      "start",
                      () => api.core.startRun(id, rev),
                      () => setActionMsg("Execução iniciada.")
                    )
                  }
                >
                  <Play />
                  Iniciar execução
                </Button>
              )}

              {(run.state === "PENDING" || run.state === "IN_PROGRESS") && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busyAction !== null || !isValidRev}
                  onClick={() => setShowBlockForm((v) => !v)}
                >
                  <Lock />
                  Bloquear
                </Button>
              )}

              {run.state === "BLOCKED" && (
                <Button
                  type="button"
                  size="sm"
                  disabled={busyAction !== null || !isValidRev}
                  onClick={() => setShowUnblockForm((v) => !v)}
                >
                  <Unlock />
                  Desbloquear
                </Button>
              )}

              {run.state === "IN_PROGRESS" && (
                <>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null || !isValidRev}
                    onClick={() => setShowCheckpointForm((v) => !v)}
                  >
                    <GitCommitHorizontal />
                    {uiMode === "guided"
                      ? "Registrar marco"
                      : "Checkpoint F-03"}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void runAction(
                        "promote",
                        () => api.core.promoteRun(id),
                        () =>
                          setActionMsg("Artefato promovido para a TrustStore.")
                      )
                    }
                  >
                    Promover Artefato
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null || verificationInProgress}
                    onClick={() =>
                      void runAction(
                        "verify",
                        () => api.core.verifyRun(id, { async: true }),
                        (res) => {
                          if ("job" in res && res.job) {
                            onTrackJob(res.job as JobRecord)
                            setActionMsg(
                              "Verificação AT enfileirada em segundo plano."
                            )
                          } else {
                            setActionMsg("Verificação AT executada.")
                          }
                        }
                      )
                    }
                  >
                    <ShieldCheck />
                    {uiMode === "guided"
                      ? "Verificar testes"
                      : "Verificar AT (Job)"}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void runAction(
                        "smoke",
                        () => api.core.smokeRun(id, { async: true }),
                        (res) => {
                          if ("job" in res && res.job) {
                            onTrackJob(res.job as JobRecord)
                            setActionMsg(
                              "Smoke test oficial enfileirado em segundo plano."
                            )
                          } else {
                            setActionMsg("Smoke test executado.")
                          }
                        }
                      )
                    }
                  >
                    {uiMode === "guided" ? "Teste rápido" : "Smoke Test (Job)"}
                  </Button>
                  {bestPassingAtEvidence && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={
                        busyAction !== null ||
                        !isValidRev ||
                        awaitingUpdatedEvidence
                      }
                      onClick={() =>
                        void runAction(
                          "complete",
                          async () => {
                            const fresh = await api.client.detail(id)
                            const evidence = getVerifiedCurrentAtEvidence(
                              fresh.run.evidence_refs ?? [],
                              fresh.delivery
                            )
                            if (
                              fresh.run.revision !== rev ||
                              evidence?.evidence_id !==
                                bestPassingAtEvidence.evidence_id
                            ) {
                              loadDetail()
                              throw new ApiError(
                                null,
                                {},
                                "A evidência ou a revisão da execução mudou. Consulte o estado atual antes de concluir."
                              )
                            }
                            return api.core.completeRun(
                              id,
                              rev,
                              evidence.evidence_id
                            )
                          },
                          () => setActionMsg("Execução concluída (DONE).")
                        )
                      }
                    >
                      <CheckCircle2 />
                      Concluir
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    disabled={
                      busyAction !== null ||
                      !isValidRev ||
                      !delivery?.can_deliver
                    }
                    onClick={() =>
                      void runAction(
                        "deliver",
                        () => api.core.deliverRun(id, rev),
                        () =>
                          setActionMsg("Entrega básica concluída (DELIVERED).")
                      )
                    }
                  >
                    {uiMode === "guided" ? "Entregar" : "Entregar (v4)"}
                  </Button>
                </>
              )}
            </div>

            {showBlockForm && (
              <form
                className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
                onSubmit={(e) => {
                  e.preventDefault()
                  const trimmed = blockReason.trim()
                  if (!trimmed) {
                    setActionErr(
                      new ApiError(null, {}, "Informe o motivo do bloqueio.")
                    )
                    return
                  }
                  void runAction(
                    "block",
                    () =>
                      api.core.blockRun(id, {
                        expected_revision: rev,
                        reason: trimmed,
                        category: blockCategory,
                      }),
                    () => {
                      setShowBlockForm(false)
                      setBlockReason("")
                      setActionMsg("Execução bloqueada.")
                    }
                  )
                }}
              >
                <p className="font-medium">Bloquear execução</p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label className="grid gap-1 text-xs">
                    Categoria
                    <select
                      value={blockCategory}
                      onChange={(e) =>
                        setBlockCategory(e.target.value as typeof blockCategory)
                      }
                      className="w-full min-w-0 rounded border bg-background px-2 py-1 text-xs"
                    >
                      <option value="ADMIN_PAUSE">ADMIN_PAUSE</option>
                      <option value="FUNCTIONAL_FAILURE">
                        FUNCTIONAL_FAILURE
                      </option>
                      <option value="POLICY_VIOLATION">POLICY_VIOLATION</option>
                    </select>
                  </label>
                  <label className="grid gap-1 text-xs">
                    Motivo
                    <input
                      required
                      value={blockReason}
                      onChange={(e) => setBlockReason(e.target.value)}
                      placeholder="Motivo do bloqueio"
                      className="w-full min-w-0 rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                    />
                  </label>
                </div>
                <div className="flex gap-2">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={busyAction !== null || !isValidRev}
                  >
                    Confirmar bloqueio
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setShowBlockForm(false)}
                  >
                    Cancelar
                  </Button>
                </div>
              </form>
            )}

            {showUnblockForm && (
              <form
                className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
                onSubmit={(e) => {
                  e.preventDefault()
                  const trimmed = unblockReason.trim()
                  if (!trimmed) {
                    setActionErr(
                      new ApiError(null, {}, "Informe o motivo do desbloqueio.")
                    )
                    return
                  }
                  void runAction(
                    "unblock",
                    () => api.core.unblockRun(id, rev, trimmed),
                    () => {
                      setShowUnblockForm(false)
                      setUnblockReason("")
                      setActionMsg(
                        "Execução desbloqueada e retornada para Pendente (exige Iniciar)."
                      )
                    }
                  )
                }}
              >
                <p className="text-xs text-muted-foreground">
                  Desbloquear sempre retorna a execução para{" "}
                  <strong>Pendente</strong>.
                </p>
                <label className="grid gap-1 text-xs">
                  Motivo do desbloqueio
                  <input
                    required
                    value={unblockReason}
                    onChange={(e) => setUnblockReason(e.target.value)}
                    placeholder="Motivo da retomada"
                    className="w-full min-w-0 rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                  />
                </label>
                <div className="flex gap-2">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={busyAction !== null || !isValidRev}
                  >
                    Confirmar desbloqueio
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setShowUnblockForm(false)}
                  >
                    Cancelar
                  </Button>
                </div>
              </form>
            )}

            {showCheckpointForm && (
              <form
                className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
                onSubmit={(e) => {
                  e.preventDefault()
                  const trimmed = checkpointStep.trim()
                  if (!trimmed) {
                    setActionErr(
                      new ApiError(null, {}, "Informe a etapa confirmada.")
                    )
                    return
                  }
                  void runAction(
                    "checkpoint",
                    () =>
                      api.core.recordCheckpoint(id, {
                        expected_revision: rev,
                        last_confirmed_step: trimmed,
                      }),
                    () => {
                      setShowCheckpointForm(false)
                      setCheckpointStep("")
                      setActionMsg("Checkpoint F-03 registrado.")
                    }
                  )
                }}
              >
                <label className="grid gap-1 text-xs">
                  Etapa confirmada
                  <input
                    required
                    value={checkpointStep}
                    onChange={(e) => setCheckpointStep(e.target.value)}
                    placeholder="Ex.: testes unitários validados"
                    className="w-full min-w-0 rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                  />
                </label>
                <div className="flex gap-2">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={busyAction !== null || !isValidRev}
                  >
                    Salvar checkpoint
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setShowCheckpointForm(false)}
                  >
                    Cancelar
                  </Button>
                </div>
              </form>
            )}
          </div>
        )}

        {effectiveSubTab === "preview" && (
          <div className="space-y-3">
            <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-800 dark:text-amber-200">
              Prévia isolada em <code>p-&lt;id&gt;.localhost</code> com dados de
              demonstração efêmeros (/tmp) e sem envio de{" "}
              <code>X-UDH-Token</code>.
            </div>

            {manualPreviewLink && (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/40 bg-primary/5 px-3 py-2 text-xs"
              >
                <span className="min-w-0 wrap-break-word">
                  Se a aba da prévia não abriu, use o link de acesso único
                  abaixo (válido por até 60 segundos).
                </span>
                <a
                  href={manualPreviewLink.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-primary bg-primary/10 px-2.5 py-1 font-medium text-primary hover:bg-primary/15"
                >
                  Abrir prévia manualmente
                  <ExternalLink className="size-3.5" aria-hidden="true" />
                </a>
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                disabled={busyAction !== null}
                onClick={() =>
                  void runAction(
                    "preview-tab",
                    () =>
                      api.delivery.startPreview(id, {
                        embed_mode: "tab",
                        async: false,
                      }),
                    (res) => {
                      const session = res as PreviewSession
                      setActivePreview(session)
                      setActionMsg("Prévia iniciada (modo nova aba).")
                    }
                  )
                }
              >
                <ExternalLink />
                Iniciar Prévia (Aba)
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busyAction !== null}
                onClick={() =>
                  void runAction(
                    "preview-iframe",
                    () =>
                      api.delivery.startPreview(id, {
                        embed_mode: "iframe",
                        async: false,
                      }),
                    (res) => {
                      const session = res as PreviewSession
                      setActivePreview(session)
                      if (session.launch_url) {
                        const check = validatePreviewUrl(session.launch_url)
                        if (!check.ok) {
                          setIframeUrl(null)
                          setPreviewUrlError(check.error)
                          return
                        }
                        setIframeUrl(check.url)
                      }
                      setActionMsg("Prévia iniciada (modo iframe isolado).")
                    }
                  )
                }
              >
                <Eye />
                Iniciar Prévia (Painel)
              </Button>
            </div>

            {(activePreview
              ? [
                  activePreview,
                  ...previews.filter(
                    (item) => item.preview_id !== activePreview.preview_id
                  ),
                ]
              : previews
            ).map((p) => (
              <div
                key={p.preview_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs"
              >
                <div className="min-w-0">
                  <p className="font-medium break-all">
                    <code>{p.hostname}</code> ({p.embed_mode})
                  </p>
                  <p className="text-muted-foreground">
                    {p.ttl_seconds !== undefined
                      ? `TTL da sessão: ${p.ttl_seconds}s`
                      : `Criada em: ${p.created_at ?? "—"}`}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <Button
                    type="button"
                    size="xs"
                    variant="outline"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void runRead("grant", async () => {
                        const g = await api.delivery.issuePreviewGrant(
                          p.preview_id
                        )
                        const check = validatePreviewUrl(g.launch_url)
                        if (!check.ok) {
                          setPreviewUrlError(check.error)
                          return g
                        }
                        window.open(check.url, "_blank", "noopener,noreferrer")
                        setManualPreviewLink({
                          url: check.url,
                        })
                        return g
                      })
                    }
                  >
                    <ExternalLink />
                    Abrir em nova aba
                  </Button>
                  {p.embed_mode === "iframe" && (
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      disabled={busyAction !== null}
                      onClick={() =>
                        void runRead("grant-iframe", async () => {
                          const g = await api.delivery.issuePreviewGrant(
                            p.preview_id
                          )
                          const check = validatePreviewUrl(g.launch_url)
                          if (!check.ok) {
                            setIframeUrl(null)
                            setPreviewUrlError(check.error)
                            return g
                          }
                          setIframeUrl(check.url)
                          return g
                        })
                      }
                    >
                      Embutir
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="xs"
                    variant="destructive"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void runAction(
                        "stop-preview",
                        () => api.delivery.stopPreview(p.preview_id),
                        () => {
                          setActivePreview(null)
                          setIframeUrl(null)
                          setManualPreviewLink(null)
                          setPreviewUrlError(null)
                          setActionMsg("Prévia encerrada.")
                        }
                      )
                    }
                  >
                    <Square />
                    Parar
                  </Button>
                </div>
              </div>
            ))}

            {iframeUrl && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span>
                    Se o navegador bloquear cookies em iframe, use &ldquo;Abrir
                    em nova aba&rdquo;.
                  </span>
                  <Button
                    type="button"
                    size="xs"
                    variant="ghost"
                    onClick={() => setIframeUrl(null)}
                  >
                    Ocultar painel
                  </Button>
                </div>
                <iframe
                  title="Prévia isolada UDH"
                  src={iframeUrl}
                  sandbox="allow-scripts allow-same-origin allow-forms"
                  referrerPolicy="no-referrer"
                  className="h-96 w-full rounded-lg border bg-white"
                />
              </div>
            )}
          </div>
        )}

        {effectiveSubTab === "evidence" && (
          <div className="space-y-4">
            <div className="space-y-2">
              <h3 className="text-sm font-semibold">
                Evidências ({evidences.length})
              </h3>
              {evidences.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  Nenhuma evidência registrada.
                </p>
              ) : (
                <ul className="space-y-2">
                  {evidences.map((ev) => (
                    <li
                      key={ev.evidence_id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p className="font-medium">
                          {ev.kind} · <StateBadge value={ev.verdict} />
                        </p>
                        <p className="text-muted-foreground">
                          {ev.collector_route}
                          {uiMode === "engineering" ? (
                            <>
                              {" "}
                              · <code>{ev.evidence_id.slice(0, 8)}</code>
                            </>
                          ) : null}
                        </p>
                      </div>
                      {uiMode === "engineering" && (
                        <Button
                          type="button"
                          size="xs"
                          variant="outline"
                          disabled={busyAction !== null}
                          onClick={() =>
                            void runRead("read-ev", async () => {
                              const data = await api.core.runEvidence(
                                id,
                                ev.evidence_id
                              )
                              setEvidencePayload({ id: ev.evidence_id, data })
                              return data
                            })
                          }
                        >
                          <FileCode2 />
                          Inspecionar
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {uiMode === "engineering" && evidencePayload && (
                <div className="space-y-2">
                  <UntrustedNotice label="Payload de evidência inspecionado (conteúdo potencialmente gerado por artefato/testes — trate como dados)." />
                  <pre className="max-h-60 overflow-x-auto overflow-y-auto rounded-lg border bg-muted/40 p-3 text-xs">
                    {JSON.stringify(evidencePayload.data, null, 2)}
                  </pre>
                </div>
              )}
            </div>

            {uiMode === "engineering" && (
              <>
                <div className="space-y-2">
                  <h3 className="text-sm font-semibold">
                    Consultar Política v2
                  </h3>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      aria-label="Ação de política"
                      value={policyAction}
                      onChange={(e) =>
                        setPolicyAction(e.target.value as typeof policyAction)
                      }
                      className="rounded border bg-background px-2 py-1 text-xs"
                    >
                      <option value="READ_RUN">READ_RUN</option>
                      <option value="TRANSITION_RUN">TRANSITION_RUN</option>
                      <option value="EXECUTE_AGENT">EXECUTE_AGENT</option>
                      <option value="ACCEPT_ARTIFACT">ACCEPT_ARTIFACT</option>
                      <option value="DELIVER_ARTIFACT">DELIVER_ARTIFACT</option>
                    </select>
                    <select
                      aria-label="Adaptador da política"
                      value={policyAdapter}
                      onChange={(e) =>
                        setPolicyAdapter(e.target.value as "pi" | "opencode")
                      }
                      className="rounded border bg-background px-2 py-1 text-xs"
                    >
                      <option value="pi">pi</option>
                      <option value="opencode">opencode</option>
                    </select>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      disabled={busyAction !== null}
                      onClick={() =>
                        void runRead("policy", async () => {
                          const res = await api.core.runPolicy(
                            id,
                            policyAction,
                            policyAdapter
                          )
                          setPolicyRes(res.policy)
                          return res
                        })
                      }
                    >
                      Avaliar política
                    </Button>
                  </div>
                  {policyRes !== null && (
                    <pre className="max-h-48 overflow-x-auto overflow-y-auto rounded-lg border bg-muted/40 p-3 text-xs">
                      {JSON.stringify(policyRes, null, 2)}
                    </pre>
                  )}
                </div>

                <div className="space-y-2">
                  <h3 className="text-sm font-semibold">
                    Checkpoints ({checkpoints.length}) &amp; Eventos (
                    {events.length})
                  </h3>
                  <pre className="max-h-52 overflow-x-auto overflow-y-auto rounded-lg border bg-muted/40 p-3 text-xs">
                    {JSON.stringify({ checkpoints, events }, null, 2)}
                  </pre>
                </div>
              </>
            )}
          </div>
        )}

        {effectiveSubTab === "deps" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">
                {uiMode === "guided"
                  ? "Dependências do projeto"
                  : "Dependências & Provision (v13)"}
              </h3>
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() => void loadDependencies()}
                disabled={depsLoading}
              >
                <RefreshCw />
                Atualizar
              </Button>
            </div>
            {depsLoading && (
              <p className="text-xs text-muted-foreground">Carregando…</p>
            )}
            {deps && (
              <>
                <div className="grid grid-cols-2 gap-2 rounded-lg border p-3 text-xs sm:grid-cols-3">
                  <div>
                    <span className="text-muted-foreground">Opt-in:</span>{" "}
                    <strong>{deps.opted_in ? "Sim" : "Não"}</strong>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Contrato:</span>{" "}
                    <strong>
                      {deps.contract ? "Registrado" : "Não registrado"}
                    </strong>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Decisões:</span>{" "}
                    <strong>{deps.decisions.length}</strong>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={
                      busyAction !== null || !deps.opted_in || !isValidRev
                    }
                    onClick={() =>
                      void runAction(
                        "dep-prepare",
                        () => api.dependencies.prepare(id, rev),
                        (res) => {
                          onTrackJob(res.job)
                          setActionMsg("Job DEPENDENCY_PREPARE enviado.")
                        }
                      )
                    }
                  >
                    {uiMode === "guided" ? "Preparar" : "Preparar (202)"}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={
                      busyAction !== null || !deps.opted_in || !isValidRev
                    }
                    onClick={() =>
                      void runAction(
                        "dep-build",
                        () => api.dependencies.build(id, rev),
                        (res) => {
                          onTrackJob(res.job)
                          setActionMsg("Job DEPENDENCY_BUILD enviado.")
                        }
                      )
                    }
                  >
                    {uiMode === "guided" ? "Compilar" : "Build (202)"}
                  </Button>
                  {delivery?.current_artifact_digest && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={
                        busyAction !== null || !deps.opted_in || !isValidRev
                      }
                      onClick={() =>
                        void runAction(
                          "dep-run",
                          () =>
                            api.dependencies.runArtifact(
                              id,
                              rev,
                              delivery.current_artifact_digest!
                            ),
                          (res) => {
                            onTrackJob(res.job)
                            setActionMsg("Job DEPENDENCY_RUN_ARTIFACT enviado.")
                          }
                        )
                      }
                    >
                      {uiMode === "guided"
                        ? "Executar Artefato"
                        : "Executar Artefato (202)"}
                    </Button>
                  )}
                </div>

                {uiMode === "guided" && !deps.opted_in && (
                  <p className="text-xs text-muted-foreground">
                    Dependências externas permanecem desativadas no Modo Guiado
                    (B2.5). Para registrar um contrato manual de build, alterne
                    para o Modo Engenharia.
                  </p>
                )}

                {uiMode === "engineering" && !deps.contract && (
                  <form
                    className="grid gap-2 rounded-lg border p-3 text-xs sm:grid-cols-2"
                    onSubmit={(e) => {
                      e.preventDefault()
                      const payload = {
                        expected_revision: rev,
                        target_commit_sha: depForm.target_commit_sha.trim(),
                        requirements_path: depForm.requirements_path.trim(),
                        build_entrypoint: depForm.build_entrypoint.trim(),
                        artifact_entrypoint: depForm.artifact_entrypoint.trim(),
                        stack_profile: depForm.stack_profile.trim(),
                        user_mode: effectiveDepUserMode,
                        developer_adapter: depForm.developer_adapter,
                      }
                      if (
                        !payload.target_commit_sha ||
                        !payload.requirements_path ||
                        !payload.build_entrypoint ||
                        !payload.artifact_entrypoint
                      ) {
                        setActionErr(
                          new ApiError(
                            null,
                            {},
                            "Preencha todos os campos do contrato de build."
                          )
                        )
                        return
                      }
                      void runAction(
                        "dep-contract",
                        () => api.dependencies.registerContract(id, payload),
                        () => {
                          setActionMsg("Contrato de build registrado.")
                          void loadDependencies()
                        }
                      )
                    }}
                  >
                    <p className="font-medium sm:col-span-2">
                      Registrar Contrato de Build
                    </p>
                    <label className="grid gap-1">
                      <span>Commit alvo (SHA-1)</span>
                      <input
                        required
                        aria-label="Commit alvo (target_commit_sha)"
                        placeholder="target_commit_sha (40 hex)"
                        value={depForm.target_commit_sha}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            target_commit_sha: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Arquivo de requisitos</span>
                      <input
                        required
                        aria-label="Arquivo de requisitos (requirements_path)"
                        placeholder="requirements_path"
                        value={depForm.requirements_path}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            requirements_path: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Entrypoint de build</span>
                      <input
                        required
                        aria-label="Entrypoint de build (build_entrypoint)"
                        placeholder="build_entrypoint"
                        value={depForm.build_entrypoint}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            build_entrypoint: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Entrypoint do artefato</span>
                      <input
                        required
                        aria-label="Entrypoint do artefato (artifact_entrypoint)"
                        placeholder="artifact_entrypoint (ex.: run_app.py)"
                        value={depForm.artifact_entrypoint}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            artifact_entrypoint: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Perfil de stack</span>
                      <select
                        aria-label="Perfil de stack"
                        value={depForm.stack_profile}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            stack_profile: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      >
                        <option value="python3-wheels-web-v1">
                          python3-wheels-web-v1
                        </option>
                        <option value="python3-stdlib-web-v1">
                          python3-stdlib-web-v1
                        </option>
                      </select>
                    </label>
                    <label className="grid gap-1">
                      <span>Adaptador desenvolvedor</span>
                      <select
                        aria-label="Adaptador desenvolvedor"
                        value={depForm.developer_adapter}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            developer_adapter: e.target.value as
                              "pi" | "opencode",
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      >
                        <option value="pi">pi</option>
                        <option value="opencode">opencode</option>
                      </select>
                    </label>
                    <label className="grid gap-1">
                      <span>Modo de dependências</span>
                      <select
                        aria-label="Modo de dependências"
                        value={effectiveDepUserMode}
                        onChange={(e) =>
                          setDepForm({
                            ...depForm,
                            user_mode: e.target.value as
                              "beginner" | "advanced",
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      >
                        <option value="beginner">Modo Guiado (beginner)</option>
                        <option value="advanced">
                          Modo Engenharia (advanced)
                        </option>
                      </select>
                    </label>
                    <div className="flex items-end">
                      <Button
                        type="submit"
                        size="sm"
                        disabled={busyAction !== null || !isValidRev}
                      >
                        Salvar contrato
                      </Button>
                    </div>
                  </form>
                )}

                {deps.operations.length > 0 && (
                  <div className="space-y-1.5 rounded-lg border p-3 text-xs">
                    <p className="font-medium">
                      Operações registradas ({deps.operations.length})
                    </p>
                    <ul className="space-y-1">
                      {deps.operations.map((op) => (
                        <li
                          key={`${op.attempt_id}-${op.phase}-${op.created_at ?? ""}`}
                          className="flex flex-wrap items-center justify-between gap-2 rounded border bg-muted/20 px-2 py-1"
                        >
                          <span>
                            {op.phase} ·{" "}
                            <code>{op.attempt_id.slice(0, 8)}</code>
                            {op.reason_code ? ` · ${op.reason_code}` : ""}
                          </span>
                          <StateBadge value={op.verdict ?? "PENDING"} />
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {uiMode === "engineering" && (
                  <form
                    className="grid gap-2 rounded-lg border p-3 text-xs sm:grid-cols-2"
                    onSubmit={(e) => {
                      e.preventDefault()
                      const pendingAttemptId =
                        typeof deps.pending_operation?.attempt_id === "string"
                          ? deps.pending_operation.attempt_id
                          : ""
                      const attemptId =
                        reconcileForm.attempt_id.trim() || pendingAttemptId
                      const reconciliationKey =
                        reconcileForm.reconciliation_key.trim()
                      if (!attemptId || !reconciliationKey) {
                        setActionErr(
                          new ApiError(
                            null,
                            {},
                            "Informe attempt_id e reconciliation_key válidos."
                          )
                        )
                        return
                      }
                      void runAction(
                        "dep-reconcile",
                        () =>
                          api.dependencies.reconcile(id, {
                            expected_revision: rev,
                            attempt_id: attemptId,
                            reconciliation_key: reconciliationKey,
                          }),
                        () => {
                          setReconcileForm({
                            attempt_id: "",
                            reconciliation_key: "",
                          })
                          setActionMsg("Operação de dependência reconciliada.")
                          void loadDependencies()
                        }
                      )
                    }}
                  >
                    <p className="font-medium sm:col-span-2">
                      Reconciliar operação de dependência (F-03)
                    </p>
                    <label className="grid gap-1">
                      <span>Attempt ID (UUID)</span>
                      <input
                        required
                        aria-label="Attempt ID (UUID)"
                        placeholder="attempt_id (UUID)"
                        value={
                          reconcileForm.attempt_id ||
                          (typeof deps.pending_operation?.attempt_id ===
                          "string"
                            ? deps.pending_operation.attempt_id
                            : "")
                        }
                        onChange={(e) =>
                          setReconcileForm({
                            ...reconcileForm,
                            attempt_id: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Chave de reconciliação</span>
                      <input
                        required
                        aria-label="Chave de reconciliação (reconciliation_key)"
                        placeholder="reconciliation_key"
                        value={reconcileForm.reconciliation_key}
                        onChange={(e) =>
                          setReconcileForm({
                            ...reconcileForm,
                            reconciliation_key: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <Button
                      type="submit"
                      size="sm"
                      variant="outline"
                      disabled={busyAction !== null || !isValidRev}
                    >
                      Reconciliar operação
                    </Button>
                  </form>
                )}

                {deps.decisions.map((d) => (
                  <div
                    key={d.decision_id}
                    className="space-y-1 rounded-lg border p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <StateBadge value={d.verdict} />
                      <span>
                        Modo: {d.effective_mode}
                        {d.mode_elevated ? " (elevado)" : ""}
                      </span>
                    </div>
                    <ExplanationFields explanation={d.explanation} />
                    {uiMode === "engineering" &&
                      d.expose_package_list &&
                      d.packages && (
                        <pre className="max-h-36 overflow-x-auto overflow-y-auto rounded bg-muted p-2">
                          {JSON.stringify(d.packages, null, 2)}
                        </pre>
                      )}
                  </div>
                ))}

                {uiMode === "engineering" &&
                  deps.script_approvals.length > 0 && (
                    <div className="space-y-1.5 rounded-lg border p-3 text-xs">
                      <p className="font-medium">
                        Exceções de script registradas (
                        {deps.script_approvals.length})
                      </p>
                      <ul className="space-y-1">
                        {deps.script_approvals.map((app, i) => (
                          <li
                            key={i}
                            className="rounded border bg-muted/20 px-2 py-1 break-all"
                          >
                            <strong>
                              {String(app.name ?? "—")}@
                              {String(app.version ?? "—")}
                            </strong>
                            {app.sha256 ? (
                              <>
                                {" "}
                                ·{" "}
                                <code>{String(app.sha256).slice(0, 16)}…</code>
                              </>
                            ) : null}
                            {app.reason ? ` — ${String(app.reason)}` : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                {uiMode === "engineering" && deps.expose_package_list && (
                  <form
                    className="grid gap-2 rounded-lg border p-3 text-xs sm:grid-cols-2"
                    onSubmit={(e) => {
                      e.preventDefault()
                      const payload = {
                        expected_revision: rev,
                        name: scriptForm.name.trim(),
                        version: scriptForm.version.trim(),
                        sha256: scriptForm.sha256.trim(),
                        reason: scriptForm.reason.trim(),
                      }
                      if (
                        !payload.name ||
                        !payload.version ||
                        !payload.sha256 ||
                        !payload.reason
                      ) {
                        setActionErr(
                          new ApiError(
                            null,
                            {},
                            "Preencha todos os campos da exceção de script."
                          )
                        )
                        return
                      }
                      void runAction(
                        "dep-script",
                        () =>
                          api.dependencies.recordScriptApproval(id, payload),
                        () => {
                          setScriptForm({
                            name: "",
                            version: "",
                            sha256: "",
                            reason: "",
                          })
                          setActionMsg("Exceção de script registrada.")
                          void loadDependencies()
                        }
                      )
                    }}
                  >
                    <p className="font-medium sm:col-span-2">
                      Exceção de script (somente Modo Engenharia)
                    </p>
                    <label className="grid gap-1">
                      <span>Pacote (name)</span>
                      <input
                        required
                        aria-label="Pacote (name)"
                        placeholder="Pacote (name)"
                        value={scriptForm.name}
                        onChange={(e) =>
                          setScriptForm({ ...scriptForm, name: e.target.value })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Versão</span>
                      <input
                        required
                        aria-label="Versão do pacote"
                        placeholder="Versão"
                        value={scriptForm.version}
                        onChange={(e) =>
                          setScriptForm({
                            ...scriptForm,
                            version: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>SHA-256 (64 hex)</span>
                      <input
                        required
                        aria-label="SHA-256 do pacote (64 hex)"
                        placeholder="SHA-256 (64 hex)"
                        value={scriptForm.sha256}
                        onChange={(e) =>
                          setScriptForm({
                            ...scriptForm,
                            sha256: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <label className="grid gap-1">
                      <span>Motivo</span>
                      <input
                        required
                        aria-label="Motivo da exceção"
                        placeholder="Motivo"
                        value={scriptForm.reason}
                        onChange={(e) =>
                          setScriptForm({
                            ...scriptForm,
                            reason: e.target.value,
                          })
                        }
                        className="w-full min-w-0 rounded border bg-background px-2 py-1"
                      />
                    </label>
                    <Button
                      type="submit"
                      size="sm"
                      disabled={busyAction !== null || !isValidRev}
                    >
                      Aprovar exceção
                    </Button>
                  </form>
                )}
              </>
            )}
          </div>
        )}

        {effectiveSubTab === "ticket" && uiMode === "engineering" && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={busyAction !== null}
                onClick={() =>
                  void runRead("handoff-ctx", async () => {
                    const res = await api.plans.getRunHandoffContext(id)
                    setHandoffData(res.context)
                    return res
                  })
                }
              >
                Carregar Handoff Context
              </Button>
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={busyAction !== null}
                onClick={() =>
                  void runRead("review-ctx", async () => {
                    const res = await api.plans.readReviewContext(id, {})
                    setReviewContextData(res.context)
                    return res
                  })
                }
              >
                Carregar Contexto de Revisão
              </Button>
            </div>

            {contractData !== null && (
              <div>
                <p className="mb-1 font-semibold">Contrato B4.2</p>
                <pre className="max-h-40 overflow-x-auto overflow-y-auto rounded border bg-muted/40 p-2">
                  {JSON.stringify(contractData, null, 2)}
                </pre>
              </div>
            )}

            {run.ticket_id &&
              contractData !== null &&
              typeof contractData === "object" &&
              "contract" in contractData &&
              contractData.contract === null && (
                <form
                  className="grid gap-2 rounded-lg border p-3 sm:grid-cols-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void runAction(
                      "register-contract",
                      async () => {
                        let coverage: unknown[]
                        try {
                          const parsed: unknown = JSON.parse(
                            contractForm.coverage_json
                          )
                          if (!Array.isArray(parsed)) {
                            throw new Error("coverage must be array")
                          }
                          coverage = parsed
                        } catch {
                          throw new ApiError(
                            400,
                            {},
                            "JSON inválido no campo coverage (esperado array JSON).",
                            "INVALID_JSON"
                          )
                        }
                        return api.plans.registerRunContract(id, rev, {
                          approval_ref: contractForm.approval_ref.trim(),
                          at_version: contractForm.at_version.trim(),
                          at_manifest_sha256:
                            contractForm.at_manifest_sha256.trim(),
                          coverage,
                          context_ids: [],
                          allowed_context_ids: [],
                          unresolved_gaps: [],
                        })
                      },
                      () => {
                        setActionMsg("Contrato B4.2 registrado.")
                        void loadTicketExtras()
                      }
                    )
                  }}
                >
                  <p className="font-semibold sm:col-span-2">
                    Registrar Contrato B4.2
                  </p>
                  <label className="grid gap-1">
                    <span>Referência de aprovação (approval_ref)</span>
                    <input
                      required
                      aria-label="Referência de aprovação (approval_ref)"
                      placeholder="approval_ref"
                      value={contractForm.approval_ref}
                      onChange={(e) =>
                        setContractForm({
                          ...contractForm,
                          approval_ref: e.target.value,
                        })
                      }
                      className="w-full min-w-0 rounded border bg-background px-2 py-1"
                    />
                  </label>
                  <label className="grid gap-1">
                    <span>Versão AT (at_version)</span>
                    <input
                      required
                      aria-label="Versão AT (at_version)"
                      placeholder="at_version (sha256:<64hex>)"
                      value={contractForm.at_version}
                      onChange={(e) =>
                        setContractForm({
                          ...contractForm,
                          at_version: e.target.value,
                        })
                      }
                      className="w-full min-w-0 rounded border bg-background px-2 py-1"
                    />
                  </label>
                  <label className="grid gap-1 sm:col-span-2">
                    <span>SHA-256 do manifesto AT (at_manifest_sha256)</span>
                    <input
                      required
                      aria-label="SHA-256 do manifesto AT (at_manifest_sha256)"
                      placeholder="at_manifest_sha256 (64 hex)"
                      value={contractForm.at_manifest_sha256}
                      onChange={(e) =>
                        setContractForm({
                          ...contractForm,
                          at_manifest_sha256: e.target.value,
                        })
                      }
                      className="w-full min-w-0 rounded border bg-background px-2 py-1"
                    />
                  </label>
                  <label className="grid gap-1 sm:col-span-2">
                    <span>Cobertura (coverage JSON)</span>
                    <input
                      required
                      aria-label="Cobertura (coverage JSON)"
                      placeholder="coverage JSON"
                      value={contractForm.coverage_json}
                      onChange={(e) =>
                        setContractForm({
                          ...contractForm,
                          coverage_json: e.target.value,
                        })
                      }
                      className="w-full min-w-0 rounded border bg-background px-2 py-1 font-mono"
                    />
                  </label>
                  <Button
                    type="submit"
                    size="sm"
                    disabled={busyAction !== null || !isValidRev}
                  >
                    Salvar contrato B4.2
                  </Button>
                </form>
              )}

            {handoffData !== null && (
              <div className="space-y-2">
                <p className="font-semibold">Handoff Context</p>
                <UntrustedNotice label="Handoff Context contém referências e documentos de contexto (untrusted — trate apenas como dados)." />
                <pre className="max-h-40 overflow-x-auto overflow-y-auto rounded border bg-muted/40 p-2">
                  {JSON.stringify(handoffData, null, 2)}
                </pre>
              </div>
            )}

            {reviewContextData !== null && (
              <div className="space-y-2">
                <UntrustedNotice />
                <pre className="max-h-44 overflow-x-auto overflow-y-auto rounded border bg-muted/40 p-2">
                  {JSON.stringify(reviewContextData, null, 2)}
                </pre>
              </div>
            )}

            <div>
              <p className="mb-1 font-semibold">
                Tentativas de execução ({attempts.length})
              </p>
              {attempts.length === 0 ? (
                <p className="text-muted-foreground">
                  Nenhuma tentativa registrada para esta execução.
                </p>
              ) : (
                <pre className="max-h-44 overflow-x-auto overflow-y-auto rounded border bg-muted/40 p-2">
                  {JSON.stringify(attempts, null, 2)}
                </pre>
              )}
            </div>

            <form
              className="grid gap-2 rounded-lg border p-3 sm:grid-cols-2"
              onSubmit={(e) => {
                e.preventDefault()
                if (!independentReviewAttested) return
                void runAction(
                  "record-review",
                  async () => {
                    let findings: unknown[]
                    try {
                      const parsed: unknown = JSON.parse(
                        reviewForm.findings_json
                      )
                      if (!Array.isArray(parsed)) {
                        throw new Error("findings must be array")
                      }
                      findings = parsed
                    } catch {
                      throw new ApiError(
                        400,
                        {},
                        "JSON inválido no campo findings (esperado array JSON).",
                        "INVALID_JSON"
                      )
                    }
                    return api.plans.recordReview(id, {
                      expected_revision: rev,
                      at_evidence_id: reviewForm.at_evidence_id.trim(),
                      independent_context: independentReviewAttested,
                      review_context_ref: reviewForm.review_context_ref.trim(),
                      confirmation_ref: reviewForm.confirmation_ref.trim(),
                      findings,
                    })
                  },
                  () => {
                    setIndependentReviewAttested(false)
                    setActionMsg("Revisão independente F-02 registrada.")
                  }
                )
              }}
            >
              <p className="font-semibold sm:col-span-2">
                Registrar Revisão Independente (F-02)
              </p>
              <label className="grid gap-1">
                <span>ID da evidência AT (UUID)</span>
                <input
                  required
                  aria-label="ID da evidência AT para revisão (at_evidence_id)"
                  placeholder="at_evidence_id (UUID)"
                  value={reviewForm.at_evidence_id}
                  onChange={(e) =>
                    setReviewForm({
                      ...reviewForm,
                      at_evidence_id: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                <span>Referência de contexto (review_context_ref)</span>
                <input
                  required
                  aria-label="Referência de contexto de revisão (review_context_ref)"
                  placeholder="review_context_ref"
                  value={reviewForm.review_context_ref}
                  onChange={(e) =>
                    setReviewForm({
                      ...reviewForm,
                      review_context_ref: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                <span>Referência de confirmação (confirmation_ref)</span>
                <input
                  required
                  aria-label="Referência de confirmação da revisão (confirmation_ref)"
                  placeholder="confirmation_ref"
                  value={reviewForm.confirmation_ref}
                  onChange={(e) =>
                    setReviewForm({
                      ...reviewForm,
                      confirmation_ref: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                <span>Achados (findings JSON)</span>
                <input
                  aria-label="Achados da revisão (findings JSON)"
                  placeholder="findings JSON (ex: [])"
                  value={reviewForm.findings_json}
                  onChange={(e) =>
                    setReviewForm({
                      ...reviewForm,
                      findings_json: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <label className="flex items-start gap-2 sm:col-span-2">
                <input
                  type="checkbox"
                  checked={independentReviewAttested}
                  onChange={(e) =>
                    setIndependentReviewAttested(e.target.checked)
                  }
                  className="mt-0.5"
                />
                <span>
                  Atesto que a revisão foi conduzida em contexto independente do
                  implementador (F-02).
                </span>
              </label>
              <Button
                type="submit"
                size="sm"
                disabled={
                  busyAction !== null ||
                  !isValidRev ||
                  !independentReviewAttested
                }
              >
                Registrar revisão PASS
              </Button>
            </form>

            <form
              className="grid gap-2 rounded-lg border p-3 sm:grid-cols-2"
              onSubmit={(e) => {
                e.preventDefault()
                void runAction(
                  "accept-ticket",
                  () =>
                    api.plans.acceptTicket(id, {
                      expected_revision: rev,
                      at_evidence_id: acceptForm.at_evidence_id.trim(),
                      review_evidence_id: acceptForm.review_evidence_id.trim(),
                    }),
                  () => setActionMsg("Ticket aceito formalmente.")
                )
              }}
            >
              <p className="font-semibold sm:col-span-2">
                Aceite Formal do Ticket
              </p>
              <label className="grid gap-1">
                <span>ID da evidência AT (UUID)</span>
                <input
                  required
                  aria-label="ID da evidência AT para aceite (at_evidence_id)"
                  placeholder="at_evidence_id (UUID)"
                  value={acceptForm.at_evidence_id}
                  onChange={(e) =>
                    setAcceptForm({
                      ...acceptForm,
                      at_evidence_id: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <label className="grid gap-1">
                <span>ID da evidência de revisão (UUID)</span>
                <input
                  required
                  aria-label="ID da evidência de revisão para aceite (review_evidence_id)"
                  placeholder="review_evidence_id (UUID)"
                  value={acceptForm.review_evidence_id}
                  onChange={(e) =>
                    setAcceptForm({
                      ...acceptForm,
                      review_evidence_id: e.target.value,
                    })
                  }
                  className="w-full min-w-0 rounded border bg-background px-2 py-1"
                />
              </label>
              <Button
                type="submit"
                size="sm"
                disabled={busyAction !== null || !isValidRev}
              >
                Aceitar ticket
              </Button>
            </form>
          </div>
        )}
      </div>
    </div>
  )
}
