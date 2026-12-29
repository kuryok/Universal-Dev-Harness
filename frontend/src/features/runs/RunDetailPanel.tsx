import { useCallback, useEffect, useState } from "react"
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
import type { DependencyView, JobRecord, PreviewSession } from "@/api/types"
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

export function RunDetailPanel({
  api,
  id,
  uiMode,
  onTrackJob,
  onMutated,
  settledTick = 0,
}: {
  api: UdhApi
  id: string
  uiMode: "guided" | "engineering"
  onTrackJob: (job: JobRecord) => void
  onMutated: () => void
  settledTick?: number
}) {
  const [result, setResult] = useState<
    { data: Detail } | { error: ApiError } | null
  >(null)
  const [subTab, setSubTab] = useState<DetailSubTab>("flow")
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [actionMsg, setActionMsg] = useState<string | null>(null)
  const [actionErr, setActionErr] = useState<ApiError | null>(null)

  // Block / Unblock / Checkpoint inline forms
  const [reasonInput, setReasonInput] = useState("")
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

  const loadDetail = useCallback(
    (signal?: AbortSignal) => {
      void api.client.detail(id, signal).then(
        (data) => {
          if (!signal?.aborted) setResult({ data })
        },
        (err: unknown) => {
          if (!signal?.aborted) {
            setResult({
              error: err instanceof ApiError ? err : new ApiError(null),
            })
          }
        }
      )
    },
    [api, id]
  )

  useEffect(() => {
    const controller = new AbortController()
    loadDetail(controller.signal)
    return () => controller.abort()
  }, [loadDetail, settledTick])

  async function runAction<T>(
    label: string,
    fn: () => Promise<T>,
    onSuccess?: (res: T) => void
  ) {
    setBusyAction(label)
    setActionErr(null)
    setActionMsg(null)
    try {
      const res = await fn()
      onSuccess?.(res)
      loadDetail()
      onMutated()
    } catch (err) {
      setActionErr(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      setBusyAction(null)
    }
  }

  const loadDependencies = useCallback(async () => {
    setDepsLoading(true)
    setActionErr(null)
    try {
      const res = await api.dependencies.get(id)
      setDeps(res.dependencies)
    } catch (err) {
      setActionErr(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      setDepsLoading(false)
    }
  }, [api, id])

  const loadTicketExtras = useCallback(async () => {
    setActionErr(null)
    try {
      const [att, ctr] = await Promise.allSettled([
        api.plans.getRunAttempts(id),
        api.plans.getRunContract(id),
      ])
      if (att.status === "fulfilled") setAttempts(att.value.attempts)
      if (ctr.status === "fulfilled") setContractData(ctr.value)
    } catch {
      /* ignore */
    }
  }, [api, id])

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
  const rev = run.revision ?? 0
  const evidences = run.evidence_refs ?? []
  const checkpoints = run.checkpoints ?? []
  const events = run.events ?? []

  const passingAtEvidences = [
    ...evidences.filter(
      (e) =>
        e.verdict === "PASS" &&
        e.collector_route === "TRUSTED_EXECUTOR" &&
        e.kind === "AT_RESULT"
    ),
    ...evidences.filter(
      (e) =>
        e.verdict === "PASS" &&
        e.collector_route === "TRUSTED_EXECUTOR" &&
        e.kind !== "AT_RESULT"
    ),
  ]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold wrap-break-word">{run.spec_id}</p>
          <p className="text-xs text-muted-foreground">
            ID: <code>{run.run_id}</code> · Revisão {rev}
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
        className="flex flex-wrap gap-1 border-b pb-2"
      >
        {(
          [
            ["flow", "Fluxo & Ações", Play],
            ["preview", `Prévia (${previews.length})`, Eye],
            ["evidence", `Evidências (${evidences.length})`, ShieldCheck],
            ["deps", "Dependências", Package],
            ["ticket", "Ticket & Revisão", Layers],
          ] as const
        ).map(([key, label, Icon]) => (
          <Button
            key={key}
            type="button"
            role="tab"
            size="sm"
            variant={subTab === key ? "secondary" : "ghost"}
            aria-selected={subTab === key}
            onClick={() => {
              setSubTab(key)
              if (key === "deps" && !deps) void loadDependencies()
              if (key === "ticket") void loadTicketExtras()
            }}
          >
            <Icon className="size-3.5" />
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
      {actionErr && (
        <ReadError error={actionErr} onRetry={() => loadDetail()} />
      )}

      {subTab === "flow" && (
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
                <span className="text-muted-foreground">Artefato íntegro:</span>{" "}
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
                disabled={busyAction !== null}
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
                disabled={busyAction !== null}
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
                disabled={busyAction !== null}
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
                  disabled={busyAction !== null}
                  onClick={() => setShowCheckpointForm((v) => !v)}
                >
                  <GitCommitHorizontal />
                  Checkpoint F-03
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
                  disabled={busyAction !== null}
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
                  Verificar AT (Job)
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
                  Smoke Test (Job)
                </Button>
                {passingAtEvidences.length > 0 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={busyAction !== null}
                    onClick={() =>
                      void runAction(
                        "complete",
                        () =>
                          api.core.completeRun(
                            id,
                            rev,
                            passingAtEvidences[0].evidence_id
                          ),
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
                  disabled={busyAction !== null || !delivery?.can_deliver}
                  onClick={() =>
                    void runAction(
                      "deliver",
                      () => api.core.deliverRun(id, rev),
                      () =>
                        setActionMsg("Entrega básica concluída (DELIVERED).")
                    )
                  }
                >
                  Entregar (v4)
                </Button>
              </>
            )}
          </div>

          {showBlockForm && (
            <form
              className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
              onSubmit={(e) => {
                e.preventDefault()
                void runAction(
                  "block",
                  () =>
                    api.core.blockRun(id, {
                      expected_revision: rev,
                      reason: reasonInput,
                      category: blockCategory,
                    }),
                  () => {
                    setShowBlockForm(false)
                    setReasonInput("")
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
                    value={reasonInput}
                    onChange={(e) => setReasonInput(e.target.value)}
                    placeholder="Motivo do bloqueio"
                    className="rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                  />
                </label>
              </div>
              <div className="flex gap-2">
                <Button type="submit" size="sm" disabled={busyAction !== null}>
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
                void runAction(
                  "unblock",
                  () => api.core.unblockRun(id, rev, reasonInput),
                  () => {
                    setShowUnblockForm(false)
                    setReasonInput("")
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
                  value={reasonInput}
                  onChange={(e) => setReasonInput(e.target.value)}
                  placeholder="Motivo da retomada"
                  className="rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                />
              </label>
              <div className="flex gap-2">
                <Button type="submit" size="sm" disabled={busyAction !== null}>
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
                void runAction(
                  "checkpoint",
                  () =>
                    api.core.recordCheckpoint(id, {
                      expected_revision: rev,
                      last_confirmed_step: checkpointStep,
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
                  className="rounded-md border border-input bg-background px-2 py-1 text-base sm:text-sm"
                />
              </label>
              <div className="flex gap-2">
                <Button type="submit" size="sm" disabled={busyAction !== null}>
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

      {subTab === "preview" && (
        <div className="space-y-3">
          <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-800 dark:text-amber-200">
            Prévia isolada em <code>p-&lt;id&gt;.localhost</code> com dados de
            demonstração efêmeros (/tmp) e sem envio de <code>X-UDH-Token</code>
            .
          </div>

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
                    setIframeUrl(session.launch_url ?? null)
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
              <div>
                <p className="font-medium">
                  <code>{p.hostname}</code> ({p.embed_mode})
                </p>
                <p className="text-muted-foreground">
                  {p.ttl_seconds !== undefined
                    ? `TTL do grant: ${p.ttl_seconds}s`
                    : `Criada em: ${p.created_at ?? "—"}`}
                </p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    void runAction("grant", async () => {
                      const g = await api.delivery.issuePreviewGrant(
                        p.preview_id
                      )
                      window.open(g.launch_url, "_blank", "noopener,noreferrer")
                      return g
                    })
                  }
                >
                  <ExternalLink />
                  Abrir em nova aba
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    void runAction("grant-iframe", async () => {
                      const g = await api.delivery.issuePreviewGrant(
                        p.preview_id
                      )
                      setIframeUrl(g.launch_url)
                      return g
                    })
                  }
                >
                  Embutir
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="destructive"
                  onClick={() =>
                    void runAction(
                      "stop-preview",
                      () => api.delivery.stopPreview(p.preview_id),
                      () => {
                        setActivePreview(null)
                        setIframeUrl(null)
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
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>
                  Se o navegador bloquear cookies em iframe, use &ldquo;Abrir em
                  nova aba&rdquo;.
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

      {subTab === "evidence" && (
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
                    <div>
                      <p className="font-medium">
                        {ev.kind} · <StateBadge value={ev.verdict} />
                      </p>
                      <p className="text-muted-foreground">
                        {ev.collector_route} ·{" "}
                        <code>{ev.evidence_id.slice(0, 8)}</code>
                      </p>
                    </div>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void runAction("read-ev", async () => {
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
                  </li>
                ))}
              </ul>
            )}
            {evidencePayload && (
              <pre className="max-h-60 overflow-auto rounded-lg border bg-muted/40 p-3 text-xs">
                {JSON.stringify(evidencePayload.data, null, 2)}
              </pre>
            )}
          </div>

          <div className="space-y-2">
            <h3 className="text-sm font-semibold">Consultar Política v2</h3>
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Ação de política"
                value={policyAction}
                onChange={(e) =>
                  setPolicyAction(e.target.value as typeof policyAction)
                }
                className="text-xs"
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
                className="text-xs"
              >
                <option value="pi">pi</option>
                <option value="opencode">opencode</option>
              </select>
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() =>
                  void runAction("policy", async () => {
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
              <pre className="max-h-48 overflow-auto rounded-lg border bg-muted/40 p-3 text-xs">
                {JSON.stringify(policyRes, null, 2)}
              </pre>
            )}
          </div>

          {uiMode === "engineering" && (
            <div className="space-y-2">
              <h3 className="text-sm font-semibold">
                Checkpoints ({checkpoints.length}) &amp; Eventos (
                {events.length})
              </h3>
              <pre className="max-h-52 overflow-auto rounded-lg border bg-muted/40 p-3 text-xs">
                {JSON.stringify({ checkpoints, events }, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}

      {subTab === "deps" && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold">
              Dependências &amp; Provision (v13)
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
                  disabled={busyAction !== null}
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
                  Preparar (202)
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busyAction !== null}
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
                  Build (202)
                </Button>
                {delivery?.current_artifact_digest && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busyAction !== null}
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
                    Executar Artefato (202)
                  </Button>
                )}
              </div>

              {!deps.contract && (
                <form
                  className="grid gap-2 rounded-lg border p-3 text-xs sm:grid-cols-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void runAction(
                      "dep-contract",
                      () =>
                        api.dependencies.registerContract(id, {
                          expected_revision: rev,
                          ...depForm,
                        }),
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
                  <input
                    required
                    placeholder="target_commit_sha (40 hex)"
                    value={depForm.target_commit_sha}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        target_commit_sha: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="requirements_path"
                    value={depForm.requirements_path}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        requirements_path: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="build_entrypoint"
                    value={depForm.build_entrypoint}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        build_entrypoint: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="artifact_entrypoint (ex.: run_app.py)"
                    value={depForm.artifact_entrypoint}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        artifact_entrypoint: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <select
                    aria-label="Perfil de stack"
                    value={depForm.stack_profile}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        stack_profile: e.target.value,
                      })
                    }
                  >
                    <option value="python3-wheels-web-v1">
                      python3-wheels-web-v1
                    </option>
                    <option value="python3-stdlib-web-v1">
                      python3-stdlib-web-v1
                    </option>
                  </select>
                  <select
                    aria-label="Adaptador desenvolvedor"
                    value={depForm.developer_adapter}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        developer_adapter: e.target.value as "pi" | "opencode",
                      })
                    }
                  >
                    <option value="pi">pi</option>
                    <option value="opencode">opencode</option>
                  </select>
                  <select
                    aria-label="Modo de dependências"
                    value={depForm.user_mode}
                    onChange={(e) =>
                      setDepForm({
                        ...depForm,
                        user_mode: e.target.value as "beginner" | "advanced",
                      })
                    }
                  >
                    <option value="beginner">Modo Guiado (beginner)</option>
                    <option value="advanced">Modo Engenharia (advanced)</option>
                  </select>
                  <Button type="submit" size="sm">
                    Salvar contrato
                  </Button>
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
                          {op.phase} · <code>{op.attempt_id.slice(0, 8)}</code>
                          {op.reason_code ? ` · ${op.reason_code}` : ""}
                        </span>
                        <StateBadge value={op.verdict ?? "PENDING"} />
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {(deps.pending_operation !== null ||
                uiMode === "engineering") && (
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
                    void runAction(
                      "dep-reconcile",
                      () =>
                        api.dependencies.reconcile(id, {
                          expected_revision: rev,
                          attempt_id: attemptId,
                          reconciliation_key:
                            reconcileForm.reconciliation_key.trim(),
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
                  <input
                    required
                    placeholder="attempt_id (UUID)"
                    value={
                      reconcileForm.attempt_id ||
                      (typeof deps.pending_operation?.attempt_id === "string"
                        ? deps.pending_operation.attempt_id
                        : "")
                    }
                    onChange={(e) =>
                      setReconcileForm({
                        ...reconcileForm,
                        attempt_id: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="reconciliation_key"
                    value={reconcileForm.reconciliation_key}
                    onChange={(e) =>
                      setReconcileForm({
                        ...reconcileForm,
                        reconciliation_key: e.target.value,
                      })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <Button type="submit" size="sm" variant="outline">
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
                      <pre className="max-h-36 overflow-auto rounded bg-muted p-2">
                        {JSON.stringify(d.packages, null, 2)}
                      </pre>
                    )}
                </div>
              ))}

              {uiMode === "engineering" && deps.expose_package_list && (
                <form
                  className="grid gap-2 rounded-lg border p-3 text-xs sm:grid-cols-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    void runAction(
                      "dep-script",
                      () =>
                        api.dependencies.recordScriptApproval(id, {
                          expected_revision: rev,
                          ...scriptForm,
                        }),
                      () => {
                        setActionMsg("Exceção de script registrada.")
                        void loadDependencies()
                      }
                    )
                  }}
                >
                  <p className="font-medium sm:col-span-2">
                    Exceção de script (somente Modo Engenharia)
                  </p>
                  <input
                    required
                    placeholder="Pacote (name)"
                    value={scriptForm.name}
                    onChange={(e) =>
                      setScriptForm({ ...scriptForm, name: e.target.value })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="Versão"
                    value={scriptForm.version}
                    onChange={(e) =>
                      setScriptForm({ ...scriptForm, version: e.target.value })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="SHA-256 (64 hex)"
                    value={scriptForm.sha256}
                    onChange={(e) =>
                      setScriptForm({ ...scriptForm, sha256: e.target.value })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <input
                    required
                    placeholder="Motivo"
                    value={scriptForm.reason}
                    onChange={(e) =>
                      setScriptForm({ ...scriptForm, reason: e.target.value })
                    }
                    className="rounded border px-2 py-1"
                  />
                  <Button type="submit" size="sm">
                    Aprovar exceção
                  </Button>
                </form>
              )}
            </>
          )}
        </div>
      )}

      {subTab === "ticket" && (
        <div className="space-y-4 text-xs">
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() =>
                void runAction("handoff-ctx", async () => {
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
              onClick={() =>
                void runAction("review-ctx", async () => {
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
              <pre className="max-h-40 overflow-auto rounded border bg-muted/40 p-2">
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
                <input
                  required
                  placeholder="approval_ref"
                  value={contractForm.approval_ref}
                  onChange={(e) =>
                    setContractForm({
                      ...contractForm,
                      approval_ref: e.target.value,
                    })
                  }
                  className="rounded border px-2 py-1"
                />
                <input
                  required
                  placeholder="at_version (sha256:<64hex>)"
                  value={contractForm.at_version}
                  onChange={(e) =>
                    setContractForm({
                      ...contractForm,
                      at_version: e.target.value,
                    })
                  }
                  className="rounded border px-2 py-1"
                />
                <input
                  required
                  placeholder="at_manifest_sha256 (64 hex)"
                  value={contractForm.at_manifest_sha256}
                  onChange={(e) =>
                    setContractForm({
                      ...contractForm,
                      at_manifest_sha256: e.target.value,
                    })
                  }
                  className="rounded border px-2 py-1 sm:col-span-2"
                />
                <input
                  required
                  placeholder="coverage JSON"
                  value={contractForm.coverage_json}
                  onChange={(e) =>
                    setContractForm({
                      ...contractForm,
                      coverage_json: e.target.value,
                    })
                  }
                  className="rounded border px-2 py-1 font-mono sm:col-span-2"
                />
                <Button type="submit" size="sm">
                  Salvar contrato B4.2
                </Button>
              </form>
            )}

          {handoffData !== null && (
            <div>
              <p className="mb-1 font-semibold">Handoff Context</p>
              <pre className="max-h-40 overflow-auto rounded border bg-muted/40 p-2">
                {JSON.stringify(handoffData, null, 2)}
              </pre>
            </div>
          )}

          {reviewContextData !== null && (
            <div className="space-y-2">
              <UntrustedNotice />
              <pre className="max-h-44 overflow-auto rounded border bg-muted/40 p-2">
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
              <pre className="max-h-44 overflow-auto rounded border bg-muted/40 p-2">
                {JSON.stringify(attempts, null, 2)}
              </pre>
            )}
          </div>

          <form
            className="grid gap-2 rounded-lg border p-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault()
              void runAction(
                "record-review",
                async () => {
                  let findings: unknown[]
                  try {
                    const parsed: unknown = JSON.parse(reviewForm.findings_json)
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
                    at_evidence_id: reviewForm.at_evidence_id,
                    independent_context: true,
                    review_context_ref: reviewForm.review_context_ref,
                    confirmation_ref: reviewForm.confirmation_ref,
                    findings,
                  })
                },
                () => setActionMsg("Revisão independente F-02 registrada.")
              )
            }}
          >
            <p className="font-semibold sm:col-span-2">
              Registrar Revisão Independente (F-02)
            </p>
            <input
              required
              placeholder="at_evidence_id (UUID)"
              value={reviewForm.at_evidence_id}
              onChange={(e) =>
                setReviewForm({ ...reviewForm, at_evidence_id: e.target.value })
              }
              className="rounded border px-2 py-1"
            />
            <input
              required
              placeholder="review_context_ref"
              value={reviewForm.review_context_ref}
              onChange={(e) =>
                setReviewForm({
                  ...reviewForm,
                  review_context_ref: e.target.value,
                })
              }
              className="rounded border px-2 py-1"
            />
            <input
              required
              placeholder="confirmation_ref"
              value={reviewForm.confirmation_ref}
              onChange={(e) =>
                setReviewForm({
                  ...reviewForm,
                  confirmation_ref: e.target.value,
                })
              }
              className="rounded border px-2 py-1"
            />
            <input
              placeholder="findings JSON (ex: [])"
              value={reviewForm.findings_json}
              onChange={(e) =>
                setReviewForm({ ...reviewForm, findings_json: e.target.value })
              }
              className="rounded border px-2 py-1"
            />
            <Button type="submit" size="sm">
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
                    at_evidence_id: acceptForm.at_evidence_id,
                    review_evidence_id: acceptForm.review_evidence_id,
                  }),
                () => setActionMsg("Ticket aceito formalmente.")
              )
            }}
          >
            <p className="font-semibold sm:col-span-2">
              Aceite Formal do Ticket
            </p>
            <input
              required
              placeholder="at_evidence_id (UUID)"
              value={acceptForm.at_evidence_id}
              onChange={(e) =>
                setAcceptForm({ ...acceptForm, at_evidence_id: e.target.value })
              }
              className="rounded border px-2 py-1"
            />
            <input
              required
              placeholder="review_evidence_id (UUID)"
              value={acceptForm.review_evidence_id}
              onChange={(e) =>
                setAcceptForm({
                  ...acceptForm,
                  review_evidence_id: e.target.value,
                })
              }
              className="rounded border px-2 py-1"
            />
            <Button type="submit" size="sm">
              Aceitar ticket
            </Button>
          </form>
        </div>
      )}
    </div>
  )
}
