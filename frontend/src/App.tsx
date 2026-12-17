import { ChevronLeft, ChevronRight } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"

import {
  ApiError,
  createClient,
  type Client,
  type Explanation,
  type Health,
  type Page,
} from "@/api/client"
import { AccentThemeToggle } from "@/components/accent-theme-toggle"
import { ModeToggle } from "@/components/mode-toggle"
import { DiscoveryWorkspace } from "@/components/discovery-workspace"
import { PlansWorkspace } from "@/components/plans-workspace"
import { Button } from "@/components/ui/button"

const PAGE_SIZE = 10
const STATES: Record<string, string> = {
  PENDING: "Pendente",
  IN_PROGRESS: "Em andamento",
  BLOCKED: "Bloqueada",
  DONE: "Concluída",
}
const STAGES: Record<string, string> = {
  PENDING: "Pendente",
  IMPLEMENTED: "Implementada",
  TESTED: "Testada",
  ACCEPTED: "Aceita",
  DELIVERED: "Entregue",
}
const EXPLANATION_LABELS = {
  what_happened: "O que aconteceu",
  why_it_matters: "Por que importa",
  what_was_verified: "O que foi verificado",
  safe_next_action: "Próxima ação",
} satisfies Record<keyof Explanation, string>

type Result<T> = { data: T } | { error: ApiError } | null

function useRead<T>(read: (signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<Result<T>>(null)

  useEffect(() => {
    const controller = new AbortController()
    void read(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ data })
      },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({
            error: error instanceof ApiError ? error : new ApiError(null),
          })
        }
      }
    )
    return () => controller.abort()
  }, [read])

  return result
}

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
              <dd className="wrap-break-word">{explanation[key]}</dd>
            </div>
          )
      )}
    </dl>
  )
}

function ReadError({ error }: { error: ApiError }) {
  let message =
    "O UDH está indisponível. Verifique se ele está em execução e tente novamente."
  if (error.status === 401 || error.status === 403) {
    message =
      "A sessão foi recusada. Reabra a interface pelo endereço fornecido pelo UDH."
  } else if (error.status === 404) {
    message = "A execução não foi encontrada."
  }

  return (
    <div role="alert" className="rounded-md border border-destructive/40 p-3">
      <p>{message}</p>
      <ExplanationFields explanation={error.explanation} />
    </div>
  )
}

function HealthPanel({ client }: { client: Client }) {
  const result = useRead<Health>(client.overview)
  return (
    <section
      aria-labelledby="health-title"
      className="rounded-lg border bg-card p-5"
    >
      <h2 id="health-title" className="text-lg font-semibold">
        Saúde do ambiente
      </h2>
      <div className="mt-2">
        {!result && <p role="status">Consultando o ambiente…</p>}
        {result &&
          ("error" in result ? (
            <ReadError error={result.error} />
          ) : (
            <>
              <p className="font-medium">{result.data.status_label}</p>
              <p className="text-sm text-muted-foreground">
                {result.data.checks_ready} de {result.data.checks_total}{" "}
                verificações prontas
              </p>
              {result.data.alerts.map((alert, index) => (
                <ExplanationFields key={index} explanation={alert} />
              ))}
            </>
          ))}
      </div>
    </section>
  )
}

function RunPage({
  client,
  offset,
  selected,
  onPage,
  onSelect,
}: {
  client: Client
  offset: number
  selected: string | null
  onPage: (offset: number) => void
  onSelect: (id: string) => void
}) {
  const read = useMemo(
    () => (signal: AbortSignal) => client.runs(PAGE_SIZE, offset, signal),
    [client, offset]
  )
  const result = useRead<Page>(read)
  const page = result && "data" in result ? result.data : null

  return (
    <>
      {!result && <p role="status">Carregando execuções…</p>}
      {result && "error" in result && <ReadError error={result.error} />}
      {page?.runs.length === 0 && (
        <p>Nenhuma execução encontrada nesta página.</p>
      )}
      {page && page.runs.length > 0 && (
        <ul className="grid gap-2">
          {page.runs.map((run) => (
            <li key={run.run_id}>
              <Button
                type="button"
                variant="outline"
                aria-pressed={selected === run.run_id}
                className="h-auto w-full justify-between gap-3 px-3 py-2 text-left whitespace-normal aria-pressed:border-primary"
                onClick={() => onSelect(run.run_id)}
              >
                <span className="min-w-0 wrap-break-word">{run.spec_id}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {STATES[run.state] ?? run.state}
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
          disabled={offset === 0}
          onClick={() => onPage(Math.max(0, offset - PAGE_SIZE))}
        >
          <ChevronLeft aria-hidden="true" />
          Anterior
        </Button>
        {page && (
          <p
            role="status"
            className="text-center text-sm text-muted-foreground"
          >
            Página {Math.floor(page.offset / PAGE_SIZE) + 1} · {page.total} no
            total
          </p>
        )}
        <Button
          type="button"
          variant="outline"
          disabled={!page?.has_more}
          onClick={() => onPage(offset + PAGE_SIZE)}
        >
          Próxima
          <ChevronRight aria-hidden="true" />
        </Button>
      </nav>
    </>
  )
}

function RunDetail({ client, id }: { client: Client; id: string }) {
  const read = useMemo(
    () => (signal: AbortSignal) => client.detail(id, signal),
    [client, id]
  )
  const result = useRead(read)
  if (!result) return <p role="status">Carregando detalhes…</p>
  if ("error" in result) return <ReadError error={result.error} />

  const { run, delivery_stage, block_explanation, delivery_explanation } =
    result.data
  return (
    <>
      <p className="font-medium wrap-break-word">{run.spec_id}</p>
      <dl className="mt-3 grid gap-2 text-sm">
        <div>
          <dt className="text-muted-foreground">Estado</dt>
          <dd>{STATES[run.state] ?? run.state}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Etapa da entrega</dt>
          <dd>{STAGES[delivery_stage] ?? delivery_stage}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Versão da especificação</dt>
          <dd>{run.spec_version}</dd>
        </div>
        {run.ticket_id && (
          <div>
            <dt className="text-muted-foreground">Ticket</dt>
            <dd>{run.ticket_id}</dd>
          </div>
        )}
        <div>
          <dt className="text-muted-foreground">Criada em</dt>
          <dd>
            <time dateTime={run.created_at}>{run.created_at}</time>
          </dd>
        </div>
      </dl>
      <ExplanationFields explanation={block_explanation} />
      <ExplanationFields explanation={delivery_explanation} />
    </>
  )
}

function GuidedView({ client }: { client: Client }) {
  const runsTitle = useRef<HTMLHeadingElement>(null)
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<string | null>(null)
  return (
    <>
      <HealthPanel client={client} />
      <div className="grid gap-4 md:grid-cols-2">
        <section
          aria-labelledby="runs-title"
          className="min-w-0 rounded-lg border bg-card p-5"
        >
          <h2
            ref={runsTitle}
            tabIndex={-1}
            id="runs-title"
            className="mb-3 text-lg font-semibold focus-visible:outline-2 focus-visible:outline-ring"
          >
            Execuções
          </h2>
          <RunPage
            key={offset}
            client={client}
            offset={offset}
            selected={selected}
            onPage={(next) => {
              setSelected(null)
              setOffset(next)
              runsTitle.current?.focus()
            }}
            onSelect={setSelected}
          />
        </section>
        <section
          aria-labelledby="detail-title"
          className="min-w-0 rounded-lg border bg-card p-5"
        >
          <h2 id="detail-title" className="mb-3 text-lg font-semibold">
            Detalhes da execução
          </h2>
          {selected ? (
            <RunDetail key={selected} client={client} id={selected} />
          ) : (
            <p className="text-muted-foreground">
              Selecione uma execução na lista.
            </p>
          )}
        </section>
      </div>
    </>
  )
}

export default function App({ token }: { token: string | null }) {
  const [area, setArea] = useState<"runs" | "discovery" | "plans">("runs")
  const client = useMemo(() => (token ? createClient(token) : null), [token])
  return (
    <main className="mx-auto grid max-w-5xl gap-4 px-4 py-8 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-4 pb-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          Universal Dev Harness
        </h1>
        <div className="flex flex-wrap gap-3">
          <ModeToggle />
          <AccentThemeToggle />
        </div>
      </header>
      {client ? (
        <>
          <nav
            aria-label="Áreas do UDH"
            className="flex flex-wrap gap-2 border-b pb-3"
          >
            <Button
              variant={area === "runs" ? "default" : "ghost"}
              aria-pressed={area === "runs"}
              onClick={() => setArea("runs")}
            >
              Execuções
            </Button>
            <Button
              variant={area === "discovery" ? "default" : "ghost"}
              aria-pressed={area === "discovery"}
              onClick={() => setArea("discovery")}
            >
              Minha ideia
            </Button>
            <Button
              variant={area === "plans" ? "default" : "ghost"}
              aria-pressed={area === "plans"}
              onClick={() => setArea("plans")}
            >
              Planos
            </Button>
          </nav>
          {area === "runs" ? (
            <GuidedView client={client} />
          ) : area === "discovery" ? (
            <DiscoveryWorkspace token={token!} />
          ) : (
            <PlansWorkspace token={token!} />
          )}
        </>
      ) : (
        <p role="status" className="rounded-lg border bg-card p-5">
          Sessão ausente. Reabra a interface pelo endereço fornecido pelo UDH.
        </p>
      )}
    </main>
  )
}
