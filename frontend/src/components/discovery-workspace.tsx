import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { ApiError } from "@/api/client"
import {
  answerDigest,
  createDiscoveryClient,
  requestIdentity,
  type Action,
  type DiscoveryClient,
  type Gap,
  type Session,
  type SessionPage,
} from "@/api/discovery"
import { createJobsClient, parseJobResponse } from "@/api/jobs"
import { useDiscoveryJob } from "@/hooks/use-discovery-job"
import { Button } from "@/components/ui/button"

const STATES = {
  DISCOVERY: "Em descoberta",
  DRAFT: "Rascunho para revisão",
  SPEC_READY: "Pronta para especificação",
}
const JOB_STATES = {
  QUEUED: "Na fila",
  RUNNING: "Em andamento",
  SUCCEEDED: "Concluída pelo Core",
  FAILED: "Falhou. Consulte a sessão antes de tentar outra ação.",
  CANCELLED: "Cancelada. Consulte a sessão antes de continuar.",
}
const refused = (e: ApiError | null) => e?.status === 401 || e?.status === 403
const apiError = (e: unknown) =>
  e instanceof ApiError ? e : new ApiError(null)

function Failure({
  error,
  jobFailure = false,
}: {
  error: ApiError
  jobFailure?: boolean
}) {
  let message = jobFailure
    ? "A operação falhou. Confira a orientação do Core antes de tentar uma nova ação."
    : "O resultado não pôde ser confirmado. Atualize a sessão antes de continuar; nenhuma ação foi repetida automaticamente."
  if (refused(error))
    message =
      "A sessão foi recusada. Reabra a interface pelo endereço fornecido pelo UDH."
  else if (error.status === 409)
    message =
      "A sessão mudou ou a configuração necessária está indisponível. Confira a revisão atual e a orientação do Core antes de uma nova ação."
  else if (error.status === 404)
    message =
      "A sessão ou operação não foi encontrada. O resultado pode ser desconhecido após reinício do Core."
  else if (error.status === 400 || error.status === 413)
    message =
      "O Core recusou os dados. Confira os campos e os limites antes de enviar novamente."
  else if (error.status === 503)
    message =
      "O Core está indisponível. Atualize a sessão antes de uma nova tentativa."
  return (
    <div role="alert" className="rounded-lg border border-destructive/40 p-4">
      <p>{message}</p>
      {Object.entries(error.explanation).map(([key, text]) => (
        <p key={key} className="mt-2 wrap-anywhere">
          {text}
        </p>
      ))}
    </div>
  )
}

function CreateIdea({
  client,
  onCreated,
  suspended,
}: {
  client: DiscoveryClient
  onCreated: (s: Session) => void
  suspended: boolean
}) {
  const [change, setChange] = useState("")
  const [idea, setIdea] = useState("")
  const [context, setContext] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [unknown, setUnknown] = useState(false)
  const lock = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (lock.current || unknown || refused(error) || suspended) return
    lock.current = true
    setBusy(true)
    setError(null)
    try {
      const s = await client.create(
        { change_id: change, idea, context },
        new AbortController().signal
      )
      if (mounted.current) onCreated(s)
    } catch (e) {
      if (mounted.current) {
        const failure = apiError(e)
        setError(failure)
        if (failure.status === null) setUnknown(true)
      }
    } finally {
      lock.current = false
      if (mounted.current) setBusy(false)
    }
  }
  return (
    <form
      onSubmit={(e) => void submit(e)}
      className="discovery-form"
      aria-label="Descrever uma ideia"
    >
      <h3 className="text-lg font-semibold">O que você quer construir?</h3>
      <p className="text-sm text-muted-foreground">
        Descreva o resultado que você precisa. As perguntas ajudam a esclarecer
        o que falta.
      </p>
      <label htmlFor="idea-change">Identificador</label>
      <input
        id="idea-change"
        value={change}
        onChange={(e) => setChange(e.target.value)}
        required
        maxLength={64}
        pattern="[a-z0-9]+(-[a-z0-9]+)*"
        aria-describedby="change-help"
      />
      <p id="change-help" className="text-sm text-muted-foreground">
        Nome curto com letras minúsculas, números e hífens. Exemplo:
        minha-agenda.
      </p>
      <label htmlFor="idea-text">O que você quer criar?</label>
      <textarea
        id="idea-text"
        value={idea}
        onChange={(e) => setIdea(e.target.value)}
        rows={4}
        required
      />
      <label htmlFor="idea-context">Contexto adicional (opcional)</label>
      <textarea
        id="idea-context"
        value={context}
        onChange={(e) => setContext(e.target.value)}
        rows={3}
      />
      {error && <Failure error={error} />}
      {unknown && (
        <p role="status">
          A criação pode ter sido registrada. Consulte a lista de sessões para
          localizar a ideia; o formulário foi preservado e não será reenviado.
        </p>
      )}
      <Button
        type="submit"
        disabled={
          busy || unknown || refused(error) || suspended || !idea.trim()
        }
      >
        {busy ? "Salvando ideia…" : "Salvar ideia"}
      </Button>
    </form>
  )
}

function SessionList({
  client,
  onSelect,
  onNew,
  version,
  selected,
  suspended,
}: {
  client: DiscoveryClient
  onSelect: (id: string) => void
  onNew: () => void
  version: number
  selected: string | null
  suspended: boolean
}) {
  const [offset, setOffset] = useState(0)
  const [data, setData] = useState<{
    page: SessionPage
    offset: number
  } | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [reload, setReload] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    void client.list(offset, controller.signal).then(
      (page) => {
        if (!controller.signal.aborted) {
          setData({ page, offset })
          setError(null)
        }
      },
      (e) => {
        if (!controller.signal.aborted) setError(apiError(e))
      }
    )
    return () => controller.abort()
  }, [client, offset, version, reload])
  const page = data?.offset === offset ? data.page : null
  return (
    <aside
      className="min-w-0 border-b pb-6 md:border-r md:border-b-0 md:pr-6 md:pb-0"
      aria-labelledby="ideas-title"
    >
      <h2 id="ideas-title" className="mb-4 text-lg font-semibold">
        Suas ideias
      </h2>
      <Button
        type="button"
        onClick={onNew}
        disabled={suspended}
        className="w-full"
      >
        Descrever uma ideia
      </Button>
      {!error && (
        <Button
          variant="ghost"
          className="mt-2 w-full"
          disabled={suspended}
          onClick={() => setReload((v) => v + 1)}
        >
          Atualizar lista
        </Button>
      )}
      {error ? (
        <>
          <div className="mt-4">
            <Failure error={error} />
          </div>
          <Button
            className="mt-3"
            variant="outline"
            disabled={refused(error)}
            onClick={() => setReload((v) => v + 1)}
          >
            Atualizar lista
          </Button>
        </>
      ) : !page ? (
        <p role="status" className="mt-4">
          Carregando ideias…
        </p>
      ) : (
        <>
          {!page.sessions.length && (
            <p className="mt-5 text-sm text-muted-foreground">
              Nenhuma ideia encontrada. Comece descrevendo o que você quer
              criar.
            </p>
          )}
          <ul className="mt-4 max-h-64 divide-y overflow-y-auto md:max-h-none">
            {page.sessions.map((s) => (
              <li key={s.session_id} className="py-3">
                <button
                  className="w-full rounded-md p-2 text-left hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring aria-pressed:bg-accent"
                  aria-pressed={selected === s.session_id}
                  onClick={() => onSelect(s.session_id)}
                  aria-label={`Retomar ${client.redact(s.change_id)}`}
                >
                  <span className="block font-medium wrap-anywhere">
                    {client.redact(s.change_id)}
                  </span>
                  <span className="text-sm text-muted-foreground">
                    {STATES[s.status]}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <nav
            aria-label="Páginas de ideias"
            className="mt-4 flex flex-wrap items-center justify-between gap-2"
          >
            <Button
              variant="outline"
              disabled={offset === 0}
              onClick={() => setOffset((v) => Math.max(0, v - 10))}
            >
              Anterior
            </Button>
            <span className="text-sm">{Math.floor(offset / 10) + 1}</span>
            <Button
              variant="outline"
              disabled={!page.has_more}
              onClick={() => setOffset((v) => v + 10)}
            >
              Próxima
            </Button>
          </nav>
        </>
      )}
    </aside>
  )
}

function GapForm({
  gap,
  disabled,
  redact,
  onSave,
  onConfirm,
}: {
  gap: Gap
  disabled: boolean
  redact: (s: string) => string
  onSave: (text: string) => void
  onConfirm: () => void
}) {
  const [answer, setAnswer] = useState(gap.answer ?? "")
  return (
    <form
      className="discovery-form border-b py-6 last:border-b-0"
      onSubmit={(e) => {
        e.preventDefault()
        onSave(answer)
      }}
    >
      <h4 className="font-semibold wrap-anywhere">{redact(gap.question)}</h4>
      <p className="text-sm wrap-anywhere text-muted-foreground">
        {redact(gap.reason)}
      </p>
      <label htmlFor={`answer-${gap.id}`}>Sua resposta</label>
      <textarea
        id={`answer-${gap.id}`}
        value={answer}
        onChange={(e) => setAnswer(e.target.value)}
        rows={3}
        required
        maxLength={1024}
      />
      <div className="flex flex-wrap gap-3">
        <Button
          variant="outline"
          type="submit"
          disabled={disabled || !answer.length || answer === gap.answer}
        >
          Salvar resposta
        </Button>
        <Button
          type="button"
          disabled={disabled || gap.answer === null || answer !== gap.answer}
          onClick={onConfirm}
        >
          Confirmar resposta
        </Button>
      </div>
      <p className="text-sm text-muted-foreground">
        Salvar não confirma. Confirme somente a resposta salva que você revisou.
      </p>
    </form>
  )
}

function Approval({
  session,
  disabled,
  onApprove,
}: {
  session: Session
  disabled: boolean
  onApprove: (ref: string) => void
}) {
  const [checked, setChecked] = useState(false)
  const [ref, setRef] = useState("")
  return (
    <form
      className="discovery-form mt-6 border-t pt-6"
      onSubmit={(e) => {
        e.preventDefault()
        if (checked) onApprove(ref)
      }}
    >
      <h3 className="text-lg font-semibold">Sua aprovação</h3>
      <p className="text-sm">
        Aprovar registra sua decisão sobre este rascunho. O encaminhamento será
        uma ação separada.
      </p>
      <label htmlFor="approval-ref">Referência da aprovação</label>
      <input
        id="approval-ref"
        required
        maxLength={256}
        value={ref}
        onChange={(e) => setRef(e.target.value)}
        aria-describedby="approval-help"
      />
      <p id="approval-help" className="text-sm text-muted-foreground">
        Uma identificação para esta decisão, sem dados sensíveis. Exemplo:
        revisao-pessoal.
      </p>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          checked={checked}
          onChange={(e) => setChecked(e.target.checked)}
        />
        <span>
          Revisei os documentos e aprovo este rascunho da revisão{" "}
          {session.revision}.
        </span>
      </label>
      <Button type="submit" disabled={disabled || !checked || !ref.trim()}>
        Aprovar este rascunho
      </Button>
    </form>
  )
}

function SessionDetail({
  id,
  client,
  token,
  accessDenied,
  onRefused,
  onChanged,
}: {
  id: string
  client: DiscoveryClient
  token: string
  accessDenied: boolean
  onRefused: () => void
  onChanged: () => void
}) {
  const jobsApi = useMemo(
    () => createJobsClient(token, onRefused),
    [token, onRefused]
  )
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
  }, [])
  const [session, setSession] = useState<Session | null>(null)
  const [epoch, setEpoch] = useState(0)
  const [syncing, setSyncing] = useState(true)
  const [readError, setReadError] = useState<ApiError | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [suspended, setSuspended] = useState(false)
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const mounted = useRef(true)
  const refresh = useCallback(() => {
    setSyncing(true)
    setEpoch((v) => v + 1)
  }, [])
  const jobs = useDiscoveryJob(
    jobsApi,
    id,
    refresh,
    !suspended && !accessDenied
  )
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])
  useEffect(() => {
    const controller = new AbortController()
    void client.get(id, controller.signal).then(
      (s) => {
        if (!controller.signal.aborted) {
          setSession(s)
          onChanged()
          setReadError(null)
          setSyncing(false)
        }
      },
      (e) => {
        if (!controller.signal.aborted) {
          const failure = apiError(e)
          setReadError(failure)
          setSyncing(false)
          if (refused(failure)) setSuspended(true)
        }
      }
    )
    return () => controller.abort()
  }, [client, id, epoch, onChanged])
  const disabled =
    busy ||
    syncing ||
    jobs.active ||
    !!readError ||
    !!jobs.error ||
    suspended ||
    accessDenied
  async function perform(
    write: (signal: AbortSignal) => Promise<unknown>,
    action?: Action,
    identity?: string
  ) {
    if (disabled || lock.current) return
    lock.current = true
    setBusy(true)
    setError(null)
    const signal = new AbortController().signal
    try {
      const result = await write(signal)
      if (!mounted.current) return
      if (action) {
        const job = parseJobResponse(result, id, client.redact)
        if (job.request_id !== identity) throw new ApiError(null)
        jobs.track(job)
      }
    } catch (e) {
      if (mounted.current) {
        const failure = apiError(e)
        setError(failure)
        if (refused(failure)) setSuspended(true)
      }
    } finally {
      lock.current = false
      if (mounted.current) {
        setBusy(false)
        refresh()
        jobs.refresh()
      }
    }
  }
  function start(action: Action) {
    if (!session) return
    const identity = requestIdentity(id, action)
    void perform(
      (signal) => client.start(id, session.revision, action, identity, signal),
      action,
      identity
    )
  }
  const last = jobs.jobs.at(-1)
  const completed =
    session?.status === "SPEC_READY" &&
    session.handoff &&
    session.approval &&
    session.snapshot_sha256 === session.handoff.snapshot_sha256 &&
    session.approval.sha256 === session.snapshot_sha256 &&
    jobs.jobs.some(
      (j) =>
        j.kind === "DISCOVERY_HANDOFF" &&
        j.status === "SUCCEEDED" &&
        j.request_id === session.handoff?.request_id &&
        j.result?.snapshot_sha256 === session.snapshot_sha256
    )
  return (
    <section className="min-w-0" aria-labelledby="discovery-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="discovery-title"
            ref={heading}
            tabIndex={-1}
            className="text-xl font-semibold wrap-anywhere"
          >
            {session ? client.redact(session.change_id) : "Sua descoberta"}
          </h2>
          {session && (
            <p className="mt-1 text-sm text-muted-foreground">
              {STATES[session.status]} · Revisão {session.revision}
            </p>
          )}
        </div>
        <Button
          variant="outline"
          disabled={busy || suspended || accessDenied || refused(jobs.error)}
          onClick={() => {
            refresh()
            jobs.refresh()
          }}
        >
          Atualizar sessão
        </Button>
      </div>
      {(syncing || jobs.checking) && (
        <p role="status" className="mt-4">
          {syncing ? "Consultando sessão…" : "Consultando operações…"}
        </p>
      )}
      {error && (
        <div className="mt-4">
          <Failure error={error} />
        </div>
      )}
      {readError && (
        <div className="mt-4">
          <Failure error={readError} />
        </div>
      )}
      {jobs.error && (
        <div className="mt-4">
          <Failure error={jobs.error} />
        </div>
      )}
      {last?.error && (
        <div className="mt-4">
          <Failure error={last.error} jobFailure />
        </div>
      )}
      {last && (
        <p role="status" className="mt-4 rounded-lg border p-4">
          Operação: {JOB_STATES[last.status]}
        </p>
      )}
      {session && (
        <>
          <p className="mt-5 text-sm text-muted-foreground">
            Rodadas concluídas: {session.rounds} de 3. A ideia e o contexto
            originais não são devolvidos nesta consulta pelo Core.
          </p>
          {completed ? (
            <div role="status" className="mt-6 rounded-lg border p-5">
              <h3 className="font-semibold">Especificação encaminhada</h3>
              <p className="mt-2 text-sm">
                O Core confirmou o encaminhamento. O planejamento ainda não está
                disponível nesta interface.
              </p>
            </div>
          ) : session.status === "SPEC_READY" ? (
            <p role="status" className="mt-5">
              O Core informa prontidão para especificação. O comprovante da
              operação não está disponível nesta consulta; nenhum novo
              encaminhamento foi iniciado.
            </p>
          ) : (
            <>
              {session.status === "DISCOVERY" && (
                <div className="mt-6">
                  <h3 className="text-lg font-semibold">Esclarecer a ideia</h3>
                  <p className="mt-2 text-sm text-muted-foreground">
                    Responda às perguntas e confirme cada resposta salva antes
                    de gerar o rascunho.
                  </p>
                  {session.open_gaps.map((g) => (
                    <GapForm
                      key={g.id}
                      gap={g}
                      disabled={disabled}
                      redact={client.redact}
                      onSave={(answer) =>
                        void perform((signal) =>
                          client.answer(
                            id,
                            session.revision,
                            g.id,
                            answer,
                            signal
                          )
                        )
                      }
                      onConfirm={() =>
                        void perform(async (signal) =>
                          client.confirm(
                            id,
                            session.revision,
                            g.id,
                            await answerDigest(g.answer!),
                            signal
                          )
                        )
                      }
                    />
                  ))}
                  {session.draft_attempts > 0 && (
                    <p role="status" className="mt-4 text-sm">
                      A tentativa de rascunho foi utilizada. Esta sessão não
                      permite novas perguntas ou outro rascunho. Consulte o
                      resultado da operação.
                    </p>
                  )}
                  <div className="mt-5 flex flex-wrap gap-3">
                    <Button
                      variant="outline"
                      disabled={
                        disabled ||
                        session.discovery_attempts >= 3 ||
                        session.draft_attempts > 0
                      }
                      onClick={() => start("discover")}
                    >
                      {session.rounds
                        ? "Buscar próximas perguntas"
                        : "Iniciar perguntas"}
                    </Button>
                    <Button
                      disabled={
                        disabled ||
                        !session.ready_for_document_review ||
                        session.draft_attempts >= 1
                      }
                      onClick={() => start("draft")}
                    >
                      Gerar rascunho
                    </Button>
                  </div>
                </div>
              )}
              {session.draft && (
                <div className="mt-8">
                  <h3 className="text-lg font-semibold">Revise o rascunho</h3>
                  <p className="mt-2 text-sm text-muted-foreground">
                    Conteúdo gerado, ainda sujeito à sua revisão. Leia cada
                    documento antes de aprovar.
                  </p>
                  <p className="mt-3 text-sm wrap-anywhere">
                    Snapshot SHA-256: {session.snapshot_sha256}
                  </p>
                  {Object.entries({
                    "proposal.md": session.draft.proposal,
                    "tasks.md": session.draft.tasks,
                    ...Object.fromEntries(
                      Object.entries(session.draft.specs).map(([k, v]) => [
                        `specs/${k}/spec.md`,
                        v,
                      ])
                    ),
                    ...(session.draft.design
                      ? { "design.md": session.draft.design }
                      : {}),
                  }).map(([name, text]) => (
                    <details key={name} className="border-b py-4" open>
                      <summary className="cursor-pointer font-medium">
                        {client.redact(name)}
                      </summary>
                      <pre className="mt-3 max-w-full font-sans text-sm leading-relaxed wrap-anywhere whitespace-pre-wrap">
                        {client.redact(text)}
                      </pre>
                    </details>
                  ))}
                  {!session.approval ? (
                    <Approval
                      key={`${session.revision}:${session.snapshot_sha256}`}
                      session={session}
                      disabled={
                        disabled ||
                        !session.ready_for_document_review ||
                        !session.snapshot_sha256
                      }
                      onApprove={(ref) =>
                        void perform((signal) =>
                          client.approve(
                            id,
                            session.revision,
                            session.snapshot_sha256!,
                            ref,
                            signal
                          )
                        )
                      }
                    />
                  ) : (
                    <div className="mt-6 border-t pt-6">
                      <p className="mb-4 text-sm">
                        Aprovação registrada pelo Core para este snapshot.
                      </p>
                      <Button
                        disabled={
                          disabled ||
                          session.approval.sha256 !== session.snapshot_sha256
                        }
                        onClick={() => start("handoff")}
                      >
                        Encaminhar para especificação
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </>
      )}
    </section>
  )
}

export function DiscoveryWorkspace({ token }: { token: string }) {
  const [accessDenied, setAccessDenied] = useState(false)
  const onRefused = useCallback(() => setAccessDenied(true), [])
  const client = useMemo(
    () => createDiscoveryClient(token, onRefused),
    [token, onRefused]
  )
  const [selected, setSelected] = useState<string | null>(null)
  const [create, setCreate] = useState(false)
  const [version, setVersion] = useState(0)
  const onChanged = useCallback(() => setVersion((v) => v + 1), [])
  return (
    <div className="grid min-w-0 gap-6 rounded-lg border bg-card p-5 md:grid-cols-[15rem_minmax(0,1fr)] md:p-6">
      <SessionList
        client={client}
        onSelect={(id) => {
          setCreate(false)
          setSelected(id)
        }}
        onNew={() => setCreate(true)}
        version={version}
        selected={selected}
        suspended={accessDenied}
      />
      {create ? (
        <CreateIdea
          client={client}
          suspended={accessDenied}
          onCreated={(s) => {
            setSelected(s.session_id)
            setCreate(false)
            setVersion((v) => v + 1)
          }}
        />
      ) : selected ? (
        <SessionDetail
          accessDenied={accessDenied}
          onRefused={onRefused}
          onChanged={onChanged}
          key={selected}
          id={selected}
          client={client}
          token={token}
        />
      ) : (
        <section className="py-8" aria-labelledby="idea-welcome">
          <h2 id="idea-welcome" className="text-xl font-semibold">
            Da ideia a uma especificação clara
          </h2>
          <p className="mt-3 max-w-prose text-muted-foreground">
            Descreva o que você precisa, esclareça as perguntas e revise o
            rascunho antes de aprovar. Você decide quando avançar.
          </p>
          <p className="mt-4 text-sm">
            Selecione uma ideia para retomar ou use “Descrever uma ideia”.
          </p>
        </section>
      )}
    </div>
  )
}
