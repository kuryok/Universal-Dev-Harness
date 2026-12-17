import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, expect, it, vi } from "vitest"
import { PlansWorkspace } from "./plans-workspace"

const token = "secret-token-value"
const specSha = "b".repeat(64)
const planSha = "c".repeat(64)
const otherSha = "d".repeat(64)
const runId1 = "00000000-0000-4000-8000-000000000001"
const runId2 = "00000000-0000-4000-8000-000000000002"
const request = vi.fn<typeof fetch>()

const json = (body: unknown, status = 200) => Response.json(body, { status })

const head = (
  change_id: string,
  active_plan_sha256: string | null = planSha,
  revision = 1
) => ({
  change_id,
  spec_version: "1.0.0",
  spec_sha256: specSha,
  revision,
  active_plan_sha256,
})

const ticket = (id: string, depends_on: string[] = []) => ({
  id,
  objective: `Objetivo ${id} <script>alert(1)</script>`,
  coverage: [{ task_id: `task-${id}`, criterion_id: `crit-${id}` }],
  depends_on,
  checks: ["python3 -m unittest"],
})

const runObj = (id: string, state = "PENDING", revision = 0) => ({
  run_id: id,
  request_id: `req-${id}`,
  spec_id: "A.legacy",
  spec_version: "1.0.0",
  state,
  created_at: "2026-12-16T10:00:00Z",
  events: [],
  revision,
})

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("paginates plans by cursor and handles unmaterialized active_plan_sha256 === null", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(async (input) => {
    const url = String(input)
    if (url === "/api/plans?limit=10") {
      return json({
        plans: [head("A.legacy", planSha)],
        next_after_change_id: "A.legacy",
      })
    }
    if (url === "/api/plans?limit=10&after_change_id=A.legacy") {
      return json({
        plans: [head("approve-input", null, 2)],
        next_after_change_id: null,
      })
    }
    if (url === "/api/plans/approve-input/head") {
      return json({ head: head("approve-input", null, 2) })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  expect(
    await screen.findByRole("button", { name: /A\.legacy/i })
  ).toBeInTheDocument()

  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: /próxima/i }))
  expect(screen.getByRole("heading", { name: "Planos" })).toHaveFocus()

  const legacyBtn = await screen.findByRole("button", {
    name: /approve-input/i,
  })
  fireEvent.click(legacyBtn)

  expect(
    await screen.findByText(/ainda não há plano ativo materializado/i)
  ).toBeInTheDocument()
  expect(
    request.mock.calls.some(([u]) => {
      const url = String(u)
      return (
        url.includes("/snapshot") ||
        url.includes("/run-next") ||
        url.includes("/git")
      )
    })
  ).toBe(false)

  fireEvent.click(screen.getByRole("button", { name: /anterior/i }))
  expect(
    await screen.findByRole("button", { name: /A\.legacy/i })
  ).toBeInTheDocument()
})

it("degrades gracefully on 409 STATE_CONFLICT from snapshot using GET /api/plans/{change_id}", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(async (input) => {
    const url = String(input)
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json(
        {
          error: "Conflito de estado",
          reason_code: "STATE_CONFLICT",
          explanation: {
            what_happened: "Tickets sem contrato B4.2 registrado.",
            safe_next_action: "Registre os contratos antes de executar.",
          },
        },
        409
      )
    }
    if (
      url === `/api/plans/A.legacy?spec_version=1.0.0&spec_sha256=${specSha}`
    ) {
      return json({
        plan: {
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          tickets: [ticket("T2", ["T1"]), ticket("T1")],
        },
        plan_sha256: planSha,
      })
    }
    if (url.startsWith("/api/plans/A.legacy/integration-run")) {
      return json({ integration: null })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return json(
        {
          reason_code: "MANAGED_LOCAL_GIT_DISABLED",
          explanation: { what_happened: "Desabilitado." },
        },
        409
      )
    }
    if (url.startsWith("/api/jobs")) {
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  expect(
    await screen.findByText("Tickets sem contrato B4.2 registrado.")
  ).toBeInTheDocument()
  expect(
    screen.getByText("Registre os contratos antes de executar.")
  ).toBeInTheDocument()
  const items = await screen.findAllByRole("listitem")
  const ticketTexts = items.map((el) => el.textContent ?? "")
  const t1Idx = ticketTexts.findIndex((t) => t.includes("T1"))
  const t2Idx = ticketTexts.findIndex((t) => t.includes("T2"))
  expect(t1Idx).toBeGreaterThan(-1)
  expect(t2Idx).toBeGreaterThan(t1Idx)
})

it("orders snapshot tickets by stage, escapes untrusted text, and refreshes attempts", async () => {
  vi.stubGlobal("fetch", request)
  let attemptsCalls = 0
  request.mockImplementation(async (input) => {
    const url = String(input)
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T2", ["T1"]), ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T2", ["T1"]),
              run: runObj(runId2, "PENDING", 0),
              contract: { ticket_id: "T2" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "DONE", 1),
              contract: { ticket_id: "T1" },
              contract_sha256: otherSha,
              acceptance: {
                change_id: "A.legacy",
                spec_version: "1.0.0",
                spec_sha256: specSha,
                approval_revision: 1,
                plan_sha256: planSha,
                run_id: runId1,
                ticket_id: "T1",
                run_revision: 1,
                rule_version: "managed-ticket-acceptance-v1",
                contract_sha256: otherSha,
                at_version: `sha256:${otherSha}`,
                commit_sha: "e".repeat(40),
                artifact_digest: otherSha,
                at_evidence_id: runId1,
                at_evidence_sha256: otherSha,
                policy_sha256: otherSha,
                review_evidence_id: runId2,
                review_evidence_sha256: otherSha,
                request_id: "acc-1",
                created_at: "2026-12-16T10:05:00Z",
                snapshot_sha256: otherSha,
              },
              attempts: [
                {
                  id: 1,
                  run_id: runId1,
                  run_revision: 1,
                  attempt_number: 1,
                  request_id: "att-1",
                  adapter: "pi",
                  outcome: "TEST_FAILED",
                  phase: "verify_step",
                  summary: `Falhou <img src=x> ${token}`,
                  evidence_sha256: null,
                  failed_checks: ["check_a"],
                  duration_seconds: 1.5,
                  created_at: "2026-12-16T10:01:00Z",
                },
              ],
            },
          ],
          integration: null,
        },
      })
    }
    if (url === `/api/runs/${runId1}/attempts`) {
      attemptsCalls += 1
      return json({
        attempts: [
          {
            id: 1,
            run_id: runId1,
            run_revision: 1,
            attempt_number: 1,
            request_id: "att-1",
            adapter: "pi",
            outcome: "TEST_FAILED",
            phase: "verify_step",
            summary: `Falhou <img src=x> ${token}`,
            evidence_sha256: null,
            failed_checks: ["check_a"],
            duration_seconds: 1.5,
            created_at: "2026-12-16T10:01:00Z",
          },
          {
            id: 2,
            run_id: runId1,
            run_revision: 1,
            attempt_number: 2,
            request_id: "att-2",
            adapter: "opencode",
            outcome: "VERIFIED_PASS",
            phase: "post_verify_integrity",
            summary: "Passou na tentativa 2",
            evidence_sha256: otherSha,
            failed_checks: [],
            duration_seconds: 0.9,
            created_at: "2026-12-16T10:02:00Z",
          },
        ],
      })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return json(
        {
          reason_code: "MANAGED_LOCAL_GIT_DISABLED",
          explanation: { what_happened: "Desabilitado." },
        },
        409
      )
    }
    if (url.startsWith("/api/jobs")) {
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  expect(await screen.findByText(/Estágio 1/i)).toBeInTheDocument()
  expect(screen.getByText(/Estágio 2/i)).toBeInTheDocument()
  expect(screen.getByText("Aceito")).toBeInTheDocument()
  expect(screen.getByText("Aguardando revisão ou aceite")).toBeInTheDocument()

  expect(document.body.innerHTML).not.toContain(token)
  expect(document.querySelector("script")).toBeNull()
  expect(document.querySelector("img")).toBeNull()

  const ticketsList = screen.getByRole("list", { name: /tickets do plano/i })
  expect(
    within(ticketsList)
      .getAllByRole("heading", { level: 4 })
      .map((h) => h.textContent)
  ).toEqual(["T1", "T2"])

  const t1Details = within(ticketsList.children[0] as HTMLElement)
  fireEvent.click(t1Details.getByText(/Tentativas \(1 de 5\)/i))
  expect(
    t1Details.getByText(/Falhou <img src=x> \[oculto\]/)
  ).toBeInTheDocument()

  fireEvent.click(
    t1Details.getByRole("button", { name: /atualizar tentativas/i })
  )
  expect(
    await t1Details.findByText("Passou na tentativa 2")
  ).toBeInTheDocument()
  expect(attemptsCalls).toBe(1)
})

const integRunId = "00000000-0000-4000-8000-000000000009"
const evId = "00000000-0000-4000-8000-000000000010"
const commitSha = "e".repeat(40)

const deliveryObj = (
  delivery_stage: "ACCEPTED" | "DELIVERED" | "PENDING",
  can_deliver: boolean,
  run_revision = 2
) => ({
  run_id: integRunId,
  run_state: delivery_stage === "PENDING" ? "PENDING" : "DONE",
  run_revision,
  delivery_stage,
  current_artifact_digest: specSha,
  artifact_intact: true,
  latest_promotion_evidence_id: evId,
  latest_at: {},
  latest_smoke: {},
  at_passed: true,
  smoke_passed: true,
  has_stale_evidences: false,
  has_unknown_pendencies: false,
  can_deliver,
  environment_verified: "debian-13",
  delivery_mode: "preview-protected-demo",
  unverified_targets: [],
})

const planJob = (
  status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED",
  reqId: string,
  extra: Record<string, unknown> = {}
) => ({
  job_id: "job-plan-1",
  kind: "PLAN_RUN_NEXT",
  status,
  request_id: reqId,
  run_id: null,
  cancel_requested: false,
  created_at: "2026-12-16T10:00:00Z",
  started_at: null,
  finished_at: null,
  result: null,
  error: null,
  ...extra,
})

it("runs PLAN_RUN_NEXT, displays job states and F-02 guidance, and registers delivery when can_deliver is true", async () => {
  vi.stubGlobal("fetch", request)
  let stage: "ACCEPTED" | "DELIVERED" = "ACCEPTED"
  let deliveredPostCalls = 0
  let runNextPostCalls = 0
  let capturedReqId = ""
  let jobPolls = 0

  request.mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "DONE", 1),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            approval_revision: 1,
            plan_sha256: planSha,
            integration_run_id: integRunId,
            request_id: "integ-req",
            created_at: "2026-12-16T10:02:00Z",
            run: runObj(integRunId, "DONE", stage === "DELIVERED" ? 3 : 2),
          },
        },
      })
    }
    if (url === `/api/runs/${integRunId}` && method === "GET") {
      return json({
        run: runObj(integRunId, "DONE", stage === "DELIVERED" ? 3 : 2),
        delivery: deliveryObj(
          stage,
          stage === "ACCEPTED",
          stage === "DELIVERED" ? 3 : 2
        ),
        block_explanation: null,
        delivery_explanation: {
          what_happened:
            stage === "DELIVERED"
              ? "Entrega registrada pelo Core."
              : "Entrega pronta para registro.",
        },
        previews: [],
      })
    }
    if (url === `/api/runs/${integRunId}/deliver` && method === "POST") {
      deliveredPostCalls += 1
      const body = JSON.parse(String(init?.body)) as {
        expected_revision: number
        request_id: string
      }
      expect(body.expected_revision).toBe(2)
      expect(body.request_id).toMatch(
        new RegExp(`^plan-deliver:${integRunId}:[0-9a-f-]{36}$`)
      )
      stage = "DELIVERED"
      return json({
        completion: {
          sequence: 5,
          run_id: integRunId,
          revision: 3,
          operation: "deliver",
          kind: "transition",
          to_state: "DONE",
          request_id: body.request_id,
          created_at: "2026-12-16T10:10:00Z",
          actor_route: "/api/runs/deliver",
          schema_version: 13,
        },
        delivery: deliveryObj("DELIVERED", false, 3),
      })
    }
    if (url === "/api/plans/A.legacy/run-next" && method === "POST") {
      runNextPostCalls += 1
      const body = JSON.parse(String(init?.body)) as { request_id: string }
      capturedReqId = body.request_id
      return json({ job: planJob("QUEUED", capturedReqId) }, 202)
    }
    if (url.startsWith("/api/jobs?kind=PLAN_RUN_NEXT")) {
      if (capturedReqId) {
        jobPolls += 1
        if (jobPolls === 1) {
          return json({
            jobs: [planJob("RUNNING", capturedReqId)],
            total: 1,
            limit: 50,
            offset: 0,
            has_more: false,
          })
        }
        return json({
          jobs: [
            planJob("SUCCEEDED", capturedReqId, {
              result: {
                status: "AWAITING_INDEPENDENT_REVIEW",
                change_id: "A.legacy",
                spec_version: "1.0.0",
                spec_sha256: specSha,
                approval_revision: 1,
                plan_sha256: planSha,
                reason_code: "AWAITING_INDEPENDENT_REVIEW",
                requires_independent_review: true,
                ticket_id: "T1",
                run_id: runId1,
                run_revision: 1,
                adapter: "pi",
                attempts: [],
                at_evidence_id: evId,
                at_evidence_sha256: specSha,
                integration_run_id: null,
                integration_run_revision: null,
                artifact_digest: specSha,
                commit_sha: commitSha,
                f05_evidence_id: null,
                smoke_evidence_id: null,
                delivery: null,
                explanation: {
                  what_happened: "Ticket T1 passou no AT.",
                  safe_next_action: "Execute revisão independente F-02.",
                },
              },
            }),
          ],
          total: 1,
          limit: 50,
          offset: 0,
          has_more: false,
        })
      }
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    if (url === "/api/jobs/job-plan-1") {
      return json({
        job: planJob("SUCCEEDED", capturedReqId, {
          result: {
            status: "AWAITING_INDEPENDENT_REVIEW",
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            approval_revision: 1,
            plan_sha256: planSha,
            reason_code: "AWAITING_INDEPENDENT_REVIEW",
            requires_independent_review: true,
            ticket_id: "T1",
            run_id: runId1,
            run_revision: 1,
            adapter: "pi",
            attempts: [],
            at_evidence_id: evId,
            at_evidence_sha256: specSha,
            integration_run_id: null,
            integration_run_revision: null,
            artifact_digest: specSha,
            commit_sha: commitSha,
            f05_evidence_id: null,
            smoke_evidence_id: null,
            delivery: null,
            explanation: {
              what_happened: "Ticket T1 passou no AT.",
              safe_next_action: "Execute revisão independente F-02.",
            },
          },
        }),
      })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return json(
        {
          reason_code: "MANAGED_LOCAL_GIT_DISABLED",
          explanation: { what_happened: "Desabilitado." },
        },
        409
      )
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  const deliverBtn = await screen.findByRole("button", {
    name: /registrar entrega/i,
  })
  expect(deliverBtn).toBeEnabled()
  expect(screen.getByText("Entrega pronta para registro.")).toBeInTheDocument()

  const runNextBtn = screen.getByRole("button", {
    name: /executar próximo passo/i,
  })
  await waitFor(() => expect(runNextBtn).toBeEnabled())
  fireEvent.click(runNextBtn)

  expect(
    await screen.findByText(
      /AWAITING_INDEPENDENT_REVIEW/i,
      {},
      { timeout: 3500 }
    )
  ).toBeInTheDocument()
  expect(
    screen.getByText(/revisão independente F-02 e aceite seguem fora da UI/i)
  ).toBeInTheDocument()
  expect(runNextPostCalls).toBe(1)

  const deliverBtnAfter = screen.getByRole("button", {
    name: /registrar entrega/i,
  })
  await waitFor(() => expect(deliverBtnAfter).toBeEnabled())
  fireEvent.click(deliverBtnAfter)
  expect(
    await screen.findByText(/entrega registrada pelo core/i)
  ).toBeInTheDocument()
  expect(deliveredPostCalls).toBe(1)
  expect(
    screen.queryByRole("button", { name: /registrar entrega/i })
  ).not.toBeInTheDocument()
})

it("handles FAILED/CANCELLED/404 job disappearance as unknown outcome without retrying POST", async () => {
  vi.stubGlobal("fetch", request)
  let runNextCalls = 0
  let capturedReqId = ""

  request.mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "PENDING", 0),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: null,
        },
      })
    }
    if (url === "/api/plans/A.legacy/run-next" && method === "POST") {
      runNextCalls += 1
      capturedReqId = (JSON.parse(String(init?.body)) as { request_id: string })
        .request_id
      return json({ job: planJob("CANCELLED", capturedReqId) }, 202)
    }
    if (url.startsWith("/api/jobs?kind=PLAN_RUN_NEXT")) {
      return json(
        {
          reason_code: "JOB_NOT_FOUND",
          explanation: { what_happened: "Job sumiu após reinício." },
        },
        404
      )
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return json(
        {
          reason_code: "MANAGED_LOCAL_GIT_DISABLED",
          explanation: { what_happened: "Desabilitado." },
        },
        409
      )
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  expect(await screen.findByText(/resultado desconhecido/i)).toBeInTheDocument()
  expect(runNextCalls).toBe(0)
})

const gitStatusObj = (
  state:
    "NOT_STARTED" | "ACTIVE" | "PROMOTED" | "ABANDONED" | "OTHER_PLAN_ACTIVE",
  overrides: Record<string, unknown> = {}
) => ({
  state,
  change_id: "A.legacy",
  spec_version: "1.0.0",
  spec_sha256: specSha,
  approval_revision: 1,
  plan_sha256: planSha,
  plan_id: specSha,
  runs_id: otherSha,
  origin_ref: "refs/heads/main",
  plan_ref: "refs/heads/udh/plan/abc",
  record_ref:
    state === "PROMOTED"
      ? "refs/udh/promoted/abc"
      : state === "ABANDONED"
        ? "refs/udh/abandoned/abc"
        : null,
  base_commit_sha: state === "NOT_STARTED" ? null : commitSha,
  tip_commit_sha: state === "NOT_STARTED" ? null : commitSha,
  head_ref:
    state === "OTHER_PLAN_ACTIVE"
      ? "refs/heads/udh/plan/other"
      : "refs/heads/udh/plan/abc",
  head_commit_sha: commitSha,
  worktree_clean: state === "ACTIVE" ? true : null,
  commits: state === "ACTIVE" ? [commitSha] : [],
  commits_truncated: false,
  changed_files: [],
  files_truncated: false,
  files_changed: 0,
  total_additions: 0,
  total_deletions: 0,
  ...overrides,
})

it("renders ACTIVE git status with truncations and binary/escaped files, and promotes idempotently after DELIVERED", async () => {
  vi.stubGlobal("fetch", request)
  let stage: "ACCEPTED" | "DELIVERED" = "ACCEPTED"
  let currentGit = gitStatusObj("ACTIVE", {
    commits_truncated: true,
    files_truncated: true,
    files_changed: 2,
    total_additions: 15,
    total_deletions: 3,
    changed_files: [
      {
        path: `src/<script>bad</script>/${token}.ts`,
        status: "M",
        additions: 15,
        deletions: 3,
      },
      {
        path: "assets/icon.bin",
        status: "A",
        additions: null,
        deletions: null,
      },
    ],
  })
  let promoteCalls = 0

  request.mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "DONE", 1),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            approval_revision: 1,
            plan_sha256: planSha,
            integration_run_id: integRunId,
            request_id: "integ-req",
            created_at: "2026-12-16T10:02:00Z",
            run: runObj(integRunId, "DONE", 3),
          },
        },
      })
    }
    if (url === `/api/runs/${integRunId}`) {
      return json({
        run: runObj(integRunId, "DONE", 3),
        delivery: deliveryObj(stage, stage === "ACCEPTED", 3),
        block_explanation: null,
        delivery_explanation: null,
        previews: [],
      })
    }
    if (
      url.startsWith("/api/plans/A.legacy/git/promote") &&
      method === "POST"
    ) {
      promoteCalls += 1
      currentGit = gitStatusObj("PROMOTED")
      return json({
        promotion: {
          status: "ALREADY_PROMOTED",
          reason_code: "PLAN_BRANCH_ALREADY_PROMOTED",
          already_promoted: true,
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          approval_revision: 1,
          plan_sha256: planSha,
          origin_ref: "refs/heads/main",
          plan_ref: "refs/heads/udh/plan/abc",
          promoted_ref: "refs/udh/promoted/abc",
          base_commit_sha: commitSha,
          promoted_commit_sha: commitSha,
          integration_run_id: integRunId,
          integration_run_revision: 3,
          artifact_digest: specSha,
          f05_evidence_id: evId,
          smoke_evidence_id: evId,
          delivery: deliveryObj("DELIVERED", false, 3),
        },
      })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return json({ git_status: currentGit })
    }
    if (url.startsWith("/api/jobs")) {
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  expect(await screen.findByText(/Branch do plano ativa/i)).toBeInTheDocument()
  expect(screen.getByText(/Árvore de trabalho limpa/i)).toBeInTheDocument()
  expect(screen.getByText(/histórico de commits truncado/i)).toBeInTheDocument()

  fireEvent.click(screen.getByText(/Arquivos alterados \(2\)/i))
  expect(
    screen.getByText(/src\/<script>bad<\/script>\/\[oculto\]\.ts/)
  ).toBeInTheDocument()
  expect(screen.getByText(/binário \/ indisponível/i)).toBeInTheDocument()
  expect(screen.getByText(/lista de arquivos truncada/i)).toBeInTheDocument()
  expect(document.body.innerHTML).not.toContain(token)

  expect(
    screen.getByText(/promoção só é liberada após a entrega.*DELIVERED/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /promover branch do plano/i })
  ).not.toBeInTheDocument()

  stage = "DELIVERED"
  fireEvent.click(screen.getByRole("button", { name: /atualizar plano/i }))

  const promoteBtn = await screen.findByRole("button", {
    name: /promover branch do plano/i,
  })
  const promoteCheckbox = screen.getByRole("checkbox", {
    name: /promover esta branch/i,
  })
  expect(promoteCheckbox).not.toBeChecked()
  expect(promoteBtn).toBeDisabled()

  fireEvent.click(promoteCheckbox)
  expect(promoteBtn).toBeEnabled()
  fireEvent.click(promoteBtn)

  expect(
    await screen.findByText(/refs\/udh\/promoted\/abc/)
  ).toBeInTheDocument()
  expect(promoteCalls).toBe(1)
  expect(
    screen.getByRole("button", { name: /executar próximo passo/i })
  ).toBeDisabled()
})

it("handles dirty worktree, 409 HANDOFF_INTEGRITY_VIOLATION, OTHER_PLAN_ACTIVE, WORKSPACE_BUSY, and ABANDONED", async () => {
  vi.stubGlobal("fetch", request)
  let currentGitResponse: () => Response = () =>
    json({
      git_status: gitStatusObj("ACTIVE", { worktree_clean: false }),
    })

  request.mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "PENDING", 0),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: null,
        },
      })
    }
    if (
      url.startsWith("/api/plans/A.legacy/git/abandon") &&
      method === "POST"
    ) {
      currentGitResponse = () => json({ git_status: gitStatusObj("ABANDONED") })
      return json({
        abandonment: {
          status: "ABANDONED",
          reason_code: "PLAN_BRANCH_ABANDONED",
          already_abandoned: false,
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          approval_revision: 1,
          plan_sha256: planSha,
          origin_ref: "refs/heads/main",
          plan_ref: "refs/heads/udh/plan/abc",
          abandoned_ref: "refs/udh/abandoned/abc",
          base_commit_sha: commitSha,
          abandoned_commit_sha: commitSha,
          ticket_states: { T1: "PENDING" },
          integration_state: null,
        },
      })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return currentGitResponse()
    }
    if (url.startsWith("/api/jobs")) {
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  expect(
    await screen.findByText(/409 HANDOFF_INTEGRITY_VIOLATION/i)
  ).toBeInTheDocument()
  const abandonBtn = screen.getByRole("button", {
    name: /abandonar branch do plano/i,
  })
  expect(abandonBtn).toBeDisabled()

  currentGitResponse = () => json({ git_status: gitStatusObj("NOT_STARTED") })
  fireEvent.click(screen.getByRole("button", { name: /atualizar estado git/i }))
  expect(
    await screen.findByText(/Branch ainda não iniciada/i)
  ).toBeInTheDocument()

  currentGitResponse = () =>
    json(
      {
        reason_code: "WORKSPACE_BUSY",
        explanation: { what_happened: "Workspace em uso por outra operação." },
      },
      409
    )
  fireEvent.click(screen.getByRole("button", { name: /atualizar estado git/i }))
  expect(
    await screen.findByText(/Workspace em uso por outra operação\./i)
  ).toBeInTheDocument()

  currentGitResponse = () =>
    json({ git_status: gitStatusObj("OTHER_PLAN_ACTIVE") })
  fireEvent.click(screen.getByRole("button", { name: /atualizar estado git/i }))
  expect(
    await screen.findByText(/outro plano ativo no workspace/i)
  ).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /executar próximo passo/i })
  ).toBeDisabled()

  currentGitResponse = () =>
    json({ git_status: gitStatusObj("ACTIVE", { worktree_clean: true }) })
  fireEvent.click(screen.getByRole("button", { name: /atualizar estado git/i }))
  const abandonCheck = await screen.findByRole("checkbox", {
    name: /abandonar esta branch/i,
  })
  expect(abandonCheck).not.toBeChecked()
  fireEvent.click(abandonCheck)
  fireEvent.click(
    screen.getByRole("button", { name: /abandonar branch do plano/i })
  )

  expect(
    await screen.findByText(/refs\/udh\/abandoned\/abc/)
  ).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /executar próximo passo/i })
  ).toBeDisabled()
})

it("handles concurrent abandon 409, WORKSPACE_UNCONFIGURED notice, FAILED/CANCELLED jobs, and 401 refusal", async () => {
  vi.stubGlobal("fetch", request)
  let gitResp: () => Response = () =>
    json({ git_status: gitStatusObj("ACTIVE", { worktree_clean: true }) })
  let jobsList: unknown[] = []
  let headStatus = 200

  request.mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      if (headStatus !== 200) {
        return json(
          {
            reason_code: "UNAUTHORIZED",
            explanation: { what_happened: "Token expirado." },
          },
          headStatus
        )
      }
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "PENDING", 0),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: null,
        },
      })
    }
    if (
      url.startsWith("/api/plans/A.legacy/git/abandon") &&
      method === "POST"
    ) {
      return json(
        {
          reason_code: "HANDOFF_INTEGRITY_VIOLATION",
          explanation: {
            what_happened: "Alterações locais detectadas no workspace.",
            safe_next_action: "Limpe o workspace e tente novamente.",
          },
        },
        409
      )
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      return gitResp()
    }
    if (url.startsWith("/api/jobs?kind=PLAN_RUN_NEXT")) {
      return json({
        jobs: jobsList,
        total: jobsList.length,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))

  const abandonCheck = await screen.findByRole("checkbox", {
    name: /abandonar esta branch/i,
  })
  fireEvent.click(abandonCheck)
  fireEvent.click(
    screen.getByRole("button", { name: /abandonar branch do plano/i })
  )
  expect(
    await screen.findByText(/Alterações locais detectadas no workspace\./i)
  ).toBeInTheDocument()

  gitResp = () =>
    json(
      {
        reason_code: "WORKSPACE_UNCONFIGURED",
        explanation: { what_happened: "Configure --workspace no servidor." },
      },
      409
    )
  const reqId = `plan:A.legacy:1:${planSha}:${runId2}`
  jobsList = [
    planJob("FAILED", reqId, {
      error: {
        error: "Falha",
        reason_code: "PLAN_ORCHESTRATION_UNCONFIGURED",
        explanation: {
          what_happened: `Gateway não configurado ${token}`,
          safe_next_action: "Configure o gateway.",
        },
      },
    }),
  ]
  fireEvent.click(screen.getByRole("button", { name: /atualizar plano/i }))

  expect(await screen.findByText(/WORKSPACE_UNCONFIGURED/i)).toBeInTheDocument()
  expect(
    screen.getByText(/Gateway não configurado \[oculto\]/i)
  ).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /executar próximo passo/i })
  ).toBeEnabled()

  jobsList = [planJob("CANCELLED", reqId)]
  fireEvent.click(screen.getByRole("button", { name: /atualizar plano/i }))
  expect(
    await screen.findByText(
      /Cancelada\. Consulte o plano antes de continuar\./i
    )
  ).toBeInTheDocument()

  headStatus = 401
  fireEvent.click(screen.getByRole("button", { name: /atualizar plano/i }))
  expect(await screen.findByText(/sessão foi recusada/i)).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /executar próximo passo/i })
  ).toBeDisabled()
})

it("sends exactly one GET /git per plan load or refresh without self-collision", async () => {
  vi.stubGlobal("fetch", request)
  let gitCalls = 0

  request.mockImplementation(async (input) => {
    const url = String(input)
    if (url === "/api/plans?limit=10") {
      return json({ plans: [head("A.legacy")], next_after_change_id: null })
    }
    if (url === "/api/plans/A.legacy/head") {
      return json({ head: head("A.legacy") })
    }
    if (url.startsWith("/api/plans/A.legacy/snapshot")) {
      return json({
        snapshot: {
          head: head("A.legacy"),
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticket("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticket("T1"),
              run: runObj(runId1, "PENDING", 0),
              contract: { ticket_id: "T1" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [],
            },
          ],
          integration: null,
        },
      })
    }
    if (url.startsWith("/api/plans/A.legacy/git")) {
      gitCalls += 1
      return json({
        git_status: gitStatusObj("ACTIVE", { worktree_clean: true }),
      })
    }
    if (url.startsWith("/api/jobs?kind=PLAN_RUN_NEXT")) {
      return json({ jobs: [], total: 0, limit: 50, offset: 0, has_more: false })
    }
    return json({}, 404)
  })

  render(<PlansWorkspace token={token} />)
  fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))
  expect(await screen.findByText(/Branch do plano ativa/i)).toBeInTheDocument()
  expect(gitCalls).toBe(1)

  fireEvent.click(screen.getByRole("button", { name: /atualizar plano/i }))
  await waitFor(() => expect(gitCalls).toBe(2))
  await new Promise((r) => setTimeout(r, 30))
  expect(gitCalls).toBe(2)
})

it.each([401, 403])(
  "renders refusal alert and halts polling when PLAN_RUN_NEXT job polling fails with %i",
  async (status) => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      vi.stubGlobal("fetch", request)
      let pollCalls = 0
      const activeJob = planJob(
        "RUNNING",
        `plan:A.legacy:1:${planSha}:${runId2}`
      )

      request.mockImplementation(async (input) => {
        const url = String(input)
        if (url === "/api/plans?limit=10") {
          return json({
            plans: [head("A.legacy")],
            next_after_change_id: null,
          })
        }
        if (url === "/api/plans/A.legacy/head") {
          return json({ head: head("A.legacy") })
        }
        if (url.startsWith("/api/plans/A.legacy/snapshot")) {
          return json({
            snapshot: {
              head: head("A.legacy"),
              plan: {
                change_id: "A.legacy",
                spec_version: "1.0.0",
                spec_sha256: specSha,
                tickets: [ticket("T1")],
              },
              plan_sha256: planSha,
              tickets: [
                {
                  ticket: ticket("T1"),
                  run: runObj(runId1, "IN_PROGRESS", 1),
                  contract: { ticket_id: "T1" },
                  contract_sha256: specSha,
                  acceptance: null,
                  attempts: [],
                },
              ],
              integration: null,
            },
          })
        }
        if (url.startsWith("/api/plans/A.legacy/git")) {
          return json({
            git_status: gitStatusObj("ACTIVE", { worktree_clean: true }),
          })
        }
        if (url.startsWith("/api/jobs?kind=PLAN_RUN_NEXT")) {
          return json({
            jobs: [activeJob],
            total: 1,
            limit: 50,
            offset: 0,
            has_more: false,
          })
        }
        if (url === `/api/jobs/${activeJob.job_id}`) {
          pollCalls += 1
          return json({ error: { message: "Refused" } }, status)
        }
        return json({}, 404)
      })

      render(<PlansWorkspace token={token} />)
      fireEvent.click(await screen.findByRole("button", { name: /A\.legacy/i }))
      expect(
        await screen.findByText(/Operação de execução: Em andamento/i)
      ).toBeInTheDocument()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000)
      })

      const refusalAlert = await screen.findByText(/A sessão foi recusada/i)
      expect(refusalAlert.closest('[role="alert"]')).toBeInTheDocument()
      expect(pollCalls).toBe(1)
      expect(
        screen.getByRole("button", { name: /executar próximo passo/i })
      ).toBeDisabled()
      expect(
        screen.getByRole("button", { name: /atualizar plano/i })
      ).toBeDisabled()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000)
      })
      expect(pollCalls).toBe(1)
    } finally {
      vi.useRealTimers()
    }
  }
)
