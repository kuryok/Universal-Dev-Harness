import { useCallback, useEffect, useRef, useState } from "react"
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
import type {
  DiscoveryChangeRequest,
  DiscoveryDraft,
  DiscoverySessionRecord,
  JobRecord,
} from "@/api/types"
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
  "DISCOVERY_DRAFT_REVISION",
  "DISCOVERY_HANDOFF",
  "SPEC_VALIDATE",
])

const CHANGE_SLUG_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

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

function DraftDocumentBlocks({ draft }: { draft: DiscoveryDraft }) {
  const docs: Array<{ title: string; content: string }> = []
  if (typeof draft.proposal === "string") {
    docs.push({ title: "proposal.md", content: draft.proposal })
  }
  if (typeof draft.tasks === "string") {
    docs.push({ title: "tasks.md", content: draft.tasks })
  }
  if (draft.specs && typeof draft.specs === "object") {
    for (const [cap, body] of Object.entries(draft.specs)) {
      if (typeof body === "string") {
        docs.push({ title: `specs/${cap}/spec.md`, content: body })
      }
    }
  }
  if (typeof draft.design === "string" && draft.design.trim()) {
    docs.push({ title: "design.md", content: draft.design })
  }

  if (docs.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        Rascunho disponível sem blocos de texto legíveis.
      </p>
    )
  }

  return (
    <div className="space-y-2.5">
      {docs.map((doc) => (
        <div
          key={doc.title}
          className="min-w-0 rounded-lg border bg-muted/20 p-3 text-xs"
        >
          <p className="mb-1.5 font-semibold break-all">{doc.title}</p>
          <pre className="max-h-56 overflow-x-auto overflow-y-auto rounded bg-background/70 p-2.5 wrap-break-word whitespace-pre-wrap">
            {doc.content}
          </pre>
        </div>
      ))}
    </div>
  )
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
  const selectedIdRef = useRef<string | null>(null)
  const detailRequestRef = useRef<AbortController | null>(null)
  const [detail, setDetail] = useState<DiscoverySessionRecord | null>(null)
  const [loadingList, setLoadingList] = useState(true)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [statusFilter, setStatusFilter] = useState("")
  const [changeFilter, setChangeFilter] = useState("")
  const [debouncedChangeFilter, setDebouncedChangeFilter] = useState("")

  const [createOpen, setCreateOpen] = useState(false)
  const [newChangeId, setNewChangeId] = useState("")
  const [newIdea, setNewIdea] = useState("")
  const [newContext, setNewContext] = useState("")

  const [answerDrafts, setAnswerDrafts] = useState<Record<string, string>>({})
  const [approvalDraft, setApprovalDraft] = useState<{
    snapshotSha: string | null
    ref: string
    confirmed: boolean
  }>({ snapshotSha: null, ref: "", confirmed: false })
  const [changeRequestOpen, setChangeRequestOpen] = useState(false)
  const [changeRequestDraft, setChangeRequestDraft] = useState<{
    snapshotSha: string | null
    reason: string
  }>({ snapshotSha: null, reason: "" })
  const [withdrawTarget, setWithdrawTarget] = useState<{
    sessionId: string
    snapshotSha: string
    changeRequest: DiscoveryChangeRequest
    confirmed: boolean
  } | null>(null)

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

  // Debounce non-empty changeFilter (empty clears immediately in onChange)
  useEffect(() => {
    const trimmed = changeFilter.trim()
    if (!trimmed) return
    const timer = window.setTimeout(() => {
      setDebouncedChangeFilter(trimmed)
    }, 250)
    return () => window.clearTimeout(timer)
  }, [changeFilter])

  const changeFilterValid =
    debouncedChangeFilter === "" || CHANGE_SLUG_RE.test(debouncedChangeFilter)
  const activeChangeFilter = changeFilterValid ? debouncedChangeFilter : ""

  const selectSession = useCallback((sid: string | null) => {
    if (sid === selectedIdRef.current) return
    detailRequestRef.current?.abort()
    selectedIdRef.current = sid
    setSelectedId(sid)
    setDetail(null)
    setLoadingDetail(sid !== null)
    setError(null)
    setStatusMsg(null)
    setApprovalDraft({ snapshotSha: null, ref: "", confirmed: false })
    setChangeRequestOpen(false)
    setChangeRequestDraft({ snapshotSha: null, reason: "" })
    setWithdrawTarget(null)
  }, [])

  const loadList = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingList(true)
      setError(null)
      try {
        const res = await api.discovery.listSessions(
          {
            ...(statusFilter ? { status: statusFilter } : {}),
            ...(activeChangeFilter ? { change_id: activeChangeFilter } : {}),
            limit: 50,
          },
          signal
        )
        if (!signal?.aborted) setSessions(res.sessions)
      } catch (err) {
        if (signal?.aborted || (err instanceof ApiError && err.isAbort)) return
        setError(err instanceof ApiError ? err : new ApiError(null))
      } finally {
        if (!signal?.aborted) setLoadingList(false)
      }
    },
    [api, statusFilter, activeChangeFilter]
  )

  const loadDetail = useCallback(
    (sid: string) => {
      if (selectedIdRef.current !== sid) return
      detailRequestRef.current?.abort()
      const controller = new AbortController()
      detailRequestRef.current = controller
      const isCurrent = () =>
        !controller.signal.aborted && selectedIdRef.current === sid
      return api.discovery
        .getSession(sid, controller.signal)
        .then(
          (res) => {
            if (isCurrent()) setDetail(res.session)
          },
          (err: unknown) => {
            if (!isCurrent() || (err instanceof ApiError && err.isAbort)) return
            setError(err instanceof ApiError ? err : new ApiError(null))
          }
        )
        .finally(() => {
          if (isCurrent()) setLoadingDetail(false)
        })
    },
    [api]
  )

  useEffect(() => {
    const controller = new AbortController()
    void api.discovery
      .listSessions(
        {
          ...(statusFilter ? { status: statusFilter } : {}),
          ...(activeChangeFilter ? { change_id: activeChangeFilter } : {}),
          limit: 50,
        },
        controller.signal
      )
      .then(
        (res) => {
          if (!controller.signal.aborted) {
            setSessions(res.sessions)
            setError(null)
            setLoadingList(false)
          }
        },
        (err: unknown) => {
          if (
            !controller.signal.aborted &&
            !(err instanceof ApiError && err.isAbort)
          ) {
            setError(err instanceof ApiError ? err : new ApiError(null))
            setLoadingList(false)
          }
        }
      )
    return () => controller.abort()
  }, [api, statusFilter, activeChangeFilter, settledTick])

  useEffect(() => {
    if (!selectedId) return
    void loadDetail(selectedId)
    return () => detailRequestRef.current?.abort()
  }, [loadDetail, selectedId, settledTick])

  const detailSnapshotSha = detail?.snapshot_sha256 ?? null
  const approvalRef =
    approvalDraft.snapshotSha === detailSnapshotSha ? approvalDraft.ref : ""
  const approvalConfirmed =
    approvalDraft.snapshotSha === detailSnapshotSha
      ? approvalDraft.confirmed
      : false
  const changeRequestReason =
    changeRequestDraft.snapshotSha === detailSnapshotSha
      ? changeRequestDraft.reason
      : ""
  const changeRequestTrimmedLen = changeRequestReason.trim().length
  const changeRequestValid =
    changeRequestTrimmedLen >= 1 &&
    changeRequestTrimmedLen <= 1000 &&
    changeRequestReason.length <= 2000 &&
    !changeRequestReason.includes("\0")
  const changeRequests = detail?.change_requests ?? []
  const draftRevisionAttempts = detail?.draft_revision_attempts ?? 0
  const openChangeRequest =
    changeRequests.find((item) => item.status === "OPEN") ?? null
  const hasOpenChangeRequest = Boolean(openChangeRequest)
  const hasHandoff = Boolean(detail?.handoff) || Boolean(detail?.has_handoff)
  const activeWithdrawTarget =
    withdrawTarget &&
    detail &&
    !detail.approval &&
    !hasHandoff &&
    withdrawTarget.sessionId === detail.session_id &&
    withdrawTarget.snapshotSha === detailSnapshotSha &&
    openChangeRequest?.change_request_id ===
      withdrawTarget.changeRequest.change_request_id
      ? withdrawTarget
      : null

  async function act(
    label: string,
    fn: () => Promise<void>,
    sessionId: string | null = selectedId
  ) {
    if (busyRef.current) return
    const showFeedback = () =>
      sessionId === null || selectedIdRef.current === sessionId
    busyRef.current = true
    setBusy(true)
    setError(null)
    setStatusMsg(null)
    try {
      await fn()
      if (showFeedback()) setStatusMsg(label)
      await loadList()
      if (sessionId && showFeedback()) await loadDetail(sessionId)
    } catch (err) {
      if (showFeedback() && !(err instanceof ApiError && err.isAbort)) {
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
            {uiMode === "guided"
              ? "Descoberta Guiada"
              : "Descoberta Guiada (DISC-01)"}
          </h2>
          <p className="text-xs text-muted-foreground">
            Rodadas de perguntas (até 3 por rodada), confirmação de lacunas,
            rascunho e handoff para especificação.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {uiMode === "engineering" && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => setSpecOpen(true)}
            >
              <FileCheck2 />
              Validar OpenSpec
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            disabled={busy}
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
        <div className="min-w-0 space-y-2 rounded-lg border bg-card p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold">
              Último job de descoberta ({lastSettledJob.kind})
            </span>
            <StateBadge value={lastSettledJob.status} />
          </div>
          {lastSettledJob.error?.error && (
            <p className="wrap-break-word text-destructive">
              {lastSettledJob.error.reason_code
                ? `${lastSettledJob.error.reason_code}: `
                : ""}
              {lastSettledJob.error.error}
            </p>
          )}
          <ExplanationFields explanation={lastSettledJob.error?.explanation} />
          {lastSettledJob.result != null && (
            <div className="space-y-1.5">
              <UntrustedNotice label="Resultado retornado pelo job de descoberta (conteúdo não confiável)." />
              {uiMode === "engineering" && (
                <pre className="max-h-32 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                  {JSON.stringify(lastSettledJob.result, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>
      )}
      {error && <ReadError error={error} onRetry={() => void loadList()} />}

      <div className="grid gap-4 lg:grid-cols-12">
        <section
          className={`min-w-0 rounded-xl border bg-card p-4 lg:col-span-5 ${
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
              aria-label="Filtrar sessões por status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-xs"
            >
              <option value="">Todos os status</option>
              <option value="DISCOVERY">DISCOVERY</option>
              <option value="DRAFT">DRAFT</option>
              <option value="SPEC_READY">SPEC_READY</option>
            </select>
            <input
              type="search"
              aria-label="Filtrar sessões por change-id"
              placeholder="Filtrar change-id…"
              value={changeFilter}
              onChange={(e) => {
                const next = e.target.value
                setChangeFilter(next)
                if (!next.trim()) setDebouncedChangeFilter("")
              }}
              className="w-full min-w-0 rounded border border-input bg-background px-2 py-1 text-base sm:text-xs"
            />
          </div>
          {!changeFilterValid && (
            <p className="mb-2 text-[11px] text-muted-foreground">
              Digite um slug válido (ex.: <code>minha-ideia</code>) para
              filtrar.
            </p>
          )}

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
                  onClick={() => selectSession(s.session_id)}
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
          className={`min-w-0 rounded-xl border bg-card p-4 lg:col-span-7 ${
            selectedId ? "block" : "hidden lg:block"
          }`}
        >
          {selectedId && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="mb-2 lg:hidden"
              onClick={() => selectSession(null)}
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
                <div className="min-w-0">
                  <h3 className="text-base font-semibold wrap-break-word">
                    {detail.change_id}
                  </h3>
                  <p className="text-xs text-muted-foreground">
                    Revisão {detail.revision} · Rodadas: {detail.rounds ?? 0}/3
                    {" · "}Tentativas: {detail.discovery_attempts ?? 0}/3
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StateBadge value={detail.status} />
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label="Atualizar sessão"
                    onClick={() => {
                      setLoadingDetail(true)
                      setError(null)
                      void loadDetail(detail.session_id)
                    }}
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
                    busy ||
                    hasHandoff ||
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
                    busy ||
                    !detail.ready_for_document_review ||
                    ((detail.draft_attempts ?? 0) >= 1 &&
                      !detail.draft_retry_allowed) ||
                    hasHandoff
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
                  {detail.draft_retry_allowed
                    ? "Tentar gerar rascunho novamente (202)"
                    : "Gerar rascunho (202)"}
                </Button>
                {detail.draft_retry_allowed && (
                  <span>Esta ação faz uma nova chamada ao provedor.</span>
                )}
                {detail.snapshot_sha256 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={busy || !detail.approval || hasHandoff}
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
                  <UntrustedNotice label="Perguntas sugeridas pela descoberta (conteúdo não confiável) — revise e confirme suas respostas antes de prosseguir." />
                  {(detail.open_gaps ?? []).map((gap) => {
                    const draftKey = `${detail.session_id}:${gap.id}`
                    const currentAnswer =
                      answerDrafts[draftKey] ?? gap.answer ?? ""
                    return (
                      <div
                        key={gap.id}
                        className="space-y-2 rounded-lg border bg-muted/20 p-3 text-sm"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium wrap-break-word">
                            {gap.question}
                          </span>
                          <div className="flex items-center gap-1">
                            {gap.confirmed_answer_sha256 && (
                              <StateBadge value="PASS" label="Confirmada" />
                            )}
                            {gap.impact && <StateBadge value={gap.impact} />}
                          </div>
                        </div>
                        {gap.reason && (
                          <p className="text-xs wrap-break-word text-muted-foreground">
                            {gap.reason}
                          </p>
                        )}
                        <textarea
                          rows={2}
                          disabled={busy || hasOpenChangeRequest}
                          aria-label={`Resposta para: ${gap.question}`}
                          value={currentAnswer}
                          onChange={(e) =>
                            setAnswerDrafts((prev) => ({
                              ...prev,
                              [draftKey]: e.target.value,
                            }))
                          }
                          placeholder="Sua resposta…"
                          className="w-full min-w-0 rounded-md border border-input bg-background p-2 text-base sm:text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            size="xs"
                            disabled={
                              busy ||
                              hasOpenChangeRequest ||
                              !currentAnswer.trim()
                            }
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
                                busy ||
                                hasOpenChangeRequest ||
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
                  <UntrustedNotice label="Rascunho gerado para revisão humana (conteúdo não confiável) — revise todos os documentos antes de aprovar." />
                  <DraftDocumentBlocks draft={detail.draft} />
                  {detail.snapshot_sha256 && (
                    <div className="space-y-2.5 rounded-lg border p-3 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="min-w-0">
                          <h4 className="text-sm font-semibold">
                            Pedidos de alteração ({changeRequests.length}/8) ·
                            Revisões do rascunho: {draftRevisionAttempts}/3
                          </h4>
                          <p className="text-muted-foreground">
                            Até 8 pedidos por sessão e 1 aberto por vez.
                            Registrar um pedido bloqueia a aprovação até gerar
                            uma nova revisão (até 3 por sessão) ou retirar o
                            pedido explicitamente.
                          </p>
                        </div>
                        {!detail.approval && !hasHandoff && (
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={
                              busy ||
                              hasOpenChangeRequest ||
                              changeRequests.length >= 8
                            }
                            onClick={() => {
                              setError(null)
                              setChangeRequestOpen(true)
                            }}
                          >
                            Solicitar alterações
                          </Button>
                        )}
                      </div>
                      {hasOpenChangeRequest &&
                        draftRevisionAttempts >= 3 &&
                        !detail.approval &&
                        !hasHandoff && (
                          <p
                            role="status"
                            className="rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-2 text-amber-900 dark:text-amber-200"
                          >
                            Limite de 3 revisões do rascunho atingido nesta
                            sessão ({draftRevisionAttempts}/3). Retire o pedido
                            para aprovar o rascunho atual ou crie uma nova
                            descoberta.
                          </p>
                        )}
                      {changeRequests.length > 0 && (
                        <div className="space-y-2">
                          <UntrustedNotice label="Justificativas registradas (conteúdo não confiável) — exibidas somente como texto e tratadas como dados ao gerar revisão." />
                          <ul className="space-y-2">
                            {changeRequests.map((cr) => (
                              <li
                                key={cr.change_request_id}
                                className="space-y-1.5 rounded-md border bg-muted/20 p-2.5"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <StateBadge
                                    value={
                                      cr.status === "OPEN"
                                        ? "STALE"
                                        : cr.status === "RESOLVED"
                                          ? "PASS"
                                          : "WITHDRAWN"
                                    }
                                    label={
                                      cr.status === "OPEN"
                                        ? "Aberto"
                                        : cr.status === "RESOLVED"
                                          ? "Resolvido"
                                          : "Retirado"
                                    }
                                  />
                                  <code className="text-[11px] break-all text-muted-foreground">
                                    {cr.snapshot_sha256}
                                  </code>
                                </div>
                                <p className="wrap-break-word whitespace-pre-wrap">
                                  {cr.reason}
                                </p>
                                {cr.status === "RESOLVED" &&
                                  cr.resolved_snapshot_sha256 && (
                                    <p className="text-[11px] text-muted-foreground">
                                      Novo snapshot:{" "}
                                      <code className="break-all">
                                        {cr.resolved_snapshot_sha256}
                                      </code>
                                    </p>
                                  )}
                                {cr.status === "OPEN" &&
                                  !detail.approval &&
                                  !hasHandoff && (
                                    <div className="flex flex-wrap justify-end gap-2">
                                      <Button
                                        type="button"
                                        size="xs"
                                        disabled={
                                          busy || draftRevisionAttempts >= 3
                                        }
                                        onClick={() => {
                                          const targetSessionId =
                                            detail.session_id
                                          const targetRevision = detail.revision
                                          const targetSnap =
                                            detail.snapshot_sha256!
                                          const targetCrId =
                                            cr.change_request_id
                                          void act(
                                            "Revisão do rascunho enfileirada (202).",
                                            async () => {
                                              const res =
                                                await api.discovery.startDraftRevision(
                                                  targetSessionId,
                                                  targetRevision,
                                                  targetSnap,
                                                  targetCrId
                                                )
                                              onTrackJob(res.job)
                                            },
                                            targetSessionId
                                          )
                                        }}
                                      >
                                        <Sparkles />
                                        Gerar nova revisão (202)
                                      </Button>
                                      <Button
                                        type="button"
                                        size="xs"
                                        variant="outline"
                                        disabled={busy}
                                        onClick={() => {
                                          setError(null)
                                          setWithdrawTarget({
                                            sessionId: detail.session_id,
                                            snapshotSha:
                                              detail.snapshot_sha256!,
                                            changeRequest: cr,
                                            confirmed: false,
                                          })
                                        }}
                                      >
                                        Retirar pedido
                                      </Button>
                                    </div>
                                  )}
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                  {detail.snapshot_sha256 && !detail.approval && (
                    <form
                      className="space-y-2.5 rounded-lg border p-3 text-xs"
                      onSubmit={(e) => {
                        e.preventDefault()
                        if (hasOpenChangeRequest) return
                        const cleanRef = approvalRef.trim()
                        if (!cleanRef || !approvalConfirmed) return
                        void act("Rascunho aprovado.", async () => {
                          await api.discovery.approveDraft(
                            detail.session_id,
                            detail.revision,
                            detail.snapshot_sha256!,
                            cleanRef
                          )
                          if (selectedIdRef.current === detail.session_id) {
                            setApprovalDraft((current) =>
                              current.snapshotSha === detail.snapshot_sha256
                                ? {
                                    snapshotSha: null,
                                    ref: "",
                                    confirmed: false,
                                  }
                                : current
                            )
                          }
                        })
                      }}
                    >
                      {hasOpenChangeRequest && (
                        <p
                          role="status"
                          className="rounded border border-amber-500/40 bg-amber-500/10 px-2.5 py-2 text-amber-900 dark:text-amber-200"
                        >
                          Aprovação indisponível enquanto houver pedido de
                          alteração aberto. Retire o pedido explicitamente se
                          decidir aprovar este rascunho.
                        </p>
                      )}
                      <label className="grid gap-1">
                        Referência de aprovação humana
                        <input
                          required
                          disabled={busy || hasOpenChangeRequest}
                          placeholder="ex.: revisado-por-operador-2026-12-29"
                          value={approvalRef}
                          onChange={(e) =>
                            setApprovalDraft({
                              snapshotSha: detailSnapshotSha,
                              ref: e.target.value,
                              confirmed: approvalConfirmed,
                            })
                          }
                          className="w-full min-w-0 rounded border bg-background px-2 py-1 text-base sm:text-xs"
                        />
                      </label>
                      <label className="flex items-start gap-2">
                        <input
                          type="checkbox"
                          disabled={busy || hasOpenChangeRequest}
                          checked={approvalConfirmed}
                          onChange={(e) =>
                            setApprovalDraft({
                              snapshotSha: detailSnapshotSha,
                              ref: approvalRef,
                              confirmed: e.target.checked,
                            })
                          }
                          className="mt-0.5"
                        />
                        <span>
                          Confirmo que revisei os documentos do rascunho acima e
                          aprovo este snapshot para especificação.
                        </span>
                      </label>
                      <Button
                        type="submit"
                        size="sm"
                        disabled={
                          busy ||
                          hasOpenChangeRequest ||
                          !approvalRef.trim() ||
                          !approvalConfirmed
                        }
                      >
                        <Check />
                        Aprovar rascunho
                      </Button>
                    </form>
                  )}
                  {detail.approval && (
                    <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3 text-xs">
                      <p className="font-semibold">Aprovação registrada</p>
                      {uiMode === "engineering" && (
                        <p className="break-all text-muted-foreground">
                          Revisão: <code>{detail.approval.revision}</code> ·
                          SHA-256:{" "}
                          <code>{detail.approval.sha256.slice(0, 16)}…</code>
                        </p>
                      )}
                    </div>
                  )}
                  {detail.handoff && (
                    <div className="rounded-lg border border-primary/30 bg-primary/5 p-3 text-xs">
                      <p className="font-semibold">
                        {uiMode === "engineering"
                          ? "Handoff SPEC concluído (pronto para Planos)"
                          : "Especificação pronta para planejamento"}
                      </p>
                      {uiMode === "engineering" && (
                        <p className="break-all text-muted-foreground">
                          Session ID: <code>{detail.session_id}</code> ·
                          Snapshot:{" "}
                          <code>
                            {detail.handoff.snapshot_sha256.slice(0, 16)}…
                          </code>
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {uiMode === "engineering" && (
                <details className="rounded-lg border p-3 text-xs">
                  <summary className="cursor-pointer font-medium">
                    Payload completo da sessão
                  </summary>
                  <UntrustedNotice label="Dados da descoberta: conteúdo não confiável, somente para consulta." />
                  <pre className="mt-2 max-h-56 overflow-x-auto overflow-y-auto rounded bg-muted/40 p-2">
                    {JSON.stringify(detail, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
        </section>
      </div>

      <ModalDialog
        open={
          changeRequestOpen &&
          Boolean(detail?.snapshot_sha256) &&
          !detail?.approval &&
          !hasHandoff
        }
        title="Solicitar alterações no rascunho"
        onClose={() => setChangeRequestOpen(false)}
      >
        <form
          className="space-y-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            if (!detail?.snapshot_sha256 || !changeRequestValid) return
            const targetSessionId = detail.session_id
            const targetRevision = detail.revision
            const snap = detail.snapshot_sha256
            const reason = changeRequestReason
            void act(
              "Pedido de alteração registrado.",
              async () => {
                await api.discovery.createChangeRequest(
                  targetSessionId,
                  targetRevision,
                  snap,
                  reason
                )
                if (selectedIdRef.current === targetSessionId) {
                  setChangeRequestOpen(false)
                  setChangeRequestDraft((current) =>
                    current.snapshotSha === snap
                      ? { snapshotSha: null, reason: "" }
                      : current
                  )
                }
              },
              targetSessionId
            )
          }}
        >
          <p className="text-xs text-muted-foreground">
            O pedido fica salvo na sessão ({changeRequests.length}/8) e bloqueia
            a aprovação enquanto estiver aberto. Registrar este pedido não gera
            um novo rascunho automaticamente.
          </p>
          {error && <ReadError error={error} />}
          <label className="grid gap-1 text-xs">
            O que precisa mudar neste rascunho?
            <textarea
              required
              rows={4}
              maxLength={2000}
              placeholder="Descreva os ajustes desejados antes da aprovação…"
              value={changeRequestReason}
              onChange={(e) =>
                setChangeRequestDraft({
                  snapshotSha: detailSnapshotSha,
                  reason: e.target.value,
                })
              }
              className="w-full min-w-0 rounded-md border border-input bg-background p-2 text-base sm:text-sm"
            />
            <span
              className={`text-right text-[11px] ${
                changeRequestTrimmedLen > 1000
                  ? "text-destructive"
                  : "text-muted-foreground"
              }`}
            >
              {changeRequestTrimmedLen}/1000 caracteres
            </span>
          </label>
          {changeRequestTrimmedLen > 1000 && (
            <p role="alert" className="text-xs text-destructive">
              A justificativa deve ter no máximo 1000 caracteres após remover
              espaços nas extremidades.
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setChangeRequestOpen(false)}
            >
              Cancelar
            </Button>
            <Button type="submit" disabled={busy || !changeRequestValid}>
              Registrar pedido
            </Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={Boolean(activeWithdrawTarget)}
        title="Retirar pedido de alteração"
        onClose={() => setWithdrawTarget(null)}
      >
        {activeWithdrawTarget && (
          <form
            className="space-y-3 text-xs"
            onSubmit={(e) => {
              e.preventDefault()
              if (
                !activeWithdrawTarget.confirmed ||
                !detail ||
                detail.session_id !== activeWithdrawTarget.sessionId
              ) {
                return
              }
              const target = activeWithdrawTarget
              const targetRevision = detail.revision
              void act(
                "Pedido de alteração retirado.",
                async () => {
                  await api.discovery.withdrawChangeRequest(
                    target.sessionId,
                    targetRevision,
                    target.snapshotSha,
                    target.changeRequest.change_request_id
                  )
                  setWithdrawTarget((current) =>
                    current?.sessionId === target.sessionId &&
                    current.changeRequest.change_request_id ===
                      target.changeRequest.change_request_id
                      ? null
                      : current
                  )
                },
                target.sessionId
              )
            }}
          >
            <p className="text-muted-foreground">
              O pedido continuará visível no histórico como{" "}
              <strong>Retirado</strong> e a aprovação deste rascunho voltará a
              ficar disponível.
            </p>
            {error && <ReadError error={error} />}
            <div className="rounded-md border bg-muted/20 p-2.5">
              <p className="wrap-break-word whitespace-pre-wrap">
                {activeWithdrawTarget.changeRequest.reason}
              </p>
            </div>
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                checked={activeWithdrawTarget.confirmed}
                onChange={(e) =>
                  setWithdrawTarget({
                    ...activeWithdrawTarget,
                    confirmed: e.target.checked,
                  })
                }
                className="mt-0.5"
              />
              <span>
                Confirmo que desejo retirar este pedido de alteração e manter o
                rascunho atual para revisão.
              </span>
            </label>
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setWithdrawTarget(null)}
              >
                Cancelar
              </Button>
              <Button
                type="submit"
                disabled={busy || !activeWithdrawTarget.confirmed}
              >
                Confirmar retirada
              </Button>
            </div>
          </form>
        )}
      </ModalDialog>

      <ModalDialog
        open={createOpen}
        title="Nova sessão de descoberta"
        onClose={() => setCreateOpen(false)}
      >
        <form
          className="space-y-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            const changeId = newChangeId.trim()
            const idea = newIdea.trim()
            if (!changeId || !idea) {
              setError(
                new ApiError(
                  null,
                  {},
                  "Informe Change ID e a ideia do software sem espaços vazios."
                )
              )
              return
            }
            void act(
              "Sessão de descoberta criada.",
              async () => {
                const res = await api.discovery.createSession({
                  change_id: changeId,
                  idea,
                  context: newContext.trim() || undefined,
                })
                setCreateOpen(false)
                setNewChangeId("")
                setNewIdea("")
                setNewContext("")
                selectSession(res.session.session_id)
              },
              null
            )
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
              className="w-full min-w-0 rounded-md border border-input bg-background px-2.5 py-2 text-base sm:text-sm"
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
              className="w-full min-w-0 rounded-md border border-input bg-background p-2 text-base sm:text-sm"
            />
          </label>
          <label className="grid gap-1">
            Contexto adicional (opcional)
            <textarea
              rows={2}
              value={newContext}
              onChange={(e) => setNewContext(e.target.value)}
              className="w-full min-w-0 rounded-md border border-input bg-background p-2 text-base sm:text-sm"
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
            <Button type="submit" disabled={busy}>
              Criar sessão
            </Button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={uiMode === "engineering" && specOpen}
        title="Validar Snapshot OpenSpec"
        wide
        onClose={() => setSpecOpen(false)}
      >
        <form
          className="space-y-3 text-xs"
          onSubmit={(e) => {
            e.preventDefault()
            void act(
              "Validação OpenSpec enviada (202).",
              async () => {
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
              },
              null
            )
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
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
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
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
              />
            </label>
            <label className="grid gap-1">
              Capacidade (slug)
              <input
                required
                pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
                value={specForm.capability}
                onChange={(e) =>
                  setSpecForm({
                    ...specForm,
                    capability: e.target.value,
                    expected_snapshot_sha256: "",
                  })
                }
                className="w-full min-w-0 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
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
                className="min-w-0 flex-1 rounded border bg-background px-2 py-1.5 text-base sm:text-xs"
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
                setSpecForm({
                  ...specForm,
                  proposal_md: e.target.value,
                  expected_snapshot_sha256: "",
                })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            tasks.md
            <textarea
              rows={3}
              value={specForm.tasks_md}
              onChange={(e) =>
                setSpecForm({
                  ...specForm,
                  tasks_md: e.target.value,
                  expected_snapshot_sha256: "",
                })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            specs/{specForm.capability.trim() || "core"}/spec.md
            <textarea
              rows={3}
              value={specForm.spec_md}
              onChange={(e) =>
                setSpecForm({
                  ...specForm,
                  spec_md: e.target.value,
                  expected_snapshot_sha256: "",
                })
              }
              className="w-full min-w-0 rounded border bg-background p-2 font-mono text-xs"
            />
          </label>
          <label className="grid gap-1">
            design.md (opcional)
            <textarea
              rows={2}
              value={specForm.design_md}
              onChange={(e) =>
                setSpecForm({
                  ...specForm,
                  design_md: e.target.value,
                  expected_snapshot_sha256: "",
                })
              }
              placeholder="Deixe vazio para omitir design.md do snapshot"
              className="w-full min-w-0 rounded border bg-background p-2 font-mono text-xs"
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
            <Button type="submit" disabled={busy}>
              Validar snapshot (202)
            </Button>
          </div>
        </form>
      </ModalDialog>
    </div>
  )
}
