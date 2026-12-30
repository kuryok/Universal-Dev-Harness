import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ApiError, createClient } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import { planGenerationKey } from "@/api/endpoints/plans"
import type { JobRecord } from "@/api/types"
import { ModalDialog, ReadError } from "@/components/udh/shared"
import { DeliveryView } from "@/features/delivery/DeliveryView"
import { DiscoveryView } from "@/features/discovery/DiscoveryView"
import { KnowledgeView } from "@/features/knowledge/KnowledgeView"
import { PlansView } from "@/features/plans/PlansView"
import { RunDetailPanel } from "@/features/runs/RunDetailPanel"
import { RuntimeView } from "@/features/runtime/RuntimeView"

const token = "a".repeat(64)
const runId = "00000000-0000-4000-8000-000000000001"
const sessionA = "00000000-0000-4000-8000-000000000021"
const sessionB = "00000000-0000-4000-8000-000000000022"
const deliveryA = "00000000-0000-4000-8000-000000000031"
const deliveryB = "00000000-0000-4000-8000-000000000032"
const jobId = "00000000-0000-4000-8000-000000000041"
const previewTabId = "0123456789abcdef01234561"
const previewIframeId = "0123456789abcdef01234562"
const digestA = "c".repeat(64)
const digestB = "d".repeat(64)
const request = vi.fn<typeof fetch>()

function ok(body: unknown, status = 200) {
  return Response.json(body, { status })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function makeApi() {
  vi.stubGlobal("fetch", request)
  return createUdhApi(createClient(token))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  request.mockReset()
})

it("reserva os formulários com UUID, digest ou JSON para o Modo Engenharia", async () => {
  request.mockImplementation((input) => {
    const url = String(input)
    return Promise.resolve(
      ok({
        ...(url.startsWith("/api/plans")
          ? { plans: [], next_after_change_id: null }
          : {}),
        ...(url === "/api/protected-apps" ? { apps: [] } : {}),
        ...(url === "/api/deliveries" ? { deliveries: [] } : {}),
      })
    )
  })
  const api = makeApi()
  const renderViews = (uiMode: "guided" | "engineering") => (
    <>
      <PlansView
        api={api}
        uiMode={uiMode}
        onTrackJob={vi.fn()}
        onOpenRun={vi.fn()}
      />
      <DeliveryView api={api} uiMode={uiMode} onTrackJob={vi.fn()} />
    </>
  )
  const { rerender } = render(renderViews("guided"))
  expect(await screen.findByText(/Nenhum plano registrado/)).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /Aprovar entrada de plano/i })
  ).not.toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /Instalar app protegido/i })
  ).not.toBeInTheDocument()

  rerender(renderViews("engineering"))
  fireEvent.click(
    screen.getByRole("button", { name: /Aprovar entrada de plano/i })
  )
  expect(
    screen.getByRole("dialog", { name: /Aprovar entrada de plano/i })
  ).toBeInTheDocument()
  rerender(renderViews("guided"))
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
})

it("descarta uma atualização manual da sessão anterior após mudar de seleção", async () => {
  const session = (session_id: string, change_id: string) => ({
    session_id,
    change_id,
    status: "DISCOVERY",
    revision: 1,
    open_gaps: [],
  })
  const old = session(sessionA, "sessao-anterior")
  const other = session(sessionB, "sessao-selecionada")
  const stale = deferred<Response>()
  let oldReads = 0
  request.mockImplementation((input) => {
    const url = String(input)
    if (url.endsWith(sessionA)) {
      oldReads += 1
      return oldReads === 1
        ? Promise.resolve(ok({ session: old }))
        : stale.promise
    }
    if (url.endsWith(sessionB)) return Promise.resolve(ok({ session: other }))
    return Promise.resolve(ok({ sessions: [old, other] }))
  })
  render(<DiscoveryView api={makeApi()} uiMode="guided" onTrackJob={vi.fn()} />)
  fireEvent.click(
    await screen.findByRole("button", { name: /sessao-anterior/ })
  )
  fireEvent.click(
    await screen.findByRole("button", { name: "Atualizar sessão" })
  )
  await waitFor(() => expect(oldReads).toBe(2))
  fireEvent.click(screen.getByRole("button", { name: /sessao-selecionada/ }))
  await screen.findByRole("heading", { name: "sessao-selecionada" })
  await act(async () => stale.resolve(ok({ session: old })))
  expect(
    screen.getByRole("heading", { name: "sessao-selecionada" })
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("heading", { name: "sessao-anterior" })
  ).not.toBeInTheDocument()
})

it.each([200, 409])(
  "preserva a referência da sessão selecionada e não atribui a ela a aprovação anterior (HTTP %i)",
  async (status) => {
    const approval = deferred<Response>()
    const sessions = [
      {
        session_id: sessionA,
        change_id: "sessao-anterior",
        snapshot_sha256: digestA,
      },
      {
        session_id: sessionB,
        change_id: "sessao-selecionada",
        snapshot_sha256: digestB,
      },
    ].map((session) => ({
      ...session,
      revision: 1,
      status: "DRAFT",
      draft: { proposal: "Proposta" },
    }))
    request.mockImplementation((input, init) => {
      const url = String(input)
      if (init?.method === "POST") return approval.promise
      const session = sessions.find((item) => url.endsWith(item.session_id))
      return Promise.resolve(ok(session ? { session } : { sessions }))
    })
    render(
      <DiscoveryView api={makeApi()} uiMode="guided" onTrackJob={vi.fn()} />
    )
    fireEvent.click(
      await screen.findByRole("button", { name: /sessao-anterior/ })
    )
    fireEvent.change(await screen.findByLabelText(/Referência de aprovação/), {
      target: { value: "revisao-a" },
    })
    fireEvent.click(
      screen.getByRole("checkbox", { name: /Confirmo que revisei/ })
    )
    fireEvent.click(screen.getByRole("button", { name: "Aprovar rascunho" }))
    await waitFor(() =>
      expect(
        request.mock.calls.some(([, init]) => init?.method === "POST")
      ).toBe(true)
    )

    fireEvent.click(screen.getByRole("button", { name: /sessao-selecionada/ }))
    fireEvent.change(await screen.findByLabelText(/Referência de aprovação/), {
      target: { value: "revisao-b" },
    })
    await act(async () =>
      approval.resolve(
        ok(
          status === 200
            ? { session: sessions[0] }
            : { error: "A aprovação anterior não pôde ser registrada." },
          status
        )
      )
    )
    expect(screen.getByLabelText(/Referência de aprovação/)).toHaveValue(
      "revisao-b"
    )
    expect(screen.queryByText("Rascunho aprovado.")).not.toBeInTheDocument()
    expect(
      screen.queryByText("A aprovação anterior não pôde ser registrada.")
    ).not.toBeInTheDocument()
  }
)

it("mantém a conclusão indisponível até o detalhe posterior a uma verificação", async () => {
  const fresh = deferred<Response>()
  const evidenceId = "00000000-0000-4000-8000-000000000701"
  const verification: JobRecord = {
    job_id: jobId,
    kind: "VERIFY_RUN",
    status: "QUEUED",
    run_id: runId,
    request_id: "verificar",
    created_at: "2026-12-29T10:00:00Z",
  }
  let needsFresh = false
  const detail = (verdict: string) => ({
    run: {
      run_id: runId,
      spec_id: "demo",
      spec_version: "1",
      state: "IN_PROGRESS",
      revision: 4,
      created_at: "2026-12-29T10:00:00Z",
      evidence_refs: [
        {
          evidence_id: evidenceId,
          kind: "AT_RESULT",
          collector_route: "TRUSTED_EXECUTOR",
          artifact_digest: digestA,
          verdict,
        },
      ],
    },
    delivery: {
      delivery_stage: "TESTED",
      current_artifact_digest: digestA,
      at_passed: verdict === "PASS",
      latest_at: {
        evidence_id: evidenceId,
        artifact_digest: digestA,
        verdict,
        verified: true,
      },
    },
  })
  request.mockImplementation((input) => {
    if (String(input) === `/api/runs/${runId}`) {
      return needsFresh ? fresh.promise : Promise.resolve(ok(detail("PASS")))
    }
    return Promise.resolve(ok({}))
  })
  const api = makeApi()
  const view = (jobs: JobRecord[], settledTick = 0) => (
    <RunDetailPanel
      api={api}
      id={runId}
      jobs={jobs}
      uiMode="guided"
      settledTick={settledTick}
      onTrackJob={vi.fn()}
      onMutated={vi.fn()}
    />
  )
  const { rerender } = render(view([]))
  expect(await screen.findByRole("button", { name: "Concluir" })).toBeEnabled()
  rerender(view([verification]))
  expect(screen.getByRole("button", { name: "Concluir" })).toBeDisabled()

  needsFresh = true
  rerender(view([{ ...verification, status: "SUCCEEDED" }], 1))
  expect(screen.getByRole("button", { name: "Concluir" })).toBeDisabled()
  await act(async () => fresh.resolve(ok(detail("FAIL"))))
  expect(
    screen.queryByRole("button", { name: "Concluir" })
  ).not.toBeInTheDocument()
})

describe("Preview B3.6 hardening (RunDetailPanel)", () => {
  it("blocks forged launch_url, renders manual fallback link when popup is blocked, restricts Embutir to iframe mode, and shows TTL da sessão", async () => {
    const validLaunchUrl = `http://p-${previewTabId}.localhost:8787/_udh_preview_auth?grant=${"G".repeat(32)}`
    let grantAttempt = 0

    const openSpy = vi.spyOn(window, "open").mockReturnValue(null)

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === `/api/runs/${runId}` && method === "GET") {
        return Promise.resolve(
          ok({
            run: {
              run_id: runId,
              spec_id: "preview-demo",
              spec_version: "1",
              state: "IN_PROGRESS",
              revision: 2,
              created_at: "2026-12-29T10:00:00Z",
              events: [],
              checkpoints: [],
              evidence_refs: [],
            },
            delivery: { delivery_stage: "TESTED", can_deliver: false },
            block_explanation: null,
            delivery_explanation: null,
            previews: [
              {
                preview_id: previewTabId,
                run_id: runId,
                artifact_digest: digestA,
                hostname: `p-${previewTabId}.localhost`,
                embed_mode: "tab",
                ttl_seconds: 300,
              },
              {
                preview_id: previewIframeId,
                run_id: runId,
                artifact_digest: digestA,
                hostname: `p-${previewIframeId}.localhost`,
                embed_mode: "iframe",
                ttl_seconds: 300,
              },
            ],
          })
        )
      }
      if (url === `/api/previews/${previewTabId}/grant` && method === "POST") {
        grantAttempt += 1
        return Promise.resolve(
          ok({
            preview_id: previewTabId,
            hostname: `p-${previewTabId}.localhost`,
            grant: "G".repeat(32),
            data_label: "demo",
            embed_mode: "tab",
            launch_url:
              grantAttempt === 1 ? "javascript:alert(1)" : validLaunchUrl,
          })
        )
      }
      if (
        url === `/api/previews/${previewIframeId}/grant` &&
        method === "POST"
      ) {
        return Promise.resolve(
          ok({
            preview_id: previewIframeId,
            hostname: `p-${previewIframeId}.localhost`,
            grant: "H".repeat(32),
            data_label: "demo",
            embed_mode: "iframe",
            launch_url: `http://127.0.0.1:8787/_udh_preview_auth?grant=${"H".repeat(32)}`,
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    render(
      <RunDetailPanel
        api={makeApi()}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
      />
    )

    fireEvent.click(await screen.findByRole("tab", { name: /Prévia \(2\)/i }))

    // Label must say "TTL da sessão" (never "TTL do grant")
    expect(await screen.findAllByText("TTL da sessão: 300s")).toHaveLength(2)
    expect(screen.queryByText(/TTL do grant/i)).not.toBeInTheDocument()

    // "Embutir" must appear ONLY for the iframe preview, hidden for tab preview
    expect(screen.getAllByRole("button", { name: /^Embutir$/i })).toHaveLength(
      1
    )

    // 1. Forged javascript: launch_url on tab preview must be blocked (no window.open)
    const openButtons = screen.getAllByRole("button", {
      name: /Abrir em nova aba/i,
    })
    fireEvent.click(openButtons[0])
    expect(
      await screen.findByText(/URL de prévia isolada recusada/i)
    ).toBeInTheDocument()
    expect(openSpy).not.toHaveBeenCalled()

    // 2. Forged 127.0.0.1 launch_url on iframe Embutir must be blocked (no iframe mounted)
    fireEvent.click(screen.getByRole("button", { name: /^Embutir$/i }))
    expect(
      await screen.findByText(/URL de prévia isolada recusada/i)
    ).toBeInTheDocument()
    expect(screen.queryByTitle("Prévia isolada UDH")).not.toBeInTheDocument()

    // 3. Valid launch_url when popup is blocked (window.open returns null) -> fallback link
    fireEvent.click(openButtons[0])
    const fallbackLink = await screen.findByRole("link", {
      name: /Abrir prévia manualmente/i,
    })
    expect(openSpy).toHaveBeenCalledWith(
      validLaunchUrl,
      "_blank",
      "noopener,noreferrer"
    )
    expect(fallbackLink).toHaveAttribute("href", validLaunchUrl)
    expect(fallbackLink).toHaveAttribute("target", "_blank")
    expect(fallbackLink).toHaveAttribute("rel", "noopener noreferrer")
  })
})

describe("Protected Apps B3.8, 2-step purge, Export B3.9, and GUIDE.md isolation (DeliveryView)", () => {
  it("enforces running guard, validates access_url, shows popup fallback, requires modal for remove, and uses confirmation expected_revision and warning in 2-step purge", async () => {
    const appHex = "abcdef0123456789abcdef01"
    const validAccessUrl = `http://a-${appHex}.localhost:8787/_udh/auth?grant=${"K".repeat(32)}`
    let grantCalls = 0
    const removeBodies: unknown[] = []
    const purgeBodies: unknown[] = []
    const openSpy = vi.spyOn(window, "open").mockReturnValue(null)

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === "/api/protected-apps" && method === "GET") {
        return Promise.resolve(
          ok({
            apps: [
              {
                app_id: "app-running",
                run_id: runId,
                artifact_digest: digestA,
                revision: 2,
                status: "INSTALLED",
                data_status: "PRESENT",
                running: true,
              },
              {
                app_id: "app-stopped",
                run_id: runId,
                artifact_digest: digestA,
                revision: 1,
                status: "INSTALLED",
                data_status: "PRESENT",
                running: false,
              },
              {
                app_id: "app-removed",
                run_id: runId,
                artifact_digest: digestA,
                revision: 3,
                status: "REMOVED",
                data_status: "PRESENT",
                running: false,
              },
            ],
          })
        )
      }
      if (url === "/api/deliveries" && method === "GET") {
        return Promise.resolve(ok({ deliveries: [] }))
      }
      if (
        url === "/api/protected-apps/app-running/access-grant" &&
        method === "POST"
      ) {
        grantCalls += 1
        return Promise.resolve(
          ok({
            app_id: "app-running",
            access_url:
              grantCalls === 1
                ? "http://127.0.0.1:8787/_udh/auth?grant=AAAAAAAAAAAAAAAAAAAA"
                : validAccessUrl,
            expires_in_seconds: 60,
          })
        )
      }
      if (
        url === "/api/protected-apps/app-running/remove" &&
        method === "POST"
      ) {
        removeBodies.push(JSON.parse(String(init?.body)))
        return Promise.resolve(
          ok({
            app: {
              app_id: "app-running",
              status: "REMOVED",
              data_status: "PRESENT",
              revision: 3,
            },
          })
        )
      }
      if (
        url === "/api/protected-apps/app-removed/purge-confirmation" &&
        method === "POST"
      ) {
        return Promise.resolve(
          ok({
            confirmation: {
              app_id: "app-removed",
              expected_revision: 4,
              confirmation_phrase: "PURGE app-removed PERMANENTLY",
              confirmation_sha256: "e".repeat(64),
              warning:
                "AVISO CRÍTICO DO CORE: esta purga remove definitivamente /data.",
            },
          })
        )
      }
      if (
        url === "/api/protected-apps/app-removed/purge-data" &&
        method === "POST"
      ) {
        purgeBodies.push(JSON.parse(String(init?.body)))
        return Promise.resolve(
          ok({
            app: {
              app_id: "app-removed",
              status: "REMOVED",
              data_status: "PURGED",
              revision: 5,
            },
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    render(
      <DeliveryView api={makeApi()} uiMode="engineering" onTrackJob={vi.fn()} />
    )

    await screen.findByText("app-running")
    const openBtns = screen.getAllByRole("button", {
      name: /Abrir \(nova aba\)/i,
    })
    expect(openBtns).toHaveLength(3)
    expect(openBtns[0]).toBeEnabled()
    expect(openBtns[1]).toBeDisabled()
    expect(openBtns[2]).toBeDisabled()

    // 1. Invalid access_url blocked
    fireEvent.click(openBtns[0])
    expect(
      await screen.findByText(/URL de aplicativo protegido recusada/i)
    ).toBeInTheDocument()
    expect(openSpy).not.toHaveBeenCalled()

    // 2. Valid access_url with popup blocked -> manual fallback link
    fireEvent.click(openBtns[0])
    const fallback = await screen.findByRole("link", {
      name: /Abrir aplicativo manualmente/i,
    })
    expect(openSpy).toHaveBeenCalledWith(
      validAccessUrl,
      "_blank",
      "noopener,noreferrer"
    )
    expect(fallback).toHaveAttribute("href", validAccessUrl)
    expect(fallback).toHaveAttribute("target", "_blank")
    expect(fallback).toHaveAttribute("rel", "noopener noreferrer")

    // 3. Remove requires modal confirmation before sending POST
    const removeBtns = screen.getAllByRole("button", { name: /^Remover$/i })
    fireEvent.click(removeBtns[0])
    const removeDialog = await screen.findByRole("dialog", {
      name: /Confirmar remoção de App Protegido/i,
    })
    expect(removeBodies).toHaveLength(0)

    fireEvent.click(
      within(removeDialog).getByRole("button", { name: /Confirmar remoção/i })
    )
    await waitFor(() => expect(removeBodies).toHaveLength(1))
    expect(removeBodies[0]).toMatchObject({ expected_revision: 2 })

    // 4. 2-step purge must display warning and submit confirmation.expected_revision (4), NOT app.revision (3)
    fireEvent.click(screen.getByRole("button", { name: /Purgar \/data/i }))
    const purgeDialog = await screen.findByRole("dialog", {
      name: /Confirmar Purga Permanente/i,
    })
    expect(
      within(purgeDialog).getByText(
        /AVISO CRÍTICO DO CORE: esta purga remove definitivamente \/data/i
      )
    ).toBeInTheDocument()

    const confirmPurgeBtn = within(purgeDialog).getByRole("button", {
      name: /Confirmar purga/i,
    })
    expect(confirmPurgeBtn).toBeDisabled()

    fireEvent.change(
      within(purgeDialog).getByLabelText(/Frase de confirmação de purga/i),
      { target: { value: "PURGE app-removed PERMANENTLY" } }
    )
    expect(confirmPurgeBtn).toBeEnabled()
    fireEvent.click(confirmPurgeBtn)

    await waitFor(() => expect(purgeBodies).toHaveLength(1))
    expect(purgeBodies[0]).toMatchObject({
      expected_revision: 4,
      confirmation_phrase: "PURGE app-removed PERMANENTLY",
      confirmation_sha256: "e".repeat(64),
    })
  })

  it("shows B3.9 warning in export modal, renders UntrustedNotice for GUIDE.md, and never attributes delivery A's GUIDE.md under delivery B", async () => {
    request.mockImplementation((input) => {
      const url = String(input)
      if (url === "/api/protected-apps")
        return Promise.resolve(ok({ apps: [] }))
      if (url === "/api/deliveries") {
        return Promise.resolve(
          ok({
            deliveries: [
              {
                delivery_id: deliveryA,
                run_id: runId,
                modality: "exported",
                status: "DELIVERED",
                revision: 1,
                artifact_digest: digestA,
              },
              {
                delivery_id: deliveryB,
                run_id: runId,
                modality: "exported",
                status: "DELIVERED",
                revision: 1,
                artifact_digest: digestB,
              },
            ],
          })
        )
      }
      if (url === `/api/deliveries/${deliveryA}/guide`) {
        return Promise.resolve(
          ok({
            delivery_id: deliveryA,
            guide_sha256: "1".repeat(64),
            content: "# Guia Exclusivo da Entrega A",
            trust_level: "untrusted",
          })
        )
      }
      if (url === `/api/deliveries/${deliveryB}/events`) {
        return Promise.resolve(
          ok({
            events: [
              {
                operation: "EXPORT_BUNDLE_B",
                created_at: "2026-12-29T13:00:00Z",
              },
            ],
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    render(
      <DeliveryView api={makeApi()} uiMode="engineering" onTrackJob={vi.fn()} />
    )

    fireEvent.click(
      await screen.findByRole("button", { name: /Modalidades \(2\)/i })
    )

    // Export modal must show explicit B3.9 warning
    fireEvent.click(
      await screen.findByRole("button", { name: /Exportar bundle \(202\)/i })
    )
    const exportDialog = await screen.findByRole("dialog", {
      name: /Exportar Bundle Verificado/i,
    })
    expect(within(exportDialog).getByText(/Aviso B3\.9:/i)).toBeInTheDocument()
    expect(
      within(exportDialog).getByText(/não acompanham/i)
    ).toBeInTheDocument()
    fireEvent.click(
      within(exportDialog).getByRole("button", { name: /Cancelar/i })
    )

    // Read GUIDE.md of delivery A
    const guideBtns = screen.getAllByRole("button", { name: /Ler GUIDE\.md/i })
    fireEvent.click(guideBtns[0])
    expect(
      await screen.findByText("# Guia Exclusivo da Entrega A")
    ).toBeInTheDocument()
    expect(
      screen.getByText(/GUIDE\.md não confiável \(untrusted\)/i)
    ).toBeInTheDocument()

    // Now click "Eventos" of delivery B
    const eventBtns = screen.getAllByRole("button", { name: /^Eventos$/i })
    fireEvent.click(eventBtns[1])
    expect(await screen.findByText(/EXPORT_BUNDLE_B/i)).toBeInTheDocument()

    // GUIDE.md container MUST remain labeled with deliveryA and NEVER deliveryB
    const guidePre = screen.getByText("# Guia Exclusivo da Entrega A")
    const guideCard = guidePre.closest("div")!
    expect(within(guideCard).getByText(deliveryA)).toBeInTheDocument()
    expect(within(guideCard).queryByText(deliveryB)).not.toBeInTheDocument()

    // Events container MUST be labeled with deliveryB and NOT contain delivery A's GUIDE.md
    const eventsPre = screen.getByText(/EXPORT_BUNDLE_B/i)
    const eventsCard = eventsPre.closest("div")!
    expect(within(eventsCard).getByText(deliveryB)).toBeInTheDocument()
    expect(within(eventsCard).queryByText(deliveryA)).not.toBeInTheDocument()
    expect(
      within(eventsCard).queryByText(/Guia Exclusivo da Entrega A/i)
    ).not.toBeInTheDocument()
  })
})

describe("Docs & Skills queries (KnowledgeView)", () => {
  it("omits line_start/line_end for PDF (sending optional pages and displaying Páginas X–Y de Z), omits lines for Markdown section, and omits lines for PDF in mixed readBatch", async () => {
    const readBodies: Array<Record<string, unknown>> = []
    const batchBodies: Array<{ queries: Array<Record<string, unknown>> }> = []

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === "/api/docs" && method === "GET") {
        return Promise.resolve(
          ok({
            docs: [
              {
                relative_path: "guide.md",
                media_type: "text/markdown",
                size_bytes: 1024,
                sha256: digestA,
                supported: true,
                reason_code: null,
              },
              {
                relative_path: "manual.pdf",
                media_type: "application/pdf",
                size_bytes: 4096,
                sha256: digestB,
                supported: true,
                reason_code: null,
              },
            ],
            trust_boundary: { trust_level: "untrusted" },
          })
        )
      }
      if (url === "/api/docs/read" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        readBodies.push(body)
        if (body.rel_path === "manual.pdf") {
          return Promise.resolve(
            ok({
              excerpt: {
                relative_path: "manual.pdf",
                media_type: "application/pdf",
                sha256: digestB,
                size_bytes: 4096,
                total_lines: null,
                line_start: null,
                line_end: null,
                section: null,
                total_pages: 10,
                page_start: (body.page_start as number | undefined) ?? 1,
                page_end: (body.page_end as number | undefined) ?? 2,
                content: "Conteúdo extraído do PDF.",
                content_chars: 25,
                truncated: false,
                trust_boundary: { trust_level: "untrusted" },
              },
            })
          )
        }
        return Promise.resolve(
          ok({
            excerpt: {
              relative_path: "guide.md",
              media_type: "text/markdown",
              sha256: digestA,
              size_bytes: 1024,
              total_lines: 40,
              line_start: 10,
              line_end: 20,
              section: (body.section as string | undefined) ?? null,
              content: "## Arquitetura\nDetalhes.",
              content_chars: 24,
              truncated: false,
              trust_boundary: { trust_level: "untrusted" },
            },
          })
        )
      }
      if (url === "/api/docs/read-batch" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as {
          queries: Array<Record<string, unknown>>
        }
        batchBodies.push(body)
        return Promise.resolve(
          ok({
            excerpts: [
              {
                relative_path: "guide.md",
                media_type: "text/markdown",
                sha256: digestA,
                size_bytes: 1024,
                total_lines: 40,
                line_start: 1,
                line_end: 40,
                section: null,
                content: "Texto MD",
                content_chars: 8,
                truncated: false,
                trust_boundary: { trust_level: "untrusted" },
              },
              {
                relative_path: "manual.pdf",
                media_type: "application/pdf",
                sha256: digestB,
                size_bytes: 4096,
                total_lines: null,
                line_start: null,
                line_end: null,
                section: null,
                total_pages: 10,
                page_start: 2,
                page_end: 4,
                content: "Texto PDF",
                content_chars: 9,
                truncated: false,
                trust_boundary: { trust_level: "untrusted" },
              },
            ],
            total_chars: 17,
            trust_boundary: { trust_level: "untrusted" },
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    render(<KnowledgeView api={makeApi()} uiMode="guided" />)

    // 1. Click PDF -> must NOT send line_start or line_end
    fireEvent.click(await screen.findByRole("button", { name: /manual\.pdf/i }))
    expect(await screen.findByText("Páginas 1–2 de 10")).toBeInTheDocument()
    expect(readBodies[0]).toEqual({ rel_path: "manual.pdf" })
    expect(readBodies[0]).not.toHaveProperty("line_start")
    expect(readBodies[0]).not.toHaveProperty("line_end")

    // 2. Fill page_start/page_end and reload PDF -> sends page_start/page_end WITHOUT lines
    fireEvent.change(screen.getByLabelText(/Pág\. inicial \(PDF\)/i), {
      target: { value: "2" },
    })
    fireEvent.change(screen.getByLabelText(/Pág\. final \(PDF\)/i), {
      target: { value: "4" },
    })
    fireEvent.click(screen.getByRole("button", { name: /Recarregar trecho/i }))
    expect(await screen.findByText("Páginas 2–4 de 10")).toBeInTheDocument()
    expect(readBodies[1]).toEqual({
      rel_path: "manual.pdf",
      page_start: 2,
      page_end: 4,
    })

    // 3. Switch to Markdown, set section -> sends section WITHOUT line_start/line_end
    fireEvent.click(screen.getByRole("button", { name: /guide\.md/i }))
    await waitFor(() => expect(readBodies).toHaveLength(3))
    fireEvent.change(screen.getByLabelText(/Seção \(opcional\)/i), {
      target: { value: "Arquitetura" },
    })
    fireEvent.click(screen.getByRole("button", { name: /Recarregar trecho/i }))
    await waitFor(() => expect(readBodies).toHaveLength(4))
    expect(readBodies[3]).toEqual({
      rel_path: "guide.md",
      section: "Arquitetura",
    })
    expect(readBodies[3]).not.toHaveProperty("line_start")
    expect(readBodies[3]).not.toHaveProperty("line_end")

    // 4. Mixed batch (.md + .pdf) -> PDF omits lines, MD keeps lines
    fireEvent.click(
      screen.getByLabelText(/Selecionar guide\.md para leitura em lote/i)
    )
    fireEvent.click(
      screen.getByLabelText(/Selecionar manual\.pdf para leitura em lote/i)
    )
    fireEvent.click(screen.getByRole("button", { name: /Ler lote \(2\)/i }))
    await waitFor(() => expect(batchBodies).toHaveLength(1))

    const mdQuery = batchBodies[0].queries.find(
      (q) => q.rel_path === "guide.md"
    )
    const pdfQuery = batchBodies[0].queries.find(
      (q) => q.rel_path === "manual.pdf"
    )
    expect(mdQuery).toEqual({
      rel_path: "guide.md",
      line_start: 1,
      line_end: 120,
    })
    expect(pdfQuery).toEqual({
      rel_path: "manual.pdf",
      page_start: 2,
      page_end: 4,
    })
    expect(pdfQuery).not.toHaveProperty("line_start")
    expect(pdfQuery).not.toHaveProperty("line_end")
  })
})

describe("Discovery hardening (DiscoveryView)", () => {
  it("isolates answerDrafts across sessions with the same gap.id, preserves draft on 409, renders readable draft blocks with UntrustedNotice, and requires empty approvalRef + checkbox", async () => {
    const approvePayloads: unknown[] = []

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url.startsWith("/api/discovery/sessions?")) {
        return Promise.resolve(
          ok({
            sessions: [
              {
                session_id: sessionA,
                change_id: "sessao-alpha",
                revision: 2,
                status: "DRAFT",
                rounds: 1,
                discovery_attempts: 1,
                draft_attempts: 1,
                open_gaps_count: 1,
              },
              {
                session_id: sessionB,
                change_id: "sessao-beta",
                revision: 1,
                status: "DISCOVERY",
                rounds: 1,
                discovery_attempts: 1,
                draft_attempts: 0,
                open_gaps_count: 1,
              },
            ],
            total: 2,
            limit: 50,
            offset: 0,
            has_more: false,
          })
        )
      }
      if (url === `/api/discovery/sessions/${sessionA}` && method === "GET") {
        return Promise.resolve(
          ok({
            session: {
              session_id: sessionA,
              change_id: "sessao-alpha",
              revision: 2,
              status: "DRAFT",
              rounds: 1,
              discovery_attempts: 1,
              draft_attempts: 1,
              ready_for_document_review: true,
              snapshot_sha256: digestA,
              open_gaps: [
                {
                  id: "gap-1",
                  question: "Qual o perfil do usuário?",
                  answer: null,
                  confirmed_answer_sha256: null,
                },
              ],
              draft: {
                proposal: "# Proposta Alpha legível",
                tasks: "- [ ] 1.1 Tarefa Alpha",
                specs: { auth: "## ADDED Requirements\nAutenticação local." },
                design: "Arquitetura modular simples.",
              },
              approval: null,
              handoff: null,
            },
          })
        )
      }
      if (url === `/api/discovery/sessions/${sessionB}` && method === "GET") {
        return Promise.resolve(
          ok({
            session: {
              session_id: sessionB,
              change_id: "sessao-beta",
              revision: 1,
              status: "DISCOVERY",
              rounds: 1,
              discovery_attempts: 1,
              draft_attempts: 0,
              ready_for_document_review: false,
              snapshot_sha256: null,
              open_gaps: [
                {
                  id: "gap-1",
                  question: "Qual o perfil do usuário?",
                  answer: null,
                  confirmed_answer_sha256: null,
                },
              ],
              draft: null,
              approval: null,
              handoff: null,
            },
          })
        )
      }
      if (
        url === `/api/discovery/sessions/${sessionA}/answers` &&
        method === "POST"
      ) {
        return Promise.resolve(
          ok(
            {
              error: "Conflito de revisão na sessão.",
              reason_code: "REVISION_CONFLICT",
            },
            409
          )
        )
      }
      if (
        url === `/api/discovery/sessions/${sessionA}/approve` &&
        method === "POST"
      ) {
        approvePayloads.push(JSON.parse(String(init?.body)))
        return Promise.resolve(
          ok({
            session: {
              session_id: sessionA,
              change_id: "sessao-alpha",
              revision: 3,
              status: "DRAFT",
            },
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    render(
      <DiscoveryView api={makeApi()} uiMode="guided" onTrackJob={vi.fn()} />
    )

    // Select session A and type draft for gap-1
    fireEvent.click(
      await screen.findByRole("button", { name: /sessao-alpha/i })
    )
    const gapInputA = await screen.findByLabelText(
      /Resposta para: Qual o perfil do usuário\?/i
    )
    fireEvent.change(gapInputA, {
      target: { value: "Rascunho exclusivo da sessão A" },
    })

    // 409 on save MUST surface error AND preserve the local draft text
    fireEvent.click(screen.getByRole("button", { name: /Salvar resposta/i }))
    expect(
      await screen.findByText(/Conflito de revisão na sessão\./i)
    ).toBeInTheDocument()
    expect(
      screen.getByLabelText(/Resposta para: Qual o perfil do usuário\?/i)
    ).toHaveValue("Rascunho exclusivo da sessão A")

    // Switch to session B with same gap.id ("gap-1"): draft MUST NOT leak from session A
    fireEvent.click(screen.getByRole("button", { name: /sessao-beta/i }))
    await waitFor(() =>
      expect(screen.queryByText("proposal.md")).not.toBeInTheDocument()
    )
    const gapInputB = await screen.findByLabelText(
      /Resposta para: Qual o perfil do usuário\?/i
    )
    expect(gapInputB).toHaveValue("")

    // Switch back to session A: draft for A is still preserved
    fireEvent.click(screen.getByRole("button", { name: /sessao-alpha/i }))
    expect(
      await screen.findByLabelText(/Resposta para: Qual o perfil do usuário\?/i)
    ).toHaveValue("Rascunho exclusivo da sessão A")

    // detail.draft renders readable blocks with UntrustedNotice and NO raw JSON dump in guided mode
    expect(
      screen.getByText(/Rascunho gerado para revisão humana/i)
    ).toBeInTheDocument()
    expect(screen.getByText("proposal.md")).toBeInTheDocument()
    expect(screen.getByText("# Proposta Alpha legível")).toBeInTheDocument()
    expect(screen.getByText("tasks.md")).toBeInTheDocument()
    expect(screen.getByText("specs/auth/spec.md")).toBeInTheDocument()
    expect(screen.getByText("design.md")).toBeInTheDocument()
    expect(
      screen.queryByText(/Payload completo da sessão/i)
    ).not.toBeInTheDocument()

    // Approval ref starts empty and requires explicit checkbox before enabling submit
    const approvalInput = screen.getByLabelText(
      /Referência de aprovação humana/i
    )
    const approvalCheckbox = screen.getByRole("checkbox", {
      name: /Confirmo que revisei os documentos do rascunho acima/i,
    })
    const approveBtn = screen.getByRole("button", { name: /Aprovar rascunho/i })

    expect(approvalInput).toHaveValue("")
    expect(approvalCheckbox).not.toBeChecked()
    expect(approveBtn).toBeDisabled()

    fireEvent.change(approvalInput, {
      target: { value: "aprovado-em-revisao" },
    })
    expect(approveBtn).toBeDisabled()

    fireEvent.click(approvalCheckbox)
    expect(approveBtn).toBeEnabled()

    fireEvent.click(approveBtn)
    await waitFor(() => expect(approvePayloads).toHaveLength(1))
    expect(approvePayloads[0]).toEqual({
      expected_revision: 2,
      snapshot_sha256: digestA,
      approval_ref: "aprovado-em-revisao",
    })
  })

  it("registers a draft change request, blocks approval across reload, renders untrusted text safely, and withdraws with explicit confirmation", async () => {
    const crId = "00000000-0000-4000-8000-000000000091"
    const xssReason =
      '<script>window.__udhXss=1</script><img src=x onerror="1">'
    let currentRevision = 2
    let changeRequests: Array<{
      change_request_id: string
      snapshot_sha256: string
      reason: string
      status: "OPEN" | "WITHDRAWN"
    }> = []
    let failNextChangeRequest409 = true
    const sentPayloads: Array<{ url: string; body: Record<string, unknown> }> =
      []

    const buildSession = () => ({
      session_id: sessionA,
      change_id: "sessao-revisao",
      revision: currentRevision,
      status: "DRAFT",
      rounds: 1,
      discovery_attempts: 1,
      draft_attempts: 1,
      ready_for_document_review: true,
      snapshot_sha256: digestA,
      open_gaps: [],
      draft: {
        proposal: "# Proposta revisável",
        tasks: "- [ ] 1.1 Tarefa",
        specs: { core: "## ADDED Requirements\nBase." },
      },
      approval: null,
      handoff: null,
      change_requests: changeRequests,
    })

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url.startsWith("/api/discovery/sessions?")) {
        return Promise.resolve(
          ok({
            sessions: [
              {
                session_id: sessionA,
                change_id: "sessao-revisao",
                revision: currentRevision,
                status: "DRAFT",
                rounds: 1,
                discovery_attempts: 1,
                draft_attempts: 1,
                open_gaps_count: 0,
              },
            ],
            total: 1,
            limit: 50,
            offset: 0,
            has_more: false,
          })
        )
      }
      if (
        url === `/api/discovery/sessions/${sessionA}/change-requests` &&
        method === "POST"
      ) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        if (failNextChangeRequest409) {
          failNextChangeRequest409 = false
          return Promise.resolve(
            ok(
              {
                error: "Revisão do rascunho desatualizada.",
                reason_code: "STATE_CONFLICT",
              },
              409
            )
          )
        }
        sentPayloads.push({ url, body })
        currentRevision += 1
        changeRequests = [
          {
            change_request_id: crId,
            snapshot_sha256: digestA,
            reason: String(body.reason).trim(),
            status: "OPEN",
          },
        ]
        return Promise.resolve(ok({ session: buildSession() }))
      }
      if (
        url ===
          `/api/discovery/sessions/${sessionA}/change-requests/withdraw` &&
        method === "POST"
      ) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>
        sentPayloads.push({ url, body })
        currentRevision += 1
        changeRequests = changeRequests.map((item) =>
          item.change_request_id === body.change_request_id
            ? { ...item, status: "WITHDRAWN" }
            : item
        )
        return Promise.resolve(ok({ session: buildSession() }))
      }
      if (url === `/api/discovery/sessions/${sessionA}` && method === "GET") {
        return Promise.resolve(ok({ session: buildSession() }))
      }
      return Promise.resolve(ok({}))
    })

    const api = makeApi()
    const first = render(
      <DiscoveryView api={api} uiMode="guided" onTrackJob={vi.fn()} />
    )

    fireEvent.click(
      await screen.findByRole("button", { name: /sessao-revisao/i })
    )
    expect(
      await screen.findByText(/Pedidos de alteração \(0\/8\)/i)
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        /até gerar uma nova revisão \(até 3 por sessão\) ou retirar o pedido explicitamente/i
      )
    ).toBeInTheDocument()

    // Open modal, test Escape closes it, reopen and submit
    const openBtn = screen.getByRole("button", {
      name: /Solicitar alterações/i,
    })
    fireEvent.click(openBtn)
    const dialog = await screen.findByRole("dialog", {
      name: /Solicitar alterações no rascunho/i,
    })
    fireEvent.keyDown(document, { key: "Escape" })
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()

    fireEvent.click(openBtn)
    const activeDialog = await screen.findByRole("dialog", {
      name: /Solicitar alterações no rascunho/i,
    })
    const submitBtn = within(activeDialog).getByRole("button", {
      name: /Registrar pedido/i,
    })
    expect(submitBtn).toBeDisabled()
    const textarea = within(activeDialog).getByLabelText(
      /O que precisa mudar neste rascunho\?/i
    )
    fireEvent.change(textarea, { target: { value: `  ${xssReason}  ` } })
    expect(submitBtn).toBeEnabled()
    // First attempt returns 409: alert MUST appear inside the modal and preserve typed reason
    fireEvent.click(submitBtn)
    expect(
      await within(activeDialog).findByText(
        /Revisão do rascunho desatualizada\./i
      )
    ).toBeInTheDocument()
    expect(textarea).toHaveValue(`  ${xssReason}  `)
    expect(screen.getByRole("dialog")).toBeInTheDocument()
    // Retry succeeds
    fireEvent.click(submitBtn)

    await waitFor(() => expect(sentPayloads).toHaveLength(1))
    expect(sentPayloads[0].body).toMatchObject({
      expected_revision: 2,
      snapshot_sha256: digestA,
      reason: `  ${xssReason}  `,
    })
    expect(typeof sentPayloads[0].body.request_id).toBe("string")
    expect(await screen.findByText("Aberto")).toBeInTheDocument()
    expect(screen.getByText(digestA)).toBeInTheDocument()
    expect(screen.getByText(xssReason)).toBeInTheDocument()
    expect(document.querySelector("script")).toBeNull()
    expect(document.querySelector("img")).toBeNull()
    expect(
      screen.getByRole("button", { name: /Aprovar rascunho/i })
    ).toBeDisabled()

    // Simulate reload: remount DiscoveryView and confirm persisted open request still blocks approval
    first.unmount()
    render(<DiscoveryView api={api} uiMode="guided" onTrackJob={vi.fn()} />)
    fireEvent.click(
      await screen.findByRole("button", { name: /sessao-revisao/i })
    )
    expect(await screen.findByText("Aberto")).toBeInTheDocument()
    expect(screen.getByText(xssReason)).toBeInTheDocument()
    expect(
      screen.getByRole("button", { name: /Aprovar rascunho/i })
    ).toBeDisabled()

    // Withdraw requires explicit checkbox confirmation in modal
    fireEvent.click(screen.getByRole("button", { name: /Retirar pedido/i }))
    const wdDialog = await screen.findByRole("dialog", {
      name: /Retirar pedido de alteração/i,
    })
    const confirmWdBtn = within(wdDialog).getByRole("button", {
      name: /Confirmar retirada/i,
    })
    expect(confirmWdBtn).toBeDisabled()
    fireEvent.click(
      within(wdDialog).getByRole("checkbox", {
        name: /Confirmo que desejo retirar este pedido/i,
      })
    )
    expect(confirmWdBtn).toBeEnabled()
    fireEvent.click(confirmWdBtn)

    await waitFor(() => expect(sentPayloads).toHaveLength(2))
    expect(sentPayloads[1].body).toMatchObject({
      expected_revision: 3,
      snapshot_sha256: digestA,
      change_request_id: crId,
    })
    expect(await screen.findByText("Retirado")).toBeInTheDocument()
    expect(
      screen.getByLabelText(/Referência de aprovação humana/i)
    ).toBeEnabled()
    expect(dialog).not.toBeInTheDocument()
  })

  it("enqueues DISCOVERY_DRAFT_REVISION, resolves request with new snapshot across reload, enforces 3/3 limit, disables gap textarea while OPEN, and auto-closes withdraw modal", async () => {
    const crId = "00000000-0000-4000-8000-000000000095"
    const revisePayloads: Array<Record<string, unknown>> = []
    let currentRevision = 3
    let currentSnap = digestA
    let currentProposal = "# Proposta v1"
    let revisionAttempts = 0
    let changeRequests: Array<{
      change_request_id: string
      snapshot_sha256: string
      reason: string
      status: "OPEN" | "WITHDRAWN" | "RESOLVED"
      resolved_snapshot_sha256: string | null
    }> = [
      {
        change_request_id: crId,
        snapshot_sha256: digestA,
        reason: "Adicionar critério offline.",
        status: "OPEN",
        resolved_snapshot_sha256: null,
      },
    ]

    const buildSession = () => ({
      session_id: sessionA,
      change_id: "sessao-t2",
      revision: currentRevision,
      status: "DRAFT",
      rounds: 1,
      discovery_attempts: 1,
      draft_attempts: 1,
      draft_revision_attempts: revisionAttempts,
      ready_for_document_review: true,
      snapshot_sha256: currentSnap,
      open_gaps: [
        {
          id: "gap-t2",
          question: "Como avisar offline?",
          answer: "Mostrar banner.",
          confirmed_answer_sha256: "f".repeat(64),
        },
      ],
      draft: {
        proposal: currentProposal,
        tasks: "- [ ] 1.1 Tarefa",
        specs: { core: "## ADDED Requirements\nBase." },
      },
      approval: null,
      handoff: null,
      change_requests: changeRequests,
    })

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url.startsWith("/api/discovery/sessions?")) {
        return Promise.resolve(
          ok({
            sessions: [
              {
                session_id: sessionA,
                change_id: "sessao-t2",
                revision: currentRevision,
                status: "DRAFT",
                rounds: 1,
                discovery_attempts: 1,
                draft_attempts: 1,
                open_gaps_count: 1,
              },
            ],
            total: 1,
            limit: 50,
            offset: 0,
            has_more: false,
          })
        )
      }
      if (
        url === `/api/discovery/sessions/${sessionA}/change-requests/revise` &&
        method === "POST"
      ) {
        revisePayloads.push(JSON.parse(String(init?.body)))
        return Promise.resolve(
          ok(
            {
              job: {
                job_id: jobId,
                kind: "DISCOVERY_DRAFT_REVISION",
                status: "QUEUED",
                request_id: "rev-ui-1",
                run_id: null,
                created_at: "2026-12-30T10:00:00Z",
              },
            },
            202
          )
        )
      }
      if (url === `/api/discovery/sessions/${sessionA}` && method === "GET") {
        return Promise.resolve(ok({ session: buildSession() }))
      }
      return Promise.resolve(ok({}))
    })

    const api = makeApi()
    const onTrackJob = vi.fn()
    const view = render(
      <DiscoveryView
        api={api}
        uiMode="guided"
        onTrackJob={onTrackJob}
        settledTick={0}
      />
    )

    fireEvent.click(await screen.findByRole("button", { name: /sessao-t2/i }))
    expect(
      await screen.findByText(/Revisões do rascunho: 0\/3/i)
    ).toBeInTheDocument()

    // Saneamento R2 T1: textarea da lacuna fica desabilitado enquanto OPEN
    expect(
      screen.getByLabelText(/Resposta para: Como avisar offline\?/i)
    ).toBeDisabled()

    // Saneamento R2 T1: abrir modal de retirada e atualizar detail para RESOLVED -> modal fecha automaticamente
    fireEvent.click(screen.getByRole("button", { name: /Retirar pedido/i }))
    expect(
      await screen.findByRole("dialog", {
        name: /Retirar pedido de alteração/i,
      })
    ).toBeInTheDocument()

    // Enviar revisão 202 antes de resolver (re-renderizar para simular atualização em segundo plano depois)
    fireEvent.click(screen.getByRole("button", { name: /Cancelar/i }))
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    fireEvent.click(
      screen.getByRole("button", { name: /Gerar nova revisão \(202\)/i })
    )
    await waitFor(() => expect(revisePayloads).toHaveLength(1))
    expect(revisePayloads[0]).toMatchObject({
      expected_revision: 3,
      snapshot_sha256: digestA,
      change_request_id: crId,
    })
    expect(onTrackJob).toHaveBeenCalledTimes(1)

    // Reabre modal de retirada e simula conclusão do job em segundo plano (settledTick -> 1)
    fireEvent.click(screen.getByRole("button", { name: /Retirar pedido/i }))
    expect(
      await screen.findByRole("dialog", {
        name: /Retirar pedido de alteração/i,
      })
    ).toBeInTheDocument()

    currentRevision = 5
    currentSnap = digestB
    currentProposal = "# Proposta v2 revisada"
    revisionAttempts = 1
    changeRequests = [
      {
        ...changeRequests[0],
        status: "RESOLVED",
        resolved_snapshot_sha256: digestB,
      },
    ]
    view.rerender(
      <DiscoveryView
        api={api}
        uiMode="guided"
        onTrackJob={onTrackJob}
        settledTick={1}
      />
    )

    expect(await screen.findByText("Resolvido")).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(screen.getByText("# Proposta v2 revisada")).toBeInTheDocument()
    expect(screen.getByText(digestB)).toBeInTheDocument()
    expect(screen.getByText(/Revisões do rascunho: 1\/3/i)).toBeInTheDocument()
    expect(
      screen.getByLabelText(/Referência de aprovação humana/i)
    ).toBeEnabled()
    expect(
      screen.getByLabelText(/Resposta para: Como avisar offline\?/i)
    ).toBeEnabled()

    // Remount simula recarga e confirma persistência
    view.unmount()
    const remount = render(
      <DiscoveryView api={api} uiMode="guided" onTrackJob={onTrackJob} />
    )
    fireEvent.click(await screen.findByRole("button", { name: /sessao-t2/i }))
    expect(await screen.findByText("Resolvido")).toBeInTheDocument()
    expect(screen.getByText(/Revisões do rascunho: 1\/3/i)).toBeInTheDocument()

    // Limite 3/3 com pedido OPEN desabilita o botão e exibe aviso claro
    remount.unmount()
    revisionAttempts = 3
    changeRequests = [
      {
        change_request_id: "00000000-0000-4000-8000-000000000096",
        snapshot_sha256: digestB,
        reason: "Novo pedido no limite.",
        status: "OPEN",
        resolved_snapshot_sha256: null,
      },
    ]
    render(<DiscoveryView api={api} uiMode="guided" onTrackJob={onTrackJob} />)
    fireEvent.click(await screen.findByRole("button", { name: /sessao-t2/i }))
    expect(
      await screen.findByText(/Limite de 3 revisões do rascunho atingido/i)
    ).toBeInTheDocument()
    expect(
      screen.getByRole("button", { name: /Gerar nova revisão \(202\)/i })
    ).toBeDisabled()
  })
})

describe("PlansView Git confirmations, PlanRunNextResult, and 409 surfacing", () => {
  it("requires modal confirmation for promote/abandon (showing dirty worktree alert), renders PlanRunNextResult, and surfaces 409 errors from snapshot/gitStatus", async () => {
    const gitCalls: string[] = []
    let gitReturns409 = false
    let planRevision = 2

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url.startsWith("/api/plans?limit=30")) {
        return Promise.resolve(
          ok({
            plans: [
              {
                change_id: "plano-git",
                spec_version: "1",
                spec_sha256: digestA,
                revision: 2,
                active_plan_sha256: digestB,
              },
            ],
            next_after_change_id: null,
          })
        )
      }
      if (url === "/api/plans/plano-git/head") {
        return Promise.resolve(
          ok({
            head: {
              change_id: "plano-git",
              spec_version: "1",
              spec_sha256: digestA,
              revision: planRevision,
              active_plan_sha256: digestB,
            },
          })
        )
      }
      if (url.startsWith("/api/plans/plano-git?")) {
        return Promise.resolve(
          ok({
            plan: {
              change_id: "plano-git",
              spec_version: "1",
              spec_sha256: digestA,
              tickets: [
                {
                  id: "T1",
                  objective: "Ticket de teste",
                  coverage: [],
                  depends_on: [],
                  checks: [],
                },
              ],
            },
            plan_sha256: digestB,
          })
        )
      }
      if (url.startsWith("/api/plans/plano-git/snapshot?")) {
        return Promise.resolve(
          ok(
            {
              error: "Snapshot indisponível antes das execuções.",
              reason_code: "PLAN_RUNS_NOT_MATERIALIZED",
            },
            409
          )
        )
      }
      if (url.startsWith("/api/plans/plano-git/git?")) {
        if (gitReturns409) {
          return Promise.resolve(
            ok(
              {
                error: "Outra branch de plano está ativa no repositório.",
                reason_code: "OTHER_PLAN_ACTIVE",
              },
              409
            )
          )
        }
        return Promise.resolve(
          ok({
            git_status: {
              state: "ACTIVE",
              change_id: "plano-git",
              spec_version: "1",
              spec_sha256: digestA,
              approval_revision: 2,
              plan_sha256: digestB,
              plan_id: digestB,
              runs_id: digestB,
              origin_ref: "refs/heads/main",
              plan_ref: "refs/heads/udh/plan/plano-git",
              record_ref: null,
              base_commit_sha: "a".repeat(40),
              tip_commit_sha: "b".repeat(40),
              head_ref: "refs/heads/udh/plan/plano-git",
              head_commit_sha: "b".repeat(40),
              worktree_clean: false,
              commits: [],
              commits_truncated: false,
              changed_files: [],
              files_truncated: false,
              files_changed: 1,
              total_additions: 5,
              total_deletions: 0,
            },
          })
        )
      }
      if (url === "/api/plans/plano-git/git/promote" && method === "POST") {
        gitCalls.push("promote")
        return Promise.resolve(ok({ promotion: { ok: true } }))
      }
      if (url === "/api/plans/plano-git/git/abandon" && method === "POST") {
        gitCalls.push("abandon")
        return Promise.resolve(ok({ abandonment: { ok: true } }))
      }
      return Promise.resolve(ok({}))
    })

    const onOpenRun = vi.fn()
    render(
      <PlansView
        api={makeApi()}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onOpenRun={onOpenRun}
        settledPlanJobs={
          new Map([
            [
              planGenerationKey("plano-git", {
                spec_version: "1",
                spec_sha256: digestA,
                approval_revision: 2,
                plan_sha256: digestB,
              }),
              {
                job_id: jobId,
                kind: "PLAN_RUN_NEXT",
                status: "SUCCEEDED",
                request_id: "req-next",
                run_id: runId,
                created_at: "2026-12-29T12:00:00Z",
                result: {
                  status: "AWAITING_INDEPENDENT_REVIEW",
                  reason_code: "TICKET_AWAITING_REVIEW",
                  requires_independent_review: true,
                  ticket_id: "T1",
                  run_id: runId,
                },
              },
            ],
          ])
        }
      />
    )

    // 1. PlanRunNextResult banner + F-02 notice + Open Run callback
    fireEvent.click(await screen.findByRole("button", { name: /plano-git/i }))
    expect(
      await screen.findByText(/Resultado do último passo do plano/i)
    ).toBeInTheDocument()
    expect(screen.getByText("AWAITING_INDEPENDENT_REVIEW")).toBeInTheDocument()
    expect(screen.getByText("TICKET_AWAITING_REVIEW")).toBeInTheDocument()
    expect(
      screen.getByText(/requer revisão independente \(F-02\)/i)
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole("button", { name: /Abrir execução do ticket/i })
    )
    expect(onOpenRun).toHaveBeenCalledWith(runId)

    // 2. Open plan -> snapshot 409 notice is surfaced (not swallowed)
    expect(
      await screen.findByText("Snapshot indisponível antes das execuções.")
    ).toBeInTheDocument()

    // 3. Promote requires modal confirmation & warns about dirty worktree
    fireEvent.click(
      await screen.findByRole("button", { name: /Promover branch/i })
    )
    const promoteDialog = await screen.findByRole("dialog", {
      name: /Confirmar promoção da branch do plano/i,
    })
    expect(gitCalls).toEqual([])
    expect(
      within(promoteDialog).getByText(/worktree_clean = false/i)
    ).toBeInTheDocument()
    fireEvent.click(
      within(promoteDialog).getByRole("button", { name: /Confirmar promoção/i })
    )
    await waitFor(() => expect(gitCalls).toEqual(["promote"]))

    // 4. Abandon requires modal confirmation & warns about dirty worktree
    fireEvent.click(screen.getByRole("button", { name: /Abandonar branch/i }))
    const abandonDialog = await screen.findByRole("dialog", {
      name: /Confirmar abandono da branch do plano/i,
    })
    expect(gitCalls).toEqual(["promote"])
    expect(
      within(abandonDialog).getByText(/worktree_clean = false/i)
    ).toBeInTheDocument()
    fireEvent.click(
      within(abandonDialog).getByRole("button", { name: /Confirmar abandono/i })
    )
    await waitFor(() => expect(gitCalls).toEqual(["promote", "abandon"]))

    // 5. gitStatus 409 must surface ReadError (not swallowed)
    gitReturns409 = true
    planRevision = 3
    fireEvent.click(
      screen.getByRole("button", { name: /Atualizar detalhes do plano/i })
    )
    expect(
      await screen.findByText(
        "Outra branch de plano está ativa no repositório."
      )
    ).toBeInTheDocument()
    expect(screen.getByText("OTHER_PLAN_ACTIVE")).toBeInTheDocument()
    expect(
      screen.queryByRole("button", { name: /Abrir execução do ticket/i })
    ).not.toBeInTheDocument()
  })
})

describe("B2.5 guided isolation, latest matching AT_RESULT, deps reload post-job, and F-02 attestation (RunDetailPanel)", () => {
  it.each([
    "outro artefato",
    "resultado atual reprovado",
    "resultado atual sem verificação",
  ])("não permite concluir com evidência anterior: %s", async (condition) => {
    const previousId = "00000000-0000-4000-8000-000000000801"
    const currentId = "00000000-0000-4000-8000-000000000802"
    const hasCurrent = condition !== "outro artefato"
    const verdict = condition === "resultado atual reprovado" ? "FAIL" : "PASS"
    const previous = {
      evidence_id: previousId,
      kind: "AT_RESULT",
      verdict: "PASS",
      collector_route: "TRUSTED_EXECUTOR",
      artifact_digest: hasCurrent ? digestB : digestA,
    }
    const current = { ...previous, evidence_id: currentId, verdict }
    request.mockResolvedValue(
      ok({
        run: {
          run_id: runId,
          spec_id: "hardened-run",
          spec_version: "1",
          state: "IN_PROGRESS",
          revision: 4,
          created_at: "2026-12-29T10:00:00Z",
          events: [],
          checkpoints: [],
          evidence_refs: hasCurrent ? [previous, current] : [previous],
        },
        delivery: {
          delivery_stage: "IMPLEMENTED",
          current_artifact_digest: digestB,
          at_passed: false,
          latest_at: hasCurrent
            ? {
                evidence_id: currentId,
                artifact_digest: digestB,
                verdict,
                verified: verdict === "FAIL",
              }
            : null,
          can_deliver: false,
        },
        previews: [],
      })
    )
    render(
      <RunDetailPanel
        api={makeApi()}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
      />
    )
    await screen.findByRole("button", { name: "Teste rápido" })
    expect(
      screen.queryByRole("button", { name: "Concluir" })
    ).not.toBeInTheDocument()
  })

  it("hides advanced/script-approvals in Guided mode, selects latest matching AT_RESULT for completeRun, and reloads deps when settledTick advances", async () => {
    const evOld = "00000000-0000-4000-8000-000000000501"
    const evCurrentOlder = "00000000-0000-4000-8000-000000000502"
    const evCurrentNewest = "00000000-0000-4000-8000-000000000503"
    const evOtherDigestNewer = "00000000-0000-4000-8000-000000000504"
    const evUntrustedNewest = "00000000-0000-4000-8000-000000000505"
    let depsFetchCount = 0
    const completeBodies: unknown[] = []

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === `/api/runs/${runId}` && method === "GET") {
        return Promise.resolve(
          ok({
            run: {
              run_id: runId,
              spec_id: "hardened-run",
              spec_version: "1",
              state: "IN_PROGRESS",
              revision: 4,
              created_at: "2026-12-29T10:00:00Z",
              events: [],
              checkpoints: [],
              evidence_refs: [
                {
                  evidence_id: evOld,
                  kind: "AT_RESULT",
                  verdict: "PASS",
                  collector_route: "TRUSTED_EXECUTOR",
                  request_id: "r1",
                  summary_ref: "s1",
                  evidence_sha256: digestA,
                  artifact_digest: digestA,
                  created_at: "2026-12-20T10:00:00Z",
                },
                {
                  evidence_id: evCurrentOlder,
                  kind: "AT_RESULT",
                  verdict: "PASS",
                  collector_route: "TRUSTED_EXECUTOR",
                  request_id: "r2",
                  summary_ref: "s2",
                  evidence_sha256: digestB,
                  artifact_digest: digestB,
                  created_at: "2026-12-28T10:00:00Z",
                },
                {
                  evidence_id: evCurrentNewest,
                  kind: "AT_RESULT",
                  verdict: "PASS",
                  collector_route: "TRUSTED_EXECUTOR",
                  request_id: "r3",
                  summary_ref: "s3",
                  evidence_sha256: digestB,
                  artifact_digest: digestB,
                  created_at: "2026-12-29T11:00:00Z",
                },
                {
                  evidence_id: evOtherDigestNewer,
                  kind: "AT_RESULT",
                  verdict: "PASS",
                  collector_route: "TRUSTED_EXECUTOR",
                  request_id: "r4",
                  summary_ref: "s4",
                  evidence_sha256: digestA,
                  artifact_digest: digestA,
                  created_at: "2026-12-29T12:00:00Z",
                },
                {
                  evidence_id: evUntrustedNewest,
                  kind: "AT_RESULT",
                  verdict: "PASS",
                  collector_route: "AGENT_SELF_REPORT",
                  request_id: "r5",
                  summary_ref: "s5",
                  evidence_sha256: digestB,
                  artifact_digest: digestB,
                  created_at: "2026-12-29T13:00:00Z",
                },
              ],
            },
            delivery: {
              delivery_stage: "TESTED",
              current_artifact_digest: digestB,
              at_passed: true,
              latest_at: {
                evidence_id: evCurrentNewest,
                artifact_digest: digestB,
                verdict: "PASS",
                verified: true,
              },
              can_deliver: false,
            },
            block_explanation: null,
            delivery_explanation: null,
            previews: [],
          })
        )
      }
      if (url === `/api/runs/${runId}/complete` && method === "POST") {
        completeBodies.push(JSON.parse(String(init?.body)))
        return Promise.resolve(ok({ completion: {}, run: { run_id: runId } }))
      }
      if (url === `/api/runs/${runId}/dependencies` && method === "GET") {
        depsFetchCount += 1
        return Promise.resolve(
          ok({
            dependencies: {
              run_id: runId,
              run_revision: 4,
              opted_in: depsFetchCount >= 2,
              expose_package_list: true,
              contract: null,
              script_approvals: [
                { name: "pkg", version: "1.0", sha256: digestA, reason: "ok" },
              ],
              decisions: [],
              operations:
                depsFetchCount >= 2
                  ? [
                      {
                        attempt_id: "00000000-0000-4000-8000-000000000601",
                        phase: "PREPARE",
                        verdict: "PASS",
                        reason_code: "OK",
                      },
                    ]
                  : [],
              pending_operation: null,
            },
          })
        )
      }
      return Promise.resolve(ok({}))
    })

    const api = makeApi()
    const { rerender } = render(
      <RunDetailPanel
        api={api}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
        settledTick={0}
      />
    )

    // 1. Concluir must choose evCurrentNewest (matching current_artifact_digest, newest TRUSTED_EXECUTOR)
    fireEvent.click(await screen.findByRole("button", { name: /^Concluir$/i }))
    await waitFor(() => expect(completeBodies).toHaveLength(1))
    expect(completeBodies[0]).toMatchObject({
      expected_revision: 4,
      evidence_id: evCurrentNewest,
    })

    // 2. Guided mode hides Ticket & Revisão tab and hides advanced/script-approvals/contract forms in Deps
    expect(
      screen.queryByRole("tab", { name: /Ticket & Revisão/i })
    ).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("tab", { name: /Dependências/i }))
    await waitFor(() => expect(depsFetchCount).toBe(1))
    expect(
      screen.queryByText(/Registrar Contrato de Build/i)
    ).not.toBeInTheDocument()
    expect(screen.queryByText(/Exceção de script/i)).not.toBeInTheDocument()
    expect(
      screen.queryByText(/Modo Engenharia \(advanced\)/i)
    ).not.toBeInTheDocument()
    expect(screen.queryByText(/Reconciliar operação/i)).not.toBeInTheDocument()

    // 3. Advancing settledTick while Deps tab is open reloads dependencies automatically
    rerender(
      <RunDetailPanel
        api={api}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
        settledTick={1}
      />
    )
    await waitFor(() => expect(depsFetchCount).toBe(2))
    expect(
      await screen.findByText(/Operações registradas \(1\)/i)
    ).toBeInTheDocument()
  })

  it("requires explicit F-02 independent context checkbox before enabling Registrar revisão PASS in Engineering mode", async () => {
    const atEvId = "00000000-0000-4000-8000-000000000701"
    const reviewBodies: unknown[] = []

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === `/api/runs/${runId}` && method === "GET") {
        return Promise.resolve(
          ok({
            run: {
              run_id: runId,
              spec_id: "ticket-run",
              spec_version: "1",
              ticket_id: "T1",
              state: "IN_PROGRESS",
              revision: 2,
              created_at: "2026-12-29T10:00:00Z",
              events: [],
              checkpoints: [],
              evidence_refs: [],
            },
            delivery: { delivery_stage: "TESTED", can_deliver: false },
            block_explanation: null,
            delivery_explanation: null,
            previews: [],
          })
        )
      }
      if (url === `/api/runs/${runId}/attempts` && method === "GET") {
        return Promise.resolve(ok({ attempts: [] }))
      }
      if (url === `/api/runs/${runId}/contract` && method === "GET") {
        return Promise.resolve(
          ok({ contract: { ok: true }, contract_sha256: digestA })
        )
      }
      if (url === `/api/runs/${runId}/reviews` && method === "POST") {
        reviewBodies.push(JSON.parse(String(init?.body)))
        return Promise.resolve(ok({ review: { ok: true } }))
      }
      return Promise.resolve(ok({}))
    })

    render(
      <RunDetailPanel
        api={makeApi()}
        id={runId}
        uiMode="engineering"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
      />
    )

    fireEvent.click(
      await screen.findByRole("tab", { name: /Ticket & Revisão/i })
    )
    const submitBtn = await screen.findByRole("button", {
      name: /Registrar revisão PASS/i,
    })
    const checkbox = screen.getByRole("checkbox", {
      name: /Atesto que a revisão foi conduzida em contexto independente/i,
    })

    expect(checkbox).not.toBeChecked()
    expect(submitBtn).toBeDisabled()

    fireEvent.change(
      screen.getByLabelText(/ID da evidência AT para revisão/i),
      { target: { value: atEvId } }
    )
    expect(submitBtn).toBeDisabled()

    fireEvent.click(checkbox)
    expect(submitBtn).toBeEnabled()

    fireEvent.click(submitBtn)
    await waitFor(() => expect(reviewBodies).toHaveLength(1))
    expect(reviewBodies[0]).toMatchObject({
      expected_revision: 2,
      at_evidence_id: atEvId,
      independent_context: true,
    })
  })
})

describe("ReadError 403 domain handling, RuntimeView jobs/cancel/409, and CSP-safe ModalDialog", () => {
  it("preserves Core domain messages for 403 domain errors while showing session-refused message for 401 and 403 TOKEN_INVALID", () => {
    const { rerender } = render(
      <ReadError
        error={
          new ApiError(
            403,
            {},
            "Aplicativo protegido precisa estar em execução.",
            "PROTECTED_ACCESS_DENIED"
          )
        }
      />
    )
    expect(
      screen.getByText("Aplicativo protegido precisa estar em execução.")
    ).toBeInTheDocument()
    expect(screen.getByText("PROTECTED_ACCESS_DENIED")).toBeInTheDocument()
    expect(screen.queryByText(/A sessão foi recusada/i)).not.toBeInTheDocument()

    rerender(
      <ReadError
        error={new ApiError(401, {}, "Token ausente.", "TOKEN_REQUIRED")}
      />
    )
    expect(screen.getByText(/A sessão foi recusada/i)).toBeInTheDocument()

    rerender(
      <ReadError
        error={new ApiError(403, {}, "Token inválido.", "TOKEN_INVALID")}
      />
    )
    expect(screen.getByText(/A sessão foi recusada/i)).toBeInTheDocument()
  })

  it("clears hidden run_id when switching VERIFY_RUN -> DOCTOR_CONFORMANCE, requires modal for cancelJob and handles 409 without unhandled rejection, and injects zero inline <style> tags via ModalDialog", async () => {
    const createdJobPayloads: Array<Record<string, unknown>> = []

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url.startsWith("/api/doctor")) {
        return Promise.resolve(
          ok({
            raw: { overall_status: "READY", checks: [] },
            health: {
              overall_status: "READY",
              status_label: "Pronto",
              checks_total: 1,
              checks_ready: 1,
              alerts: [],
            },
          })
        )
      }
      if (url === "/api/adapters") {
        return Promise.resolve(
          ok({
            overall_status: "READY",
            canonical_order: ["pi"],
            conformant_adapters: ["pi"],
            adapters: [],
            selected_adapter: "pi",
            selection_error: null,
          })
        )
      }
      if (url === "/api/settings/providers") {
        return Promise.resolve(ok({ providers: [], vault_status: "READY" }))
      }
      if (url === "/api/jobs" && method === "POST") {
        createdJobPayloads.push(
          JSON.parse(String(init?.body)) as Record<string, unknown>
        )
        return Promise.resolve(
          ok(
            {
              job: {
                job_id: jobId,
                kind: "DOCTOR_CONFORMANCE",
                status: "QUEUED",
                request_id: "r-job",
                run_id: null,
                created_at: "2026-12-29T12:00:00Z",
              },
            },
            202
          )
        )
      }
      return Promise.resolve(ok({}))
    })

    const onCancelJob = vi
      .fn<(id: string) => Promise<void>>()
      .mockRejectedValue(
        new ApiError(
          409,
          {},
          "Job já foi concluído e não pode ser cancelado.",
          "JOB_NOT_CANCELLABLE"
        )
      )

    const headStylesBefore = document.head.querySelectorAll("style").length

    render(
      <RuntimeView
        api={makeApi()}
        uiMode="engineering"
        jobs={[
          {
            job_id: jobId,
            kind: "VERIFY_RUN",
            status: "RUNNING",
            request_id: "req-run",
            run_id: runId,
            created_at: "2026-12-29T12:00:00Z",
          },
        ]}
        events={[]}
        onTrackJob={vi.fn()}
        onRefreshJobs={vi.fn().mockResolvedValue(undefined)}
        onCancelJob={onCancelJob}
      />
    )

    // 1. Open Enfileirar job modal -> no inline <style> injected into document.head
    fireEvent.click(
      await screen.findByRole("button", { name: /Enfileirar job/i })
    )
    const jobDialog = await screen.findByRole("dialog", {
      name: /Enfileirar Job Assíncrono/i,
    })
    expect(document.head.querySelectorAll("style").length).toBe(
      headStylesBefore
    )

    // Select VERIFY_RUN, enter run_id, then switch to DOCTOR_CONFORMANCE -> hidden run_id MUST be cleared
    fireEvent.change(within(jobDialog).getByLabelText(/Tipo de job/i), {
      target: { value: "VERIFY_RUN" },
    })
    fireEvent.change(within(jobDialog).getByLabelText(/Run ID \(UUID\)/i), {
      target: { value: runId },
    })
    fireEvent.change(within(jobDialog).getByLabelText(/Tipo de job/i), {
      target: { value: "DOCTOR_CONFORMANCE" },
    })
    expect(
      within(jobDialog).queryByLabelText(/Run ID \(UUID\)/i)
    ).not.toBeInTheDocument()

    fireEvent.click(
      within(jobDialog).getByRole("button", { name: /Enfileirar \(202\)/i })
    )
    await waitFor(() => expect(createdJobPayloads).toHaveLength(1))
    expect(createdJobPayloads[0].kind).toBe("DOCTOR_CONFORMANCE")
    expect(createdJobPayloads[0]).not.toHaveProperty("run_id")

    // 2. cancelJob requires confirmation modal and handles 409 rejection cleanly
    fireEvent.click(screen.getByRole("button", { name: /^Cancelar$/i }))
    const cancelDialog = await screen.findByRole("dialog", {
      name: /Confirmar cancelamento de job/i,
    })
    expect(onCancelJob).not.toHaveBeenCalled()

    fireEvent.click(
      within(cancelDialog).getByRole("button", {
        name: /Confirmar cancelamento/i,
      })
    )
    await waitFor(() => expect(onCancelJob).toHaveBeenCalledWith(jobId))
    expect(
      await screen.findByText("Job já foi concluído e não pode ser cancelado.")
    ).toBeInTheDocument()
    expect(screen.getByText("JOB_NOT_CANCELLABLE")).toBeInTheDocument()

    // Direct ModalDialog check: opening/closing never injects inline <style> in document.head
    const stylesBeforeDirect = document.head.querySelectorAll("style").length
    const { unmount } = render(
      <ModalDialog open title="Modal CSP" onClose={vi.fn()}>
        <p>Conteúdo seguro</p>
      </ModalDialog>
    )
    expect(
      screen.getByRole("dialog", { name: "Modal CSP" })
    ).toBeInTheDocument()
    expect(document.head.querySelectorAll("style").length).toBe(
      stylesBeforeDirect
    )
    unmount()
  })
})

describe("Concurrency, race conditions, and double-click protection", () => {
  it("prevents concurrent duplicate POST submissions via busy guard", async () => {
    const startPending = deferred<Response>()
    let startPostCount = 0

    request.mockImplementation((input, init) => {
      const url = String(input)
      const method = init?.method ?? "GET"
      if (url === `/api/runs/${runId}` && method === "GET") {
        return Promise.resolve(
          ok({
            run: {
              run_id: runId,
              spec_id: "double-click-run",
              spec_version: "1",
              state: "PENDING",
              revision: 0,
              created_at: "2026-12-29T10:00:00Z",
              events: [],
              checkpoints: [],
              evidence_refs: [],
            },
            delivery: { delivery_stage: "PENDING", can_deliver: false },
            block_explanation: null,
            delivery_explanation: null,
            previews: [],
          })
        )
      }
      if (url === `/api/runs/${runId}/start` && method === "POST") {
        startPostCount += 1
        return startPending.promise
      }
      return Promise.resolve(ok({}))
    })

    render(
      <RunDetailPanel
        api={makeApi()}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
      />
    )

    const startBtn = await screen.findByRole("button", {
      name: /Iniciar execução/i,
    })

    // Fire two rapid synchronous clicks before React even disables the button
    fireEvent.click(startBtn)
    fireEvent.click(startBtn)
    expect(startPostCount).toBe(1)

    startPending.resolve(ok({ to_state: "IN_PROGRESS", revision: 1 }))
    expect(await screen.findByText("Execução iniciada.")).toBeInTheDocument()
    expect(startPostCount).toBe(1)
  })

  it("aborts superseded skill read and discards stale response on rapid switch in KnowledgeView", async () => {
    const slowSkillA = deferred<Response>()
    const fastSkillB = deferred<Response>()
    let skillAAborted = false

    request.mockImplementation((input, init) => {
      const url = String(input)
      if (url === "/api/docs") {
        return Promise.resolve(
          ok({ docs: [], trust_boundary: { trust_level: "untrusted" } })
        )
      }
      if (url.startsWith("/api/skills?")) {
        return Promise.resolve(
          ok({
            phase: "DISCOVER",
            stack_profile: null,
            skills: [
              {
                skill_id: "skill-slow",
                relative_path: "skills/slow/SKILL.md",
                sha256: digestA,
                phases: ["DISCOVER"],
                stack_profiles: null,
                reference_pins: [],
              },
              {
                skill_id: "skill-fast",
                relative_path: "skills/fast/SKILL.md",
                sha256: digestB,
                phases: ["DISCOVER"],
                stack_profiles: null,
                reference_pins: [],
              },
            ],
            trust_boundary: { trust_level: "untrusted" },
          })
        )
      }
      if (url.startsWith("/api/skills/skill-slow?")) {
        init?.signal?.addEventListener("abort", () => {
          skillAAborted = true
        })
        return slowSkillA.promise
      }
      if (url.startsWith("/api/skills/skill-fast?")) {
        return fastSkillB.promise
      }
      return Promise.resolve(ok({}))
    })

    render(<KnowledgeView api={makeApi()} uiMode="guided" />)

    fireEvent.click(await screen.findByRole("button", { name: /^Skills$/i }))
    const readBtns = await screen.findAllByRole("button", {
      name: /^Ler skill$/i,
    })
    expect(readBtns).toHaveLength(2)

    fireEvent.click(readBtns[0])
    fireEvent.click(readBtns[1])

    expect(skillAAborted).toBe(true)

    fastSkillB.resolve(
      ok({
        skill: {
          skill_id: "skill-fast",
          relative_path: "skills/fast/SKILL.md",
          sha256: digestB,
          size_bytes: 20,
          text: "Instruções da Skill B",
          trust_boundary: { trust_level: "untrusted" },
          references: [],
        },
      })
    )
    expect(await screen.findByText("Instruções da Skill B")).toBeInTheDocument()

    // Late resolution of skill-slow MUST be discarded
    slowSkillA.resolve(
      ok({
        skill: {
          skill_id: "skill-slow",
          relative_path: "skills/slow/SKILL.md",
          sha256: digestA,
          size_bytes: 20,
          text: "Instruções Antigas da Skill A",
          trust_boundary: { trust_level: "untrusted" },
          references: [],
        },
      })
    )
    await Promise.resolve()
    expect(screen.getByText("Instruções da Skill B")).toBeInTheDocument()
    expect(
      screen.queryByText("Instruções Antigas da Skill A")
    ).not.toBeInTheDocument()
  })

  it("discards stale detail response when rapidly switching selected plans in PlansView", async () => {
    const slowPlanA = deferred<Response>()
    const fastPlanB = deferred<Response>()
    let planAAborted = false

    request.mockImplementation((input, init) => {
      const url = String(input)
      if (url.startsWith("/api/plans?limit=30")) {
        return Promise.resolve(
          ok({
            plans: [
              {
                change_id: "plan-slow",
                spec_version: "1",
                spec_sha256: digestA,
                revision: 1,
                active_plan_sha256: null,
              },
              {
                change_id: "plan-fast",
                spec_version: "2",
                spec_sha256: digestB,
                revision: 1,
                active_plan_sha256: null,
              },
            ],
            next_after_change_id: null,
          })
        )
      }
      if (url === "/api/plans/plan-slow/head") {
        init?.signal?.addEventListener("abort", () => {
          planAAborted = true
        })
        return slowPlanA.promise
      }
      if (url === "/api/plans/plan-fast/head") {
        return fastPlanB.promise
      }
      if (url.startsWith("/api/plans/plan-fast?")) {
        return Promise.resolve(ok({ error: "not materialized" }, 404))
      }
      if (url.startsWith("/api/plans/plan-slow?")) {
        return Promise.resolve(ok({ error: "not materialized" }, 404))
      }
      return Promise.resolve(ok({}))
    })

    render(
      <PlansView
        api={makeApi()}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onOpenRun={vi.fn()}
      />
    )

    const btnSlow = await screen.findByRole("button", { name: /plan-slow/i })
    const btnFast = screen.getByRole("button", { name: /plan-fast/i })

    fireEvent.click(btnSlow)
    fireEvent.click(btnFast)

    expect(planAAborted).toBe(true)

    fastPlanB.resolve(
      ok({
        head: {
          change_id: "plan-fast",
          spec_version: "2",
          spec_sha256: digestB,
          revision: 1,
          active_plan_sha256: null,
        },
      })
    )
    expect(await screen.findByText(/spec v2 · rev 1/i)).toBeInTheDocument()

    // Late resolution of plan-slow MUST be discarded
    slowPlanA.resolve(
      ok({
        head: {
          change_id: "plan-slow",
          spec_version: "1",
          spec_sha256: digestA,
          revision: 1,
          active_plan_sha256: null,
        },
      })
    )
    await Promise.resolve()
    expect(screen.getByText(/spec v2 · rev 1/i)).toBeInTheDocument()
    expect(screen.queryByText(/spec v1 · rev 1/i)).not.toBeInTheDocument()
  })
})
