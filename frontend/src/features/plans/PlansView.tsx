import { useCallback, useEffect, useRef, useState } from "react"
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  GitBranch,
  Layers,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react"

import { ApiError, record } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import { planGenerationKey } from "@/api/endpoints/plans"
import type {
  JobRecord,
  PlanGitStatus,
  PlanHead,
  PlanRunNextResult,
  PlanSnapshot,
  TicketPlan,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ExplanationFields,
  ModalDialog,
  ReadError,
  StateBadge,
  UntrustedNotice,
} from "@/components/udh/shared"

function parsePlanRunNextResult(value: unknown): PlanRunNextResult | null {
  if (!record(value) || typeof value.status !== "string") return null
  return value as unknown as PlanRunNextResult
}

export function PlansView({
  api,
  uiMode,
  onTrackJob,
  onOpenRun,
  settledPlanJobs,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode: "guided" | "engineering"
  onTrackJob: (job: JobRecord, generation: string) => void
  onOpenRun: (runId: string) => void
  settledPlanJobs?: ReadonlyMap<string, JobRecord>
  settledTick?: number
}) {
  const [plans, setPlans] = useState<PlanHead[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [selectedChange, setSelectedChange] = useState<string | null>(null)
  const [head, setHead] = useState<PlanHead | null>(null)
  const [planData, setPlanData] = useState<{
    plan: TicketPlan
    plan_sha256: string
  } | null>(null)
  const [snapshot, setSnapshot] = useState<PlanSnapshot | null>(null)
  const [integrationRun, setIntegrationRun] = useState<
    PlanSnapshot["integration"] | null
  >(null)
  const [gitStatus, setGitStatus] = useState<PlanGitStatus | null>(null)
  const [detailNotice, setDetailNotice] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const selectedChangeRef = useRef<string | null>(null)
  const loadedPagesCountRef = useRef(1)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [gitConfirm, setGitConfirm] = useState<"promote" | "abandon" | null>(
    null
  )

  const [approveOpen, setApproveOpen] = useState(false)
  const [ticketModes, setTicketModes] = useState<
    Record<string, "FAST" | "STANDARD" | "DEEP">
  >({})
  const [approveJson, setApproveJson] = useState({
    session_id: "",
    tasks: '{"T1": ["C1"]}',
    task_details:
      '{"T1": {"mode": "direct", "depends_on": [], "objective": "Implementação inicial", "checks": ["Validar entrega"]}}',
  })

  useEffect(() => {
    selectedChangeRef.current = selectedChange
  }, [selectedChange])

  const loadPlans = useCallback(
    async (cursor?: string, signal?: AbortSignal) => {
      setLoading(true)
      setError(null)
      try {
        if (cursor) {
          const res = await api.plans.listPlans(
            { limit: 30, after_change_id: cursor },
            signal
          )
          if (signal?.aborted) return
          loadedPagesCountRef.current += 1
          setPlans((prev) => [...prev, ...res.plans])
          setNextCursor(res.next_after_change_id ?? null)
          return
        }

        // Reload preserving pages previously loaded without changing the initial limit=30 query
        const targetPages = Math.max(1, loadedPagesCountRef.current)
        let accumulated: PlanHead[] = []
        let next: string | null = null
        for (let pageIdx = 0; pageIdx < targetPages; pageIdx += 1) {
          const res = await api.plans.listPlans(
            {
              limit: 30,
              ...(pageIdx > 0 && next ? { after_change_id: next } : {}),
            },
            signal
          )
          if (signal?.aborted) return
          accumulated = [...accumulated, ...res.plans]
          next = res.next_after_change_id ?? null
          if (!next) break
        }
        setPlans(accumulated)
        setNextCursor(next)
      } catch (err) {
        if (signal?.aborted || (err instanceof ApiError && err.isAbort)) return
        setError(err instanceof ApiError ? err : new ApiError(null))
      } finally {
        if (!signal?.aborted) setLoading(false)
      }
    },
    [api]
  )

  const fetchPlanDetail = useCallback(
    async (changeId: string, signal?: AbortSignal) => {
      const headRes = await api.plans.getHead(changeId, signal)
      const h = headRes.head
      const ref = {
        spec_version: h.spec_version,
        spec_sha256: h.spec_sha256,
      }

      let planRes: { plan: TicketPlan; plan_sha256: string } | null
      try {
        planRes = await api.plans.getPlan(changeId, ref, signal)
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          planRes = null
        } else {
          throw err
        }
      }

      let snapRes: { snapshot: PlanSnapshot } | null = null
      let gitRes: { git_status: PlanGitStatus } | null = null
      let integRes: { integration: PlanSnapshot["integration"] } | null = null
      let snapshotNotice: string | null = null
      let subError: ApiError | null = null

      if (h.active_plan_sha256) {
        const gen = {
          ...ref,
          approval_revision: h.revision,
          plan_sha256: h.active_plan_sha256,
        }
        const [s, g, integ] = await Promise.allSettled([
          api.plans.getSnapshot(changeId, gen, signal),
          api.plans.getGitStatus(changeId, gen, signal),
          api.plans.getIntegrationRun(
            changeId,
            {
              ...ref,
              approval_revision: h.revision,
            },
            signal
          ),
        ])

        if (s.status === "fulfilled") {
          snapRes = s.value
        } else if (s.reason instanceof ApiError && !s.reason.isAbort) {
          if (s.reason.status === 409 && planRes) {
            snapshotNotice = s.reason.message
          } else {
            subError = s.reason
          }
        }

        if (g.status === "fulfilled") {
          gitRes = g.value
        } else if (g.reason instanceof ApiError && !g.reason.isAbort) {
          if (!subError) subError = g.reason
        }

        if (integ.status === "fulfilled") {
          integRes = integ.value
        } else if (integ.reason instanceof ApiError && !integ.reason.isAbort) {
          if (integ.reason.status !== 404 && !subError) {
            subError = integ.reason
          }
        }
      }

      return {
        head: h,
        planData: planRes,
        snapshot: snapRes?.snapshot ?? null,
        integrationRun:
          integRes?.integration ?? snapRes?.snapshot.integration ?? null,
        gitStatus: gitRes?.git_status ?? null,
        snapshotNotice,
        subError,
      }
    },
    [api]
  )

  const loadPlanDetail = useCallback(
    async (changeId: string, signal?: AbortSignal) => {
      setError(null)
      setDetailNotice(null)
      try {
        const detail = await fetchPlanDetail(changeId, signal)
        if (signal?.aborted || selectedChangeRef.current !== changeId) return
        setHead(detail.head)
        setPlanData(detail.planData)
        setSnapshot(detail.snapshot)
        setIntegrationRun(detail.integrationRun)
        setGitStatus(detail.gitStatus)
        setDetailNotice(detail.snapshotNotice)
        if (detail.subError) setError(detail.subError)
      } catch (err) {
        if (
          signal?.aborted ||
          selectedChangeRef.current !== changeId ||
          (err instanceof ApiError && err.isAbort)
        ) {
          return
        }
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    },
    [fetchPlanDetail]
  )

  const selectPlan = useCallback((changeId: string | null) => {
    setSelectedChange(changeId)
    setHead(null)
    setPlanData(null)
    setSnapshot(null)
    setIntegrationRun(null)
    setGitStatus(null)
    setDetailNotice(null)
    setGitConfirm(null)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const targetPages = Math.max(1, loadedPagesCountRef.current)
    void (async () => {
      try {
        let accumulated: PlanHead[] = []
        let next: string | null = null
        for (let pageIdx = 0; pageIdx < targetPages; pageIdx += 1) {
          const res = await api.plans.listPlans(
            {
              limit: 30,
              ...(pageIdx > 0 && next ? { after_change_id: next } : {}),
            },
            controller.signal
          )
          if (controller.signal.aborted) return
          accumulated = [...accumulated, ...res.plans]
          next = res.next_after_change_id ?? null
          if (!next) break
        }
        setPlans(accumulated)
        setNextCursor(next)
        setError(null)
        setLoading(false)
      } catch (err) {
        if (
          controller.signal.aborted ||
          (err instanceof ApiError && err.isAbort)
        ) {
          return
        }
        setError(err instanceof ApiError ? err : new ApiError(null))
        setLoading(false)
      }
    })()
    return () => controller.abort()
  }, [api, settledTick])

  useEffect(() => {
    if (!selectedChange) return
    const controller = new AbortController()
    const changeId = selectedChange
    void fetchPlanDetail(changeId, controller.signal).then(
      (detail) => {
        if (
          controller.signal.aborted ||
          selectedChangeRef.current !== changeId
        ) {
          return
        }
        setHead(detail.head)
        setPlanData(detail.planData)
        setSnapshot(detail.snapshot)
        setIntegrationRun(detail.integrationRun)
        setGitStatus(detail.gitStatus)
        setDetailNotice(detail.snapshotNotice)
        setError(detail.subError)
      },
      (err: unknown) => {
        if (
          controller.signal.aborted ||
          selectedChangeRef.current !== changeId ||
          (err instanceof ApiError && err.isAbort)
        ) {
          return
        }
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    )
    return () => controller.abort()
  }, [fetchPlanDetail, selectedChange, settledTick])

  async function act(msg: string, fn: () => Promise<void>) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(msg)
      await loadPlans()
      if (selectedChangeRef.current) {
        await loadPlanDetail(selectedChangeRef.current)
      }
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  const activeOrMaterializedSha =
    head?.active_plan_sha256 ?? planData?.plan_sha256 ?? null

  const generation = head?.active_plan_sha256
    ? {
        spec_version: head.spec_version,
        spec_sha256: head.spec_sha256,
        approval_revision: head.revision,
        plan_sha256: head.active_plan_sha256,
      }
    : null
  const lastPlanJob =
    head && generation
      ? settledPlanJobs?.get(planGenerationKey(head.change_id, generation))
      : undefined
  const runNextResult = parsePlanRunNextResult(lastPlanJob?.result)

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold">
            Planos, Tickets &amp; Orquestração
          </h2>
          <p className="text-xs text-muted-foreground">
            {uiMode === "guided"
              ? "Acompanhe as etapas do plano, execute o próximo passo e gerencie a branch local do projeto."
              : "Materialização de planos, grafo de tickets, execução assistida F-05 e branch local gerenciada."}
          </p>
        </div>
        {uiMode === "engineering" && (
          <Button
            type="button"
            size="sm"
            disabled={busy}
            onClick={() => setApproveOpen(true)}
          >
            <Check />
            Aprovar entrada de plano
          </Button>
        )}
      </div>

      {statusMsg && (
        <div
          role="status"
          className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}

      {lastPlanJob && (
        <div className="min-w-0 space-y-2 rounded-xl border bg-card p-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold">
              Resultado do último passo do plano
              {uiMode === "engineering" && " (PLAN_RUN_NEXT)"}
            </span>
            <StateBadge value={runNextResult?.status ?? lastPlanJob.status} />
          </div>
          <UntrustedNotice label="Resultado da tarefa: conteúdo não confiável, somente para consulta." />
          {runNextResult && (
            <div className="space-y-1.5">
              <p className="wrap-break-word text-muted-foreground">
                Código: <code>{runNextResult.reason_code}</code>
                {runNextResult.ticket_id
                  ? ` · Ticket: ${runNextResult.ticket_id}`
                  : ""}
              </p>
              {runNextResult.requires_independent_review && (
                <div
                  role="status"
                  className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-900 dark:text-amber-200"
                >
                  <AlertTriangle
                    className="mt-0.5 size-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>
                    Este ticket requer revisão independente (F-02) antes do
                    aceite formal. Abra a execução correspondente para concluir
                    a revisão.
                  </span>
                </div>
              )}
              {runNextResult.run_id && (
                <Button
                  type="button"
                  size="xs"
                  variant="outline"
                  onClick={() => onOpenRun(runNextResult.run_id!)}
                >
                  Abrir execução do ticket
                </Button>
              )}
              <ExplanationFields explanation={runNextResult.explanation} />
            </div>
          )}
          {lastPlanJob.status === "FAILED" && lastPlanJob.error && (
            <div className="space-y-1">
              {lastPlanJob.error.error && (
                <p className="wrap-break-word text-destructive">
                  {lastPlanJob.error.reason_code
                    ? `${lastPlanJob.error.reason_code}: `
                    : ""}
                  {lastPlanJob.error.error}
                </p>
              )}
              <ExplanationFields explanation={lastPlanJob.error.explanation} />
            </div>
          )}
        </div>
      )}

      {error && <ReadError error={error} onRetry={() => void loadPlans()} />}

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          className={`min-w-0 rounded-xl border bg-card p-4 lg:col-span-4 ${
            selectedChange ? "hidden lg:block" : "block"
          }`}
        >
          <div className="mb-3 flex items-center justify-between">
            <h3 className="text-sm font-semibold">Planos ({plans.length})</h3>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              aria-label="Atualizar planos"
              onClick={() => void loadPlans()}
            >
              <RefreshCw className="size-3.5" />
            </Button>
          </div>
          {loading && plans.length === 0 && (
            <p className="text-xs text-muted-foreground">Carregando…</p>
          )}
          {!loading && plans.length === 0 && (
            <p className="text-xs text-muted-foreground">
              Nenhum plano registrado no Core.
            </p>
          )}
          <ul className="space-y-2">
            {plans.map((p) => (
              <li key={`${p.change_id}-${p.revision}`}>
                <Button
                  type="button"
                  variant="outline"
                  aria-pressed={selectedChange === p.change_id}
                  className="h-auto w-full justify-between gap-2 px-3 py-2 text-left whitespace-normal aria-pressed:border-primary aria-pressed:bg-primary/5"
                  onClick={() => selectPlan(p.change_id)}
                >
                  <div className="min-w-0">
                    <span className="block font-medium wrap-break-word">
                      {p.change_id}
                    </span>
                    <span className="block text-[11px] text-muted-foreground">
                      v{p.spec_version} · rev {p.revision}
                    </span>
                  </div>
                  <StateBadge
                    value={p.active_plan_sha256 ? "READY" : "PENDING"}
                    label={p.active_plan_sha256 ? "Ativo" : "Pendente"}
                  />
                </Button>
              </li>
            ))}
          </ul>
          {nextCursor && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="mt-3 w-full"
              disabled={loading}
              onClick={() => void loadPlans(nextCursor)}
            >
              Carregar mais
            </Button>
          )}
        </section>

        <section
          className={`min-w-0 rounded-xl border bg-card p-4 lg:col-span-8 ${
            selectedChange ? "block" : "hidden lg:block"
          }`}
        >
          {selectedChange && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="mb-2 lg:hidden"
              onClick={() => selectPlan(null)}
            >
              <ArrowLeft />
              Planos
            </Button>
          )}
          {!head && (
            <p className="text-sm text-muted-foreground">
              Selecione um plano para inspecionar tickets, DAG e branch Git.
            </p>
          )}
          {head && (
            <div className="min-w-0 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b pb-3">
                <div className="min-w-0">
                  <h3 className="text-base font-semibold wrap-break-word">
                    {head.change_id}
                  </h3>
                  <p className="text-xs break-all text-muted-foreground">
                    spec v{head.spec_version} · rev {head.revision}
                    {activeOrMaterializedSha
                      ? ` · plano ${activeOrMaterializedSha.slice(0, 10)}`
                      : ""}
                  </p>
                </div>
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  aria-label="Atualizar detalhes do plano"
                  onClick={() => void loadPlanDetail(head.change_id)}
                >
                  <RefreshCw className="size-3.5" />
                </Button>
              </div>

              {detailNotice && (
                <div
                  role="status"
                  className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200"
                >
                  {detailNotice}
                </div>
              )}

              <div className="flex flex-wrap gap-2">
                {!planData && !head.active_plan_sha256 && (
                  <Button
                    type="button"
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      void act("Plano materializado.", async () => {
                        await api.plans.materialize(head.change_id, {
                          spec_version: head.spec_version,
                          spec_sha256: head.spec_sha256,
                          expected_revision: head.revision,
                        })
                      })
                    }
                  >
                    <Layers />
                    Materializar plano
                  </Button>
                )}

                {activeOrMaterializedSha && !head.active_plan_sha256 && (
                  <Button
                    type="button"
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      void act("Plano reconciliado.", async () => {
                        await api.plans.reconcile(head.change_id, {
                          spec_version: head.spec_version,
                          spec_sha256: head.spec_sha256,
                          expected_revision: head.revision,
                          plan_sha256: activeOrMaterializedSha,
                        })
                      })
                    }
                  >
                    <Check />
                    Reconciliar plano
                  </Button>
                )}

                {generation && (
                  <>
                    <Button
                      type="button"
                      size="sm"
                      disabled={busy}
                      onClick={() =>
                        void act(
                          "Passo PLAN_RUN_NEXT enfileirado (202).",
                          async () => {
                            const res = await api.plans.runNext(
                              head.change_id,
                              generation
                            )
                            onTrackJob(
                              res.job,
                              planGenerationKey(head.change_id, generation)
                            )
                          }
                        )
                      }
                    >
                      <Play />
                      {uiMode === "guided"
                        ? "Executar próximo passo"
                        : "Executar próximo passo (202)"}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void act("Plano reconciliado.", async () => {
                          await api.plans.reconcile(head.change_id, {
                            spec_version: head.spec_version,
                            spec_sha256: head.spec_sha256,
                            expected_revision: head.revision,
                            plan_sha256: head.active_plan_sha256!,
                          })
                        })
                      }
                    >
                      Reconciliar
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void act(
                          "Execução integrada F-05 consultada.",
                          async () => {
                            const res = await api.plans.getIntegrationRun(
                              head.change_id,
                              {
                                spec_version: head.spec_version,
                                spec_sha256: head.spec_sha256,
                                approval_revision: head.revision,
                              }
                            )
                            setIntegrationRun(res.integration)
                          }
                        )
                      }
                    >
                      {uiMode === "guided"
                        ? "Verificar integração"
                        : "Consultar integração F-05"}
                    </Button>
                  </>
                )}
              </div>

              {snapshot && (
                <div className="min-w-0 space-y-3">
                  <h4 className="text-sm font-semibold">
                    Tickets do DAG ({snapshot.tickets.length})
                  </h4>
                  <UntrustedNotice label="Objetivos e verificações dos tickets: conteúdo não confiável, somente para consulta." />
                  <div className="grid gap-2 sm:grid-cols-2">
                    {snapshot.tickets.map((entry) => (
                      <div
                        key={entry.ticket.id}
                        className="flex min-w-0 flex-col justify-between gap-2 rounded-lg border bg-muted/20 p-3 text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="font-semibold break-all">
                              {entry.ticket.id}
                            </p>
                            <p className="wrap-break-word text-muted-foreground">
                              {entry.ticket.objective}
                            </p>
                          </div>
                          <StateBadge value={entry.run.state} />
                        </div>
                        {entry.ticket.depends_on.length > 0 && (
                          <p className="text-[11px] wrap-break-word text-muted-foreground">
                            Depende de: {entry.ticket.depends_on.join(", ")}
                          </p>
                        )}
                        <p className="text-[11px] text-muted-foreground">
                          Tentativas: {entry.attempts.length}
                          {entry.acceptance ? " · Aceito" : ""}
                        </p>
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            onClick={() => onOpenRun(entry.run.run_id)}
                          >
                            Abrir execução
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>

                  {(integrationRun ?? snapshot.integration) && (
                    <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs">
                      <div className="min-w-0">
                        <p className="font-semibold">
                          Execução integrada
                          {uiMode === "engineering" && " F-05"}
                        </p>
                        {uiMode === "engineering" && (
                          <p className="break-all text-muted-foreground">
                            Run:{" "}
                            <code>
                              {
                                (integrationRun ?? snapshot.integration)!.run
                                  .run_id
                              }
                            </code>
                          </p>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <StateBadge
                          value={
                            (integrationRun ?? snapshot.integration)!.run.state
                          }
                        />
                        <Button
                          type="button"
                          size="xs"
                          variant="outline"
                          onClick={() =>
                            onOpenRun(
                              (integrationRun ?? snapshot.integration)!.run
                                .run_id
                            )
                          }
                        >
                          Abrir
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {!snapshot && planData && (
                <div className="min-w-0 space-y-3">
                  <h4 className="text-sm font-semibold">
                    Tickets do plano ({planData.plan.tickets.length})
                  </h4>
                  <UntrustedNotice label="Objetivos e verificações dos tickets: conteúdo não confiável, somente para consulta." />
                  <div className="grid gap-2 sm:grid-cols-2">
                    {planData.plan.tickets.map((ticket) => {
                      const modeForTicket = ticketModes[ticket.id] ?? "FAST"
                      return (
                        <div
                          key={ticket.id}
                          className="flex min-w-0 flex-col justify-between gap-2 rounded-lg border bg-muted/20 p-3 text-xs"
                        >
                          <div className="min-w-0">
                            <p className="font-semibold break-all">
                              {ticket.id}
                            </p>
                            <p className="wrap-break-word text-muted-foreground">
                              {ticket.objective}
                            </p>
                          </div>
                          {ticket.depends_on.length > 0 && (
                            <p className="text-[11px] wrap-break-word text-muted-foreground">
                              Depende de: {ticket.depends_on.join(", ")}
                            </p>
                          )}
                          {head.active_plan_sha256 && (
                            <div className="flex flex-wrap items-center gap-1.5 pt-1">
                              <select
                                aria-label={`Modo para ${ticket.id}`}
                                value={modeForTicket}
                                onChange={(e) =>
                                  setTicketModes((prev) => ({
                                    ...prev,
                                    [ticket.id]: e.target.value as
                                      "FAST" | "STANDARD" | "DEEP",
                                  }))
                                }
                                className="rounded border bg-background px-1.5 py-0.5 text-[11px]"
                              >
                                <option value="FAST">FAST</option>
                                <option value="STANDARD">STANDARD</option>
                                <option value="DEEP">DEEP</option>
                              </select>
                              <Button
                                type="button"
                                size="xs"
                                variant="secondary"
                                disabled={busy}
                                onClick={() =>
                                  void act(
                                    `Execução criada para ${ticket.id}.`,
                                    async () => {
                                      const created =
                                        await api.plans.createTicketRun(
                                          head.change_id,
                                          ticket.id,
                                          {
                                            spec_version: head.spec_version,
                                            spec_sha256: head.spec_sha256,
                                            approval_revision: head.revision,
                                            plan_sha256:
                                              head.active_plan_sha256!,
                                            mode: modeForTicket,
                                          }
                                        )
                                      onOpenRun(created.run.run_id)
                                    }
                                  )
                                }
                              >
                                Criar run ({modeForTicket})
                              </Button>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {gitStatus && head.active_plan_sha256 && (
                <div className="min-w-0 space-y-2 rounded-lg border p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="flex items-center gap-1.5 font-semibold">
                      <GitBranch className="size-3.5" aria-hidden="true" />
                      Git Local Gerenciado do Plano
                    </h4>
                    <StateBadge value={gitStatus.state} />
                  </div>
                  <p className="break-all text-muted-foreground">
                    Ref do plano:{" "}
                    <code className="break-all">{gitStatus.plan_ref}</code> ·
                    Origem:{" "}
                    <code className="break-all">
                      {gitStatus.origin_ref ?? gitStatus.head_ref ?? "—"}
                    </code>
                  </p>
                  <p className="text-muted-foreground">
                    Arquivos alterados: {gitStatus.files_changed} (+
                    {gitStatus.total_additions} / -{gitStatus.total_deletions})
                    {gitStatus.worktree_clean !== null
                      ? ` · Worktree ${gitStatus.worktree_clean ? "limpo" : "sujo"}`
                      : ""}
                  </p>
                  {gitStatus.changed_files.length > 0 && (
                    <ul className="max-h-28 space-y-0.5 overflow-x-auto overflow-y-auto rounded border bg-muted/20 p-2 font-mono text-[11px]">
                      {gitStatus.changed_files.map((file) => (
                        <li
                          key={`${file.status}-${file.path}`}
                          className="break-all"
                        >
                          <span className="font-semibold">{file.status}</span>{" "}
                          {file.path}
                          {file.additions !== null && file.deletions !== null
                            ? ` (+${file.additions}/-${file.deletions})`
                            : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      size="xs"
                      disabled={busy || gitStatus.state !== "ACTIVE"}
                      onClick={() => setGitConfirm("promote")}
                    >
                      <Check />
                      Promover branch
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="destructive"
                      disabled={busy || gitStatus.state !== "ACTIVE"}
                      onClick={() => setGitConfirm("abandon")}
                    >
                      <Trash2 />
                      Abandonar branch
                    </Button>
                  </div>
                </div>
              )}

              {uiMode === "engineering" && (snapshot || planData) && (
                <details className="rounded-lg border p-3 text-xs">
                  <summary className="cursor-pointer font-medium">
                    Snapshot bruto do plano
                  </summary>
                  <pre className="mt-2 max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                    {JSON.stringify(snapshot ?? planData, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
        </section>
      </div>

      <ModalDialog
        open={gitConfirm !== null && head !== null && gitStatus !== null}
        title={
          gitConfirm === "promote"
            ? "Confirmar promoção da branch do plano"
            : "Confirmar abandono da branch do plano"
        }
        onClose={() => {
          if (!busy) setGitConfirm(null)
        }}
      >
        {gitConfirm && head && gitStatus && head.active_plan_sha256 && (
          <div className="space-y-4 text-xs">
            <p className="break-all">
              {gitConfirm === "promote"
                ? "Deseja promover as alterações da branch "
                : "Deseja abandonar permanentemente a branch "}
              <code>{gitStatus.plan_ref}</code>
              {gitStatus.origin_ref ? (
                <>
                  {" "}
                  (origem: <code>{gitStatus.origin_ref}</code>)
                </>
              ) : null}
              ?
            </p>
            {gitStatus.worktree_clean === false && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-900 dark:text-amber-200"
              >
                <AlertTriangle
                  className="mt-0.5 size-4 shrink-0"
                  aria-hidden="true"
                />
                <span>
                  Atenção: o worktree local apresenta alterações não commitadas
                  (<code>worktree_clean = false</code>). Verifique o estado do
                  repositório antes de continuar.
                </span>
              </div>
            )}
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => setGitConfirm(null)}
              >
                Cancelar
              </Button>
              <Button
                type="button"
                variant={gitConfirm === "abandon" ? "destructive" : "default"}
                disabled={busy}
                onClick={() => {
                  const action = gitConfirm
                  const targetHead = head
                  const activeSha = head.active_plan_sha256!
                  setGitConfirm(null)
                  void act(
                    action === "promote"
                      ? "Branch do plano promovida."
                      : "Branch do plano abandonada.",
                    async () => {
                      const payload = {
                        spec_version: targetHead.spec_version,
                        spec_sha256: targetHead.spec_sha256,
                        approval_revision: targetHead.revision,
                        plan_sha256: activeSha,
                      }
                      if (action === "promote") {
                        await api.plans.promoteGit(
                          targetHead.change_id,
                          payload
                        )
                      } else {
                        await api.plans.abandonGit(
                          targetHead.change_id,
                          payload
                        )
                      }
                    }
                  )
                }}
              >
                {gitConfirm === "promote"
                  ? "Confirmar promoção"
                  : "Confirmar abandono"}
              </Button>
            </div>
          </div>
        )}
      </ModalDialog>

      <ModalDialog
        open={uiMode === "engineering" && approveOpen}
        title="Aprovar Entrada de Plano"
        onClose={() => setApproveOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Entrada de plano aprovada.", async () => {
              let parsedTasks: unknown
              let parsedTaskDetails: unknown
              try {
                parsedTasks = JSON.parse(approveJson.tasks)
                parsedTaskDetails = JSON.parse(approveJson.task_details)
              } catch {
                throw new ApiError(
                  400,
                  {},
                  "JSON inválido nos campos tasks ou task_details.",
                  "INVALID_JSON"
                )
              }
              if (!record(parsedTasks) || !record(parsedTaskDetails)) {
                throw new ApiError(
                  400,
                  {},
                  "JSON inválido nos campos tasks ou task_details (esperado objeto JSON).",
                  "INVALID_JSON"
                )
              }
              const res = await api.plans.approveInput({
                session_id: approveJson.session_id.trim(),
                tasks: parsedTasks as Record<string, string[]>,
                task_details: parsedTaskDetails,
              })
              setApproveOpen(false)
              selectPlan(res.head.change_id)
            })
          }}
        >
          <label className="grid gap-1">
            Session ID (Descoberta SPEC_READY)
            <input
              required
              value={approveJson.session_id}
              onChange={(e) =>
                setApproveJson({ ...approveJson, session_id: e.target.value })
              }
              placeholder="UUID da sessão"
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <label className="grid gap-1">
            tasks (JSON object: tarefa → critérios)
            <textarea
              rows={2}
              value={approveJson.tasks}
              onChange={(e) =>
                setApproveJson({ ...approveJson, tasks: e.target.value })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono"
            />
          </label>
          <label className="grid gap-1">
            task_details (JSON object)
            <textarea
              rows={4}
              value={approveJson.task_details}
              onChange={(e) =>
                setApproveJson({ ...approveJson, task_details: e.target.value })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setApproveOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={busy}>
              Aprovar entrada
            </Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
