import { useCallback, useEffect, useRef, useState } from "react"
import {
  AlertTriangle,
  ExternalLink,
  FileText,
  PackageCheck,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Shield,
  Square,
  Trash2,
} from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import { validateProtectedAccessUrl } from "@/api/endpoints/delivery"
import type {
  JobRecord,
  ModalityDeliveryRecord,
  ProtectedAppRecord,
} from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ModalDialog,
  ReadError,
  StateBadge,
  UntrustedNotice,
} from "@/components/udh/shared"

const EMPTY_INSTALL_FORM = {
  app_id: "",
  run_id: "",
  artifact_digest: "",
  stack_profile: "python3-stdlib-web-v1",
}

const EMPTY_EXPORT_FORM = {
  run_id: "",
  artifact_digest: "",
}

export function DeliveryView({
  api,
  uiMode = "engineering",
  onTrackJob,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode?: "guided" | "engineering"
  onTrackJob: (job: JobRecord) => void
  settledTick?: number
}) {
  const [subView, setSubView] = useState<"apps" | "deliveries">("apps")
  const [apps, setApps] = useState<ProtectedAppRecord[]>([])
  const [deliveries, setDeliveries] = useState<ModalityDeliveryRecord[]>([])
  const [inspectedApp, setInspectedApp] = useState<ProtectedAppRecord | null>(
    null
  )
  const [appEventsState, setAppEventsState] = useState<{
    appId: string
    events: Array<Record<string, unknown>>
  } | null>(null)
  const [inspectedDelivery, setInspectedDelivery] =
    useState<ModalityDeliveryRecord | null>(null)
  const [deliveryEventsState, setDeliveryEventsState] = useState<{
    deliveryId: string
    events: Array<Record<string, unknown>>
  } | null>(null)
  const [guideDataState, setGuideDataState] = useState<{
    deliveryId: string
    content: string
    guide_sha256: string
  } | null>(null)

  const [accessUrlError, setAccessUrlError] = useState<string | null>(null)
  const [manualAccessLink, setManualAccessLink] = useState<{
    appId: string
    url: string
  } | null>(null)

  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [installOpen, setInstallOpen] = useState(false)
  const [installForm, setInstallForm] = useState(EMPTY_INSTALL_FORM)

  const [removeTarget, setRemoveTarget] = useState<ProtectedAppRecord | null>(
    null
  )

  const [appMutation, setAppMutation] = useState<{
    mode: "update" | "reinstall"
    app: ProtectedAppRecord
    run_id: string
    artifact_digest: string
    stack_profile: string
  } | null>(null)

  const [staleTarget, setStaleTarget] = useState<{
    delivery: ModalityDeliveryRecord
    reason_code: string
    detail: string
  } | null>(null)

  const [exportOpen, setExportOpen] = useState(false)
  const [exportForm, setExportForm] = useState(EMPTY_EXPORT_FORM)

  const [purgeStep, setPurgeStep] = useState<{
    app: ProtectedAppRecord
    expected_revision: number
    warning: string
    confirmation_phrase: string
    confirmation_sha256: string
    typed_phrase: string
  } | null>(null)

  const loadAll = useCallback(
    async (signal?: AbortSignal) => {
      setError(null)
      const [appsRes, delivRes] = await Promise.allSettled([
        api.delivery.listProtectedApps(signal),
        api.delivery.listDeliveries({}, signal),
      ])
      if (signal?.aborted) return

      if (appsRes.status === "fulfilled") {
        setApps(appsRes.value.apps)
      } else if (
        appsRes.reason instanceof ApiError &&
        !appsRes.reason.isAbort &&
        appsRes.reason.reasonCode !== "PROTECTED_DATA_ROOT_UNCONFIGURED"
      ) {
        setError(appsRes.reason)
      }
      if (delivRes.status === "fulfilled") {
        setDeliveries(delivRes.value.deliveries)
      } else if (
        delivRes.reason instanceof ApiError &&
        !delivRes.reason.isAbort
      ) {
        setError(delivRes.reason)
      }
    },
    [api]
  )

  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([
      api.delivery.listProtectedApps(controller.signal),
      api.delivery.listDeliveries({}, controller.signal),
    ]).then(([appsRes, delivRes]) => {
      if (controller.signal.aborted) return
      let nextErr: ApiError | null = null
      if (appsRes.status === "fulfilled") {
        setApps(appsRes.value.apps)
      } else if (
        appsRes.reason instanceof ApiError &&
        !appsRes.reason.isAbort &&
        appsRes.reason.reasonCode !== "PROTECTED_DATA_ROOT_UNCONFIGURED"
      ) {
        nextErr = appsRes.reason
      }
      if (delivRes.status === "fulfilled") {
        setDeliveries(delivRes.value.deliveries)
      } else if (
        delivRes.reason instanceof ApiError &&
        !delivRes.reason.isAbort
      ) {
        nextErr = delivRes.reason
      }
      setError(nextErr)
    })
    return () => {
      controller.abort()
    }
  }, [api, settledTick])

  async function act(msg: string, fn: () => Promise<void>) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    setAccessUrlError(null)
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
    setAccessUrlError(null)
    try {
      await fn()
      setStatusMsg(msg)
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    }
  }

  async function handleOpenProtectedApp(app: ProtectedAppRecord) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    setAccessUrlError(null)
    setManualAccessLink(null)
    try {
      const g = await api.delivery.issueProtectedAccessGrant(app.app_id)
      const expectedOrigin =
        typeof window !== "undefined" ? window.location.origin : undefined
      const validation = validateProtectedAccessUrl(g.access_url, {
        expectedOrigin,
        containsSecret: api.client.containsToken,
      })
      if (!validation.ok) {
        setAccessUrlError(validation.error)
        return
      }
      window.open(validation.url, "_blank", "noopener,noreferrer")
      setManualAccessLink({
        appId: app.app_id,
        url: validation.url,
      })
    } catch (err) {
      if (!(err instanceof ApiError && err.isAbort)) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      }
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold">
            Entregas &amp; Aplicativos Protegidos
          </h2>
          <p className="text-xs text-muted-foreground">
            {uiMode === "guided"
              ? "Instale e execute aplicativos com isolamento e dados persistentes, ou exporte pacotes com guia de uso."
              : "Apps persistentes isolados em a-<id>.localhost (B3.8) e pacotes exportados com GUIDE.md (B3.9)."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant={subView === "apps" ? "default" : "outline"}
            onClick={() => setSubView("apps")}
          >
            <Shield />
            Apps Protegidos ({apps.length})
          </Button>
          <Button
            type="button"
            size="sm"
            variant={subView === "deliveries" ? "default" : "outline"}
            onClick={() => setSubView("deliveries")}
          >
            <PackageCheck />
            Modalidades ({deliveries.length})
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
      {accessUrlError && (
        <div
          role="alert"
          className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs font-medium text-destructive"
        >
          {accessUrlError}
        </div>
      )}
      {manualAccessLink && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/40 bg-primary/5 px-3 py-2 text-xs"
        >
          <span className="min-w-0 wrap-break-word">
            Se a aba do aplicativo não abriu, use o link de acesso único abaixo
            (válido por até 60 segundos).
          </span>
          <a
            href={manualAccessLink.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-primary bg-primary/10 px-2.5 py-1 font-medium text-primary hover:bg-primary/15"
          >
            Abrir aplicativo manualmente
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
        </div>
      )}
      {error && <ReadError error={error} onRetry={() => void loadAll()} />}

      {subView === "apps" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Aplicativos instalados</h3>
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
              {uiMode === "engineering" && (
                <Button
                  type="button"
                  size="sm"
                  disabled={busy}
                  onClick={() => setInstallOpen(true)}
                >
                  <Plus />
                  Instalar app protegido
                </Button>
              )}
            </div>
          </div>

          {apps.length === 0 ? (
            <p className="rounded-xl border bg-card p-4 text-sm text-muted-foreground">
              {uiMode === "guided"
                ? "Nenhum aplicativo protegido instalado neste ambiente."
                : "Nenhum aplicativo protegido instalado (ou configure --protected-data-root no servidor)."}
            </p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {apps.map((app) => {
                const isInstalled = app.status === "INSTALLED"
                const canOpen = isInstalled && app.running === true
                return (
                  <div
                    key={app.app_id}
                    className="min-w-0 space-y-3 rounded-xl border bg-card p-4 text-xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold break-all">
                          {app.app_id}
                        </p>
                        <p className="text-muted-foreground">
                          Run <code>{app.run_id.slice(0, 8)}</code> · rev{" "}
                          {app.revision}
                          {app.running === true
                            ? " · Em execução"
                            : app.running === false
                              ? " · Parado"
                              : ""}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        <StateBadge value={app.status} />
                        <StateBadge value={app.data_status} />
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Button
                        type="button"
                        size="xs"
                        disabled={busy || !canOpen}
                        title={
                          canOpen
                            ? "Abrir aplicativo protegido em nova aba"
                            : "Inicie o aplicativo protegido antes de abrir"
                        }
                        onClick={() => void handleOpenProtectedApp(app)}
                      >
                        <ExternalLink />
                        Abrir (nova aba)
                      </Button>
                      {isInstalled && (
                        <>
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              void act(
                                "Start assíncrono enviado (202).",
                                async () => {
                                  const res =
                                    await api.delivery.startProtectedApp(
                                      app.app_id,
                                      { async: true }
                                    )
                                  if (res.job) onTrackJob(res.job)
                                }
                              )
                            }
                          >
                            <Play />
                            Iniciar
                          </Button>
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              void act(
                                "Restart assíncrono enviado (202).",
                                async () => {
                                  const res =
                                    await api.delivery.restartProtectedApp(
                                      app.app_id,
                                      { async: true }
                                    )
                                  if (res.job) onTrackJob(res.job)
                                }
                              )
                            }
                          >
                            <RotateCcw />
                            Reiniciar
                          </Button>
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              void act("App parado.", async () => {
                                await api.delivery.stopProtectedApp(app.app_id)
                                if (manualAccessLink?.appId === app.app_id) {
                                  setManualAccessLink(null)
                                }
                              })
                            }
                          >
                            <Square />
                            Parar
                          </Button>
                        </>
                      )}
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        onClick={() =>
                          void runRead(
                            "Detalhes do app carregados.",
                            async () => {
                              const res = await api.delivery.getProtectedApp(
                                app.app_id
                              )
                              setInspectedApp(res.app)
                            }
                          )
                        }
                      >
                        Detalhes
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        onClick={() =>
                          void runRead("Eventos carregados.", async () => {
                            const ev =
                              await api.delivery.listProtectedAppEvents(
                                app.app_id
                              )
                            setAppEventsState({
                              appId: app.app_id,
                              events: ev.events,
                            })
                          })
                        }
                      >
                        Eventos
                      </Button>
                      {isInstalled && (
                        <>
                          {uiMode === "engineering" && (
                            <Button
                              type="button"
                              size="xs"
                              variant="outline"
                              disabled={busy}
                              onClick={() =>
                                setAppMutation({
                                  mode: "update",
                                  app,
                                  run_id: app.run_id,
                                  artifact_digest: app.artifact_digest,
                                  stack_profile:
                                    app.stack_profile ??
                                    "python3-stdlib-web-v1",
                                })
                              }
                            >
                              Atualizar versão
                            </Button>
                          )}
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            disabled={busy}
                            onClick={() =>
                              void act(
                                "Entrega protegida registrada.",
                                async () => {
                                  await api.delivery.recordProtectedDelivery(
                                    app.run_id,
                                    app.app_id
                                  )
                                }
                              )
                            }
                          >
                            Registrar entrega
                          </Button>
                          <Button
                            type="button"
                            size="xs"
                            variant="outline"
                            disabled={busy}
                            onClick={() => setRemoveTarget(app)}
                          >
                            Remover
                          </Button>
                        </>
                      )}
                      {app.status === "REMOVED" &&
                        app.data_status === "PRESENT" && (
                          <>
                            <Button
                              type="button"
                              size="xs"
                              variant="outline"
                              disabled={busy}
                              onClick={() =>
                                setAppMutation({
                                  mode: "reinstall",
                                  app,
                                  run_id: app.run_id,
                                  artifact_digest: app.artifact_digest,
                                  stack_profile:
                                    app.stack_profile ??
                                    "python3-stdlib-web-v1",
                                })
                              }
                            >
                              Reinstalar
                            </Button>
                            <Button
                              type="button"
                              size="xs"
                              variant="destructive"
                              disabled={busy}
                              onClick={() =>
                                void act(
                                  "Confirmação de purga emitida.",
                                  async () => {
                                    const res =
                                      await api.delivery.issuePurgeConfirmation(
                                        app.app_id
                                      )
                                    setPurgeStep({
                                      app,
                                      expected_revision:
                                        res.confirmation.expected_revision ??
                                        app.revision,
                                      warning:
                                        res.confirmation.warning ||
                                        `Esta ação apaga permanentemente os dados do aplicativo ${app.app_id}.`,
                                      confirmation_phrase:
                                        res.confirmation.confirmation_phrase,
                                      confirmation_sha256:
                                        res.confirmation.confirmation_sha256,
                                      typed_phrase: "",
                                    })
                                  }
                                )
                              }
                            >
                              <Trash2 />
                              Purgar /data
                            </Button>
                          </>
                        )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          {inspectedApp && (
            <div className="min-w-0 rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold break-all">
                Detalhes de {inspectedApp.app_id}
              </p>
              {uiMode === "engineering" ? (
                <pre className="max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                  {JSON.stringify(inspectedApp, null, 2)}
                </pre>
              ) : (
                <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <div>
                    <dt className="text-muted-foreground">Status</dt>
                    <dd className="font-medium">{inspectedApp.status}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Dados</dt>
                    <dd className="font-medium">{inspectedApp.data_status}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Em execução</dt>
                    <dd className="font-medium">
                      {inspectedApp.running ? "Sim" : "Não"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Revisão</dt>
                    <dd className="font-medium">{inspectedApp.revision}</dd>
                  </div>
                  {inspectedApp.data_label && (
                    <div className="col-span-2">
                      <dt className="text-muted-foreground">Armazenamento</dt>
                      <dd className="font-medium">{inspectedApp.data_label}</dd>
                    </div>
                  )}
                </dl>
              )}
            </div>
          )}

          {appEventsState && (
            <div className="min-w-0 rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold break-all">
                Eventos de {appEventsState.appId} (
                {appEventsState.events.length})
              </p>
              {uiMode === "engineering" ? (
                <pre className="max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                  {JSON.stringify(appEventsState.events, null, 2)}
                </pre>
              ) : appEventsState.events.length === 0 ? (
                <p className="text-muted-foreground">
                  Nenhum evento registrado.
                </p>
              ) : (
                <ul className="space-y-1">
                  {appEventsState.events.map((ev, i) => (
                    <li
                      key={i}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border bg-muted/20 px-2 py-1"
                    >
                      <span className="font-medium">
                        {String(ev.operation ?? "EVENT")}
                      </span>
                      <span className="text-muted-foreground">
                        rev {String(ev.revision ?? "—")} ·{" "}
                        {String(ev.created_at ?? "")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {subView === "deliveries" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">
              {uiMode === "guided"
                ? "Registros de entrega"
                : "Registros de entrega (v12)"}
            </h3>
            {uiMode === "engineering" && (
              <Button
                type="button"
                size="sm"
                disabled={busy}
                onClick={() => setExportOpen(true)}
              >
                <Plus />
                Exportar bundle (202)
              </Button>
            )}
          </div>

          {deliveries.length === 0 ? (
            <p className="rounded-xl border bg-card p-4 text-sm text-muted-foreground">
              Nenhuma entrega registrada ainda.
            </p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {deliveries.map((d) => (
                <div
                  key={d.delivery_id}
                  className="min-w-0 space-y-2 rounded-xl border bg-card p-4 text-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="font-semibold">
                        {d.modality === "protected"
                          ? "App Protegido"
                          : "Exportação Verificada"}
                      </p>
                      <p className="text-muted-foreground">
                        ID <code>{d.delivery_id.slice(0, 8)}</code> · Run{" "}
                        <code>{d.run_id.slice(0, 8)}</code>
                      </p>
                    </div>
                    <StateBadge value={d.status} />
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void runRead(
                          "Detalhes da entrega carregados.",
                          async () => {
                            const res = await api.delivery.getDelivery(
                              d.delivery_id
                            )
                            setInspectedDelivery(res.delivery)
                          }
                        )
                      }
                    >
                      Detalhes
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void runRead(
                          "Eventos da entrega carregados.",
                          async () => {
                            const res = await api.delivery.getDeliveryEvents(
                              d.delivery_id
                            )
                            setDeliveryEventsState({
                              deliveryId: d.delivery_id,
                              events: res.events,
                            })
                          }
                        )
                      }
                    >
                      Eventos
                    </Button>
                    {d.modality === "exported" && (
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        onClick={() =>
                          void runRead("GUIDE.md carregado.", async () => {
                            const g = await api.delivery.getDeliveryGuide(
                              d.delivery_id
                            )
                            setGuideDataState({
                              deliveryId: g.delivery_id || d.delivery_id,
                              content: g.content,
                              guide_sha256: g.guide_sha256,
                            })
                          })
                        }
                      >
                        <FileText />
                        Ler GUIDE.md
                      </Button>
                    )}
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void act(
                          uiMode === "guided"
                            ? "Atualidade da entrega verificada."
                            : "Staleness reconciliado.",
                          async () => {
                            await api.delivery.reconcileDeliveryStaleness(
                              d.delivery_id
                            )
                          }
                        )
                      }
                    >
                      {uiMode === "guided"
                        ? "Verificar atualidade"
                        : "Reconciliar staleness"}
                    </Button>
                    {uiMode === "engineering" && (
                      <Button
                        type="button"
                        size="xs"
                        variant="outline"
                        disabled={busy}
                        onClick={() =>
                          setStaleTarget({
                            delivery: d,
                            reason_code: "ARTIFACT_SUPERSEDED",
                            detail: "Marcado manualmente pelo operador.",
                          })
                        }
                      >
                        Marcar STALE
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}

          {inspectedDelivery && (
            <div className="min-w-0 rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold break-all">
                Detalhes da entrega <code>{inspectedDelivery.delivery_id}</code>
              </p>
              {uiMode === "engineering" ? (
                <pre className="max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                  {JSON.stringify(inspectedDelivery, null, 2)}
                </pre>
              ) : (
                <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <div>
                    <dt className="text-muted-foreground">Modalidade</dt>
                    <dd className="font-medium">
                      {inspectedDelivery.modality === "protected"
                        ? "App Protegido"
                        : "Exportação Verificada"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Status</dt>
                    <dd className="font-medium">{inspectedDelivery.status}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">Revisão</dt>
                    <dd className="font-medium">
                      {inspectedDelivery.revision}
                    </dd>
                  </div>
                </dl>
              )}
            </div>
          )}

          {deliveryEventsState && (
            <div className="min-w-0 rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold break-all">
                Eventos da entrega <code>{deliveryEventsState.deliveryId}</code>{" "}
                ({deliveryEventsState.events.length})
              </p>
              {uiMode === "engineering" ? (
                <pre className="max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                  {JSON.stringify(deliveryEventsState.events, null, 2)}
                </pre>
              ) : deliveryEventsState.events.length === 0 ? (
                <p className="text-muted-foreground">
                  Nenhum evento registrado.
                </p>
              ) : (
                <ul className="space-y-1">
                  {deliveryEventsState.events.map((ev, i) => (
                    <li
                      key={i}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border bg-muted/20 px-2 py-1"
                    >
                      <span className="font-medium">
                        {String(ev.operation ?? "EVENT")}
                      </span>
                      <span className="text-muted-foreground">
                        {String(ev.created_at ?? "")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {guideDataState && (
            <div className="min-w-0 space-y-2 rounded-xl border bg-card p-4 text-xs">
              <UntrustedNotice label="GUIDE.md não confiável (untrusted). A proteção do runtime não acompanha pacotes exportados." />
              {uiMode === "engineering" && (
                <p className="break-all text-muted-foreground">
                  Entrega: <code>{guideDataState.deliveryId}</code> · SHA-256:{" "}
                  <code>{guideDataState.guide_sha256.slice(0, 16)}…</code>
                </p>
              )}
              <pre className="max-h-80 overflow-x-auto overflow-y-auto rounded border bg-muted/30 p-3 wrap-break-word whitespace-pre-wrap">
                {guideDataState.content}
              </pre>
            </div>
          )}
        </div>
      )}

      <ModalDialog
        open={uiMode === "engineering" && installOpen}
        title="Instalar App Protegido"
        onClose={() => setInstallOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            const appId = installForm.app_id.trim()
            const runId = installForm.run_id.trim()
            const artifactDigest = installForm.artifact_digest.trim()
            const stackProfile = installForm.stack_profile.trim()
            if (!appId || !runId || !artifactDigest || !stackProfile) {
              setError(
                new ApiError(
                  null,
                  {},
                  "Preencha todos os campos obrigatórios sem espaços vazios."
                )
              )
              return
            }
            void act("App protegido instalado.", async () => {
              await api.delivery.installProtectedApp({
                app_id: appId,
                run_id: runId,
                artifact_digest: artifactDigest,
                stack_profile: stackProfile,
              })
              setInstallForm(EMPTY_INSTALL_FORM)
              setInstallOpen(false)
            })
          }}
        >
          <label className="grid gap-1">
            App ID
            <input
              required
              value={installForm.app_id}
              onChange={(e) =>
                setInstallForm({ ...installForm, app_id: e.target.value })
              }
              placeholder="ex.: meu-app"
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <label className="grid gap-1">
            Run ID (DONE)
            <input
              required
              value={installForm.run_id}
              onChange={(e) =>
                setInstallForm({ ...installForm, run_id: e.target.value })
              }
              placeholder="UUID da execução"
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <label className="grid gap-1">
            Artifact Digest (64 hex)
            <input
              required
              value={installForm.artifact_digest}
              onChange={(e) =>
                setInstallForm({
                  ...installForm,
                  artifact_digest: e.target.value,
                })
              }
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <label className="grid gap-1">
            Stack Profile
            <input
              required
              value={installForm.stack_profile}
              onChange={(e) =>
                setInstallForm({
                  ...installForm,
                  stack_profile: e.target.value,
                })
              }
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setInstallOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={busy}>
              Instalar
            </Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={removeTarget !== null}
        title="Confirmar remoção de App Protegido"
        onClose={() => {
          if (!busy) setRemoveTarget(null)
        }}
      >
        {removeTarget && (
          <div className="space-y-4 text-xs">
            <p>
              Tem certeza de que deseja remover o aplicativo{" "}
              <strong>{removeTarget.app_id}</strong>? Os dados persistentes em{" "}
              <code>/data</code> serão preservados e poderão ser reutilizados em
              uma reinstalação futura.
            </p>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => setRemoveTarget(null)}
              >
                Cancelar
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={busy}
                onClick={() => {
                  const target = removeTarget
                  setRemoveTarget(null)
                  void act("App removido (dados preservados).", async () => {
                    await api.delivery.removeProtectedApp(
                      target.app_id,
                      target.revision
                    )
                    if (manualAccessLink?.appId === target.app_id) {
                      setManualAccessLink(null)
                    }
                  })
                }}
              >
                Confirmar remoção
              </Button>
            </div>
          </div>
        )}
      </ModalDialog>

      <ModalDialog
        open={uiMode === "engineering" && exportOpen}
        title="Exportar Bundle Verificado (202)"
        onClose={() => setExportOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            const runId = exportForm.run_id.trim()
            const artifactDigest = exportForm.artifact_digest.trim()
            if (!runId || !artifactDigest) {
              setError(
                new ApiError(
                  null,
                  {},
                  "Informe Run ID e Artifact Digest válidos antes de exportar."
                )
              )
              return
            }
            void act("Exportação enfileirada (202).", async () => {
              const res = await api.delivery.exportDelivery(
                runId,
                artifactDigest
              )
              onTrackJob(res.job)
              setExportForm(EMPTY_EXPORT_FORM)
              setExportOpen(false)
            })
          }}
        >
          <div
            role="note"
            className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 text-amber-900 dark:text-amber-200"
          >
            <AlertTriangle
              className="mt-0.5 size-4 shrink-0"
              aria-hidden="true"
            />
            <span>
              <strong>Aviso B3.9:</strong> a proteção, o sandbox e o isolamento
              do Universal Dev Harness <strong>não acompanham</strong> o bundle
              exportado. Após a exportação, o pacote executa sob
              responsabilidade do ambiente de destino.
            </span>
          </div>
          <label className="grid gap-1">
            Run ID (DONE)
            <input
              required
              value={exportForm.run_id}
              onChange={(e) =>
                setExportForm({ ...exportForm, run_id: e.target.value })
              }
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <label className="grid gap-1">
            Artifact Digest (64 hex)
            <input
              required
              value={exportForm.artifact_digest}
              onChange={(e) =>
                setExportForm({
                  ...exportForm,
                  artifact_digest: e.target.value,
                })
              }
              className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setExportOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={busy}>
              Exportar (202)
            </Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={
          appMutation !== null &&
          (uiMode === "engineering" || appMutation.mode === "reinstall")
        }
        title={
          appMutation?.mode === "reinstall"
            ? "Reinstalar App Protegido (preserva /data)"
            : "Atualizar Versão do App Protegido"
        }
        onClose={() => setAppMutation(null)}
      >
        {appMutation && (
          <form
            className="space-y-3 text-xs"
            onSubmit={(e) => {
              e.preventDefault()
              const target = appMutation
              const runId =
                uiMode === "engineering"
                  ? target.run_id.trim()
                  : target.app.run_id
              const artifactDigest =
                uiMode === "engineering"
                  ? target.artifact_digest.trim()
                  : target.app.artifact_digest
              const stackProfile =
                uiMode === "engineering"
                  ? target.stack_profile.trim() || undefined
                  : (target.app.stack_profile ?? undefined)
              if (!runId || !artifactDigest) {
                setError(
                  new ApiError(
                    null,
                    {},
                    "Informe Run ID e Artifact Digest válidos."
                  )
                )
                return
              }
              void act(
                target.mode === "reinstall"
                  ? "App protegido reinstalado."
                  : "App protegido atualizado.",
                async () => {
                  const payload = {
                    expected_revision: target.app.revision,
                    run_id: runId,
                    artifact_digest: artifactDigest,
                    stack_profile: stackProfile,
                  }
                  if (target.mode === "reinstall") {
                    await api.delivery.reinstallProtectedApp(
                      target.app.app_id,
                      payload
                    )
                  } else {
                    await api.delivery.updateProtectedApp(
                      target.app.app_id,
                      payload
                    )
                  }
                  setAppMutation(null)
                }
              )
            }}
          >
            {uiMode === "engineering" ? (
              <>
                <label className="grid gap-1">
                  Run ID (DONE)
                  <input
                    required
                    value={appMutation.run_id}
                    onChange={(e) =>
                      setAppMutation({ ...appMutation, run_id: e.target.value })
                    }
                    className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
                  />
                </label>
                <label className="grid gap-1">
                  Artifact Digest (64 hex)
                  <input
                    required
                    value={appMutation.artifact_digest}
                    onChange={(e) =>
                      setAppMutation({
                        ...appMutation,
                        artifact_digest: e.target.value,
                      })
                    }
                    className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
                  />
                </label>
                <label className="grid gap-1">
                  Stack Profile
                  <input
                    required
                    value={appMutation.stack_profile}
                    onChange={(e) =>
                      setAppMutation({
                        ...appMutation,
                        stack_profile: e.target.value,
                      })
                    }
                    className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
                  />
                </label>
              </>
            ) : (
              <p>
                Reinstalar a versão registrada deste aplicativo, preservando os
                dados existentes?
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setAppMutation(null)}
              >
                Cancelar
              </Button>
              <Button type="submit" disabled={busy}>
                {appMutation.mode === "reinstall" ? "Reinstalar" : "Atualizar"}
              </Button>
            </div>
          </form>
        )}
      </ModalDialog>

      <ModalDialog
        open={staleTarget !== null}
        title="Marcar Entrega como STALE"
        onClose={() => setStaleTarget(null)}
      >
        {staleTarget && (
          <form
            className="space-y-3 text-xs"
            onSubmit={(e) => {
              e.preventDefault()
              const target = staleTarget
              const reasonCode = target.reason_code.trim()
              const detail = target.detail.trim()
              if (!reasonCode || !detail) {
                setError(
                  new ApiError(
                    null,
                    {},
                    "Informe Reason Code e Detalhe não vazios."
                  )
                )
                return
              }
              void act("Entrega marcada como STALE.", async () => {
                await api.delivery.markDeliveryStale(
                  target.delivery.delivery_id,
                  {
                    expected_revision: target.delivery.revision,
                    reason_code: reasonCode,
                    detail,
                  }
                )
                setStaleTarget(null)
              })
            }}
          >
            <label className="grid gap-1">
              Reason Code
              <input
                required
                value={staleTarget.reason_code}
                onChange={(e) =>
                  setStaleTarget({
                    ...staleTarget,
                    reason_code: e.target.value,
                  })
                }
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <label className="grid gap-1">
              Detalhe
              <input
                required
                value={staleTarget.detail}
                onChange={(e) =>
                  setStaleTarget({ ...staleTarget, detail: e.target.value })
                }
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setStaleTarget(null)}
              >
                Cancelar
              </Button>
              <Button type="submit" disabled={busy}>
                Confirmar STALE
              </Button>
            </div>
          </form>
        )}
      </ModalDialog>

      <ModalDialog
        open={purgeStep !== null}
        title="Confirmar Purga Permanente de /data"
        onClose={() => setPurgeStep(null)}
      >
        {purgeStep && (
          <form
            className="space-y-3 text-xs"
            onSubmit={(e) => {
              e.preventDefault()
              const step = purgeStep
              void act("Dados /data purgados permanentemente.", async () => {
                await api.delivery.purgeAppData(step.app.app_id, {
                  expected_revision: step.expected_revision,
                  confirmation_phrase: step.typed_phrase,
                  confirmation_sha256: step.confirmation_sha256,
                })
                setPurgeStep(null)
              })
            }}
          >
            <div
              role="alert"
              className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-2.5 text-destructive"
            >
              <AlertTriangle
                className="mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
              <span className="min-w-0 wrap-break-word">
                {purgeStep.warning}
              </span>
            </div>
            <p className="wrap-break-word">
              Digite exatamente a frase (revisão esperada:{" "}
              <code>{purgeStep.expected_revision}</code>):{" "}
              <code className="rounded bg-muted px-1 py-0.5 break-all">
                {purgeStep.confirmation_phrase}
              </code>
            </p>
            <label htmlFor="udh-purge-phrase" className="grid gap-1">
              Frase de confirmação de purga
              <input
                id="udh-purge-phrase"
                required
                value={purgeStep.typed_phrase}
                onChange={(e) =>
                  setPurgeStep({ ...purgeStep, typed_phrase: e.target.value })
                }
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setPurgeStep(null)}
              >
                Cancelar
              </Button>
              <Button
                type="submit"
                variant="destructive"
                disabled={
                  busy ||
                  purgeStep.typed_phrase !== purgeStep.confirmation_phrase
                }
              >
                Confirmar purga
              </Button>
            </div>
          </form>
        )}
      </ModalDialog>
    </div>
  )
}
