import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, expect, it, vi } from "vitest"
import { DiscoveryWorkspace } from "./discovery-workspace"
import type { Session } from "@/api/discovery"

const id = "00000000-0000-4000-8000-000000000001"
const token = "fixture-session-token"
const hash = "b".repeat(64)
const initial = (): Session => ({
  session_id: id,
  change_id: "agenda",
  revision: 0,
  status: "DISCOVERY",
  rounds: 0,
  discovery_attempts: 0,
  draft_attempts: 0,
  ready_for_document_review: false,
  snapshot_sha256: null,
  open_gaps: [],
  draft: null,
  approval: null,
  handoff: null,
})
let current = initial()
const posts: { path: string; body: Record<string, unknown> }[] = []
const request = vi.fn<typeof fetch>()
function start(listStatus = 200) {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(async (path, options) => {
    if (
      listStatus !== 200 &&
      String(path).startsWith("/api/discovery/sessions?")
    )
      return Response.json({}, { status: listStatus })
    const p = String(path)
    if (p.startsWith("/api/jobs?"))
      return Response.json({
        jobs: [],
        total: 0,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    if (options?.method === "POST") {
      const body = JSON.parse(String(options.body))
      posts.push({ path: p, body })
      if (p.endsWith("/answers"))
        current = {
          ...current,
          revision: current.revision + 1,
          open_gaps: current.open_gaps.map((g) => ({
            ...g,
            answer: String(body.answer),
          })),
        }
      if (p.endsWith("/confirm"))
        current = {
          ...current,
          revision: current.revision + 1,
          open_gaps: [],
          ready_for_document_review: true,
        }
      if (p.endsWith("/approve"))
        current = {
          ...current,
          revision: current.revision + 1,
          approval: {
            ref: String(body.approval_ref),
            revision: "r1",
            sha256: hash,
          },
        }
      return Response.json(
        { session: current },
        { status: p === "/api/discovery/sessions" ? 201 : 200 }
      )
    }
    if (p === `/api/discovery/sessions/${id}`)
      return Response.json({ session: current })
    return Response.json({
      sessions: [
        {
          ...current,
          open_gaps_count: current.open_gaps.length,
          has_draft: !!current.draft,
          has_approval: !!current.approval,
          has_handoff: !!current.handoff,
        },
      ],
      total: 1,
      limit: 10,
      offset: 0,
      has_more: false,
    })
  })
  return render(<DiscoveryWorkspace token={token} />)
}
async function select() {
  fireEvent.click(
    await screen.findByRole("button", { name: /Retomar agenda/i })
  )
  await screen.findByText(/· Revisão 0/i)
  await waitFor(() =>
    expect(screen.queryByText(/Consultando operações/i)).not.toBeInTheDocument()
  )
}
afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
  current = initial()
  posts.length = 0
})
it("creates an idea from a labeled form and opens the server session", async () => {
  start()
  fireEvent.click(screen.getByRole("button", { name: "Descrever uma ideia" }))
  fireEvent.change(screen.getByLabelText("Identificador"), {
    target: { value: "agenda" },
  })
  fireEvent.change(screen.getByLabelText("O que você quer criar?"), {
    target: { value: "Uma agenda" },
  })
  fireEvent.click(screen.getByRole("button", { name: "Salvar ideia" }))
  expect(await screen.findByText(/· Revisão 0/i)).toBeInTheDocument()
  expect(posts[0]?.body).toEqual({
    change_id: "agenda",
    idea: "Uma agenda",
    context: "",
  })
})
it("saves an answer without confirming and hashes only the exact saved text", async () => {
  current = {
    ...current,
    rounds: 1,
    open_gaps: [
      {
        id: "g1",
        impact: "behavior",
        question: "Quem usa?",
        reason: "Definir público",
        answer: null,
        confirmed_answer_sha256: null,
      },
    ],
  }
  start()
  await select()
  const user = userEvent.setup()
  await user.type(screen.getByLabelText("Sua resposta"), "Só eu")
  expect(
    screen.getByRole("button", { name: "Confirmar resposta" })
  ).toBeDisabled()
  fireEvent.click(screen.getByRole("button", { name: "Salvar resposta" }))
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Confirmar resposta" })
    ).toBeEnabled()
  )
  expect(posts).toHaveLength(1)
  expect(posts[0]?.path).toMatch(/\/answers$/)
  fireEvent.click(screen.getByRole("button", { name: "Confirmar resposta" }))
  await waitFor(() => expect(posts).toHaveLength(2))
  expect(posts[1]?.body).toMatchObject({
    expected_revision: 1,
    gap_id: "g1",
    answer_sha256: expect.stringMatching(/^[a-f0-9]{64}$/),
  })
})
it("shows every draft document as inert text and requires explicit approval", async () => {
  current = {
    ...current,
    status: "DRAFT",
    draft_attempts: 1,
    rounds: 1,
    ready_for_document_review: true,
    snapshot_sha256: hash,
    draft: {
      proposal: "<script>alert(1)</script>",
      tasks: "Tarefas completas",
      specs: { agenda: "[link](javascript:alert(1))" },
      design: "Desenho completo",
    },
  }
  const { container } = start()
  await select()
  for (const name of [
    "proposal.md",
    "tasks.md",
    "specs/agenda/spec.md",
    "design.md",
  ])
    expect(screen.getByText(name)).toBeInTheDocument()
  expect(container.querySelector("script")).toBeNull()
  expect(container.querySelector('a[href^="javascript:"]')).toBeNull()
  expect(posts).toHaveLength(0)
  const approve = screen.getByRole("button", { name: "Aprovar este rascunho" })
  expect(approve).toBeDisabled()
  fireEvent.change(screen.getByLabelText("Referência da aprovação"), {
    target: { value: "pessoa-local" },
  })
  fireEvent.click(screen.getByLabelText(/Revisei os documentos/i))
  fireEvent.click(approve)
  await waitFor(() => expect(posts).toHaveLength(1))
  expect(posts[0]?.body).toEqual({
    expected_revision: 0,
    snapshot_sha256: hash,
    approval_ref: "pessoa-local",
  })
  expect(
    await screen.findByRole("button", { name: "Encaminhar para especificação" })
  ).toBeEnabled()
})
it("preserves unsent answers after a revision conflict", async () => {
  current = {
    ...current,
    rounds: 1,
    open_gaps: [
      {
        id: "g1",
        impact: "behavior",
        question: "Quem usa?",
        reason: "Público",
        answer: null,
        confirmed_answer_sha256: null,
      },
    ],
  }
  start()
  await select()
  request.mockImplementationOnce(async () => {
    current = { ...current, revision: 1 }
    return Response.json({}, { status: 409 })
  })
  fireEvent.change(screen.getByLabelText("Sua resposta"), {
    target: { value: "Minha resposta local" },
  })
  fireEvent.click(screen.getByRole("button", { name: "Salvar resposta" }))
  expect(await screen.findByRole("alert")).toHaveTextContent(/mudou/i)
  expect(screen.getByLabelText("Sua resposta")).toHaveValue(
    "Minha resposta local"
  )
  expect(await screen.findByText(/Revisão 1/i)).toBeInTheDocument()
})
it("keeps mutations disabled after a refused read and never exposes the token", async () => {
  start()
  await select()
  request.mockResolvedValueOnce(
    Response.json({ explanation: { what_happened: token } }, { status: 403 })
  )
  fireEvent.click(screen.getByRole("button", { name: "Atualizar sessão" }))
  expect(await screen.findByRole("alert")).toHaveTextContent(/reabra/i)
  expect(
    screen.getByRole("button", { name: "Iniciar perguntas" })
  ).toBeDisabled()
  expect(document.body.textContent).not.toContain(token)
})
it("does not announce handoff success from a session that lacks a matching receipt", async () => {
  current = {
    ...current,
    status: "SPEC_READY",
    handoff: {
      request_id: "unrelated",
      requested_revision: 0,
      snapshot_sha256: hash,
      cli_version: null,
    },
    snapshot_sha256: hash,
  }
  start()
  await select()
  expect(
    screen.queryByText("Especificação encaminhada")
  ).not.toBeInTheDocument()
})

it("runs discovery, draft and handoff only on explicit actions and confirms the matching job receipt", async () => {
  start()
  const fallback = request.getMockImplementation()!
  let jobs: Record<string, unknown>[] = []
  request.mockImplementation(async (path, options) => {
    const p = String(path)
    if (p.startsWith("/api/jobs?")) {
      const kind = new URL(p, "http://localhost").searchParams.get("kind")
      const selected = jobs.filter((j) => j.kind === kind)
      return Response.json({
        jobs: selected,
        limit: 50,
        offset: 0,
        total: selected.length,
        has_more: false,
      })
    }
    const action = p.split("/").at(-1)
    if (
      options?.method === "POST" &&
      ["discover", "draft", "handoff"].includes(action!)
    ) {
      const body = JSON.parse(String(options.body))
      posts.push({ path: p, body })
      if (action === "discover")
        current = {
          ...current,
          revision: 2,
          rounds: 1,
          discovery_attempts: 1,
          ready_for_document_review: true,
        }
      if (action === "draft")
        current = {
          ...current,
          revision: 4,
          draft_attempts: 1,
          status: "DRAFT",
          snapshot_sha256: hash,
          draft: {
            proposal: "Proposta",
            tasks: "Tarefas",
            specs: { agenda: "Requisitos" },
          },
        }
      if (action === "handoff")
        current = {
          ...current,
          revision: 6,
          status: "SPEC_READY",
          handoff: {
            request_id: body.request_id,
            requested_revision: 5,
            snapshot_sha256: hash,
            cli_version: "2.1.1",
          },
        }
      const job = {
        job_id: `job-${action}`,
        kind:
          action === "discover"
            ? "DISCOVERY_ROUND"
            : action === "draft"
              ? "DISCOVERY_DRAFT"
              : "DISCOVERY_HANDOFF",
        status: "SUCCEEDED",
        request_id: body.request_id,
        run_id: null,
        created_at: `2026-12-14T00:00:0${jobs.length}Z`,
        result: { session: current },
        error: null,
      }
      jobs = [...jobs, job]
      return Response.json({ job }, { status: 202 })
    }
    return fallback(path, options)
  })
  await select()
  const begin = screen.getByRole("button", { name: "Iniciar perguntas" })
  fireEvent.click(begin)
  fireEvent.click(begin)
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Gerar rascunho" })).toBeEnabled()
  )
  expect(posts).toHaveLength(1)
  fireEvent.click(screen.getByRole("button", { name: "Gerar rascunho" }))
  await screen.findByText("proposal.md")
  await waitFor(() =>
    expect(
      within(
        screen.getByRole("complementary", { name: "Suas ideias" })
      ).getByText("Rascunho para revisão")
    ).toBeInTheDocument()
  )
  await waitFor(() =>
    expect(screen.queryByText(/Consultando operações/i)).not.toBeInTheDocument()
  )
  expect(posts).toHaveLength(2)
  fireEvent.change(screen.getByLabelText("Referência da aprovação"), {
    target: { value: "revisao-local" },
  })
  fireEvent.click(screen.getByLabelText(/Revisei os documentos/i))
  fireEvent.click(screen.getByRole("button", { name: "Aprovar este rascunho" }))
  const handoff = await screen.findByRole("button", {
    name: "Encaminhar para especificação",
  })
  await waitFor(() => expect(handoff).toBeEnabled())
  expect(posts).toHaveLength(3)
  fireEvent.click(handoff)
  expect(
    await screen.findByText("Especificação encaminhada")
  ).toBeInTheDocument()
  expect(posts).toHaveLength(4)
  expect(posts[3]?.body).toMatchObject({
    expected_revision: 5,
    request_id: expect.stringContaining(`discovery:${id}:handoff:`),
  })
})

it("blocks creation when the session list refuses authentication", async () => {
  start(403)
  await screen.findByRole("alert")
  expect(
    screen.getByRole("button", { name: "Descrever uma ideia" })
  ).toBeDisabled()
  expect(posts).toHaveLength(0)
})

it("preserves a creation form after a lost response and never resubmits it", async () => {
  start()
  await screen.findByRole("button", { name: /Retomar agenda/i })
  fireEvent.click(screen.getByRole("button", { name: "Descrever uma ideia" }))
  fireEvent.change(screen.getByLabelText("Identificador"), {
    target: { value: "agenda" },
  })
  fireEvent.change(screen.getByLabelText("O que você quer criar?"), {
    target: { value: "Uma agenda" },
  })
  request.mockRejectedValueOnce(new TypeError("connection lost"))
  fireEvent.click(screen.getByRole("button", { name: "Salvar ideia" }))
  expect(
    await screen.findByText(/A criação pode ter sido registrada/i)
  ).toBeInTheDocument()
  expect(screen.getByLabelText("O que você quer criar?")).toHaveValue(
    "Uma agenda"
  )
  expect(screen.getByRole("button", { name: "Salvar ideia" })).toBeDisabled()
  const before = request.mock.calls.filter(
    ([, options]) => options?.method === "POST"
  ).length
  fireEvent.click(screen.getByRole("button", { name: "Atualizar lista" }))
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: /Retomar agenda/i })
    ).toBeInTheDocument()
  )
  expect(
    request.mock.calls.filter(([, options]) => options?.method === "POST")
  ).toHaveLength(before)
})

it("shows the Core next action when an asynchronous job fails and hides echoed tokens", async () => {
  start()
  const fallback = request.getMockImplementation()!
  let failed: Record<string, unknown> | null = null
  request.mockImplementation(async (path, options) => {
    const p = String(path)
    if (p.endsWith("/discover") && options?.method === "POST") {
      const body = JSON.parse(String(options.body))
      failed = {
        job_id: "failed-job",
        kind: "DISCOVERY_ROUND",
        status: "FAILED",
        request_id: body.request_id,
        run_id: null,
        created_at: "2026",
        result: null,
        error: {
          error: "Indisponível",
          reason_code: "DISCOVERY_FLOW_FAILED",
          explanation: {
            what_happened: "Não foi possível consultar o agente.",
            safe_next_action: `Confira a configuração local. ${token}`,
          },
        },
      }
      return Response.json({ job: failed }, { status: 202 })
    }
    if (p.startsWith("/api/jobs?") && failed && p.includes("DISCOVERY_ROUND"))
      return Response.json({
        jobs: [failed],
        total: 1,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    return fallback(path, options)
  })
  await select()
  fireEvent.click(screen.getByRole("button", { name: "Iniciar perguntas" }))
  expect(
    await screen.findByText(/Confira a configuração local/i)
  ).toHaveTextContent("[oculto]")
  expect(document.body.textContent).not.toContain(token)
})

it("requires a new confirmation when approval conflicts with a newer snapshot", async () => {
  current = {
    ...current,
    status: "DRAFT",
    rounds: 1,
    draft_attempts: 1,
    ready_for_document_review: true,
    snapshot_sha256: hash,
    draft: {
      proposal: "Proposta",
      tasks: "Tarefas",
      specs: { agenda: "Requisitos" },
    },
  }
  start()
  await select()
  fireEvent.change(screen.getByLabelText("Referência da aprovação"), {
    target: { value: "minha-decisao" },
  })
  fireEvent.click(screen.getByLabelText(/Revisei os documentos/i))
  request.mockImplementationOnce(async () => {
    current = { ...current, revision: 1, snapshot_sha256: "c".repeat(64) }
    return Response.json({}, { status: 409 })
  })
  fireEvent.click(screen.getByRole("button", { name: "Aprovar este rascunho" }))
  await screen.findByRole("alert")
  await waitFor(() =>
    expect(screen.getByLabelText(/Revisei os documentos/i)).not.toBeChecked()
  )
  expect(screen.getByLabelText("Referência da aprovação")).toHaveValue("")
  expect(
    screen.getByRole("button", { name: "Aprovar este rascunho" })
  ).toBeDisabled()
  expect(screen.getByText(/Snapshot SHA-256:/)).toHaveTextContent(
    "c".repeat(64)
  )
})
it("paginates ideas from the server without treating an empty page as a failure", async () => {
  start()
  const fallback = request.getMockImplementation()!
  request.mockImplementation(async (path, options) => {
    const p = String(path)
    if (p.startsWith("/api/discovery/sessions?")) {
      const offset = Number(
        new URL(p, "http://localhost").searchParams.get("offset")
      )
      return Response.json({
        sessions: offset
          ? []
          : [
              {
                ...current,
                open_gaps_count: 0,
                has_draft: false,
                has_approval: false,
                has_handoff: false,
              },
            ],
        total: 11,
        limit: 10,
        offset,
        has_more: offset === 0,
      })
    }
    return fallback(path, options)
  })
  fireEvent.click(screen.getByRole("button", { name: "Atualizar lista" }))
  const nav = await screen.findByRole("navigation", {
    name: "Páginas de ideias",
  })
  await waitFor(() =>
    expect(within(nav).getByRole("button", { name: "Próxima" })).toBeEnabled()
  )
  fireEvent.click(within(nav).getByRole("button", { name: "Próxima" }))
  expect(
    await screen.findByText(/Nenhuma ideia encontrada/)
  ).toBeInTheDocument()
  expect(
    request.mock.calls.some(([p]) => String(p).endsWith("offset=10"))
  ).toBe(true)
  expect(
    within(
      screen.getByRole("navigation", { name: "Páginas de ideias" })
    ).getByRole("button", { name: "Anterior" })
  ).toBeEnabled()
  expect(screen.queryByRole("alert")).not.toBeInTheDocument()
})

it("respects the Core phase limit after the single draft attempt is consumed", async () => {
  current = {
    ...current,
    rounds: 1,
    discovery_attempts: 1,
    draft_attempts: 1,
    ready_for_document_review: true,
  }
  start()
  await select()
  expect(
    screen.getByRole("button", { name: "Buscar próximas perguntas" })
  ).toBeDisabled()
  expect(screen.getByRole("button", { name: "Gerar rascunho" })).toBeDisabled()
  expect(
    screen.getByText(/A tentativa de rascunho foi utilizada/)
  ).toBeInTheDocument()
  expect(posts).toHaveLength(0)
})
