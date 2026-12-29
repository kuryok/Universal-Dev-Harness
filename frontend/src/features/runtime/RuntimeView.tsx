import { useCallback, useEffect, useRef, useState } from "react"
import {
  Activity,
  Cpu,
  Plus,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type {
  AdaptersResponse,
  DoctorResponse,
  JobEventRecord,
  JobRecord,
  ProviderRecord,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ExplanationFields,
  ModalDialog,
  ReadError,
  StateBadge,
  UntrustedNotice,
} from "@/components/udh/shared"
import { ProviderSettings } from "@/features/runtime/ProviderSettings"

const RUN_SCOPED_JOB_KINDS = new Set([
  "VERIFY_RUN",
  "SMOKE_RUN",
  "PREVIEW_START",
])

const JOB_PAYLOAD_TEMPLATES: Record<string, string> = {
  DOCTOR_CONFORMANCE: '{"adapter":"all","include_db":true}',
  VERIFY_RUN: "{}",
  SMOKE_RUN: "{}",
  PREVIEW_START: '{"embed_mode":"tab"}',
  DISCOVERY_ROUND: '{"session_id":"","expected_revision":0}',
  DISCOVERY_DRAFT: '{"session_id":"","expected_revision":1}',
  DISCOVERY_HANDOFF: '{"session_id":"","expected_revision":2}',
}

export function RuntimeView({
  api,
  uiMode = "engineering",
  jobs,
  events,
  pollError = null,
  trackerNotice = null,
  onTrackJob,
  onRefreshJobs,
  onCancelJob,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode?: "guided" | "engineering"
  jobs: JobRecord[]
  events: JobEventRecord[]
  pollError?: ApiError | null
  trackerNotice?: string | null
  onTrackJob: (job: JobRecord) => void
  onRefreshJobs: () => Promise<void>
  onCancelJob: (jobId: string) => Promise<void>
  settledTick?: number
}) {
  const [doctor, setDoctor] = useState<DoctorResponse | null>(null)
  const [preferredAdapter, setPreferredAdapter] = useState<
    "" | "pi" | "opencode"
  >("")
  const [adapters, setAdapters] = useState<AdaptersResponse | null>(null)
  const [providers, setProviders] = useState<ProviderRecord[]>([])
  const [vaultStatus, setVaultStatus] = useState<string>("")
  const [inspectedJob, setInspectedJob] = useState<JobRecord | null>(null)
  const [createJobOpen, setCreateJobOpen] = useState(false)
  const [cancelTarget, setCancelTarget] = useState<JobRecord | null>(null)
  const [jobForm, setJobForm] = useState({
    kind: "DOCTOR_CONFORMANCE",
    run_id: "",
    payload_json: '{"adapter":"all","include_db":true}',
  })
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const loadAll = useCallback(
    async (signal?: AbortSignal) => {
      setError(null)
      const [docRes, adRes, provRes] = await Promise.allSettled([
        api.core.doctor({ includeDb: true, includeProviders: true }, signal),
        api.core.adapters(preferredAdapter || undefined, signal),
        api.core.listProviders(signal),
      ])
      if (signal?.aborted) return

      let firstErr: ApiError | null = null
      const captureErr = (reason: unknown) => {
        if (reason instanceof ApiError && reason.isAbort) return
        if (!firstErr) {
          firstErr = reason instanceof ApiError ? reason : new ApiError(null)
        }
      }

      if (docRes.status === "fulfilled") setDoctor(docRes.value)
      else captureErr(docRes.reason)

      if (adRes.status === "fulfilled") setAdapters(adRes.value)
      else captureErr(adRes.reason)

      if (provRes.status === "fulfilled") {
        setProviders(provRes.value.providers)
        setVaultStatus(provRes.value.vault_status)
      } else {
        captureErr(provRes.reason)
      }

      if (firstErr) setError(firstErr)
      await onRefreshJobs()
    },
    [api, onRefreshJobs, preferredAdapter]
  )

  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([
      api.core.doctor(
        { includeDb: true, includeProviders: true },
        controller.signal
      ),
      api.core.adapters(preferredAdapter || undefined, controller.signal),
      api.core.listProviders(controller.signal),
    ]).then(([docRes, adRes, provRes]) => {
      if (controller.signal.aborted) return
      let firstErr: ApiError | null = null
      const captureErr = (reason: unknown) => {
        if (reason instanceof ApiError && reason.isAbort) return
        if (!firstErr) {
          firstErr = reason instanceof ApiError ? reason : new ApiError(null)
        }
      }
      if (docRes.status === "fulfilled") setDoctor(docRes.value)
      else captureErr(docRes.reason)
      if (adRes.status === "fulfilled") setAdapters(adRes.value)
      else captureErr(adRes.reason)
      if (provRes.status === "fulfilled") {
        setProviders(provRes.value.providers)
        setVaultStatus(provRes.value.vault_status)
      } else {
        captureErr(provRes.reason)
      }
      setError(firstErr)
    })
    void onRefreshJobs()
    return () => {
      controller.abort()
    }
  }, [api, onRefreshJobs, preferredAdapter, settledTick])

  async function act(msg: string, fn: () => Promise<void>) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(msg)
      await loadAll()
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  async function runRead(msg: string, fn: () => Promise<void>) {
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(msg)
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    }
  }

  const selectedAdapterName =
    typeof adapters?.selected_adapter === "string"
      ? adapters.selected_adapter
      : (adapters?.selected_adapter?.selected_adapter ?? null)
  const selectedAdapterReason =
    adapters?.selected_adapter && typeof adapters.selected_adapter === "object"
      ? adapters.selected_adapter.reason_code
      : null

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold">
            Ambiente, Provedores &amp; Jobs
          </h2>
          <p className="text-xs text-muted-foreground">
            {uiMode === "guided"
              ? "Verificação do ambiente local, provedores no cofre e acompanhamento de tarefas em segundo plano."
              : "Diagnóstico detalhado, conformance de adaptadores, cofre seguro de credenciais e fila assíncrona 202."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void loadAll()}
          >
            <RefreshCw />
            Atualizar
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={busy}
            onClick={() =>
              void act(
                uiMode === "guided"
                  ? "Verificação do ambiente enfileirada."
                  : "Conformance enfileirado (202).",
                async () => {
                  const res = await api.core.runConformance({ adapter: "all" })
                  onTrackJob(res.job)
                }
              )
            }
          >
            <ShieldCheck />
            {uiMode === "guided"
              ? "Verificar ambiente"
              : "Rodar Conformance (202)"}
          </Button>
        </div>
      </div>

      {statusMsg && (
        <div
          role="status"
          className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}
      {trackerNotice && (
        <div
          role="alert"
          className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200"
        >
          {trackerNotice}
        </div>
      )}
      {pollError && (
        <ReadError error={pollError} onRetry={() => void onRefreshJobs()} />
      )}
      {error && <ReadError error={error} onRetry={() => void loadAll()} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold">
              <Cpu className="size-4" aria-hidden="true" />
              Doctor &amp; Adaptadores
            </h3>
            {doctor && <StateBadge value={doctor.raw.overall_status} />}
          </div>
          {doctor?.raw.checks.map((c) => (
            <div
              key={c.id}
              className="flex items-start justify-between gap-2 rounded-lg border p-2.5"
            >
              <div className="min-w-0">
                <p className="font-medium wrap-break-word">{c.id}</p>
                <p className="wrap-break-word text-muted-foreground">
                  {c.message ?? c.summary ?? c.reason_code ?? ""}
                </p>
                {c.next_action && (
                  <p className="text-[11px] wrap-break-word text-muted-foreground">
                    Próxima ação: {c.next_action}
                  </p>
                )}
              </div>
              <StateBadge value={c.status} />
            </div>
          ))}
          {adapters && (
            <div className="space-y-2 border-t pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="min-w-0 font-semibold wrap-break-word">
                  Adaptador selecionado:{" "}
                  <code>{selectedAdapterName ?? "nenhum"}</code>
                  {selectedAdapterReason ? (
                    <span className="ml-2 font-normal text-muted-foreground">
                      ({selectedAdapterReason})
                    </span>
                  ) : null}
                </p>
                <label className="flex items-center gap-1.5 text-[11px]">
                  Preferência:
                  <select
                    aria-label="Adaptador preferido"
                    value={preferredAdapter}
                    onChange={(e) =>
                      setPreferredAdapter(
                        e.target.value as "" | "pi" | "opencode"
                      )
                    }
                    className="rounded border bg-background px-1.5 py-1 text-xs"
                  >
                    <option value="">Padrão canônico</option>
                    <option value="pi">pi</option>
                    <option value="opencode">opencode</option>
                  </select>
                </label>
              </div>
              {adapters.selection_error && (
                <p className="text-[11px] wrap-break-word text-destructive">
                  {adapters.selection_error.message}
                </p>
              )}
              <div className="grid gap-2 sm:grid-cols-2">
                {adapters.adapters.map((a) => (
                  <div key={a.adapter} className="min-w-0 rounded border p-2">
                    <div className="flex items-center justify-between gap-2">
                      <strong>{a.adapter}</strong>
                      <StateBadge
                        value={a.conformant ? "READY" : "NOT_READY"}
                        label={a.conformant ? "Conformant" : "Pendente"}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        <ProviderSettings
          api={api}
          providers={providers}
          vaultStatus={vaultStatus}
          onProvidersUpdated={setProviders}
          onRefresh={() => loadAll()}
        />
      </div>

      <section className="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <Activity className="size-4" aria-hidden="true" />
            {uiMode === "guided"
              ? `Tarefas em andamento e histórico (${jobs.length})`
              : `Jobs Assíncronos (${jobs.length}) & Eventos (${events.length})`}
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            {uiMode === "engineering" && (
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={busy}
                onClick={() => setCreateJobOpen(true)}
              >
                <Plus />
                Enfileirar job
              </Button>
            )}
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() => void onRefreshJobs()}
            >
              Atualizar fila
            </Button>
          </div>
        </div>

        {jobs.length === 0 ? (
          <p className="text-muted-foreground">
            Nenhum job enfileirado nesta sessão do Core.
          </p>
        ) : (
          <div className="grid gap-2 md:grid-cols-2">
            {jobs.map((job) => (
              <div
                key={job.job_id}
                className="min-w-0 space-y-1 rounded-lg border p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold wrap-break-word">
                    {job.kind}
                  </span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StateBadge value={job.status} />
                    {uiMode === "engineering" && (
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        onClick={() =>
                          void runRead(
                            "Detalhes do job carregados.",
                            async () => {
                              const res = await api.jobs.getJob(job.job_id)
                              setInspectedJob(res.job)
                            }
                          )
                        }
                      >
                        Inspecionar
                      </Button>
                    )}
                    {(job.status === "QUEUED" || job.status === "RUNNING") && (
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => setCancelTarget(job)}
                      >
                        <XCircle />
                        Cancelar
                      </Button>
                    )}
                  </div>
                </div>
                <p className="text-[11px] wrap-break-word text-muted-foreground">
                  {uiMode === "engineering" && (
                    <>
                      ID: <code>{job.job_id.slice(0, 8)}</code> ·{" "}
                    </>
                  )}
                  {job.created_at}
                </p>
                {job.error?.explanation && (
                  <ExplanationFields explanation={job.error.explanation} />
                )}
                {uiMode === "engineering" &&
                  job.status === "SUCCEEDED" &&
                  job.result != null && (
                    <details className="pt-1">
                      <summary className="cursor-pointer text-[11px] font-medium">
                        Resultado
                      </summary>
                      <UntrustedNotice label="Resultado da tarefa: conteúdo não confiável, somente para consulta." />
                      <pre className="mt-1 max-h-32 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2 text-[11px]">
                        {JSON.stringify(job.result, null, 2)}
                      </pre>
                    </details>
                  )}
              </div>
            ))}
          </div>
        )}

        {uiMode === "engineering" && inspectedJob && (
          <div className="min-w-0 rounded-lg border bg-muted/20 p-3 text-xs">
            <p className="mb-1 font-semibold break-all">
              Job inspecionado: <code>{inspectedJob.job_id}</code>
            </p>
            <UntrustedNotice label="Dados da tarefa: conteúdo não confiável, somente para consulta." />
            <pre className="max-h-48 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
              {JSON.stringify(inspectedJob, null, 2)}
            </pre>
          </div>
        )}

        {uiMode === "engineering" && events.length > 0 && (
          <details className="rounded-lg border p-2.5">
            <summary className="cursor-pointer font-medium">
              Feed incremental de eventos ({events.length})
            </summary>
            <div className="mt-2 max-h-48 space-y-1 overflow-auto">
              {events.map((ev) => (
                <div
                  key={ev.seq}
                  className="flex flex-wrap items-center justify-between gap-2 border-b py-1 text-[11px]"
                >
                  <span className="min-w-0 wrap-break-word">
                    #{ev.seq} · {ev.job_kind} · {ev.job_status} ({ev.event_type}
                    ){ev.summary ? ` — ${ev.summary}` : ""}
                  </span>
                  <span className="shrink-0 text-muted-foreground">
                    {ev.created_at}
                  </span>
                </div>
              ))}
            </div>
          </details>
        )}
      </section>

      <ModalDialog
        open={cancelTarget !== null}
        title="Confirmar cancelamento de job"
        onClose={() => {
          if (!busy) setCancelTarget(null)
        }}
      >
        {cancelTarget && (
          <div className="space-y-4 text-xs">
            <p>
              Deseja solicitar o cancelamento desta tarefa
              {uiMode === "engineering" && (
                <>
                  {" "}
                  — <strong>{cancelTarget.kind}</strong> (
                  <code>{cancelTarget.job_id.slice(0, 8)}</code>)
                </>
              )}
              ?
            </p>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => setCancelTarget(null)}
              >
                Voltar
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={busy}
                onClick={() => {
                  const target = cancelTarget
                  setCancelTarget(null)
                  void act("Cancelamento de job solicitado.", async () => {
                    await onCancelJob(target.job_id)
                  })
                }}
              >
                Confirmar cancelamento
              </Button>
            </div>
          </div>
        )}
      </ModalDialog>

      <ModalDialog
        open={uiMode === "engineering" && createJobOpen}
        title="Enfileirar Job Assíncrono (POST /api/jobs)"
        onClose={() => setCreateJobOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Job enfileirado (202).", async () => {
              let payload: Record<string, unknown> = {}
              if (jobForm.payload_json.trim()) {
                try {
                  const parsed: unknown = JSON.parse(jobForm.payload_json)
                  if (
                    typeof parsed !== "object" ||
                    parsed === null ||
                    Array.isArray(parsed)
                  ) {
                    throw new Error("payload must be object")
                  }
                  payload = parsed as Record<string, unknown>
                } catch {
                  throw new ApiError(
                    400,
                    {},
                    "Payload JSON inválido (esperado objeto JSON).",
                    "INVALID_JSON"
                  )
                }
              }
              const needsRunId = RUN_SCOPED_JOB_KINDS.has(jobForm.kind)
              const cleanRunId = jobForm.run_id.trim()
              if (needsRunId && !cleanRunId) {
                throw new ApiError(
                  null,
                  {},
                  "Informe o Run ID (UUID) para este tipo de job."
                )
              }
              const res = await api.jobs.createJob({
                kind: jobForm.kind,
                ...(needsRunId ? { run_id: cleanRunId } : {}),
                payload,
              })
              onTrackJob(res.job)
              setCreateJobOpen(false)
              setJobForm({
                kind: "DOCTOR_CONFORMANCE",
                run_id: "",
                payload_json: JOB_PAYLOAD_TEMPLATES.DOCTOR_CONFORMANCE,
              })
            })
          }}
        >
          <label className="grid gap-1">
            Tipo de job (kind)
            <select
              value={jobForm.kind}
              onChange={(e) => {
                const nextKind = e.target.value
                setJobForm({
                  kind: nextKind,
                  run_id: RUN_SCOPED_JOB_KINDS.has(nextKind)
                    ? jobForm.run_id
                    : "",
                  payload_json: JOB_PAYLOAD_TEMPLATES[nextKind] ?? "{}",
                })
              }}
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            >
              <option value="DOCTOR_CONFORMANCE">DOCTOR_CONFORMANCE</option>
              <option value="VERIFY_RUN">VERIFY_RUN</option>
              <option value="SMOKE_RUN">SMOKE_RUN</option>
              <option value="PREVIEW_START">PREVIEW_START</option>
              <option value="DISCOVERY_ROUND">DISCOVERY_ROUND</option>
              <option value="DISCOVERY_DRAFT">DISCOVERY_DRAFT</option>
              <option value="DISCOVERY_HANDOFF">DISCOVERY_HANDOFF</option>
            </select>
          </label>
          {RUN_SCOPED_JOB_KINDS.has(jobForm.kind) && (
            <label className="grid gap-1">
              Run ID (UUID)
              <input
                required
                value={jobForm.run_id}
                onChange={(e) =>
                  setJobForm({ ...jobForm, run_id: e.target.value })
                }
                placeholder="UUID da execução"
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
          )}
          <label className="grid gap-1">
            Payload (JSON object)
            <textarea
              rows={3}
              value={jobForm.payload_json}
              onChange={(e) =>
                setJobForm({ ...jobForm, payload_json: e.target.value })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateJobOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={busy}>
              Enfileirar (202)
            </Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
