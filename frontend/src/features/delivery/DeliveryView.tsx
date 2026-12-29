import { useCallback, useEffect, useState } from "react"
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

export function DeliveryView({
  api,
  onTrackJob,
  settledTick = 0,
}: {
  api: UdhApi
  onTrackJob: (job: JobRecord) => void
  settledTick?: number
}) {
  const [subView, setSubView] = useState<"apps" | "deliveries">("apps")
  const [apps, setApps] = useState<ProtectedAppRecord[]>([])
  const [deliveries, setDeliveries] = useState<ModalityDeliveryRecord[]>([])
  const [selectedApp, setSelectedApp] = useState<ProtectedAppRecord | null>(
    null
  )
  const [inspectedApp, setInspectedApp] = useState<ProtectedAppRecord | null>(
    null
  )
  const [appEvents, setAppEvents] = useState<Array<Record<string, unknown>>>([])
  const [selectedDelivery, setSelectedDelivery] =
    useState<ModalityDeliveryRecord | null>(null)
  const [inspectedDelivery, setInspectedDelivery] =
    useState<ModalityDeliveryRecord | null>(null)
  const [deliveryEvents, setDeliveryEvents] = useState<
    Array<Record<string, unknown>>
  >([])
  const [guideData, setGuideData] = useState<{
    content: string
    guide_sha256: string
  } | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [installOpen, setInstallOpen] = useState(false)
  const [installForm, setInstallForm] = useState({
    app_id: "",
    run_id: "",
    artifact_digest: "",
    stack_profile: "python3-stdlib-web-v1",
  })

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
  const [exportForm, setExportForm] = useState({
    run_id: "",
    artifact_digest: "",
  })

  const [purgeStep, setPurgeStep] = useState<{
    app: ProtectedAppRecord
    confirmation_phrase: string
    confirmation_sha256: string
    typed_phrase: string
  } | null>(null)

  const loadAll = useCallback(async () => {
    setError(null)
    const [appsRes, delivRes] = await Promise.allSettled([
      api.delivery.listProtectedApps(),
      api.delivery.listDeliveries(),
    ])
    if (appsRes.status === "fulfilled") setApps(appsRes.value.apps)
    else if (
      appsRes.reason instanceof ApiError &&
      appsRes.reason.reasonCode !== "PROTECTED_DATA_ROOT_UNCONFIGURED"
    ) {
      setError(appsRes.reason)
    }
    if (delivRes.status === "fulfilled") {
      setDeliveries(delivRes.value.deliveries)
    } else if (delivRes.reason instanceof ApiError) {
      setError(delivRes.reason)
    }
  }, [api])

  useEffect(() => {
    let active = true
    void Promise.allSettled([
      api.delivery.listProtectedApps(),
      api.delivery.listDeliveries(),
    ]).then(([appsRes, delivRes]) => {
      if (!active) return
      if (appsRes.status === "fulfilled") setApps(appsRes.value.apps)
      else if (
        appsRes.reason instanceof ApiError &&
        appsRes.reason.reasonCode !== "PROTECTED_DATA_ROOT_UNCONFIGURED"
      ) {
        setError(appsRes.reason)
      }
      if (delivRes.status === "fulfilled") {
        setDeliveries(delivRes.value.deliveries)
      } else if (delivRes.reason instanceof ApiError) {
        setError(delivRes.reason)
      }
    })
    return () => {
      active = false
    }
  }, [api, settledTick])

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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div>
          <h2 className="text-lg font-semibold">
            Entregas &amp; Aplicativos Protegidos
          </h2>
          <p className="text-xs text-muted-foreground">
            Apps persistentes isolados em <code>a-&lt;id&gt;.localhost</code>{" "}
            (B3.8) e pacotes exportados com GUIDE.md (B3.9).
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
      {error && <ReadError error={error} onRetry={() => void loadAll()} />}

      {subView === "apps" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Aplicativos instalados</h3>
            <div className="flex gap-2">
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
                onClick={() => setInstallOpen(true)}
              >
                <Plus />
                Instalar app protegido
              </Button>
            </div>
          </div>

          {apps.length === 0 ? (
            <p className="rounded-xl border bg-card p-4 text-sm text-muted-foreground">
              Nenhum aplicativo protegido instalado (ou configure{" "}
              <code>--protected-data-root</code> no servidor).
            </p>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {apps.map((app) => (
                <div
                  key={app.app_id}
                  className="space-y-3 rounded-xl border bg-card p-4 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold">{app.app_id}</p>
                      <p className="text-muted-foreground">
                        Run <code>{app.run_id.slice(0, 8)}</code> · rev{" "}
                        {app.revision}
                      </p>
                    </div>
                    <div className="flex gap-1">
                      <StateBadge value={app.status} />
                      <StateBadge value={app.data_status} />
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      type="button"
                      size="xs"
                      onClick={() =>
                        void act("Grant de acesso emitido.", async () => {
                          const g =
                            await api.delivery.issueProtectedAccessGrant(
                              app.app_id
                            )
                          window.open(
                            g.access_url,
                            "_blank",
                            "noopener,noreferrer"
                          )
                        })
                      }
                    >
                      <ExternalLink />
                      Abrir (nova aba)
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void act(
                          "Start assíncrono enviado (202).",
                          async () => {
                            const res = await api.delivery.startProtectedApp(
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
                      onClick={() =>
                        void act(
                          "Restart assíncrono enviado (202).",
                          async () => {
                            const res = await api.delivery.restartProtectedApp(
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
                      onClick={() =>
                        void act("App parado.", async () => {
                          await api.delivery.stopProtectedApp(app.app_id)
                        })
                      }
                    >
                      <Square />
                      Parar
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void act("Detalhes do app carregados.", async () => {
                          const res = await api.delivery.getProtectedApp(
                            app.app_id
                          )
                          setInspectedApp(res.app)
                        })
                      }
                    >
                      Detalhes
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        void act("Eventos carregados.", async () => {
                          const ev = await api.delivery.listProtectedAppEvents(
                            app.app_id
                          )
                          setSelectedApp(app)
                          setAppEvents(ev.events)
                        })
                      }
                    >
                      Eventos
                    </Button>
                    {app.status === "INSTALLED" && (
                      <>
                        <Button
                          type="button"
                          size="xs"
                          variant="outline"
                          onClick={() =>
                            setAppMutation({
                              mode: "update",
                              app,
                              run_id: app.run_id,
                              artifact_digest: app.artifact_digest,
                              stack_profile:
                                app.stack_profile ?? "python3-stdlib-web-v1",
                            })
                          }
                        >
                          Atualizar versão
                        </Button>
                        <Button
                          type="button"
                          size="xs"
                          variant="outline"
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
                          onClick={() =>
                            void act(
                              "App removido (dados preservados).",
                              async () => {
                                await api.delivery.removeProtectedApp(
                                  app.app_id,
                                  app.revision
                                )
                              }
                            )
                          }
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
                            onClick={() =>
                              setAppMutation({
                                mode: "reinstall",
                                app,
                                run_id: app.run_id,
                                artifact_digest: app.artifact_digest,
                                stack_profile:
                                  app.stack_profile ?? "python3-stdlib-web-v1",
                              })
                            }
                          >
                            Reinstalar
                          </Button>
                          <Button
                            type="button"
                            size="xs"
                            variant="destructive"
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
              ))}
            </div>
          )}

          {inspectedApp && (
            <div className="rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold">
                Detalhes de {inspectedApp.app_id}
              </p>
              <pre className="max-h-56 overflow-auto rounded bg-muted/40 p-2">
                {JSON.stringify(inspectedApp, null, 2)}
              </pre>
            </div>
          )}

          {selectedApp && (
            <div className="rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold">
                Eventos de {selectedApp.app_id}
              </p>
              <pre className="max-h-56 overflow-auto rounded bg-muted/40 p-2">
                {JSON.stringify(appEvents, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}

      {subView === "deliveries" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">
              Registros de entrega (v12)
            </h3>
            <Button type="button" size="sm" onClick={() => setExportOpen(true)}>
              <Plus />
              Exportar bundle (202)
            </Button>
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
                  className="space-y-2 rounded-xl border bg-card p-4 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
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
                        void act(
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
                        void act("Eventos da entrega carregados.", async () => {
                          const res = await api.delivery.getDeliveryEvents(
                            d.delivery_id
                          )
                          setSelectedDelivery(d)
                          setDeliveryEvents(res.events)
                        })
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
                          void act("GUIDE.md carregado.", async () => {
                            const g = await api.delivery.getDeliveryGuide(
                              d.delivery_id
                            )
                            setSelectedDelivery(d)
                            setGuideData(g)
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
                      onClick={() =>
                        void act("Staleness reconciliado.", async () => {
                          await api.delivery.reconcileDeliveryStaleness(
                            d.delivery_id
                          )
                        })
                      }
                    >
                      Reconciliar staleness
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="outline"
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
                  </div>
                </div>
              ))}
            </div>
          )}

          {inspectedDelivery && (
            <div className="rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold">
                Detalhes da entrega <code>{inspectedDelivery.delivery_id}</code>
              </p>
              <pre className="max-h-56 overflow-auto rounded bg-muted/40 p-2">
                {JSON.stringify(inspectedDelivery, null, 2)}
              </pre>
            </div>
          )}

          {selectedDelivery && deliveryEvents.length > 0 && (
            <div className="rounded-xl border bg-card p-4 text-xs">
              <p className="mb-2 font-semibold">
                Eventos da entrega <code>{selectedDelivery.delivery_id}</code>
              </p>
              <pre className="max-h-56 overflow-auto rounded bg-muted/40 p-2">
                {JSON.stringify(deliveryEvents, null, 2)}
              </pre>
            </div>
          )}

          {guideData && selectedDelivery && (
            <div className="space-y-2 rounded-xl border bg-card p-4 text-xs">
              <UntrustedNotice label="GUIDE.md não confiável (untrusted). A proteção do runtime não acompanha pacotes exportados." />
              <p className="text-muted-foreground">
                Entrega: <code>{selectedDelivery.delivery_id}</code> · SHA-256:{" "}
                <code>{guideData.guide_sha256.slice(0, 16)}…</code>
              </p>
              <pre className="max-h-80 overflow-auto rounded border bg-muted/30 p-3 whitespace-pre-wrap">
                {guideData.content}
              </pre>
            </div>
          )}
        </div>
      )}

      <ModalDialog
        open={installOpen}
        title="Instalar App Protegido"
        onClose={() => setInstallOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("App protegido instalado.", async () => {
              await api.delivery.installProtectedApp(installForm)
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
            <Button type="submit">Instalar</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={exportOpen}
        title="Exportar Bundle Verificado (202)"
        onClose={() => setExportOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Exportação enfileirada (202).", async () => {
              const res = await api.delivery.exportDelivery(
                exportForm.run_id.trim(),
                exportForm.artifact_digest.trim()
              )
              onTrackJob(res.job)
              setExportOpen(false)
            })
          }}
        >
          <label className="grid gap-1">
            Run ID (DONE)
            <input
              required
              value={exportForm.run_id}
              onChange={(e) =>
                setExportForm({ ...exportForm, run_id: e.target.value })
              }
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
            <Button type="submit">Exportar (202)</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={appMutation !== null}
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
              void act(
                target.mode === "reinstall"
                  ? "App protegido reinstalado."
                  : "App protegido atualizado.",
                async () => {
                  const payload = {
                    expected_revision: target.app.revision,
                    run_id: target.run_id.trim(),
                    artifact_digest: target.artifact_digest.trim(),
                    stack_profile: target.stack_profile.trim() || undefined,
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
            <label className="grid gap-1">
              Run ID (DONE)
              <input
                required
                value={appMutation.run_id}
                onChange={(e) =>
                  setAppMutation({ ...appMutation, run_id: e.target.value })
                }
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setAppMutation(null)}
              >
                Cancelar
              </Button>
              <Button type="submit">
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
              void act("Entrega marcada como STALE.", async () => {
                await api.delivery.markDeliveryStale(
                  target.delivery.delivery_id,
                  {
                    expected_revision: target.delivery.revision,
                    reason_code: target.reason_code.trim(),
                    detail: target.detail.trim(),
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
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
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
              <Button type="submit">Confirmar STALE</Button>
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
              void act("Dados /data purgados permanentemente.", async () => {
                await api.delivery.purgeAppData(purgeStep.app.app_id, {
                  expected_revision: purgeStep.app.revision,
                  confirmation_phrase: purgeStep.typed_phrase,
                  confirmation_sha256: purgeStep.confirmation_sha256,
                })
                setPurgeStep(null)
              })
            }}
          >
            <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-2.5 text-destructive">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>
                Esta ação apaga permanentemente os dados do aplicativo{" "}
                <strong>{purgeStep.app.app_id}</strong>.
              </span>
            </div>
            <p>
              Digite exatamente a frase:{" "}
              <code className="rounded bg-muted px-1 py-0.5">
                {purgeStep.confirmation_phrase}
              </code>
            </p>
            <input
              required
              value={purgeStep.typed_phrase}
              onChange={(e) =>
                setPurgeStep({ ...purgeStep, typed_phrase: e.target.value })
              }
              className="w-full rounded border px-2 py-1.5 text-base sm:text-xs"
            />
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
