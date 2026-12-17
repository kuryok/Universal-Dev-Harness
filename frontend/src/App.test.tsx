import { act, fireEvent, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, expect, it, vi } from "vitest"

import App from "./App"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { ThemeProvider } from "@/components/theme-provider"

const token = "a".repeat(64)
const alpha = "00000000-0000-4000-8000-000000000001"
const beta = "00000000-0000-4000-8000-000000000002"
const request = vi.fn<typeof fetch>()
const run = (run_id: string, spec_id: string) => ({
  run_id,
  spec_id,
  spec_version: "1",
  state: "PENDING",
  ticket_id: null,
  mode: "FAST",
  revision: 0,
  created_at: "2026-12-12",
})
const response = (body: unknown, status = 200) =>
  Response.json(body, { status })
const overview = () =>
  response({
    health: {
      overall_status: "READY",
      status_label: "Pronto",
      checks_total: 4,
      checks_ready: 4,
      alerts: [],
    },
    counts: { PENDING: 0, IN_PROGRESS: 0, BLOCKED: 0, DONE: 0 },
    runs: [],
    has_default_at: false,
    has_trusted_smoke_checks: false,
  })
const page = (runs: ReturnType<typeof run>[], offset = 0, has_more = false) =>
  response({
    runs,
    limit: 10,
    offset,
    has_more,
    total: has_more ? 11 : runs.length + offset,
  })
const detail = (id: string, title: string) =>
  response({
    run: { ...run(id, title), request_id: "fixture-request", events: [] },
    delivery: {
      run_id: id,
      run_state: "PENDING",
      run_revision: 0,
      delivery_stage: "PENDING",
      current_artifact_digest: null,
      artifact_intact: false,
      latest_promotion_evidence_id: null,
      latest_at: null,
      latest_smoke: null,
      at_passed: false,
      smoke_passed: false,
      has_stale_evidences: false,
      has_unknown_pendencies: false,
      can_deliver: false,
      environment_verified: null,
      delivery_mode: "preview-protected-demo",
      unverified_targets: [],
    },
    block_explanation: null,
    delivery_explanation: null,
    previews: [],
  })

function start(session: string | null = token) {
  vi.stubGlobal("fetch", request)
  return render(
    <ThemeProvider>
      <AccentThemeProvider>
        <App token={session} />
      </AccentThemeProvider>
    </ThemeProvider>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("explains how to reopen a missing session without fetching", () => {
  start(null)
  expect(screen.getByText(/reabra a interface/i)).toBeInTheDocument()
  expect(request).not.toHaveBeenCalled()
})

it("loads overview and list, paginates and opens detail in place", async () => {
  request
    .mockResolvedValueOnce(overview())
    .mockResolvedValueOnce(page([run(alpha, "Alpha")], 0, true))
    .mockResolvedValueOnce(page([run(beta, "Beta")], 10))
    .mockResolvedValueOnce(detail(beta, "Detalhe Beta"))
  start()
  expect(screen.getByText(/carregando execuções/i)).toBeInTheDocument()
  expect(await screen.findByText("Pronto")).toBeInTheDocument()
  expect(
    await screen.findByRole("button", { name: /alpha/i })
  ).toBeInTheDocument()
  screen.getByRole("button", { name: /próxima/i }).focus()
  await userEvent.setup().keyboard("{Enter}")
  expect(screen.getByRole("heading", { name: "Execuções" })).toHaveFocus()
  fireEvent.click(await screen.findByRole("button", { name: /beta/i }))
  expect(await screen.findByText("Detalhe Beta")).toBeInTheDocument()
  expect(request.mock.calls[2]?.[0]).toBe("/api/runs?limit=10&offset=10")
  expect(screen.getByRole("button", { name: /anterior/i })).toBeEnabled()
})

it("keeps the latest selection after an older detail responds", async () => {
  let finish: (value: Response) => void = () => undefined
  request
    .mockResolvedValueOnce(overview())
    .mockResolvedValueOnce(page([run(alpha, "Alpha"), run(beta, "Beta")]))
    .mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        finish = resolve
      })
    )
    .mockResolvedValueOnce(detail(beta, "Detalhe Beta"))
  start()
  fireEvent.click(await screen.findByRole("button", { name: /alpha/i }))
  fireEvent.click(screen.getByRole("button", { name: /beta/i }))
  await screen.findByText("Detalhe Beta")
  await act(async () => finish(detail(alpha, "Detalhe Alpha")))
  expect(screen.queryByText("Detalhe Alpha")).not.toBeInTheDocument()
  expect(screen.getByText("Detalhe Beta")).toBeInTheDocument()
})

it("distinguishes an empty list from an unavailable API", async () => {
  request
    .mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(page([]))
  start()
  expect(await screen.findByText(/UDH está indisponível/i)).toBeInTheDocument()
  expect(
    await screen.findByText(/nenhuma execução encontrada/i)
  ).toBeInTheDocument()
})

it.each([401, 403])("explains a refused session (%s)", async (status) => {
  request
    .mockResolvedValueOnce(response({}, status))
    .mockResolvedValueOnce(page([]))
  start()
  expect(await screen.findByText(/sessão foi recusada/i)).toBeInTheDocument()
})

it("shows why an execution disappeared and distinguishes a 503 response", async () => {
  request
    .mockResolvedValueOnce(response({}, 503))
    .mockResolvedValueOnce(page([run(alpha, "Alpha")]))
    .mockResolvedValueOnce(
      response(
        {
          explanation: { safe_next_action: "Consulte novamente a lista." },
        },
        404
      )
    )
  start()
  fireEvent.click(await screen.findByRole("button", { name: /alpha/i }))
  expect(
    await screen.findByText(/execução não foi encontrada/i)
  ).toBeInTheDocument()
  expect(screen.getByText("Consulte novamente a lista.")).toBeInTheDocument()
  expect(screen.getByText(/UDH está indisponível/i)).toBeInTheDocument()
})

it("opens discovery on demand and returns to the existing executions", async () => {
  request.mockImplementation(async (path) =>
    String(path).startsWith("/api/discovery/")
      ? response({
          sessions: [],
          total: 0,
          limit: 10,
          offset: 0,
          has_more: false,
        })
      : String(path) === "/api/overview"
        ? overview()
        : page([])
  )
  start()
  await screen.findByText(/nenhuma execução encontrada/i)
  expect(
    request.mock.calls.some(([path]) =>
      String(path).startsWith("/api/discovery/")
    )
  ).toBe(false)
  fireEvent.click(screen.getByRole("button", { name: "Minha ideia" }))
  expect(
    await screen.findByText(/nenhuma ideia encontrada/i)
  ).toBeInTheDocument()
  fireEvent.click(screen.getByRole("button", { name: "Execuções" }))
  expect(
    await screen.findByText(/nenhuma execução encontrada/i)
  ).toBeInTheDocument()
})

it("opens Planos on demand and preserves Execuções and Minha ideia", async () => {
  request.mockImplementation(async (path) => {
    const url = String(path)
    if (url.startsWith("/api/plans")) {
      return response({ plans: [], next_after_change_id: null })
    }
    if (url.startsWith("/api/discovery/")) {
      return response({
        sessions: [],
        total: 0,
        limit: 10,
        offset: 0,
        has_more: false,
      })
    }
    return url === "/api/overview" ? overview() : page([])
  })
  start()
  await screen.findByText(/nenhuma execução encontrada/i)
  expect(
    request.mock.calls.some(([path]) => String(path).startsWith("/api/plans"))
  ).toBe(false)

  fireEvent.click(screen.getByRole("button", { name: "Planos" }))
  expect(
    await screen.findByText(/nenhum plano aprovado encontrado/i)
  ).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: "Minha ideia" }))
  expect(
    await screen.findByText(/nenhuma ideia encontrada/i)
  ).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: "Execuções" }))
  expect(
    await screen.findByText(/nenhuma execução encontrada/i)
  ).toBeInTheDocument()
})
