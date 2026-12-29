import { useCallback, useEffect, useState } from "react"
import {
  ArrowLeft,
  Check,
  GitBranch,
  Layers,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type {
  JobRecord,
  PlanGitStatus,
  PlanHead,
  PlanSnapshot,
  TicketPlan,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import { ModalDialog, ReadError, StateBadge } from "@/components/udh/shared"

export function PlansView({
  api,
  uiMode,
  onTrackJob,
  onOpenRun,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode: "guided" | "engineering"
  onTrackJob: (job: JobRecord) => void
  onOpenRun: (runId: string) => void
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
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [approveOpen, setApproveOpen] = useState(false)
  const [ticketMode, setTicketMode] = useState<"FAST" | "STANDARD" | "DEEP">(
    "FAST"
  )
  const [approveJson, setApproveJson] = useState({
    session_id: "",
    tasks: '{"T1": ["C1"]}',
    task_details:
      '{"T1": {"mode": "direct", "depends_on": [], "objective": "Implementação inicial", "checks": ["Validar entrega"]}}',
  })

  const loadPlans = useCallback(
    async (cursor?: string) => {
      setLoading(true)
      setError(null)
      try {
        const res = await api.plans.listPlans({
          limit: 30,
          ...(cursor ? { after_change_id: cursor } : {}),
        })
        setPlans((prev) => (cursor ? [...prev, ...res.plans] : res.plans))
        setNextCursor(res.next_after_change_id ?? null)
      } catch (err) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      } finally {
        setLoading(false)
      }
    },
    [api]
  )

  const fetchPlanDetail = useCallback(
    async (changeId: string) => {
      const headRes = await api.plans.getHead(changeId)
      const h = headRes.head
      const ref = {
        spec_version: h.spec_version,
        spec_sha256: h.spec_sha256,
      }
      const planRes = await api.plans.getPlan(changeId, ref).catch(() => null)
      let snapRes: { snapshot: PlanSnapshot } | null = null
      let gitRes: { git_status: PlanGitStatus } | null = null
      let integRes: { integration: PlanSnapshot["integration"] } | null = null
      if (h.active_plan_sha256) {
        const gen = {
          ...ref,
          approval_revision: h.revision,
          plan_sha256: h.active_plan_sha256,
        }
        const [s, g, integ] = await Promise.allSettled([
          api.plans.getSnapshot(changeId, gen),
          api.plans.getGitStatus(changeId, gen),
          api.plans.getIntegrationRun(changeId, {
            ...ref,
            approval_revision: h.revision,
          }),
        ])
        if (s.status === "fulfilled") snapRes = s.value
        if (g.status === "fulfilled") gitRes = g.value
        if (integ.status === "fulfilled") integRes = integ.value
      }
      return {
        head: h,
        planData: planRes,
        snapshot: snapRes?.snapshot ?? null,
        integrationRun:
          integRes?.integration ?? snapRes?.snapshot.integration ?? null,
        gitStatus: gitRes?.git_status ?? null,
      }
    },
    [api]
  )

  const loadPlanDetail = useCallback(
    async (changeId: string) => {
      setError(null)
      try {
        const detail = await fetchPlanDetail(changeId)
        setHead(detail.head)
        setPlanData(detail.planData)
        setSnapshot(detail.snapshot)
        setIntegrationRun(detail.integrationRun)
        setGitStatus(detail.gitStatus)
      } catch (err) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    },
    [fetchPlanDetail]
  )

  useEffect(() => {
    let active = true
    void api.plans.listPlans({ limit: 30 }).then(
      (res) => {
        if (active) {
          setPlans(res.plans)
          setNextCursor(res.next_after_change_id ?? null)
          setLoading(false)
        }
      },
      (err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err : new ApiError(null))
          setLoading(false)
        }
      }
    )
    return () => {
      active = false
    }
  }, [api, settledTick])

  useEffect(() => {
    if (!selectedChange) return
    let active = true
    void fetchPlanDetail(selectedChange).then(
      (detail) => {
        if (!active) return
        setHead(detail.head)
        setPlanData(detail.planData)
        setSnapshot(detail.snapshot)
        setIntegrationRun(detail.integrationRun)
        setGitStatus(detail.gitStatus)
      },
      (err: unknown) => {
        if (active) setError(err instanceof ApiError ? err : new ApiError(null))
      }
    )
    return () => {
      active = false
    }
  }, [fetchPlanDetail, selectedChange, settledTick])

  async function act(msg: string, fn: () => Promise<void>) {
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(msg)
      await loadPlans()
      if (selectedChange) await loadPlanDetail(selectedChange)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }

  const activeOrMaterializedSha =
    head?.active_plan_sha256 ?? planData?.plan_sha256 ?? null

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div>
          <h2 className="text-lg font-semibold">
            Planos, Tickets &amp; Orquestração
          </h2>
          <p className="text-xs text-muted-foreground">
            Materialização de planos, grafo de tickets, execução assistida F-05
            e branch local gerenciada.
          </p>
        </div>
        <Button type="button" size="sm" onClick={() => setApproveOpen(true)}>
          <Check />
          Aprovar entrada de plano
        </Button>
      </div>

      {statusMsg && (
        <div
          role="status"
          className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}
      {error && <ReadError error={error} onRetry={() => void loadPlans()} />}

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          className={`rounded-xl border bg-card p-4 lg:col-span-4 ${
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
                  onClick={() => setSelectedChange(p.change_id)}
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
              onClick={() => void loadPlans(nextCursor)}
            >
              Carregar mais
            </Button>
          )}
        </section>

        <section
          className={`rounded-xl border bg-card p-4 lg:col-span-8 ${
            selectedChange ? "block" : "hidden lg:block"
          }`}
        >
          {selectedChange && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="mb-2 lg:hidden"
              onClick={() => setSelectedChange(null)}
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
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b pb-3">
                <div>
                  <h3 className="text-base font-semibold">{head.change_id}</h3>
                  <p className="text-xs text-muted-foreground">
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
                  onClick={() => void loadPlanDetail(head.change_id)}
                >
                  <RefreshCw className="size-3.5" />
                </Button>
              </div>

              <div className="flex flex-wrap gap-2">
                {!planData && !head.active_plan_sha256 && (
                  <Button
                    type="button"
                    size="sm"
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

                {head.active_plan_sha256 && (
                  <>
                    <Button
                      type="button"
                      size="sm"
                      onClick={() =>
                        void act(
                          "Passo PLAN_RUN_NEXT enfileirado (202).",
                          async () => {
                            const res = await api.plans.runNext(
                              head.change_id,
                              {
                                spec_version: head.spec_version,
                                spec_sha256: head.spec_sha256,
                                approval_revision: head.revision,
                                plan_sha256: head.active_plan_sha256!,
                              }
                            )
                            onTrackJob(res.job)
                          }
                        )
                      }
                    >
                      <Play />
                      Executar próximo passo (202)
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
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
                      Consultar integração F-05
                    </Button>
                  </>
                )}
              </div>

              {snapshot && (
                <div className="space-y-3">
                  <h4 className="text-sm font-semibold">
                    Tickets do DAG ({snapshot.tickets.length})
                  </h4>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {snapshot.tickets.map((entry) => (
                      <div
                        key={entry.ticket.id}
                        className="flex flex-col justify-between gap-2 rounded-lg border bg-muted/20 p-3 text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <p className="font-semibold">{entry.ticket.id}</p>
                            <p className="text-muted-foreground">
                              {entry.ticket.objective}
                            </p>
                          </div>
                          <StateBadge value={entry.run.state} />
                        </div>
                        {entry.ticket.depends_on.length > 0 && (
                          <p className="text-[11px] text-muted-foreground">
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
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs">
                      <div>
                        <p className="font-semibold">Execução Integrada F-05</p>
                        <p className="text-muted-foreground">
                          Run:{" "}
                          <code>
                            {
                              (integrationRun ?? snapshot.integration)!.run
                                .run_id
                            }
                          </code>
                        </p>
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
                <div className="space-y-3">
                  <h4 className="text-sm font-semibold">
                    Tickets do plano ({planData.plan.tickets.length})
                  </h4>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {planData.plan.tickets.map((ticket) => (
                      <div
                        key={ticket.id}
                        className="flex flex-col justify-between gap-2 rounded-lg border bg-muted/20 p-3 text-xs"
                      >
                        <div>
                          <p className="font-semibold">{ticket.id}</p>
                          <p className="text-muted-foreground">
                            {ticket.objective}
                          </p>
                        </div>
                        {ticket.depends_on.length > 0 && (
                          <p className="text-[11px] text-muted-foreground">
                            Depende de: {ticket.depends_on.join(", ")}
                          </p>
                        )}
                        {head.active_plan_sha256 && (
                          <div className="flex flex-wrap items-center gap-1.5 pt-1">
                            <select
                              aria-label={`Modo para ${ticket.id}`}
                              value={ticketMode}
                              onChange={(e) =>
                                setTicketMode(
                                  e.target.value as "FAST" | "STANDARD" | "DEEP"
                                )
                              }
                              className="rounded border px-1.5 py-0.5 text-[11px]"
                            >
                              <option value="FAST">FAST</option>
                              <option value="STANDARD">STANDARD</option>
                              <option value="DEEP">DEEP</option>
                            </select>
                            <Button
                              type="button"
                              size="xs"
                              variant="secondary"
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
                                          plan_sha256: head.active_plan_sha256!,
                                          mode: ticketMode,
                                        }
                                      )
                                    onOpenRun(created.run.run_id)
                                  }
                                )
                              }
                            >
                              Criar run ({ticketMode})
                            </Button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {gitStatus && head.active_plan_sha256 && (
                <div className="space-y-2 rounded-lg border p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="flex items-center gap-1.5 font-semibold">
                      <GitBranch className="size-3.5" />
                      Git Local Gerenciado do Plano
                    </h4>
                    <StateBadge value={gitStatus.state} />
                  </div>
                  <p className="text-muted-foreground">
                    Ref do plano: <code>{gitStatus.plan_ref}</code> · Origem:{" "}
                    <code>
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
                    <ul className="max-h-28 space-y-0.5 overflow-auto rounded border bg-muted/20 p-2 font-mono text-[11px]">
                      {gitStatus.changed_files.map((file) => (
                        <li key={`${file.status}-${file.path}`}>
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
                      disabled={gitStatus.state !== "ACTIVE"}
                      onClick={() =>
                        void act("Branch do plano promovida.", async () => {
                          await api.plans.promoteGit(head.change_id, {
                            spec_version: head.spec_version,
                            spec_sha256: head.spec_sha256,
                            approval_revision: head.revision,
                            plan_sha256: head.active_plan_sha256!,
                          })
                        })
                      }
                    >
                      <Check />
                      Promover branch
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="destructive"
                      disabled={gitStatus.state !== "ACTIVE"}
                      onClick={() =>
                        void act("Branch do plano abandonada.", async () => {
                          await api.plans.abandonGit(head.change_id, {
                            spec_version: head.spec_version,
                            spec_sha256: head.spec_sha256,
                            approval_revision: head.revision,
                            plan_sha256: head.active_plan_sha256!,
                          })
                        })
                      }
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
                  <pre className="mt-2 max-h-56 overflow-auto rounded bg-muted/40 p-2">
                    {JSON.stringify(snapshot ?? planData, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
        </section>
      </div>

      <ModalDialog
        open={approveOpen}
        title="Aprovar Entrada de Plano"
        onClose={() => setApproveOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Entrada de plano aprovada.", async () => {
              let parsedTasks: Record<string, string[]>
              let parsedTaskDetails: Record<string, unknown>
              try {
                parsedTasks = JSON.parse(approveJson.tasks) as Record<
                  string,
                  string[]
                >
                parsedTaskDetails = JSON.parse(
                  approveJson.task_details
                ) as Record<string, unknown>
              } catch {
                throw new ApiError(
                  400,
                  {},
                  "JSON inválido nos campos tasks ou task_details.",
                  "INVALID_JSON"
                )
              }
              const res = await api.plans.approveInput({
                session_id: approveJson.session_id.trim(),
                tasks: parsedTasks,
                task_details: parsedTaskDetails,
              })
              setApproveOpen(false)
              setSelectedChange(res.head.change_id)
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border p-2 font-mono"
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
              className="rounded border p-2 font-mono"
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
            <Button type="submit">Aprovar entrada</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
