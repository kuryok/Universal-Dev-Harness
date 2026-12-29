import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import App from "./App"
import type { JobRecord } from "@/api/types"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { ThemeProvider } from "@/components/theme-provider"

const token = "a".repeat(64)
const runId = "00000000-0000-4000-8000-000000000001"
const sessionId = "00000000-0000-4000-8000-000000000020"
const appId = "demo-protected-app"
const digest = "b".repeat(64)
const request = vi.fn<typeof fetch>()

function ok(body: unknown, status = 200) {
  return Response.json(body, { status })
}

function renderApp() {
  vi.stubGlobal("fetch", request)
  return render(
    <ThemeProvider>
      <AccentThemeProvider>
        <App token={token} />
      </AccentThemeProvider>
    </ThemeProvider>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("switches between coupled sections, toggles Guided/Engineering mode, and interacts with real OpenAPI shapes", async () => {
  let jobs: JobRecord[] = []
  const planJob: JobRecord = {
    job_id: "00000000-0000-4000-8000-000000000098",
    kind: "PLAN_RUN_NEXT",
    status: "QUEUED",
    request_id: "passo-do-plano",
    run_id: null,
    created_at: "2026-12-17T10:00:00Z",
  }
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/overview") {
      return Promise.resolve(
        ok({
          health: {
            overall_status: "READY",
            status_label: "Pronto para uso",
            checks_total: 4,
            checks_ready: 4,
            alerts: [],
          },
          counts: { PENDING: 1, IN_PROGRESS: 0, BLOCKED: 0, DONE: 0 },
          runs: [],
          has_default_at: true,
          has_trusted_smoke_checks: true,
        })
      )
    }
    if (url.startsWith("/api/runs?") && method === "GET") {
      return Promise.resolve(
        ok({
          runs: [
            {
              run_id: runId,
              spec_id: "demo-app",
              spec_version: "1",
              ticket_id: null,
              mode: "FAST",
              state: "PENDING",
              revision: 0,
              created_at: "2026-12-17T10:00:00Z",
            },
          ],
          limit: 10,
          offset: 0,
          total: 1,
          has_more: false,
        })
      )
    }
    if (url === `/api/runs/${runId}` && method === "GET") {
      return Promise.resolve(
        ok({
          run: {
            run_id: runId,
            request_id: "req-1",
            spec_id: "demo-app",
            spec_version: "1",
            state: "PENDING",
            revision: 0,
            created_at: "2026-12-17T10:00:00Z",
            events: [],
            evidence_refs: [],
            checkpoints: [],
          },
          delivery: {
            run_id: runId,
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
      )
    }
    if (url === `/api/runs/${runId}/start` && method === "POST") {
      return Promise.resolve(ok({ to_state: "IN_PROGRESS", revision: 1 }))
    }
    if (url.startsWith("/api/discovery/sessions") && method === "GET") {
      return Promise.resolve(
        ok({
          sessions: [
            {
              session_id: sessionId,
              change_id: "nova-ideia",
              revision: 1,
              status: "DISCOVERY",
              rounds: 1,
              discovery_attempts: 1,
              draft_attempts: 0,
              ready_for_document_review: false,
              snapshot_sha256: null,
              open_gaps_count: 1,
              has_draft: false,
              has_approval: false,
              has_handoff: false,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url === `/api/discovery/sessions/${sessionId}` && method === "GET") {
      return Promise.resolve(
        ok({
          session: {
            session_id: sessionId,
            change_id: "nova-ideia",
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
                impact: "behavior",
                reason: "Detalhe",
                question: "Qual o fluxo principal?",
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
    if (url === "/api/plans?limit=30" && method === "GET") {
      return Promise.resolve(
        ok({
          plans: [
            {
              change_id: "plano-demo",
              spec_version: "1",
              spec_sha256: digest,
              revision: 1,
              active_plan_sha256: digest,
            },
          ],
          next_after_change_id: null,
        })
      )
    }
    if (url === "/api/plans/plano-demo/head" && method === "GET") {
      return Promise.resolve(
        ok({
          head: {
            change_id: "plano-demo",
            spec_version: "1",
            spec_sha256: digest,
            revision: 1,
            active_plan_sha256: digest,
          },
        })
      )
    }
    if (url.startsWith("/api/plans/plano-demo?") && method === "GET") {
      return Promise.resolve(
        ok({
          plan: {
            change_id: "plano-demo",
            spec_version: "1",
            spec_sha256: digest,
            tickets: [],
          },
          plan_sha256: digest,
        })
      )
    }
    if (url.startsWith("/api/plans/plano-demo/snapshot?") && method === "GET") {
      return Promise.resolve(
        ok({
          snapshot: {
            head: {
              change_id: "plano-demo",
              spec_version: "1",
              spec_sha256: digest,
              revision: 1,
              active_plan_sha256: digest,
            },
            plan: {
              change_id: "plano-demo",
              spec_version: "1",
              spec_sha256: digest,
              tickets: [],
            },
            plan_sha256: digest,
            tickets: [
              {
                ticket: {
                  id: "T1",
                  objective: "Implementar rota inicial",
                  coverage: [{ task_id: "T1", criterion_id: "C1" }],
                  depends_on: [],
                  checks: ["Testar"],
                },
                run: {
                  run_id: runId,
                  spec_id: "plano-demo",
                  spec_version: "1",
                  state: "IN_PROGRESS",
                  revision: 1,
                  created_at: "2026-12-17T10:00:00Z",
                },
                contract: {},
                contract_sha256: digest,
                acceptance: null,
                attempts: [],
              },
            ],
            integration: null,
          },
        })
      )
    }
    if (url.startsWith("/api/plans/plano-demo/git?") && method === "GET") {
      return Promise.resolve(
        ok({
          git_status: {
            state: "ACTIVE",
            change_id: "plano-demo",
            spec_version: "1",
            spec_sha256: digest,
            approval_revision: 1,
            plan_sha256: digest,
            plan_id: digest,
            runs_id: digest,
            origin_ref: "refs/heads/main",
            plan_ref: "refs/heads/udh/plan/demo",
            record_ref: null,
            base_commit_sha: "c".repeat(40),
            tip_commit_sha: "c".repeat(40),
            head_ref: "refs/heads/udh/plan/demo",
            head_commit_sha: "c".repeat(40),
            worktree_clean: true,
            commits: [],
            commits_truncated: false,
            changed_files: [],
            files_truncated: false,
            files_changed: 1,
            total_additions: 12,
            total_deletions: 2,
          },
        })
      )
    }
    if (url === "/api/docs" && method === "GET") {
      return Promise.resolve(
        ok({
          docs: [
            {
              relative_path: "README.md",
              media_type: "text/markdown",
              size_bytes: 1200,
              sha256: digest,
              supported: true,
              reason_code: null,
            },
          ],
          trust_boundary: { trust_level: "untrusted" },
        })
      )
    }
    if (url === "/api/docs/read" && method === "POST") {
      return Promise.resolve(
        ok({
          excerpt: {
            relative_path: "README.md",
            media_type: "text/markdown",
            sha256: digest,
            size_bytes: 1200,
            total_lines: 10,
            line_start: 1,
            line_end: 10,
            section: null,
            content: "# Documento Lido",
            content_chars: 16,
            truncated: false,
            trust_boundary: { trust_level: "untrusted" },
          },
        })
      )
    }
    if (url === "/api/protected-apps") {
      return Promise.resolve(
        ok({
          apps: [
            {
              app_id: appId,
              run_id: runId,
              artifact_digest: digest,
              stack_profile: "python3-stdlib-web-v1",
              data_volume_id: "vol-1",
              status: "INSTALLED",
              data_status: "PRESENT",
              revision: 1,
              created_at: "2026-12-17T10:00:00Z",
              updated_at: "2026-12-17T10:00:00Z",
              data_label: "dados persistentes",
              data_dir_exists: true,
              running: false,
            },
          ],
        })
      )
    }
    if (url === "/api/deliveries") {
      return Promise.resolve(ok({ deliveries: [] }))
    }
    if (url.startsWith("/api/doctor")) {
      return Promise.resolve(
        ok({
          raw: { overall_status: "READY", checks: [] },
          health: {
            overall_status: "READY",
            status_label: "Pronto para uso",
            checks_total: 4,
            checks_ready: 4,
            alerts: [],
          },
        })
      )
    }
    if (url === "/api/adapters") {
      return Promise.resolve(
        ok({
          overall_status: "READY",
          canonical_order: ["pi", "opencode"],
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
    if (url === "/api/plans/plano-demo/run-next" && method === "POST") {
      jobs = [
        {
          ...planJob,
          status: "SUCCEEDED",
          result: {
            change_id: "plano-demo",
            status: "AWAITING_INDEPENDENT_REVIEW",
            reason_code: "TICKET_AWAITING_REVIEW",
            requires_independent_review: true,
            ticket_id: "T1",
            run_id: runId,
          },
        },
      ]
      return Promise.resolve(ok({ job: planJob }, 202))
    }
    if (url.startsWith("/api/jobs?")) {
      return Promise.resolve(
        ok({ jobs, total: jobs.length, limit: 30, offset: 0, has_more: false })
      )
    }
    if (url.startsWith("/api/events?")) {
      const diagnostic = jobs.find((job) => job.kind === "DOCTOR_CONFORMANCE")
      const since = Number(
        new URLSearchParams(url.split("?")[1]).get("since_seq")
      )
      const events = [
        {
          seq: 1,
          event_type: "JOB_SUCCEEDED",
          created_at: "2026-12-17T10:00:00Z",
          job_id: "00000000-0000-4000-8000-000000000097",
          job_kind: "DOCTOR_CONFORMANCE",
          job_status: "SUCCEEDED",
          run_id: null,
          reason_code: null,
          summary: "Conformant",
        },
      ]
      if (diagnostic) {
        events.push({ ...events[0], seq: 2, job_id: diagnostic.job_id })
      }
      return Promise.resolve(
        ok({
          events: events.filter((event) => event.seq > since),
          latest_seq: events.length,
          oldest_seq: 1,
          has_more: false,
          truncated: false,
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  renderApp()

  expect(await screen.findByText("Pronto para uso")).toBeInTheDocument()
  fireEvent.click(await screen.findByRole("button", { name: /demo-app/i }))
  expect(
    await screen.findByRole("button", { name: /Iniciar execução/i })
  ).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Iniciar execução/i }))
  expect(await screen.findByText(/Execução iniciada/i)).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Alternar modo/i }))
  expect(screen.getByText("Modo Engenharia")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Docs & Skills/i }))
  const readmeBtn = await screen.findByRole("button", { name: /README\.md/i })
  fireEvent.click(readmeBtn)
  expect(await screen.findByText("# Documento Lido")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Planos & Tickets/i }))
  fireEvent.click(await screen.findByRole("button", { name: /plano-demo/i }))
  expect(
    await screen.findByText("Implementar rota inicial")
  ).toBeInTheDocument()
  expect(screen.getByRole("button", { name: /Promover branch/i })).toBeEnabled()
  fireEvent.click(
    screen.getByRole("button", { name: /Executar próximo passo/i })
  )
  await screen.findByText(/Passo PLAN_RUN_NEXT enfileirado/)
  fireEvent(document, new Event("visibilitychange"))
  expect(
    await screen.findByRole("button", { name: /Abrir execução do ticket/i })
  ).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /Ambiente & Jobs/i }))
  expect(
    await screen.findByText(/Feed incremental de eventos/i)
  ).toBeInTheDocument()
  expect(
    screen.getByText(/#1 · DOCTOR_CONFORMANCE · SUCCEEDED/i)
  ).toBeInTheDocument()

  jobs = [
    {
      job_id: "00000000-0000-4000-8000-000000000099",
      kind: "DOCTOR_CONFORMANCE",
      status: "SUCCEEDED",
      request_id: "diagnostico",
      run_id: null,
      created_at: "2026-12-17T10:01:00Z",
    },
    ...jobs,
  ]
  fireEvent.click(screen.getByRole("button", { name: "Atualizar fila" }))
  expect(
    await screen.findAllByText("DOCTOR_CONFORMANCE", { exact: true })
  ).toHaveLength(3)

  fireEvent.click(screen.getByRole("button", { name: /Planos & Tickets/i }))
  fireEvent.click(await screen.findByRole("button", { name: /plano-demo/i }))
  expect(
    await screen.findByText(/requer revisão independente/i)
  ).toBeInTheDocument()
})
