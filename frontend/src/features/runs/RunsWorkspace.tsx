import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Plus,
  RefreshCw,
} from "lucide-react"

import { ApiError, type OverviewFull, type Page } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { JobRecord } from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ExplanationFields,
  ModalDialog,
  ReadError,
  StateBadge,
} from "@/components/udh/shared"
import { RUN_STATES } from "@/components/udh/constants"
import { RunDetailPanel } from "./RunDetailPanel"

const PAGE_SIZE = 10

const EMPTY_CREATE_FORM = {
  spec_id: "",
  spec_version: "1",
  ticket_id: "",
  mode: "FAST" as "FAST" | "STANDARD" | "DEEP",
}

export function RunsWorkspace({
  api,
  uiMode,
  jobs = [],
  selectedId,
  onSelectId,
  onTrackJob,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode: "guided" | "engineering"
  jobs?: JobRecord[]
  selectedId: string | null
  onSelectId: (id: string | null) => void
  onTrackJob: (job: JobRecord) => void
  settledTick?: number
}) {
  const runsTitle = useRef<HTMLHeadingElement>(null)
  const [overviewRes, setOverviewRes] = useState<
    { data: OverviewFull } | { error: ApiError } | null
  >(null)
  const [pageRes, setPageRes] = useState<
    { data: Page } | { error: ApiError } | null
  >(null)
  const [offset, setOffset] = useState(0)
  const [stateFilter, setStateFilter] = useState("")
  const [specFilter, setSpecFilter] = useState("")
  const [ticketFilter, setTicketFilter] = useState("")
  const [debouncedSpec, setDebouncedSpec] = useState("")
  const [debouncedTicket, setDebouncedTicket] = useState("")
  const [refreshTick, setRefreshTick] = useState(0)

  const [createOpen, setCreateOpen] = useState(false)
  const [createForm, setCreateForm] = useState(EMPTY_CREATE_FORM)
  const [createError, setCreateError] = useState<ApiError | null>(null)
  const [creating, setCreating] = useState(false)

  const triggerRefresh = useCallback(() => {
    setRefreshTick((t) => t + 1)
  }, [])

  useEffect(() => {
    const trimmed = specFilter.trim()
    if (!trimmed) return
    const timer = window.setTimeout(() => setDebouncedSpec(trimmed), 250)
    return () => window.clearTimeout(timer)
  }, [specFilter])

  useEffect(() => {
    const trimmed = ticketFilter.trim()
    if (!trimmed) return
    const timer = window.setTimeout(() => setDebouncedTicket(trimmed), 250)
    return () => window.clearTimeout(timer)
  }, [ticketFilter])

  useEffect(() => {
    const controller = new AbortController()
    void api.client.overviewFull(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setOverviewRes({ data })
      },
      (err: unknown) => {
        if (
          !controller.signal.aborted &&
          !(err instanceof ApiError && err.isAbort)
        ) {
          setOverviewRes({
            error: err instanceof ApiError ? err : new ApiError(null),
          })
        }
      }
    )
    return () => controller.abort()
  }, [api, refreshTick, settledTick])

  const filters = useMemo(
    () => ({
      ...(stateFilter ? { state: stateFilter } : {}),
      ...(debouncedSpec ? { spec_id: debouncedSpec } : {}),
      ...(debouncedTicket ? { ticket_id: debouncedTicket } : {}),
    }),
    [stateFilter, debouncedSpec, debouncedTicket]
  )

  useEffect(() => {
    const controller = new AbortController()
    void api.client
      .runs(
        PAGE_SIZE,
        offset,
        controller.signal,
        Object.keys(filters).length ? filters : undefined
      )
      .then(
        (data) => {
          if (!controller.signal.aborted) setPageRes({ data })
        },
        (err: unknown) => {
          if (
            !controller.signal.aborted &&
            !(err instanceof ApiError && err.isAbort)
          ) {
            setPageRes({
              error: err instanceof ApiError ? err : new ApiError(null),
            })
          }
        }
      )
    return () => controller.abort()
  }, [api, offset, filters, refreshTick, settledTick])

  const page = pageRes && "data" in pageRes ? pageRes.data : null

  return (
    <div className="min-w-0 space-y-4">
      <section
        aria-labelledby="health-title"
        className="min-w-0 rounded-xl border bg-card p-4 sm:p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="health-title" className="text-lg font-semibold">
            Saúde do ambiente
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label="Atualizar visão geral"
            onClick={triggerRefresh}
          >
            <RefreshCw className="size-4" />
          </Button>
        </div>
        <div className="mt-2">
          {!overviewRes && <p role="status">Consultando o ambiente…</p>}
          {overviewRes &&
            ("error" in overviewRes ? (
              <ReadError error={overviewRes.error} onRetry={triggerRefresh} />
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="font-medium">
                    {overviewRes.data.health.status_label}
                  </p>
                  {overviewRes.data.health.overall_status && (
                    <StateBadge
                      value={overviewRes.data.health.overall_status}
                    />
                  )}
                </div>
                <p className="text-sm text-muted-foreground">
                  {overviewRes.data.health.checks_ready} de{" "}
                  {overviewRes.data.health.checks_total} verificações prontas
                </p>
                {Object.keys(overviewRes.data.counts).length > 0 && (
                  <div className="grid grid-cols-2 gap-2 pt-1 sm:grid-cols-4">
                    {(
                      ["PENDING", "IN_PROGRESS", "BLOCKED", "DONE"] as const
                    ).map((st) => (
                      <div
                        key={st}
                        className="rounded-lg border bg-muted/30 px-3 py-2 text-xs"
                      >
                        <span className="text-muted-foreground">
                          {RUN_STATES[st]}
                        </span>
                        <p className="text-base font-semibold">
                          {overviewRes.data.counts[st] ?? 0}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
                {overviewRes.data.health.alerts.length > 0 && (
                  <div className="space-y-2 pt-1">
                    {overviewRes.data.health.alerts.map((alert, index) => (
                      <div
                        key={index}
                        className="rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2.5"
                      >
                        <ExplanationFields explanation={alert} />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          aria-labelledby="runs-title"
          className={`min-w-0 rounded-xl border bg-card p-4 sm:p-5 lg:col-span-5 ${
            selectedId ? "hidden lg:block" : "block"
          }`}
        >
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2
              ref={runsTitle}
              tabIndex={-1}
              id="runs-title"
              className="text-lg font-semibold focus-visible:outline-2 focus-visible:outline-ring"
            >
              Execuções
            </h2>
            <Button
              type="button"
              size="sm"
              onClick={() => {
                setCreateError(null)
                setCreateOpen(true)
              }}
            >
              <Plus />
              Nova execução
            </Button>
          </div>

          <div className="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
            <select
              aria-label="Filtrar por estado"
              value={stateFilter}
              onChange={(e) => {
                setOffset(0)
                setStateFilter(e.target.value)
              }}
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-1.5 text-sm sm:col-span-2"
            >
              <option value="">Todos os estados</option>
              <option value="PENDING">Pendente</option>
              <option value="IN_PROGRESS">Em andamento</option>
              <option value="BLOCKED">Bloqueada</option>
              <option value="DONE">Concluída</option>
            </select>
            <input
              type="search"
              aria-label="Filtrar por spec_id"
              placeholder="Filtrar por spec_id…"
              value={specFilter}
              onChange={(e) => {
                const next = e.target.value
                setOffset(0)
                setSpecFilter(next)
                if (!next.trim()) setDebouncedSpec("")
              }}
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-1.5 text-base sm:text-sm"
            />
            <input
              type="search"
              aria-label="Filtrar por ticket_id"
              placeholder="Filtrar por ticket_id…"
              value={ticketFilter}
              onChange={(e) => {
                const next = e.target.value
                setOffset(0)
                setTicketFilter(next)
                if (!next.trim()) setDebouncedTicket("")
              }}
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-1.5 text-base sm:text-sm"
            />
          </div>

          {!pageRes && <p role="status">Carregando execuções…</p>}
          {pageRes && "error" in pageRes && (
            <ReadError error={pageRes.error} onRetry={triggerRefresh} />
          )}
          {page?.runs.length === 0 && (
            <p className="text-sm text-muted-foreground">
              Nenhuma execução encontrada nesta página.
            </p>
          )}
          {page && page.runs.length > 0 && (
            <ul className="grid gap-2">
              {page.runs.map((run) => (
                <li key={run.run_id}>
                  <Button
                    type="button"
                    variant="outline"
                    aria-pressed={selectedId === run.run_id}
                    className="h-auto w-full justify-between gap-3 px-3 py-2.5 text-left whitespace-normal aria-pressed:border-primary aria-pressed:bg-primary/5"
                    onClick={() => onSelectId(run.run_id)}
                  >
                    <div className="min-w-0">
                      <span className="block font-medium wrap-break-word">
                        {run.spec_id}
                      </span>
                      <span className="block text-[11px] text-muted-foreground">
                        v{run.spec_version}
                        {run.ticket_id ? ` · ${run.ticket_id}` : ""}
                      </span>
                    </div>
                    <span className="shrink-0 text-xs text-muted-foreground">
                      {RUN_STATES[run.state] ?? run.state}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
          )}

          <nav
            aria-label="Paginação de execuções"
            className="mt-4 flex items-center justify-between gap-2"
          >
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={offset === 0}
              onClick={() => {
                onSelectId(null)
                setOffset(Math.max(0, offset - PAGE_SIZE))
                runsTitle.current?.focus()
              }}
            >
              <ChevronLeft aria-hidden="true" />
              Anterior
            </Button>
            {page && (
              <p
                role="status"
                className="text-center text-xs text-muted-foreground"
              >
                Página {Math.floor(page.offset / PAGE_SIZE) + 1} · {page.total}{" "}
                no total
              </p>
            )}
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!page?.has_more}
              onClick={() => {
                onSelectId(null)
                setOffset(offset + PAGE_SIZE)
                runsTitle.current?.focus()
              }}
            >
              Próxima
              <ChevronRight aria-hidden="true" />
            </Button>
          </nav>
        </section>

        <section
          aria-labelledby="detail-title"
          className={`min-w-0 rounded-xl border bg-card p-4 sm:p-5 lg:col-span-7 ${
            selectedId ? "block" : "hidden lg:block"
          }`}
        >
          <div className="mb-3 flex items-center gap-2">
            {selectedId && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="lg:hidden"
                onClick={() => onSelectId(null)}
              >
                <ArrowLeft />
                Execuções
              </Button>
            )}
            <h2 id="detail-title" className="text-lg font-semibold">
              Detalhes da execução
            </h2>
          </div>

          {selectedId ? (
            <RunDetailPanel
              key={selectedId}
              api={api}
              id={selectedId}
              uiMode={uiMode}
              jobs={jobs}
              onTrackJob={onTrackJob}
              onMutated={triggerRefresh}
              settledTick={settledTick}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              Selecione uma execução na lista.
            </p>
          )}
        </section>
      </div>

      <ModalDialog
        open={createOpen}
        title="Nova execução"
        onClose={() => setCreateOpen(false)}
      >
        <form
          className="space-y-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            const specId = createForm.spec_id.trim()
            const specVersion = createForm.spec_version.trim()
            if (!specId || !specVersion) {
              setCreateError(
                new ApiError(
                  null,
                  {},
                  "Informe Spec ID e Versão da Spec válidos."
                )
              )
              return
            }
            setCreating(true)
            setCreateError(null)
            void api.core
              .createRun({
                spec_id: specId,
                spec_version: specVersion,
                ticket_id: createForm.ticket_id.trim() || null,
                mode: createForm.mode,
              })
              .then(
                (res) => {
                  setCreating(false)
                  setCreateForm(EMPTY_CREATE_FORM)
                  setCreateOpen(false)
                  onSelectId(res.run.run_id)
                  triggerRefresh()
                },
                (err: unknown) => {
                  setCreating(false)
                  setCreateError(
                    err instanceof ApiError ? err : new ApiError(null)
                  )
                }
              )
          }}
        >
          <label className="grid gap-1">
            Spec ID
            <input
              required
              value={createForm.spec_id}
              onChange={(e) =>
                setCreateForm({ ...createForm, spec_id: e.target.value })
              }
              placeholder="ex.: meu-app-v1"
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
            />
          </label>
          <div className="grid grid-cols-2 gap-2">
            <label className="grid gap-1">
              Versão da Spec
              <input
                required
                value={createForm.spec_version}
                onChange={(e) =>
                  setCreateForm({ ...createForm, spec_version: e.target.value })
                }
                className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
              />
            </label>
            <label className="grid gap-1">
              Modo
              <select
                value={createForm.mode}
                onChange={(e) =>
                  setCreateForm({
                    ...createForm,
                    mode: e.target.value as "FAST" | "STANDARD" | "DEEP",
                  })
                }
                className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
              >
                <option value="FAST">FAST</option>
                <option value="STANDARD">STANDARD</option>
                <option value="DEEP">DEEP</option>
              </select>
            </label>
          </div>
          <label className="grid gap-1">
            Ticket ID (opcional)
            <input
              value={createForm.ticket_id}
              onChange={(e) =>
                setCreateForm({ ...createForm, ticket_id: e.target.value })
              }
              placeholder="ex.: T1"
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
            />
          </label>
          {createError && <ReadError error={createError} />}
          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={creating}>
              {creating ? "Criando…" : "Criar execução"}
            </Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
