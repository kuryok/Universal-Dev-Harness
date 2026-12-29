import { useCallback, useEffect, useState } from "react"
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
} from "@/components/udh/shared"
import { ProviderSettings } from "@/features/runtime/ProviderSettings"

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
  jobs,
  events,
  onTrackJob,
  onRefreshJobs,
  onCancelJob,
  settledTick = 0,
}: {
  api: UdhApi
  jobs: JobRecord[]
  events: JobEventRecord[]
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
  const [jobForm, setJobForm] = useState({
    kind: "DOCTOR_CONFORMANCE",
    run_id: "",
    payload_json: '{"adapter":"all","include_db":true}',
  })
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const loadAll = useCallback(async () => {
    setError(null)
    const [docRes, adRes, provRes] = await Promise.allSettled([
      api.core.doctor({ includeDb: true, includeProviders: true }),
      api.core.adapters(preferredAdapter || undefined),
      api.core.listProviders(),
    ])
    if (docRes.status === "fulfilled") setDoctor(docRes.value)
    else if (docRes.reason instanceof ApiError) setError(docRes.reason)
    if (adRes.status === "fulfilled") setAdapters(adRes.value)
    if (provRes.status === "fulfilled") {
      setProviders(provRes.value.providers)
      setVaultStatus(provRes.value.vault_status)
    } else if (
      provRes.reason instanceof ApiError &&
      docRes.status === "fulfilled"
    ) {
      setError(provRes.reason)
    }
    await onRefreshJobs()
  }, [api, onRefreshJobs, preferredAdapter])

  useEffect(() => {
    let active = true
    void Promise.allSettled([
      api.core.doctor({ includeDb: true, includeProviders: true }),
      api.core.adapters(preferredAdapter || undefined),
      api.core.listProviders(),
    ]).then(([docRes, adRes, provRes]) => {
      if (!active) return
      if (docRes.status === "fulfilled") setDoctor(docRes.value)
      else if (docRes.reason instanceof ApiError) setError(docRes.reason)
      if (adRes.status === "fulfilled") setAdapters(adRes.value)
      if (provRes.status === "fulfilled") {
        setProviders(provRes.value.providers)
        setVaultStatus(provRes.value.vault_status)
      } else if (
        provRes.reason instanceof ApiError &&
        docRes.status === "fulfilled"
      ) {
        setError(provRes.reason)
      }
    })
    void onRefreshJobs()
    return () => {
      active = false
    }
  }, [api, onRefreshJobs, preferredAdapter, settledTick])

  async function act(msg: string, fn: () => Promise<void>) {
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(msg)
      await loadAll()
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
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
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div>
          <h2 className="text-lg font-semibold">
            Ambiente, Provedores &amp; Jobs
          </h2>
          <p className="text-xs text-muted-foreground">
            Diagnóstico detalhado, conformance de adaptadores, cofre seguro de
            credenciais e fila assíncrona 202.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void loadAll()}
          >
            <RefreshCw />
            Atualizar
          </Button>
          <Button
            type="button"
            size="sm"
            onClick={() =>
              void act("Conformance enfileirado (202).", async () => {
                const res = await api.core.runConformance({ adapter: "all" })
                onTrackJob(res.job)
              })
            }
          >
            <ShieldCheck />
            Rodar Conformance (202)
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
      {error && <ReadError error={error} onRetry={() => void loadAll()} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="space-y-3 rounded-xl border bg-card p-4 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold">
              <Cpu className="size-4" />
              Doctor &amp; Adaptadores
            </h3>
            {doctor && <StateBadge value={doctor.raw.overall_status} />}
          </div>
          {doctor?.raw.checks.map((c) => (
            <div
              key={c.id}
              className="flex items-start justify-between gap-2 rounded-lg border p-2.5"
            >
              <div>
                <p className="font-medium">{c.id}</p>
                <p className="text-muted-foreground">
                  {c.message ?? c.summary ?? c.reason_code ?? ""}
                </p>
                {c.next_action && (
                  <p className="text-[11px] text-muted-foreground">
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
                <p className="font-semibold">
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
                  >
                    <option value="">Padrão canônico</option>
                    <option value="pi">pi</option>
                    <option value="opencode">opencode</option>
                  </select>
                </label>
              </div>
              {adapters.selection_error && (
                <p className="text-[11px] text-destructive">
                  {adapters.selection_error.message}
                </p>
              )}
              <div className="grid gap-2 sm:grid-cols-2">
                {adapters.adapters.map((a) => (
                  <div key={a.adapter} className="rounded border p-2">
                    <div className="flex items-center justify-between">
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
          onRefresh={loadAll}
        />
      </div>

      <section className="space-y-3 rounded-xl border bg-card p-4 text-xs">
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            <Activity className="size-4" />
            Jobs Assíncronos ({jobs.length}) &amp; Eventos ({events.length})
          </h3>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="xs"
              variant="outline"
              onClick={() => setCreateJobOpen(true)}
            >
              <Plus />
              Enfileirar job
            </Button>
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
              <div key={job.job_id} className="space-y-1 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">{job.kind}</span>
                  <div className="flex items-center gap-1.5">
                    <StateBadge value={job.status} />
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void act("Detalhes do job carregados.", async () => {
                          const res = await api.jobs.getJob(job.job_id)
                          setInspectedJob(res.job)
                        })
                      }
                    >
                      Inspecionar
                    </Button>
                    {(job.status === "QUEUED" || job.status === "RUNNING") && (
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        onClick={() => void onCancelJob(job.job_id)}
                      >
                        <XCircle />
                        Cancelar
                      </Button>
                    )}
                  </div>
                </div>
                <p className="text-[11px] text-muted-foreground">
                  ID: <code>{job.job_id.slice(0, 8)}</code> · {job.created_at}
                </p>
                {job.error?.explanation && (
                  <ExplanationFields explanation={job.error.explanation} />
                )}
                {job.status === "SUCCEEDED" && job.result != null && (
                  <details className="pt-1">
                    <summary className="cursor-pointer text-[11px] font-medium">
                      Resultado
                    </summary>
                    <pre className="mt-1 max-h-32 overflow-auto rounded bg-muted/40 p-2 text-[11px]">
                      {JSON.stringify(job.result, null, 2)}
                    </pre>
                  </details>
                )}
              </div>
            ))}
          </div>
        )}

        {inspectedJob && (
          <div className="rounded-lg border bg-muted/20 p-3 text-xs">
            <p className="mb-1 font-semibold">
              Job inspecionado: <code>{inspectedJob.job_id}</code>
            </p>
            <pre className="max-h-48 overflow-auto rounded bg-muted/40 p-2">
              {JSON.stringify(inspectedJob, null, 2)}
            </pre>
          </div>
        )}

        {events.length > 0 && (
          <details className="rounded-lg border p-2.5">
            <summary className="cursor-pointer font-medium">
              Feed incremental de eventos ({events.length})
            </summary>
            <div className="mt-2 max-h-48 space-y-1 overflow-auto">
              {events.map((ev) => (
                <div
                  key={ev.seq}
                  className="flex items-center justify-between gap-2 border-b py-1 text-[11px]"
                >
                  <span>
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
        open={createJobOpen}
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
              const res = await api.jobs.createJob({
                kind: jobForm.kind,
                run_id: jobForm.run_id.trim() || undefined,
                payload,
              })
              onTrackJob(res.job)
              setCreateJobOpen(false)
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
                  ...jobForm,
                  kind: nextKind,
                  payload_json: JOB_PAYLOAD_TEMPLATES[nextKind] ?? "{}",
                })
              }}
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
          {["VERIFY_RUN", "SMOKE_RUN", "PREVIEW_START"].includes(
            jobForm.kind
          ) && (
            <label className="grid gap-1">
              Run ID (UUID)
              <input
                required
                value={jobForm.run_id}
                onChange={(e) =>
                  setJobForm({ ...jobForm, run_id: e.target.value })
                }
                placeholder="UUID da execução"
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border p-2 font-mono"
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
            <Button type="submit">Enfileirar (202)</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
