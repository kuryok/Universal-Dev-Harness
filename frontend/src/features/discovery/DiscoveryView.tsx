import { useCallback, useEffect, useState } from "react"
import {
  ArrowLeft,
  Check,
  FileCheck2,
  MessageSquarePlus,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
} from "lucide-react"

import { ApiError } from "@/api/client"
import type { UdhApi } from "@/api/endpoints"
import type { DiscoverySessionRecord, JobRecord } from "@/api/types"
import { Button } from "@/components/ui/button"
import {
  ExplanationFields,
  ModalDialog,
  ReadError,
  StateBadge,
  UntrustedNotice,
} from "@/components/udh/shared"

const DISCOVERY_JOB_KINDS = new Set([
  "DISCOVERY_ROUND",
  "DISCOVERY_DRAFT",
  "DISCOVERY_HANDOFF",
  "SPEC_VALIDATE",
])

async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text)
  const buf = await crypto.subtle.digest("SHA-256", bytes)
  return Array.from(new Uint8Array(buf), (b) =>
    b.toString(16).padStart(2, "0")
  ).join("")
}

async function computeSpecSnapshotSha256(
  proposal: string,
  tasks: string,
  capability: string,
  specMd: string,
  designMd?: string
): Promise<string> {
  const entries: Array<[string, string]> = [
    ["proposal.md", await sha256Hex(proposal)],
    [`specs/${capability}/spec.md`, await sha256Hex(specMd)],
    ["tasks.md", await sha256Hex(tasks)],
  ]
  if (designMd && designMd.trim()) {
    entries.push(["design.md", await sha256Hex(designMd)])
  }
  entries.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
  return sha256Hex(JSON.stringify(entries))
}

export function DiscoveryView({
  api,
  uiMode,
  onTrackJob,
  lastSettledJob,
  settledTick = 0,
}: {
  api: UdhApi
  uiMode: "guided" | "engineering"
  onTrackJob: (job: JobRecord) => void
  lastSettledJob?: JobRecord | null
  settledTick?: number
}) {
  const [sessions, setSessions] = useState<DiscoverySessionRecord[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<DiscoverySessionRecord | null>(null)
  const [loadingList, setLoadingList] = useState(true)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [statusFilter, setStatusFilter] = useState("")
  const [changeFilter, setChangeFilter] = useState("")

  const [createOpen, setCreateOpen] = useState(false)
  const [newChangeId, setNewChangeId] = useState("")
  const [newIdea, setNewIdea] = useState("")
  const [newContext, setNewContext] = useState("")

  const [answerDrafts, setAnswerDrafts] = useState<Record<string, string>>({})
  const [approvalRef, setApprovalRef] = useState("aprovado-operador")

  const [specOpen, setSpecOpen] = useState(false)
  const [specForm, setSpecForm] = useState({
    change_id: "",
    revision: "1",
    capability: "core",
    expected_snapshot_sha256: "",
    proposal_md: "# Proposal\n\nResumo da proposta.\n",
    tasks_md: "- [ ] 1.1 Tarefa inicial\n",
    spec_md:
      "## ADDED Requirements\n\n### Requirement: Fluxo inicial\nO sistema MUST responder.\n\n#### Scenario: Caso base\n- **WHEN** acionado\n- **THEN** responde\n",
    design_md: "",
  })

  const loadList = useCallback(async () => {
    setLoadingList(true)
    setError(null)
    try {
      const res = await api.discovery.listSessions({
        ...(statusFilter ? { status: statusFilter } : {}),
        ...(changeFilter.trim() ? { change_id: changeFilter.trim() } : {}),
        limit: 50,
      })
      setSessions(res.sessions)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    } finally {
      setLoadingList(false)
    }
  }, [api, statusFilter, changeFilter])

  const loadDetail = useCallback(
    async (sid: string) => {
      setLoadingDetail(true)
      setError(null)
      try {
        const res = await api.discovery.getSession(sid)
        setDetail(res.session)
      } catch (err) {
        setError(err instanceof ApiError ? err : new ApiError(null))
      } finally {
        setLoadingDetail(false)
      }
    },
    [api]
  )

  useEffect(() => {
    let active = true
    void api.discovery
      .listSessions({
        ...(statusFilter ? { status: statusFilter } : {}),
        ...(changeFilter.trim() ? { change_id: changeFilter.trim() } : {}),
        limit: 50,
      })
      .then(
        (res) => {
          if (active) {
            setSessions(res.sessions)
            setLoadingList(false)
          }
        },
        (err: unknown) => {
          if (active) {
            setError(err instanceof ApiError ? err : new ApiError(null))
            setLoadingList(false)
          }
        }
      )
    return () => {
      active = false
    }
  }, [api, statusFilter, changeFilter, settledTick])

  useEffect(() => {
    if (!selectedId) return
    let active = true
    void api.discovery.getSession(selectedId).then(
      (res) => {
        if (active) {
          setDetail(res.session)
          setLoadingDetail(false)
        }
      },
      (err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err : new ApiError(null))
          setLoadingDetail(false)
        }
      }
    )
    return () => {
      active = false
    }
  }, [api, selectedId, settledTick])

  async function act(label: string, fn: () => Promise<void>) {
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      setStatusMsg(label)
      await loadList()
      if (selectedId) await loadDetail(selectedId)
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(null))
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card p-4">
        <div>
          <h2 className="text-lg font-semibold">Descoberta Guiada (DISC-01)</h2>
          <p className="text-xs text-muted-foreground">
            Rodadas de perguntas (até 3 por rodada), confirmação de lacunas,
            rascunho e handoff para especificação.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setSpecOpen(true)}
          >
            <FileCheck2 />
            Validar OpenSpec
          </Button>
          <Button
            type="button"
            size="sm"
            onClick={() => {
              setError(null)
              setCreateOpen(true)
            }}
          >
            <Plus />
            Nova descoberta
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
      {lastSettledJob && DISCOVERY_JOB_KINDS.has(lastSettledJob.kind) && (
        <div className="space-y-2 rounded-lg border bg-card p-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold">
              Último job de descoberta ({lastSettledJob.kind})
            </span>
            <StateBadge value={lastSettledJob.status} />
          </div>
          {lastSettledJob.error?.error && (
            <p className="text-destructive">
              {lastSettledJob.error.reason_code
                ? `${lastSettledJob.error.reason_code}: `
                : ""}
              {lastSettledJob.error.error}
            </p>
          )}
          <ExplanationFields explanation={lastSettledJob.error?.explanation} />
          {lastSettledJob.result != null && (
            <pre className="max-h-32 overflow-auto rounded bg-muted/40 p-2">
              {JSON.stringify(lastSettledJob.result, null, 2)}
            </pre>
          )}
        </div>
      )}
      {error && <ReadError error={error} onRetry={() => void loadList()} />}

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          className={`rounded-xl border bg-card p-4 lg:col-span-5 ${
            selectedId ? "hidden lg:block" : "block"
          }`}
        >
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Sessões</h3>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              aria-label="Atualizar sessões"
              onClick={() => void loadList()}
            >
              <RefreshCw className="size-3.5" />
            </Button>
          </div>
          <div className="mb-3 grid gap-2 sm:grid-cols-2">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="text-xs"
            >
              <option value="">Todos os status</option>
              <option value="DISCOVERY">DISCOVERY</option>
              <option value="DRAFT">DRAFT</option>
              <option value="SPEC_READY">SPEC_READY</option>
            </select>
            <input
              type="search"
              placeholder="Filtrar change-id…"
              value={changeFilter}
              onChange={(e) => setChangeFilter(e.target.value)}
              className="rounded border border-input bg-background px-2 py-1 text-base sm:text-xs"
            />
          </div>

          {loadingList && (
            <p className="text-xs text-muted-foreground">Carregando…</p>
          )}
          {!loadingList && sessions.length === 0 && (
            <p className="text-xs text-muted-foreground">
              Nenhuma sessão de descoberta encontrada.
            </p>
          )}
          <ul className="space-y-2">
            {sessions.map((s) => (
              <li key={s.session_id}>
                <Button
                  type="button"
                  variant="outline"
                  aria-pressed={selectedId === s.session_id}
                  className="h-auto w-full justify-between gap-2 px-3 py-2 text-left whitespace-normal aria-pressed:border-primary aria-pressed:bg-primary/5"
                  onClick={() => setSelectedId(s.session_id)}
                >
                  <div className="min-w-0">
                    <span className="block font-medium wrap-break-word">
                      {s.change_id}
                    </span>
                    <span className="block text-[11px] text-muted-foreground">
                      Rodadas: {s.rounds ?? 0} · Lacunas:{" "}
                      {s.open_gaps_count ?? s.open_gaps?.length ?? 0}
                    </span>
                  </div>
                  <StateBadge value={s.status} />
                </Button>
              </li>
            ))}
          </ul>
        </section>

        <section
          className={`rounded-xl border bg-card p-4 lg:col-span-7 ${
            selectedId ? "block" : "hidden lg:block"
          }`}
        >
          {selectedId && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="mb-2 lg:hidden"
              onClick={() => setSelectedId(null)}
            >
              <ArrowLeft />
              Sessões
            </Button>
          )}
          {!selectedId && (
            <p className="text-sm text-muted-foreground">
              Selecione uma sessão de descoberta ou crie uma nova.
            </p>
          )}
          {loadingDetail && (
            <p className="text-xs text-muted-foreground">Carregando sessão…</p>
          )}
          {detail && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b pb-3">
                <div>
                  <h3 className="text-base font-semibold">
                    {detail.change_id}
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    Revisão {detail.revision} · Rodadas: {detail.rounds ?? 0}/3
                    {" · "}Tentativas: {detail.discovery_attempts ?? 0}/3
                  </p>
                  {detail.idea && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      {detail.idea}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <StateBadge value={detail.status} />
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    onClick={() => void loadDetail(detail.session_id)}
                  >
                    <RefreshCw className="size-3.5" />
                  </Button>
                </div>
              </div>

              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={
                    Boolean(detail.has_handoff) ||
                    (detail.discovery_attempts ?? 0) >= 3 ||
                    (detail.draft_attempts ?? 0) > 0
                  }
                  onClick={() =>
                    void act(
                      "Rodada de descoberta iniciada (202).",
                      async () => {
                        const res = await api.discovery.startRound(
                          detail.session_id,
                          detail.revision
                        )
                        onTrackJob(res.job)
                      }
                    )
                  }
                >
                  <MessageSquarePlus />
                  Gerar perguntas (202)
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={
                    !detail.ready_for_document_review ||
                    (detail.draft_attempts ?? 0) >= 1 ||
                    Boolean(detail.handoff) ||
                    Boolean(detail.has_handoff)
                  }
                  onClick={() =>
                    void act(
                      "Rascunho OpenSpec enfileirado (202).",
                      async () => {
                        const res = await api.discovery.startDraft(
                          detail.session_id,
                          detail.revision
                        )
                        onTrackJob(res.job)
                      }
                    )
                  }
                >
                  <Sparkles />
                  Gerar rascunho (202)
                </Button>
                {detail.snapshot_sha256 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={
                      !detail.approval ||
                      Boolean(detail.handoff) ||
                      Boolean(detail.has_handoff)
                    }
                    onClick={() =>
                      void act(
                        "Handoff para SPEC enfileirado (202).",
                        async () => {
                          const res = await api.discovery.startHandoff(
                            detail.session_id,
                            detail.revision
                          )
                          onTrackJob(res.job)
                        }
                      )
                    }
                  >
                    <Send />
                    Handoff SPEC (202)
                  </Button>
                )}
              </div>

              {(detail.discovery_attempts ?? 0) >= 3 &&
                !detail.ready_for_document_review && (
                  <div
                    role="status"
                    className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200"
                  >
                    Limite de 3 tentativas atingido nesta sessão (
                    {detail.discovery_attempts}/3). Crie uma{" "}
                    <strong>Nova descoberta</strong> (ex.: outro Change ID) para
                    iniciar novas rodadas.
                  </div>
                )}

              {(detail.open_gaps ?? []).length > 0 && (
                <div className="space-y-3">
                  <h4 className="text-sm font-semibold">
                    Perguntas em aberto ({detail.open_gaps?.length})
                  </h4>
                  {(detail.open_gaps ?? []).map((gap) => {
                    const currentAnswer =
                      answerDrafts[gap.id] ?? gap.answer ?? ""
                    return (
                      <div
                        key={gap.id}
                        className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium">{gap.question}</span>
                          <div className="flex items-center gap-1">
                            {gap.confirmed_answer_sha256 && (
                              <StateBadge value="PASS" label="Confirmada" />
                            )}
                            {gap.impact && <StateBadge value={gap.impact} />}
                          </div>
                        </div>
                        {gap.reason && (
                          <p className="text-xs text-muted-foreground">
                            {gap.reason}
                          </p>
                        )}
                        <textarea
                          rows={2}
                          value={currentAnswer}
                          onChange={(e) =>
                            setAnswerDrafts((prev) => ({
                              ...prev,
                              [gap.id]: e.target.value,
                            }))
                          }
                          placeholder="Sua resposta…"
                          className="w-full rounded-md border border-input bg-background p-2 text-base sm:text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            size="xs"
                            disabled={!currentAnswer.trim()}
                            onClick={() =>
                              void act("Resposta registrada.", async () => {
                                await api.discovery.answerGap(
                                  detail.session_id,
                                  detail.revision,
                                  gap.id,
                                  currentAnswer.trim()
                                )
                              })
                            }
                          >
                            Salvar resposta
                          </Button>
                          {gap.answer && (
                            <Button
                              type="button"
                              size="xs"
                              variant="outline"
                              disabled={
                                currentAnswer.trim() !== gap.answer ||
                                Boolean(gap.confirmed_answer_sha256)
                              }
                              onClick={() =>
                                void act("Resposta confirmada.", async () => {
                                  const digest = await sha256Hex(gap.answer!)
                                  await api.discovery.confirmGap(
                                    detail.session_id,
                                    detail.revision,
                                    gap.id,
                                    digest
                                  )
                                })
                              }
                            >
                              <Check />
                              Confirmar entendimento
                            </Button>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}

              {detail.draft && (
                <div className="space-y-3">
                  <UntrustedNotice label="Rascunho gerado para revisão humana — confirme antes de aprovar." />
                  <pre className="max-h-64 overflow-auto rounded-lg border bg-muted/30 p-3 text-xs">
                    {JSON.stringify(detail.draft, null, 2)}
                  </pre>
                  {detail.snapshot_sha256 && !detail.approval && (
                    <form
                      className="flex flex-wrap items-end gap-2 rounded-lg border p-3 text-xs"
                      onSubmit={(e) => {
                        e.preventDefault()
                        void act("Rascunho aprovado.", async () => {
                          await api.discovery.approveDraft(
                            detail.session_id,
                            detail.revision,
                            detail.snapshot_sha256!,
                            approvalRef
                          )
                        })
                      }}
                    >
                      <label className="grid flex-1 gap-1">
                        Referência de aprovação humana
                        <input
                          required
                          value={approvalRef}
                          onChange={(e) => setApprovalRef(e.target.value)}
                          className="rounded border px-2 py-1 text-base sm:text-xs"
                        />
                      </label>
                      <Button type="submit" size="sm">
                        <Check />
                        Aprovar rascunho
                      </Button>
                    </form>
                  )}
                  {detail.approval && (
                    <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-xs">
                      <p className="font-semibold">Aprovação registrada</p>
                      <p className="text-muted-foreground">
                        Revisão: <code>{detail.approval.revision}</code> ·
                        SHA-256:{" "}
                        <code>{detail.approval.sha256.slice(0, 16)}…</code>
                      </p>
                    </div>
                  )}
                  {detail.handoff && (
                    <div className="rounded-lg border border-primary/30 bg-primary/5 p-3 text-xs">
                      <p className="font-semibold">
                        Handoff SPEC concluído (pronto para Planos)
                      </p>
                      <p className="text-muted-foreground">
                        Session ID: <code>{detail.session_id}</code> · Snapshot:{" "}
                        <code>
                          {detail.handoff.snapshot_sha256.slice(0, 16)}…
                        </code>
                      </p>
                    </div>
                  )}
                </div>
              )}

              {uiMode === "engineering" && (
                <details className="rounded-lg border p-3 text-xs">
                  <summary className="cursor-pointer font-medium">
                    Payload completo da sessão
                  </summary>
                  <pre className="mt-2 max-h-56 overflow-auto rounded bg-muted/40 p-2">
                    {JSON.stringify(detail, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
        </section>
      </div>

      <ModalDialog
        open={createOpen}
        title="Nova sessão de descoberta"
        onClose={() => setCreateOpen(false)}
      >
        <form
          className="space-y-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Sessão de descoberta criada.", async () => {
              const res = await api.discovery.createSession({
                change_id: newChangeId.trim(),
                idea: newIdea.trim(),
                context: newContext.trim() || undefined,
              })
              setCreateOpen(false)
              setNewChangeId("")
              setNewIdea("")
              setNewContext("")
              setSelectedId(res.session.session_id)
            })
          }}
        >
          <label className="grid gap-1">
            Change ID (slug)
            <input
              required
              pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
              placeholder="ex.: minha-ideia-v1"
              value={newChangeId}
              onChange={(e) => setNewChangeId(e.target.value)}
              className="rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
            />
          </label>
          <label className="grid gap-1">
            Ideia do software
            <textarea
              required
              rows={3}
              placeholder="O que quer criar e para quem?"
              value={newIdea}
              onChange={(e) => setNewIdea(e.target.value)}
              className="rounded-md border border-input bg-background p-2 text-base sm:text-sm"
            />
          </label>
          <label className="grid gap-1">
            Contexto adicional (opcional)
            <textarea
              rows={2}
              value={newContext}
              onChange={(e) => setNewContext(e.target.value)}
              className="rounded-md border border-input bg-background p-2 text-base sm:text-sm"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setCreateOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit">Criar sessão</Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={specOpen}
        title="Validar Snapshot OpenSpec"
        wide
        onClose={() => setSpecOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act("Validação OpenSpec enviada (202).", async () => {
              const capability = specForm.capability.trim() || "core"
              const design = specForm.design_md.trim()
                ? specForm.design_md
                : undefined
              const expectedDigest =
                specForm.expected_snapshot_sha256.trim() ||
                (await computeSpecSnapshotSha256(
                  specForm.proposal_md,
                  specForm.tasks_md,
                  capability,
                  specForm.spec_md,
                  design
                ))
              const res = await api.discovery.validateSpec({
                change_id: specForm.change_id.trim(),
                revision: specForm.revision.trim(),
                expected_snapshot_sha256: expectedDigest,
                artifacts: {
                  proposal: specForm.proposal_md,
                  tasks: specForm.tasks_md,
                  specs: {
                    [capability]: specForm.spec_md,
                  },
                  ...(design ? { design } : {}),
                },
              })
              onTrackJob(res.job)
              setSpecOpen(false)
            })
          }}
        >
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="grid gap-1">
              Change ID
              <input
                required
                pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
                value={specForm.change_id}
                onChange={(e) =>
                  setSpecForm({ ...specForm, change_id: e.target.value })
                }
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <label className="grid gap-1">
              Revisão
              <input
                required
                value={specForm.revision}
                onChange={(e) =>
                  setSpecForm({ ...specForm, revision: e.target.value })
                }
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <label className="grid gap-1">
              Capacidade (slug)
              <input
                required
                pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
                value={specForm.capability}
                onChange={(e) =>
                  setSpecForm({ ...specForm, capability: e.target.value })
                }
                className="rounded border px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
          </div>
          <label className="grid gap-1">
            Digest esperado (SHA-256 — opcional, calculado automaticamente se
            vazio)
            <div className="flex gap-2">
              <input
                value={specForm.expected_snapshot_sha256}
                onChange={(e) =>
                  setSpecForm({
                    ...specForm,
                    expected_snapshot_sha256: e.target.value,
                  })
                }
                placeholder="64 hexadecimais (ou deixe vazio para calcular)"
                className="min-w-0 flex-1 rounded border px-2 py-1.5 text-base sm:text-xs"
              />
              <Button
                type="button"
                size="xs"
                variant="outline"
                onClick={() => {
                  const cap = specForm.capability.trim() || "core"
                  void computeSpecSnapshotSha256(
                    specForm.proposal_md,
                    specForm.tasks_md,
                    cap,
                    specForm.spec_md,
                    specForm.design_md.trim() ? specForm.design_md : undefined
                  ).then((digest) =>
                    setSpecForm((prev) => ({
                      ...prev,
                      expected_snapshot_sha256: digest,
                    }))
                  )
                }}
              >
                Calcular
              </Button>
            </div>
          </label>
          <label className="grid gap-1">
            proposal.md
            <textarea
              rows={3}
              value={specForm.proposal_md}
              onChange={(e) =>
                setSpecForm({ ...specForm, proposal_md: e.target.value })
              }
              className="rounded border p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            tasks.md
            <textarea
              rows={3}
              value={specForm.tasks_md}
              onChange={(e) =>
                setSpecForm({ ...specForm, tasks_md: e.target.value })
              }
              className="rounded border p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            specs/{specForm.capability.trim() || "core"}/spec.md
            <textarea
              rows={3}
              value={specForm.spec_md}
              onChange={(e) =>
                setSpecForm({ ...specForm, spec_md: e.target.value })
              }
              className="rounded border p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            design.md (opcional)
            <textarea
              rows={2}
              value={specForm.design_md}
              onChange={(e) =>
                setSpecForm({ ...specForm, design_md: e.target.value })
              }
              placeholder="Deixe vazio para omitir design.md do snapshot"
              className="rounded border p-2 font-mono text-xs"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setSpecOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit">Validar snapshot (202)</Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
