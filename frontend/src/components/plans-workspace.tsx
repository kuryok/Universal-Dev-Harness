import { ChevronLeft, ChevronRight } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { ApiError, type Explanation } from "@/api/client"
import {
  createPlanJobsClient,
  parsePlanJobResponse,
  type PlanJob,
} from "@/api/plan-jobs"
import {
  createPlansClient,
  orderTicketsByStage,
  planDeliverRequestId,
  planRunNextRequestId,
  type IntegrationDeliveryDetail,
  type ManagedTicket,
  type ManagedTicketAttempt,
  type PlanGeneration,
  type PlanGitStatus,
  type PlanHead,
  type PlanIntegrationRun,
  type PlanListPage,
  type PlanRunNextResult,
  type PlansClient,
  type PlanSnapshot,
  type PlanSnapshotTicket,
  type TicketPlanData,
} from "@/api/plans"
import { usePlanJob } from "@/hooks/use-plan-job"
import { Button } from "@/components/ui/button"

const RUN_STATES: Record<string, string> = {
  PENDING: "Pendente",
  IN_PROGRESS: "Em andamento",
  BLOCKED: "Bloqueada",
  DONE: "Concluída",
}

const DELIVERY_STAGES: Record<string, string> = {
  PENDING: "Pendente",
  IMPLEMENTED: "Implementada",
  TESTED: "Testada",
  ACCEPTED: "Aceita",
  DELIVERED: "Entregue",
}

const JOB_STATES: Record<PlanJob["status"], string> = {
  QUEUED: "Na fila",
  RUNNING: "Em andamento",
  SUCCEEDED: "Concluída pelo Core",
  FAILED: "Falhou. Consulte a orientação do Core antes de tentar outra ação.",
  CANCELLED: "Cancelada. Consulte o plano antes de continuar.",
}

const PLAN_NEXT_STATUSES: Record<PlanRunNextResult["status"], string> = {
  PLAN_BLOCKED: "Plano bloqueado",
  AWAITING_INDEPENDENT_REVIEW: "Aguardando revisão independente e aceite",
  READY_FOR_DELIVERY: "Pronto para registrar entrega",
  DELIVERED: "Entregue",
}

const GIT_STATE_LABELS: Record<PlanGitStatus["state"], string> = {
  NOT_STARTED: "Branch ainda não iniciada",
  ACTIVE: "Branch do plano ativa",
  PROMOTED: "Branch promovida",
  ABANDONED: "Branch abandonada",
  OTHER_PLAN_ACTIVE: "Outro plano ativo no workspace",
}

const GIT_FILE_STATUS_LABELS: Record<
  PlanGitStatus["changed_files"][number]["status"],
  string
> = {
  A: "A (Adicionado)",
  M: "M (Modificado)",
  D: "D (Removido)",
  T: "T (Tipo alterado)",
}

const GIT_DISABLED_CODES = new Set([
  "MANAGED_LOCAL_GIT_DISABLED",
  "WORKSPACE_UNCONFIGURED",
  "GIT_DIR_UNCONFIGURED",
])

const EXPLANATION_LABELS = {
  what_happened: "O que aconteceu",
  why_it_matters: "Por que importa",
  what_was_verified: "O que foi verificado",
  safe_next_action: "Próxima ação",
} satisfies Record<keyof Explanation, string>

const refused = (e: ApiError | null) => e?.status === 401 || e?.status === 403
const apiError = (e: unknown) =>
  e instanceof ApiError ? e : new ApiError(null)

function ExplanationFields({ explanation }: { explanation: Explanation }) {
  const fields = Object.entries(EXPLANATION_LABELS) as [
    keyof Explanation,
    string,
  ][]
  if (!fields.some(([key]) => explanation[key])) return null

  return (
    <dl className="mt-2 grid gap-2 text-sm">
      {fields.map(
        ([key, label]) =>
          explanation[key] && (
            <div key={key}>
              <dt className="font-medium">{label}</dt>
              <dd className="wrap-anywhere">{explanation[key]}</dd>
            </div>
          )
      )}
    </dl>
  )
}

function Failure({
  error,
  jobFailure = false,
}: {
  error: ApiError
  jobFailure?: boolean
}) {
  let message = jobFailure
    ? "A operação falhou. Confira a orientação do Core antes de tentar uma nova ação."
    : "O resultado não pôde ser confirmado. Atualize o plano antes de continuar; nenhuma ação foi repetida automaticamente."
  if (refused(error)) {
    message =
      "A sessão foi recusada. Reabra a interface pelo endereço fornecido pelo UDH."
  } else if (error.status === 409) {
    message =
      "O estado do plano mudou ou uma pré-condição está pendente. Confira a orientação do Core antes de tentar uma nova ação."
  } else if (error.status === 404) {
    message =
      "O plano ou operação não foi encontrado. O resultado pode ser desconhecido após reinício do Core."
  } else if (error.status === 400 || error.status === 413) {
    message =
      "O Core recusou os dados enviados. Confira a identidade e os limites do plano."
  } else if (error.status === 503) {
    message =
      "O Core está indisponível. Atualize a consulta antes de uma nova tentativa."
  }

  return (
    <div role="alert" className="rounded-lg border border-destructive/40 p-4">
      <p>{message}</p>
      <ExplanationFields explanation={error.explanation} />
    </div>
  )
}

function PlanList({
  client,
  selected,
  version,
  suspended,
  onSelect,
}: {
  client: PlansClient
  selected: string | null
  version: number
  suspended: boolean
  onSelect: (changeId: string) => void
}) {
  const listHeading = useRef<HTMLHeadingElement>(null)
  const [cursors, setCursors] = useState<(string | null)[]>([null])
  const [reload, setReload] = useState(0)
  const [state, setState] = useState<{
    cursor: string | null
    page: PlanListPage | null
    error: ApiError | null
  }>({ cursor: null, page: null, error: null })

  const currentCursor = cursors.at(-1) ?? null

  useEffect(() => {
    const controller = new AbortController()
    void client.list(currentCursor, controller.signal, 10).then(
      (page) => {
        if (!controller.signal.aborted) {
          setState({ cursor: currentCursor, page, error: null })
        }
      },
      (e) => {
        if (!controller.signal.aborted) {
          setState({ cursor: currentCursor, page: null, error: apiError(e) })
        }
      }
    )
    return () => controller.abort()
  }, [client, currentCursor, version, reload])

  const page = state.cursor === currentCursor ? state.page : null
  const error = state.cursor === currentCursor ? state.error : null

  return (
    <aside
      className="min-w-0 border-b pb-6 md:border-r md:border-b-0 md:pr-6 md:pb-0"
      aria-labelledby="plans-list-title"
    >
      <h2
        id="plans-list-title"
        ref={listHeading}
        tabIndex={-1}
        className="mb-4 text-lg font-semibold focus-visible:outline-2 focus-visible:outline-ring"
      >
        Planos
      </h2>
      <Button
        type="button"
        variant="ghost"
        className="w-full"
        disabled={suspended || refused(error)}
        onClick={() => setReload((v) => v + 1)}
      >
        Atualizar lista
      </Button>
      {error ? (
        <div className="mt-4">
          <Failure error={error} />
        </div>
      ) : !page ? (
        <p role="status" className="mt-4">
          Carregando planos…
        </p>
      ) : (
        <>
          {page.plans.length === 0 && (
            <p className="mt-5 text-sm text-muted-foreground">
              Nenhum plano aprovado encontrado no Core ainda.
            </p>
          )}
          <ul className="mt-4 max-h-64 divide-y overflow-y-auto md:max-h-none">
            {page.plans.map((p) => (
              <li key={p.change_id} className="py-3">
                <button
                  type="button"
                  className="w-full rounded-md p-2 text-left hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring aria-pressed:bg-accent"
                  aria-pressed={selected === p.change_id}
                  onClick={() => onSelect(p.change_id)}
                >
                  <span className="block font-medium wrap-anywhere">
                    {client.redact(p.change_id)}
                  </span>
                  <span className="tabular-data text-xs text-muted-foreground">
                    Revisão {p.revision} ·{" "}
                    {p.active_plan_sha256
                      ? "Plano ativo"
                      : "Sem plano materializado"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <nav
            aria-label="Páginas de planos"
            className="mt-4 flex flex-wrap items-center justify-between gap-2"
          >
            <Button
              type="button"
              variant="outline"
              disabled={cursors.length <= 1}
              onClick={() => {
                setCursors((prev) =>
                  prev.length > 1 ? prev.slice(0, -1) : prev
                )
                listHeading.current?.focus()
              }}
            >
              <ChevronLeft aria-hidden="true" />
              Anterior
            </Button>
            <span role="status" className="tabular-data text-sm">
              Página {cursors.length}
            </span>
            <Button
              type="button"
              variant="outline"
              disabled={!page.next_after_change_id}
              onClick={() => {
                if (!page.next_after_change_id) return
                const nextCursor = page.next_after_change_id
                setCursors((prev) => [...prev, nextCursor])
                listHeading.current?.focus()
              }}
            >
              Próxima
              <ChevronRight aria-hidden="true" />
            </Button>
          </nav>
        </>
      )}
    </aside>
  )
}

function PlanAttemptsDetails({
  runId,
  initialAttempts,
  client,
  disabled,
}: {
  runId: string
  initialAttempts: ManagedTicketAttempt[]
  client: PlansClient
  disabled: boolean
}) {
  const [refreshed, setRefreshed] = useState<{
    source: ManagedTicketAttempt[]
    list: ManagedTicketAttempt[]
  } | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const attempts =
    refreshed?.source === initialAttempts ? refreshed.list : initialAttempts

  async function refreshAttempts() {
    if (loading || disabled) return
    setLoading(true)
    setError(null)
    try {
      const list = await client.attempts(runId, new AbortController().signal)
      if (mounted.current) setRefreshed({ source: initialAttempts, list })
    } catch (e) {
      if (mounted.current) setError(apiError(e))
    } finally {
      if (mounted.current) setLoading(false)
    }
  }

  return (
    <details className="mt-3">
      <summary className="cursor-pointer text-sm font-medium">
        Tentativas ({attempts.length} de 5)
      </summary>
      <div className="mt-3 grid gap-3">
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading || disabled}
            onClick={() => void refreshAttempts()}
          >
            {loading ? "Atualizando tentativas…" : "Atualizar tentativas"}
          </Button>
        </div>
        {error && <Failure error={error} />}
        {attempts.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            Nenhuma tentativa registrada ainda.
          </p>
        ) : (
          <ol className="grid gap-3 border-l pl-4 text-sm">
            {attempts.map((a) => (
              <li key={a.id} className="grid gap-1">
                <p className="tabular-data font-medium">
                  Tentativa {a.attempt_number} · {a.adapter} · {a.outcome} ·{" "}
                  {a.phase} · {a.duration_seconds.toFixed(2)} s
                </p>
                <p className="wrap-anywhere text-muted-foreground">
                  {a.summary}
                </p>
                {a.failed_checks.length > 0 && (
                  <p className="text-xs wrap-anywhere text-destructive">
                    Verificações com falha: {a.failed_checks.join(", ")}
                  </p>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>
    </details>
  )
}

function TicketFallbackList({
  tickets,
  redact,
}: {
  tickets: ManagedTicket[]
  redact: (s: string) => string
}) {
  const ordered = useMemo(
    () => orderTicketsByStage(tickets, (t) => t),
    [tickets]
  )
  return (
    <ul aria-label="Tickets do plano" className="mt-4 divide-y">
      {ordered.map(({ item: t, stage }) => (
        <li key={t.id} className="grid gap-2 py-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="font-semibold wrap-anywhere">{redact(t.id)}</h4>
            <span className="tabular-data text-xs text-muted-foreground">
              Estágio {stage}
            </span>
          </div>
          <p className="text-sm wrap-anywhere">{redact(t.objective)}</p>
          <p className="text-xs wrap-anywhere text-muted-foreground">
            Depende de:{" "}
            {t.depends_on.length > 0
              ? t.depends_on.map(redact).join(", ")
              : "Nenhum"}
          </p>
          <p className="text-xs wrap-anywhere text-muted-foreground">
            Cobertura:{" "}
            {t.coverage
              .map((c) => `${redact(c.task_id)} → ${redact(c.criterion_id)}`)
              .join("; ")}
          </p>
          <p className="text-xs wrap-anywhere text-muted-foreground">
            Verificações: {t.checks.map(redact).join("; ")}
          </p>
        </li>
      ))}
    </ul>
  )
}

function TicketSnapshotList({
  tickets,
  client,
  disabled,
}: {
  tickets: PlanSnapshotTicket[]
  client: PlansClient
  disabled: boolean
}) {
  const ordered = useMemo(
    () => orderTicketsByStage(tickets, (entry) => entry.ticket),
    [tickets]
  )
  return (
    <ul aria-label="Tickets do plano" className="mt-4 divide-y">
      {ordered.map(({ item: entry, stage }) => (
        <li key={entry.ticket.id} className="grid gap-2 py-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="font-semibold wrap-anywhere">
              {client.redact(entry.ticket.id)}
            </h4>
            <div className="tabular-data flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <span>Estágio {stage}</span>
              <span>{RUN_STATES[entry.run.state] ?? entry.run.state}</span>
              <span>
                {entry.acceptance ? "Aceito" : "Aguardando revisão ou aceite"}
              </span>
            </div>
          </div>
          <p className="text-sm wrap-anywhere">
            {client.redact(entry.ticket.objective)}
          </p>
          <p className="text-xs wrap-anywhere text-muted-foreground">
            Depende de:{" "}
            {entry.ticket.depends_on.length > 0
              ? entry.ticket.depends_on.map(client.redact).join(", ")
              : "Nenhum"}
          </p>
          <PlanAttemptsDetails
            runId={entry.run.run_id}
            initialAttempts={entry.attempts}
            client={client}
            disabled={disabled}
          />
        </li>
      ))}
    </ul>
  )
}

function RunNextResultPanel({
  result,
  redact,
}: {
  result: PlanRunNextResult
  redact: (s: string) => string
}) {
  return (
    <div
      role="status"
      className="mt-4 grid gap-2 rounded-lg border p-4 text-sm"
    >
      <p className="font-medium">
        Resultado do passo: {PLAN_NEXT_STATUSES[result.status] ?? result.status}{" "}
        ({redact(result.reason_code)})
      </p>
      {result.ticket_id && (
        <p className="wrap-anywhere text-muted-foreground">
          Ticket: {redact(result.ticket_id)}
          {result.adapter ? ` · Adaptador: ${redact(result.adapter)}` : ""}
        </p>
      )}
      {result.commit_sha && (
        <p className="font-mono text-xs wrap-anywhere text-muted-foreground">
          Commit: {result.commit_sha}
        </p>
      )}
      {result.requires_independent_review && (
        <p className="text-sm font-medium">
          Atenção: revisão independente F-02 e aceite seguem fora da UI neste
          incremento. Conclua a revisão e o aceite via CLI ou API do Core antes
          de avançar tickets dependentes.
        </p>
      )}
      {result.explanation && (
        <ExplanationFields explanation={result.explanation} />
      )}
    </div>
  )
}

function IntegrationSection({
  integration,
  deliveryDetail,
  deliveryError,
  deliverBusy,
  deliverError,
  deliverUnknown,
  deliverMessage,
  disabled,
  redact,
  onRefresh,
  onDeliver,
}: {
  integration: PlanIntegrationRun | null
  deliveryDetail: IntegrationDeliveryDetail | null
  deliveryError: ApiError | null
  deliverBusy: boolean
  deliverError: ApiError | null
  deliverUnknown: boolean
  deliverMessage: string | null
  disabled: boolean
  redact: (s: string) => string
  onRefresh: () => void
  onDeliver: () => void
}) {
  const delivery = deliveryDetail?.delivery ?? null
  const canDeliver =
    delivery !== null &&
    delivery.can_deliver &&
    delivery.delivery_stage !== "DELIVERED"

  return (
    <div className="mt-6 border-t pt-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-lg font-semibold">Integração e entrega</h3>
        {integration && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={disabled || deliverBusy}
            onClick={onRefresh}
          >
            Atualizar entrega
          </Button>
        )}
      </div>

      {deliverMessage && (
        <p role="status" className="mt-3 rounded-lg border p-3 text-sm">
          {deliverMessage}
        </p>
      )}
      {deliverUnknown && (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-destructive/40 p-3 text-sm"
        >
          A resposta do registro de entrega não foi confirmada (resultado
          desconhecido). Atualize a entrega antes de tentar novamente.
        </p>
      )}
      {deliverError && (
        <div className="mt-3">
          <Failure error={deliverError} />
        </div>
      )}
      {deliveryError && (
        <div className="mt-3">
          <Failure error={deliveryError} />
        </div>
      )}

      {!integration ? (
        <p className="mt-3 text-sm text-muted-foreground">
          Nenhuma execução de integração vinculada a esta geração ainda.
        </p>
      ) : !deliveryDetail || !delivery ? (
        <p role="status" className="mt-3 text-sm">
          Consultando entrega da integração…
        </p>
      ) : (
        <div className="mt-4 grid gap-4">
          <dl className="grid gap-2 text-sm">
            <div>
              <dt className="text-muted-foreground">Execução de integração</dt>
              <dd className="font-mono text-xs wrap-anywhere">
                {integration.integration_run_id}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Etapa da entrega</dt>
              <dd>
                {DELIVERY_STAGES[delivery.delivery_stage] ??
                  delivery.delivery_stage}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Estado da execução</dt>
              <dd className="tabular-data">
                {RUN_STATES[delivery.run_state] ?? delivery.run_state} · Revisão{" "}
                {delivery.run_revision}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Verificações</dt>
              <dd>
                AT: {delivery.at_passed ? "Aprovado" : "Pendente"} · Smoke:{" "}
                {delivery.smoke_passed ? "Aprovado" : "Pendente"} · Artefato
                íntegro: {delivery.artifact_intact ? "Sim" : "Não"}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Pendências e modo</dt>
              <dd className="wrap-anywhere">
                Evidências obsoletas:{" "}
                {delivery.has_stale_evidences ? "Sim" : "Não"} · Pendências
                desconhecidas: {delivery.has_unknown_pendencies ? "Sim" : "Não"}{" "}
                · Modo: {redact(delivery.delivery_mode)}
                {delivery.environment_verified
                  ? ` · Ambiente: ${redact(delivery.environment_verified)}`
                  : ""}
              </dd>
            </div>
            {delivery.unverified_targets.length > 0 && (
              <div>
                <dt className="text-muted-foreground">Alvos não verificados</dt>
                <dd className="wrap-anywhere">
                  {delivery.unverified_targets.map(redact).join(", ")}
                </dd>
              </div>
            )}
          </dl>

          <ExplanationFields
            explanation={deliveryDetail.delivery_explanation}
          />
          <ExplanationFields explanation={deliveryDetail.block_explanation} />

          {canDeliver && (
            <div>
              <Button
                type="button"
                disabled={
                  disabled ||
                  deliverBusy ||
                  !Number.isSafeInteger(delivery.run_revision)
                }
                onClick={onDeliver}
              >
                {deliverBusy ? "Registrando entrega…" : "Registrar entrega"}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function GitConfirmForm({
  id,
  label,
  buttonLabel,
  disabled,
  variant = "default",
  onConfirm,
}: {
  id: string
  label: string
  buttonLabel: string
  disabled: boolean
  variant?: "default" | "destructive" | "outline"
  onConfirm: () => void
}) {
  const [checked, setChecked] = useState(false)
  return (
    <form
      className="plans-confirm border-t pt-4"
      onSubmit={(e) => {
        e.preventDefault()
        if (checked && !disabled) onConfirm()
      }}
    >
      <label htmlFor={id} className="flex items-start gap-3 text-sm">
        <input
          id={id}
          type="checkbox"
          checked={checked}
          onChange={(e) => setChecked(e.target.checked)}
        />
        <span>{label}</span>
      </label>
      <div>
        <Button type="submit" variant={variant} disabled={disabled || !checked}>
          {buttonLabel}
        </Button>
      </div>
    </form>
  )
}

function PlanGitSection({
  gitLoading,
  gitStatus,
  gitError,
  gitBusy,
  gitActionError,
  gitUnknown,
  gitMessage,
  deliveryStage,
  revisionSafe,
  disabled,
  refreshDisabled,
  redact,
  onRefresh,
  onPromote,
  onAbandon,
}: {
  gitLoading: boolean
  gitStatus: PlanGitStatus | null
  gitError: ApiError | null
  gitBusy: boolean
  gitActionError: ApiError | null
  gitUnknown: boolean
  gitMessage: string | null
  deliveryStage: string | null
  revisionSafe: boolean
  disabled: boolean
  refreshDisabled: boolean
  redact: (s: string) => string
  onRefresh: () => void
  onPromote: () => void
  onAbandon: () => void
}) {
  const isDisabledNotice =
    gitError?.reasonCode !== null &&
    gitError?.reasonCode !== undefined &&
    GIT_DISABLED_CODES.has(gitError.reasonCode)
  const isBusyNotice = gitError?.reasonCode === "WORKSPACE_BUSY"
  const confirmKey = gitStatus
    ? `${gitStatus.plan_sha256}:${gitStatus.tip_commit_sha ?? ""}:${gitStatus.worktree_clean ?? ""}`
    : "none"

  return (
    <div className="mt-6 border-t pt-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-lg font-semibold">Git local do plano</h3>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={refreshDisabled || gitBusy}
          onClick={onRefresh}
        >
          Atualizar estado Git
        </Button>
      </div>

      {gitMessage && (
        <p role="status" className="mt-3 rounded-lg border p-3 text-sm">
          {gitMessage}
        </p>
      )}
      {gitUnknown && (
        <p
          role="alert"
          className="mt-3 rounded-lg border border-destructive/40 p-3 text-sm"
        >
          A resposta da operação Git não foi confirmada (resultado
          desconhecido). Atualize o estado Git antes de tentar novamente.
        </p>
      )}
      {gitActionError && (
        <div className="mt-3">
          <Failure error={gitActionError} />
        </div>
      )}

      {gitLoading ? (
        <p role="status" className="mt-3 text-sm">
          Consultando estado Git do plano…
        </p>
      ) : gitError ? (
        isDisabledNotice ? (
          <div role="status" className="mt-3 rounded-lg border p-4 text-sm">
            <p>
              O Git local gerenciado não está habilitado ou configurado no
              servidor ({gitError.reasonCode}). A leitura e a execução de planos
              seguem disponíveis normalmente.
            </p>
            <ExplanationFields explanation={gitError.explanation} />
          </div>
        ) : isBusyNotice ? (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-destructive/40 p-4 text-sm"
          >
            <p>
              O workspace ou diretório Git está ocupado por outra operação.
              Aguarde e use “Atualizar estado Git” manualmente.
            </p>
            <ExplanationFields explanation={gitError.explanation} />
          </div>
        ) : (
          <div className="mt-3">
            <Failure error={gitError} />
          </div>
        )
      ) : gitStatus ? (
        <div className="mt-4 grid gap-4">
          <p className="font-medium">
            Estado Git: {GIT_STATE_LABELS[gitStatus.state]}
          </p>

          <dl className="grid gap-2 text-sm">
            {gitStatus.origin_ref && (
              <div>
                <dt className="text-muted-foreground">Referência de origem</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.origin_ref}
                </dd>
              </div>
            )}
            <div>
              <dt className="text-muted-foreground">Branch do plano</dt>
              <dd className="font-mono text-xs wrap-anywhere">
                {gitStatus.plan_ref}
              </dd>
            </div>
            {gitStatus.record_ref && (
              <div>
                <dt className="text-muted-foreground">Referência registrada</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.record_ref}
                </dd>
              </div>
            )}
            {gitStatus.head_ref && (
              <div>
                <dt className="text-muted-foreground">HEAD atual</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.head_ref}
                </dd>
              </div>
            )}
            {gitStatus.base_commit_sha && (
              <div>
                <dt className="text-muted-foreground">Commit base</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.base_commit_sha}
                </dd>
              </div>
            )}
            {gitStatus.tip_commit_sha && (
              <div>
                <dt className="text-muted-foreground">Commit da ponta</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.tip_commit_sha}
                </dd>
              </div>
            )}
            {gitStatus.head_commit_sha && (
              <div>
                <dt className="text-muted-foreground">Commit HEAD atual</dt>
                <dd className="font-mono text-xs wrap-anywhere">
                  {gitStatus.head_commit_sha}
                </dd>
              </div>
            )}
          </dl>

          {gitStatus.state === "OTHER_PLAN_ACTIVE" && (
            <p role="status" className="rounded-lg border p-3 text-sm">
              Outro plano está ativo no workspace. Conclua, promova ou abandone
              a branch ativa antes de executar este plano.
            </p>
          )}

          {gitStatus.state === "ABANDONED" && (
            <p role="status" className="rounded-lg border p-3 text-sm">
              Esta branch foi abandonada e não pode ser reaberta nem promovida.
            </p>
          )}

          {gitStatus.state === "ACTIVE" && (
            <>
              <div className="grid gap-2 text-sm">
                <p>
                  {gitStatus.worktree_clean === true
                    ? "Árvore de trabalho limpa."
                    : gitStatus.worktree_clean === false
                      ? "Árvore de trabalho com alterações não confirmadas."
                      : "Estado da árvore de trabalho não verificado."}
                </p>
                <p className="tabular-data text-muted-foreground">
                  Commits: {gitStatus.commits.length}
                  {gitStatus.commits_truncated
                    ? " (histórico de commits truncado pelo Core)"
                    : ""}{" "}
                  · Alterações: {gitStatus.files_changed} arquivo(s), +
                  {gitStatus.total_additions} / -{gitStatus.total_deletions}
                </p>
              </div>

              <details>
                <summary className="cursor-pointer text-sm font-medium">
                  Arquivos alterados ({gitStatus.changed_files.length})
                </summary>
                <div className="mt-3 grid gap-2 text-sm">
                  {gitStatus.files_truncated && (
                    <p className="text-xs text-muted-foreground">
                      Lista de arquivos truncada pelo Core.
                    </p>
                  )}
                  {gitStatus.changed_files.length === 0 ? (
                    <p className="text-muted-foreground">
                      Nenhum arquivo alterado registrado entre a base e a ponta.
                    </p>
                  ) : (
                    <ul className="divide-y border-t">
                      {gitStatus.changed_files.map((file) => (
                        <li
                          key={`${file.status}:${file.path}`}
                          className="grid gap-1 py-2"
                        >
                          <span className="font-mono text-xs wrap-anywhere">
                            {GIT_FILE_STATUS_LABELS[file.status]} ·{" "}
                            {redact(file.path)}
                          </span>
                          <span className="tabular-data text-xs text-muted-foreground">
                            {file.additions === null || file.deletions === null
                              ? "binário / indisponível"
                              : `+${file.additions} / -${file.deletions}`}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </details>

              <div key={confirmKey} className="grid gap-4">
                {deliveryStage === "DELIVERED" ? (
                  <GitConfirmForm
                    id="git-promote-confirm"
                    label="Confirmo que a entrega foi concluída e desejo promover esta branch do plano para a referência de origem."
                    buttonLabel={
                      gitBusy
                        ? "Promovendo branch…"
                        : "Promover branch do plano"
                    }
                    disabled={disabled || gitBusy || !revisionSafe}
                    onConfirm={onPromote}
                  />
                ) : (
                  <p className="border-t pt-4 text-sm text-muted-foreground">
                    A promoção só é liberada após a entrega da integração
                    atingir o estado Entregue (DELIVERED) no Core.
                  </p>
                )}

                <div className="grid gap-2 border-t pt-4">
                  <p className="text-sm text-muted-foreground">
                    Ao abandonar, a branch é registrada em
                    refs/udh/abandoned/... e este plano não poderá ser reaberto
                    nem promovido.
                  </p>
                  {gitStatus.worktree_clean === false && (
                    <p role="alert" className="text-sm text-destructive">
                      Há alterações não confirmadas na árvore de trabalho; o
                      Core recusa o abandono (409 HANDOFF_INTEGRITY_VIOLATION)
                      até que o workspace esteja limpo.
                    </p>
                  )}
                  <GitConfirmForm
                    id="git-abandon-confirm"
                    label="Confirmo que desejo abandonar esta branch de forma irreversível."
                    buttonLabel={
                      gitBusy
                        ? "Abandonando branch…"
                        : "Abandonar branch do plano"
                    }
                    variant="destructive"
                    disabled={
                      disabled ||
                      gitBusy ||
                      gitStatus.worktree_clean === false ||
                      !revisionSafe
                    }
                    onConfirm={onAbandon}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      ) : null}
    </div>
  )
}

function PlanDetail({
  changeId,
  client,
  token,
  accessDenied,
  onRefused,
  onListRefresh,
}: {
  changeId: string
  client: PlansClient
  token: string
  accessDenied: boolean
  onRefused: () => void
  onListRefresh: () => void
}) {
  const planJobsApi = useMemo(
    () => createPlanJobsClient(token, onRefused),
    [token, onRefused]
  )
  const heading = useRef<HTMLHeadingElement>(null)
  const mounted = useRef(true)
  const actionLock = useRef(false)

  const [epoch, setEpoch] = useState(0)
  const [loading, setLoading] = useState(true)
  const [readError, setReadError] = useState<ApiError | null>(null)
  const [head, setHead] = useState<PlanHead | null>(null)
  const [snapshot, setSnapshot] = useState<PlanSnapshot | null>(null)
  const [snapshotConflict, setSnapshotConflict] = useState<ApiError | null>(
    null
  )
  const [fallbackPlan, setFallbackPlan] = useState<TicketPlanData | null>(null)
  const [fallbackIntegration, setFallbackIntegration] =
    useState<PlanIntegrationRun | null>(null)
  const [deliveryDetail, setDeliveryDetail] =
    useState<IntegrationDeliveryDetail | null>(null)
  const [deliveryError, setDeliveryError] = useState<ApiError | null>(null)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionError, setActionError] = useState<ApiError | null>(null)
  const [runNextUnknown, setRunNextUnknown] = useState(false)
  const [deliverBusy, setDeliverBusy] = useState(false)
  const [deliverError, setDeliverError] = useState<ApiError | null>(null)
  const [deliverUnknown, setDeliverUnknown] = useState(false)
  const [deliverMessage, setDeliverMessage] = useState<string | null>(null)
  const [gitRefreshing, setGitRefreshing] = useState(false)
  const [gitStatus, setGitStatus] = useState<PlanGitStatus | null>(null)
  const [gitError, setGitError] = useState<ApiError | null>(null)
  const gitController = useRef<AbortController | null>(null)
  const [gitBusy, setGitBusy] = useState(false)
  const [gitActionError, setGitActionError] = useState<ApiError | null>(null)
  const [gitUnknown, setGitUnknown] = useState(false)
  const [gitMessage, setGitMessage] = useState<string | null>(null)
  const [suspended, setSuspended] = useState(false)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      gitController.current?.abort()
    }
  }, [])

  useEffect(() => {
    heading.current?.focus()
  }, [])

  const headChangeId = head?.change_id ?? null
  const headSpecVersion = head?.spec_version ?? null
  const headSpecSha256 = head?.spec_sha256 ?? null
  const headRevision = head?.revision ?? null
  const headActivePlanSha256 = head?.active_plan_sha256 ?? null

  const generation = useMemo<PlanGeneration | null>(() => {
    if (
      headChangeId === null ||
      headSpecVersion === null ||
      headSpecSha256 === null ||
      headRevision === null ||
      headActivePlanSha256 === null
    ) {
      return null
    }
    return {
      change_id: headChangeId,
      spec_version: headSpecVersion,
      spec_sha256: headSpecSha256,
      approval_revision: headRevision,
      plan_sha256: headActivePlanSha256,
    }
  }, [
    headChangeId,
    headSpecVersion,
    headSpecSha256,
    headRevision,
    headActivePlanSha256,
  ])

  const refresh = useCallback(() => {
    gitController.current?.abort()
    setLoading(true)
    setEpoch((v) => v + 1)
  }, [])

  const jobs = usePlanJob(
    planJobsApi,
    generation,
    refresh,
    generation !== null && !suspended && !accessDenied
  )

  const gitLoading = loading || gitRefreshing

  async function refreshGit() {
    if (!generation || loading || gitRefreshing || suspended || accessDenied) {
      return
    }
    gitController.current?.abort()
    const controller = new AbortController()
    gitController.current = controller
    setGitRefreshing(true)
    try {
      const status = await client.gitStatus(generation, controller.signal)
      if (mounted.current && !controller.signal.aborted) {
        setGitStatus(status)
        setGitError(null)
      }
    } catch (err) {
      if (mounted.current && !controller.signal.aborted) {
        const failure = apiError(err)
        setGitStatus(null)
        setGitError(failure)
        if (refused(failure)) {
          setSuspended(true)
          onRefused()
        }
      }
    } finally {
      if (mounted.current && !controller.signal.aborted) {
        setGitRefreshing(false)
      }
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    let active = true

    async function load() {
      try {
        const nextHead = await client.head(changeId, controller.signal)
        if (!active || controller.signal.aborted) return
        setHead(nextHead)
        setReadError(null)
        onListRefresh()

        if (nextHead.active_plan_sha256 === null) {
          setSnapshot(null)
          setSnapshotConflict(null)
          setFallbackPlan(null)
          setFallbackIntegration(null)
          setDeliveryDetail(null)
          setDeliveryError(null)
          setGitStatus(null)
          setGitError(null)
          setLoading(false)
          return
        }

        const gen: PlanGeneration = {
          change_id: nextHead.change_id,
          spec_version: nextHead.spec_version,
          spec_sha256: nextHead.spec_sha256,
          approval_revision: nextHead.revision,
          plan_sha256: nextHead.active_plan_sha256,
        }

        let resolvedIntegration: PlanIntegrationRun | null = null

        try {
          const nextSnap = await client.snapshot(gen, controller.signal)
          if (!active || controller.signal.aborted) return
          setSnapshot(nextSnap)
          setSnapshotConflict(null)
          setFallbackPlan(null)
          setFallbackIntegration(null)
          resolvedIntegration = nextSnap.integration
        } catch (snapErr) {
          if (!active || controller.signal.aborted) return
          const failure = apiError(snapErr)
          if (refused(failure)) {
            setSuspended(true)
            onRefused()
            setReadError(failure)
          } else if (failure.status === 409) {
            setSnapshot(null)
            setSnapshotConflict(failure)
            const planData = await client.plan(changeId, controller.signal, {
              spec_version: nextHead.spec_version,
              spec_sha256: nextHead.spec_sha256,
            })
            if (!active || controller.signal.aborted) return
            setFallbackPlan(planData)
            try {
              const integ = await client.integrationRun(
                {
                  change_id: gen.change_id,
                  spec_version: gen.spec_version,
                  spec_sha256: gen.spec_sha256,
                  approval_revision: gen.approval_revision,
                },
                controller.signal
              )
              if (!active || controller.signal.aborted) return
              setFallbackIntegration(integ)
              resolvedIntegration = integ
            } catch (integErr) {
              if (!active || controller.signal.aborted) return
              const integFailure = apiError(integErr)
              if (refused(integFailure)) {
                setSuspended(true)
                onRefused()
                setReadError(integFailure)
              }
            }
          } else {
            setReadError(failure)
          }
        }

        if (resolvedIntegration && active && !controller.signal.aborted) {
          try {
            const detail = await client.integrationDelivery(
              resolvedIntegration.integration_run_id,
              controller.signal
            )
            if (!active || controller.signal.aborted) return
            setDeliveryDetail(detail)
            setDeliveryError(null)
          } catch (delErr) {
            if (!active || controller.signal.aborted) return
            const delFailure = apiError(delErr)
            setDeliveryDetail(null)
            setDeliveryError(delFailure)
            if (refused(delFailure)) {
              setSuspended(true)
              onRefused()
            }
          }
        } else if (active && !controller.signal.aborted) {
          setDeliveryDetail(null)
          setDeliveryError(null)
        }

        if (active && !controller.signal.aborted) {
          try {
            const nextGit = await client.gitStatus(gen, controller.signal)
            if (!active || controller.signal.aborted) return
            setGitStatus(nextGit)
            setGitError(null)
          } catch (gitErr) {
            if (!active || controller.signal.aborted) return
            const nextGitFailure = apiError(gitErr)
            setGitStatus(null)
            setGitError(nextGitFailure)
            if (refused(nextGitFailure)) {
              setSuspended(true)
              onRefused()
            }
          }
        }

        if (active && !controller.signal.aborted) setLoading(false)
      } catch (err) {
        if (!active || controller.signal.aborted) return
        const failure = apiError(err)
        setReadError(failure)
        setLoading(false)
        if (refused(failure)) {
          setSuspended(true)
          onRefused()
        }
      }
    }

    void load()
    return () => {
      active = false
      controller.abort()
    }
  }, [changeId, client, epoch, onListRefresh, onRefused])

  const effectiveIntegration = snapshot?.integration ?? fallbackIntegration
  const disabled =
    loading ||
    actionBusy ||
    deliverBusy ||
    gitBusy ||
    jobs.active ||
    !!readError ||
    suspended ||
    accessDenied

  const runNextBlockedByGit =
    gitLoading ||
    gitStatus?.state === "OTHER_PLAN_ACTIVE" ||
    gitStatus?.state === "PROMOTED" ||
    gitStatus?.state === "ABANDONED"

  async function handleRunNext() {
    if (!generation || disabled || actionLock.current || !!jobs.error) return
    actionLock.current = true
    setActionBusy(true)
    setActionError(null)
    setRunNextUnknown(false)
    try {
      const requestId = planRunNextRequestId(generation)
      const response = await client.runNext(
        generation,
        requestId,
        new AbortController().signal
      )
      if (!mounted.current) return
      const parsed = parsePlanJobResponse(
        response,
        generation,
        client.redact,
        token
      )
      if (parsed.request_id !== requestId) throw new ApiError(null)
      jobs.track(parsed)
    } catch (err) {
      if (!mounted.current) return
      const failure = apiError(err)
      setActionError(failure)
      if (refused(failure)) {
        setSuspended(true)
        onRefused()
      } else if (failure.status === null) {
        setRunNextUnknown(true)
      }
      refresh()
    } finally {
      actionLock.current = false
      if (mounted.current) setActionBusy(false)
    }
  }

  async function handleDeliver() {
    if (
      !effectiveIntegration ||
      !deliveryDetail ||
      disabled ||
      actionLock.current ||
      !deliveryDetail.delivery.can_deliver ||
      deliveryDetail.delivery.delivery_stage === "DELIVERED"
    ) {
      return
    }
    actionLock.current = true
    setDeliverBusy(true)
    setDeliverError(null)
    setDeliverUnknown(false)
    setDeliverMessage(null)
    try {
      const reqId = planDeliverRequestId(
        effectiveIntegration.integration_run_id
      )
      const result = await client.deliver(
        effectiveIntegration.integration_run_id,
        deliveryDetail.delivery.run_revision,
        reqId,
        new AbortController().signal
      )
      if (!mounted.current) return
      setDeliveryDetail((prev) =>
        prev ? { ...prev, delivery: result.delivery } : prev
      )
      setDeliverMessage("Entrega registrada pelo Core.")
      refresh()
    } catch (err) {
      if (!mounted.current) return
      const failure = apiError(err)
      setDeliverError(failure)
      if (refused(failure)) {
        setSuspended(true)
        onRefused()
      } else if (failure.status === null) {
        setDeliverUnknown(true)
      }
      refresh()
    } finally {
      actionLock.current = false
      if (mounted.current) setDeliverBusy(false)
    }
  }

  async function handleGitMutation(action: "promote" | "abandon") {
    if (
      !generation ||
      disabled ||
      actionLock.current ||
      gitStatus?.state !== "ACTIVE"
    ) {
      return
    }
    if (
      action === "promote" &&
      deliveryDetail?.delivery.delivery_stage !== "DELIVERED"
    ) {
      return
    }
    if (action === "abandon" && gitStatus.worktree_clean === false) {
      return
    }
    actionLock.current = true
    setGitBusy(true)
    setGitActionError(null)
    setGitUnknown(false)
    setGitMessage(null)
    try {
      if (action === "promote") {
        const promo = await client.promoteGit(
          generation,
          new AbortController().signal
        )
        if (!mounted.current) return
        setGitMessage(
          promo.already_promoted
            ? `Branch já promovida em ${promo.promoted_ref} (${promo.promoted_commit_sha}).`
            : `Branch promovida para ${promo.origin_ref}; registro em ${promo.promoted_ref} (${promo.promoted_commit_sha}).`
        )
      } else {
        const aband = await client.abandonGit(
          generation,
          new AbortController().signal
        )
        if (!mounted.current) return
        setGitMessage(
          aband.already_abandoned
            ? `Branch já abandonada em ${aband.abandoned_ref} (${aband.abandoned_commit_sha}).`
            : `Branch abandonada e registrada em ${aband.abandoned_ref} (${aband.abandoned_commit_sha}).`
        )
      }
      refresh()
    } catch (err) {
      if (!mounted.current) return
      const failure = apiError(err)
      setGitActionError(failure)
      if (refused(failure)) {
        setSuspended(true)
        onRefused()
      } else if (failure.status === null) {
        setGitUnknown(true)
      }
      refresh()
    } finally {
      actionLock.current = false
      if (mounted.current) setGitBusy(false)
    }
  }

  const lastJob = jobs.jobs.at(-1) ?? null
  const hasRefusalAlert =
    refused(readError) ||
    refused(actionError) ||
    refused(jobs.error) ||
    refused(deliveryError) ||
    refused(deliverError) ||
    refused(gitError) ||
    refused(gitActionError)

  return (
    <section className="min-w-0" aria-labelledby="plan-detail-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="plan-detail-title"
            ref={heading}
            tabIndex={-1}
            className="text-xl font-semibold wrap-anywhere focus-visible:outline-2 focus-visible:outline-ring"
          >
            {head ? client.redact(head.change_id) : client.redact(changeId)}
          </h2>
          {head && (
            <p className="tabular-data mt-1 text-sm text-muted-foreground">
              Versão {client.redact(head.spec_version)} · Revisão{" "}
              {head.revision}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {generation && (
            <Button
              type="button"
              disabled={
                disabled ||
                runNextBlockedByGit ||
                !!jobs.error ||
                !Number.isSafeInteger(head?.revision)
              }
              onClick={() => void handleRunNext()}
            >
              {actionBusy ? "Iniciando passo…" : "Executar próximo passo"}
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            disabled={suspended || accessDenied || refused(jobs.error)}
            onClick={() => {
              refresh()
              jobs.refresh()
            }}
          >
            Atualizar plano
          </Button>
        </div>
      </div>

      {(loading || jobs.checking) && (
        <p role="status" className="mt-4">
          {loading ? "Consultando plano…" : "Consultando operações do plano…"}
        </p>
      )}
      {accessDenied && !hasRefusalAlert && (
        <div className="mt-4">
          <Failure error={new ApiError(401)} />
        </div>
      )}
      {readError && (
        <div className="mt-4">
          <Failure error={readError} />
        </div>
      )}
      {actionError && (
        <div className="mt-4">
          <Failure error={actionError} />
        </div>
      )}
      {runNextUnknown && (
        <p
          role="alert"
          className="mt-4 rounded-lg border border-destructive/40 p-4 text-sm"
        >
          A resposta de execução não pôde ser confirmada (resultado
          desconhecido). O plano foi reconsultado sem repetir o envio.
        </p>
      )}
      {jobs.unknownOutcome && (
        <p
          role="alert"
          className="mt-4 rounded-lg border border-destructive/40 p-4 text-sm"
        >
          A operação de execução desapareceu ou não pôde ser confirmada
          (resultado desconhecido). O plano foi reconsultado; nenhuma nova ação
          foi reenviada automaticamente.
        </p>
      )}
      {jobs.error && (
        <div className="mt-4">
          <Failure error={jobs.error} />
        </div>
      )}
      {lastJob?.error && (
        <div className="mt-4">
          <Failure error={lastJob.error} jobFailure />
        </div>
      )}
      {lastJob && (
        <p role="status" className="mt-4 rounded-lg border p-4 text-sm">
          Operação de execução: {JOB_STATES[lastJob.status]}
        </p>
      )}
      {lastJob?.status === "SUCCEEDED" && lastJob.result && (
        <RunNextResultPanel result={lastJob.result} redact={client.redact} />
      )}

      {head && (
        <>
          <dl className="mt-4 grid gap-2 text-sm">
            <div>
              <dt className="text-muted-foreground">Identificador</dt>
              <dd className="wrap-anywhere">{client.redact(head.change_id)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Versão da especificação</dt>
              <dd className="wrap-anywhere">
                {client.redact(head.spec_version)}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Revisão da aprovação</dt>
              <dd className="tabular-data">{head.revision}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">
                SHA-256 da especificação
              </dt>
              <dd className="font-mono text-xs wrap-anywhere">
                {head.spec_sha256}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">SHA-256 do plano ativo</dt>
              <dd className="font-mono text-xs wrap-anywhere">
                {head.active_plan_sha256 ?? "Não materializado"}
              </dd>
            </div>
          </dl>

          {head.active_plan_sha256 === null ? (
            <p role="status" className="mt-5 rounded-lg border p-4 text-sm">
              Ainda não há plano ativo materializado para esta aprovação.
              Materialize o plano antes de acompanhar tickets ou execução.
            </p>
          ) : (
            <>
              <div className="mt-6 border-t pt-6">
                <h3 className="text-lg font-semibold">Tickets e tentativas</h3>
                {snapshotConflict && (
                  <div className="mt-3">
                    <Failure error={snapshotConflict} />
                  </div>
                )}
                {snapshot ? (
                  <TicketSnapshotList
                    tickets={snapshot.tickets}
                    client={client}
                    disabled={disabled}
                  />
                ) : fallbackPlan ? (
                  <TicketFallbackList
                    tickets={fallbackPlan.plan.tickets}
                    redact={client.redact}
                  />
                ) : null}
              </div>

              <IntegrationSection
                integration={effectiveIntegration}
                deliveryDetail={deliveryDetail}
                deliveryError={deliveryError}
                deliverBusy={deliverBusy}
                deliverError={deliverError}
                deliverUnknown={deliverUnknown}
                deliverMessage={deliverMessage}
                disabled={disabled}
                redact={client.redact}
                onRefresh={refresh}
                onDeliver={() => void handleDeliver()}
              />

              <PlanGitSection
                gitLoading={gitLoading}
                gitStatus={gitStatus}
                gitError={gitError}
                gitBusy={gitBusy}
                gitActionError={gitActionError}
                gitUnknown={gitUnknown}
                gitMessage={gitMessage}
                deliveryStage={deliveryDetail?.delivery.delivery_stage ?? null}
                revisionSafe={Number.isSafeInteger(head.revision)}
                disabled={disabled}
                refreshDisabled={suspended || accessDenied || refused(gitError)}
                redact={client.redact}
                onRefresh={() => void refreshGit()}
                onPromote={() => void handleGitMutation("promote")}
                onAbandon={() => void handleGitMutation("abandon")}
              />
            </>
          )}
        </>
      )}
    </section>
  )
}

export function PlansWorkspace({ token }: { token: string }) {
  const [accessDenied, setAccessDenied] = useState(false)
  const onRefused = useCallback(() => setAccessDenied(true), [])
  const client = useMemo(
    () => createPlansClient(token, onRefused),
    [token, onRefused]
  )
  const [selected, setSelected] = useState<string | null>(null)
  const [version, setVersion] = useState(0)
  const onListRefresh = useCallback(() => setVersion((v) => v + 1), [])

  return (
    <div className="grid min-w-0 gap-6 rounded-lg border bg-card p-5 md:grid-cols-[15rem_minmax(0,1fr)] md:p-6">
      <PlanList
        client={client}
        selected={selected}
        version={version}
        suspended={accessDenied}
        onSelect={setSelected}
      />
      {selected ? (
        <PlanDetail
          key={selected}
          changeId={selected}
          client={client}
          token={token}
          accessDenied={accessDenied}
          onRefused={onRefused}
          onListRefresh={onListRefresh}
        />
      ) : (
        <section className="py-8" aria-labelledby="plans-welcome">
          <h2 id="plans-welcome" className="text-xl font-semibold">
            Planos, execução e Git local
          </h2>
          <p className="mt-3 max-w-prose text-muted-foreground">
            Selecione um plano na lista para acompanhar tickets, tentativas,
            orquestração passo a passo, entrega da integração e estado da branch
            gerenciada pelo Core.
          </p>
        </section>
      )}
    </div>
  )
}
