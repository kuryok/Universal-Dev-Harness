import {
  Component,
  type ErrorInfo,
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react"
import {
  Activity,
  BookOpen,
  Compass,
  Cpu,
  Layers,
  ListChecks,
  PackageCheck,
  Palette,
  PlayCircle,
  Search,
  Sparkles,
  Wrench,
} from "lucide-react"

import { createClient, isSessionRefusalError, record } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import { planGenerationKey } from "@/api/endpoints/plans"
import type { JobRecord } from "@/api/types"
import { AccentThemeToggle } from "@/components/accent-theme-toggle"
import { ModeToggle } from "@/components/mode-toggle"
import { Button } from "@/components/ui/button"
import {
  AppearancePanel,
  ModalDialog,
  ReadError,
  StateBadge,
} from "@/components/udh/shared"
import { ProjectSwitcher } from "@/features/projects/ProjectSwitcher"
import { RunsWorkspace } from "@/features/runs/RunsWorkspace"
import { useJobTracker } from "@/hooks/use-job-tracker"
import { cn } from "@/lib/utils"

const DiscoveryView = lazy(() =>
  import("@/features/discovery/DiscoveryView").then((m) => ({
    default: m.DiscoveryView,
  }))
)
const PlansView = lazy(() =>
  import("@/features/plans/PlansView").then((m) => ({ default: m.PlansView }))
)
const DeliveryView = lazy(() =>
  import("@/features/delivery/DeliveryView").then((m) => ({
    default: m.DeliveryView,
  }))
)
const KnowledgeView = lazy(() =>
  import("@/features/knowledge/KnowledgeView").then((m) => ({
    default: m.KnowledgeView,
  }))
)
const RuntimeView = lazy(() =>
  import("@/features/runtime/RuntimeView").then((m) => ({
    default: m.RuntimeView,
  }))
)

type SectionId =
  "runs" | "discovery" | "plans" | "delivery" | "knowledge" | "runtime"

const NAV_ITEMS: ReadonlyArray<{
  id: SectionId
  label: string
  shortLabel: string
  icon: typeof PlayCircle
}> = [
  {
    id: "runs",
    label: "Visão Geral & Execuções",
    shortLabel: "Execuções",
    icon: PlayCircle,
  },
  {
    id: "discovery",
    label: "Descoberta Guiada",
    shortLabel: "Descoberta",
    icon: Compass,
  },
  {
    id: "plans",
    label: "Planos & Tickets",
    shortLabel: "Planos",
    icon: ListChecks,
  },
  {
    id: "delivery",
    label: "Entregas & Apps",
    shortLabel: "Entregas",
    icon: PackageCheck,
  },
  {
    id: "knowledge",
    label: "Docs & Skills",
    shortLabel: "Docs",
    icon: BookOpen,
  },
  {
    id: "runtime",
    label: "Ambiente & Jobs",
    shortLabel: "Ambiente",
    icon: Cpu,
  },
]

function readUiMode(): "guided" | "engineering" {
  try {
    return localStorage.getItem("udh.uiMode") === "engineering"
      ? "engineering"
      : "guided"
  } catch {
    return "guided"
  }
}

class SectionErrorBoundary extends Component<
  {
    resetKey: string
    redact: (text: string) => string
    onBack: () => void
    children: ReactNode
  },
  { errorMessage: string | null }
> {
  state: { errorMessage: string | null } = { errorMessage: null }

  static getDerivedStateFromError(error: Error) {
    return { errorMessage: error.message || "Erro desconhecido." }
  }

  componentDidUpdate(prevProps: { resetKey: string }) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.errorMessage) {
      this.setState({ errorMessage: null })
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    const safeMsg = this.props.redact(error.message || "")
    const safeStack = this.props.redact(info.componentStack || "")
    console.error("Section render error:", safeMsg, safeStack)
  }

  render() {
    if (this.state.errorMessage !== null) {
      return (
        <div
          role="alert"
          className="space-y-3 rounded-xl border border-destructive/40 bg-destructive/10 p-4 text-xs"
        >
          <p className="font-semibold text-destructive">
            Erro inesperado ao renderizar este módulo.
          </p>
          <p className="wrap-break-word text-muted-foreground">
            {this.props.redact(this.state.errorMessage)}
          </p>
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => this.setState({ errorMessage: null })}
            >
              Tentar novamente
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={() => {
                this.setState({ errorMessage: null })
                this.props.onBack()
              }}
            >
              Voltar para Execuções
            </Button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

export default function App({ token }: { token: string | null }) {
  const [manualToken, setManualToken] = useState<string | null>(null)
  const [tokenInput, setTokenInput] = useState("")
  const [tokenFormatError, setTokenFormatError] = useState<string | null>(null)
  const activeToken = token ?? manualToken

  const api = useMemo(() => {
    if (!activeToken) return null
    return createUdhApi(createClient(activeToken))
  }, [activeToken])

  const [section, setSection] = useState<SectionId>("runs")
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)
  const [projectScope, setProjectScope] = useState({
    projectId: "initial",
    epoch: 0,
  })
  const projectScopeKey = `${projectScope.projectId}:${projectScope.epoch}`
  const [uiMode, setUiMode] = useState<"guided" | "engineering">(readUiMode)
  const [appearanceOpen, setAppearanceOpen] = useState(false)
  const [commandsOpen, setCommandsOpen] = useState(false)
  const [lastSettledJob, setLastSettledJob] = useState<JobRecord | null>(null)
  const [settledTick, setSettledTick] = useState(0)
  const [planResults, setPlanResults] = useState<{
    api: typeof api
    jobs: ReadonlyMap<string, JobRecord>
  } | null>(null)
  const submittedPlanJobs = useRef(new Map<string, string>())

  useEffect(() => {
    submittedPlanJobs.current.clear()
  }, [api])

  const handleSettled = useCallback(
    (job: JobRecord) => {
      setLastSettledJob(job)
      setSettledTick((t) => t + 1)
      if (job.kind !== "PLAN_RUN_NEXT") return

      const submittedGeneration = submittedPlanJobs.current.get(job.job_id)
      submittedPlanJobs.current.delete(job.job_id)
      const result = record(job.result) ? job.result : null
      const generation =
        submittedGeneration ??
        (result &&
        typeof result.change_id === "string" &&
        typeof result.spec_version === "string" &&
        typeof result.spec_sha256 === "string" &&
        typeof result.approval_revision === "number" &&
        typeof result.plan_sha256 === "string"
          ? planGenerationKey(result.change_id, {
              spec_version: result.spec_version,
              spec_sha256: result.spec_sha256,
              approval_revision: result.approval_revision,
              plan_sha256: result.plan_sha256,
            })
          : null)
      if (!generation) return

      setPlanResults((previous) => {
        const jobs = new Map(previous?.api === api ? previous.jobs : undefined)
        jobs.set(generation, job)
        return { api, jobs }
      })
    },
    [api]
  )

  const handleProjectSwitched = useCallback((nextProjectId: string) => {
    submittedPlanJobs.current.clear()
    setSelectedRunId(null)
    setLastSettledJob(null)
    setSettledTick(0)
    setPlanResults(null)
    setProjectScope((prev) => ({
      projectId: nextProjectId,
      epoch: prev.epoch + 1,
    }))
  }, [])

  const {
    jobs,
    events,
    hasActive,
    pollError,
    trackerNotice,
    trackJob,
    refreshJobs,
    cancelJob,
  } = useJobTracker(api, handleSettled, projectScopeKey)

  const trackPlanJob = useCallback(
    (job: JobRecord, generation: string) => {
      submittedPlanJobs.current.set(job.job_id, generation)
      trackJob(job)
    },
    [trackJob]
  )

  useEffect(() => {
    try {
      localStorage.setItem("udh.uiMode", uiMode)
    } catch {
      /* ignore restricted storage */
    }
  }, [uiMode])

  useEffect(() => {
    if (!api) return
    function onKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        setCommandsOpen((v) => !v)
      }
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [api])

  const openRunFromPlan = useCallback((runId: string) => {
    setSelectedRunId(runId)
    setSection("runs")
  }, [])

  if (!api) {
    return (
      <main className="mx-auto grid max-w-5xl gap-4 px-4 py-8 sm:px-6">
        <header className="flex flex-wrap items-center justify-between gap-4 pb-2">
          <div className="flex items-center gap-2">
            <Layers className="size-6 text-primary" aria-hidden="true" />
            <h1 className="text-2xl font-semibold tracking-tight">
              Universal Dev Harness
            </h1>
          </div>
          <div className="flex flex-wrap gap-3">
            <ModeToggle />
            <AccentThemeToggle />
          </div>
        </header>
        <div role="status" className="space-y-3 rounded-xl border bg-card p-5">
          <p>
            Sessão ausente. Reabra a interface pelo endereço fornecido pelo UDH.
          </p>
          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer font-medium">
              Conectar token manualmente (somente em memória)
            </summary>
            <form
              className="mt-3 space-y-2"
              onSubmit={(e) => {
                e.preventDefault()
                const clean = tokenInput.trim()
                if (/^[A-Za-z0-9_-]{16,128}$/.test(clean)) {
                  setTokenFormatError(null)
                  setTokenInput("")
                  setManualToken(clean)
                } else {
                  setTokenFormatError(
                    "Formato de token inválido. Informe de 16 a 128 caracteres alfanuméricos, '_' ou '-' (sem o prefixo #token=)."
                  )
                }
              }}
            >
              <div className="flex flex-wrap gap-2">
                <label htmlFor="udh-manual-token" className="sr-only">
                  Token de sessão
                </label>
                <input
                  id="udh-manual-token"
                  type="password"
                  autoComplete="off"
                  placeholder="Cole o token de sessão (#token=...)"
                  value={tokenInput}
                  onChange={(e) => {
                    setTokenInput(e.target.value)
                    if (tokenFormatError) setTokenFormatError(null)
                  }}
                  className="min-w-0 flex-1 rounded-md border border-input bg-background px-2.5 py-1.5 text-base sm:text-xs"
                />
                <Button type="submit" size="sm">
                  Conectar
                </Button>
              </div>
              {tokenFormatError && (
                <p role="alert" className="text-xs text-destructive">
                  {tokenFormatError}
                </p>
              )}
            </form>
          </details>
        </div>
      </main>
    )
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b bg-background/95 backdrop-blur-xs">
        <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-2 px-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            <Layers
              className="size-5 shrink-0 text-primary"
              aria-hidden="true"
            />
            <h1 className="truncate text-base font-semibold tracking-tight sm:text-lg">
              Universal Dev Harness
            </h1>
            <ProjectSwitcher
              api={api}
              uiMode={uiMode}
              onProjectSwitched={handleProjectSwitched}
            />
            <span className="hidden rounded-full border bg-muted/50 px-2 py-0.5 text-[11px] font-medium text-muted-foreground sm:inline-flex">
              {uiMode === "guided" ? "Modo Guiado" : "Modo Engenharia"}
            </span>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2">
            {hasActive && (
              <Button
                type="button"
                size="xs"
                variant="outline"
                aria-label="Jobs ativos"
                onClick={() => setSection("runtime")}
              >
                <Activity
                  className="size-3.5 animate-pulse text-primary"
                  aria-hidden="true"
                />
                <span className="hidden sm:inline">Jobs ativos</span>
              </Button>
            )}

            <Button
              type="button"
              size="sm"
              variant="outline"
              aria-label={`Alternar modo (atual: ${uiMode === "guided" ? "Guiado" : "Engenharia"})`}
              onClick={() =>
                setUiMode((m) => (m === "guided" ? "engineering" : "guided"))
              }
            >
              {uiMode === "guided" ? (
                <Sparkles aria-hidden="true" />
              ) : (
                <Wrench aria-hidden="true" />
              )}
              <span className="hidden md:inline">
                {uiMode === "guided" ? "Guiado" : "Engenharia"}
              </span>
            </Button>

            <Button
              type="button"
              size="sm"
              variant="outline"
              title="Comandos (Ctrl+K)"
              aria-label="Abrir comandos rápidos"
              onClick={() => setCommandsOpen(true)}
            >
              <Search aria-hidden="true" />
              <span className="hidden lg:inline">Comandos</span>
              <kbd className="hidden rounded bg-muted px-1 text-[10px] lg:inline">
                Ctrl K
              </kbd>
            </Button>

            <Button
              type="button"
              size="sm"
              variant="ghost"
              title="Aparência"
              aria-label="Aparência"
              onClick={() => setAppearanceOpen(true)}
            >
              <Palette aria-hidden="true" />
              <span className="hidden sm:inline">Aparência</span>
            </Button>
          </div>
        </div>

        {/* Tablet & Mobile horizontal nav */}
        <nav
          aria-label="Navegação principal"
          className="flex gap-1 overflow-x-auto border-t px-3 py-1.5 lg:hidden"
        >
          {NAV_ITEMS.map(({ id, shortLabel, icon: Icon }) => (
            <Button
              key={id}
              type="button"
              size="xs"
              variant={section === id ? "secondary" : "ghost"}
              aria-current={section === id ? "page" : undefined}
              className="shrink-0"
              onClick={() => setSection(id)}
            >
              <Icon className="size-3.5" aria-hidden="true" />
              {shortLabel}
            </Button>
          ))}
        </nav>
      </header>

      <div className="mx-auto flex w-full max-w-[1440px] flex-1 gap-5 px-3 py-4 sm:px-5 sm:py-5">
        {/* Desktop sidebar */}
        <aside className="hidden w-56 shrink-0 flex-col gap-1 lg:flex">
          <nav aria-label="Menu lateral" className="grid gap-1">
            {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
              <Button
                key={id}
                type="button"
                variant={section === id ? "secondary" : "ghost"}
                aria-current={section === id ? "page" : undefined}
                className={cn(
                  "justify-start gap-2.5 px-3",
                  section === id && "font-semibold"
                )}
                onClick={() => setSection(id)}
              >
                <Icon className="size-4" aria-hidden="true" />
                <span className="truncate">{label}</span>
              </Button>
            ))}
          </nav>

          {lastSettledJob && (
            <div className="mt-4 rounded-xl border bg-card p-3 text-xs">
              <p className="font-medium">Último job</p>
              <p className="truncate text-muted-foreground">
                {lastSettledJob.kind}
              </p>
              <div className="mt-1">
                <StateBadge value={lastSettledJob.status} />
              </div>
              {lastSettledJob.status === "FAILED" &&
                (lastSettledJob.error?.reason_code ||
                  lastSettledJob.error?.error) && (
                  <p className="mt-1.5 text-[11px] wrap-break-word text-destructive">
                    {lastSettledJob.error.reason_code
                      ? `${lastSettledJob.error.reason_code}: `
                      : ""}
                    {lastSettledJob.error.error ??
                      lastSettledJob.error.message ??
                      ""}
                  </p>
                )}
            </div>
          )}
        </aside>

        <main className="min-w-0 flex-1 space-y-3">
          {lastSettledJob && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card px-3 py-2 text-xs lg:hidden">
              <div className="min-w-0">
                <span className="font-medium">Último job:</span>{" "}
                <span className="text-muted-foreground">
                  {lastSettledJob.kind}
                </span>
              </div>
              <StateBadge value={lastSettledJob.status} />
            </div>
          )}

          {section !== "runtime" && trackerNotice && (
            <div
              role="alert"
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200"
            >
              {trackerNotice}
            </div>
          )}

          {section !== "runtime" &&
            pollError &&
            isSessionRefusalError(pollError) && (
              <ReadError error={pollError} onRetry={() => void refreshJobs()} />
            )}

          <SectionErrorBoundary
            resetKey={`${projectScopeKey}:${section}`}
            redact={api.client.redact}
            onBack={() => setSection("runs")}
          >
            {section === "runs" && (
              <RunsWorkspace
                key={projectScopeKey}
                api={api}
                uiMode={uiMode}
                jobs={jobs}
                selectedId={selectedRunId}
                onSelectId={setSelectedRunId}
                onTrackJob={trackJob}
                settledTick={settledTick}
              />
            )}

            {section !== "runs" && (
              <Suspense
                fallback={
                  <p
                    role="status"
                    className="p-4 text-sm text-muted-foreground"
                  >
                    Carregando módulo…
                  </p>
                }
              >
                {section === "discovery" && (
                  <DiscoveryView
                    key={projectScopeKey}
                    api={api}
                    uiMode={uiMode}
                    onTrackJob={trackJob}
                    lastSettledJob={lastSettledJob}
                    settledTick={settledTick}
                  />
                )}
                {section === "plans" && (
                  <PlansView
                    key={projectScopeKey}
                    api={api}
                    uiMode={uiMode}
                    onTrackJob={trackPlanJob}
                    onOpenRun={openRunFromPlan}
                    settledPlanJobs={
                      planResults?.api === api ? planResults.jobs : undefined
                    }
                    settledTick={settledTick}
                  />
                )}
                {section === "delivery" && (
                  <DeliveryView
                    key={projectScopeKey}
                    api={api}
                    uiMode={uiMode}
                    onTrackJob={trackJob}
                    settledTick={settledTick}
                  />
                )}
                {section === "knowledge" && (
                  <KnowledgeView
                    key={projectScopeKey}
                    api={api}
                    uiMode={uiMode}
                  />
                )}
                {section === "runtime" && (
                  <RuntimeView
                    key={projectScopeKey}
                    api={api}
                    uiMode={uiMode}
                    jobs={jobs}
                    events={events}
                    pollError={pollError}
                    trackerNotice={trackerNotice}
                    onTrackJob={trackJob}
                    onRefreshJobs={refreshJobs}
                    onCancelJob={cancelJob}
                    settledTick={settledTick}
                  />
                )}
              </Suspense>
            )}
          </SectionErrorBoundary>
        </main>
      </div>

      <ModalDialog
        open={appearanceOpen}
        title="Aparência"
        onClose={() => setAppearanceOpen(false)}
      >
        <AppearancePanel />
      </ModalDialog>

      <ModalDialog
        open={commandsOpen}
        title="Comandos rápidos"
        onClose={() => setCommandsOpen(false)}
      >
        <div className="grid gap-1">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
            <Button
              key={id}
              type="button"
              variant="ghost"
              className="justify-start gap-2"
              onClick={() => {
                setSection(id)
                setCommandsOpen(false)
              }}
            >
              <Icon className="size-4" aria-hidden="true" />
              {label}
            </Button>
          ))}
          <Button
            type="button"
            variant="ghost"
            className="justify-start gap-2"
            onClick={() => {
              setUiMode((m) => (m === "guided" ? "engineering" : "guided"))
              setCommandsOpen(false)
            }}
          >
            {uiMode === "guided" ? (
              <Wrench aria-hidden="true" />
            ) : (
              <Sparkles aria-hidden="true" />
            )}
            Alternar para modo {uiMode === "guided" ? "Engenharia" : "Guiado"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="justify-start gap-2"
            onClick={() => {
              setCommandsOpen(false)
              setAppearanceOpen(true)
            }}
          >
            <Palette aria-hidden="true" />
            Configurar aparência
          </Button>
        </div>
      </ModalDialog>
    </div>
  )
}
