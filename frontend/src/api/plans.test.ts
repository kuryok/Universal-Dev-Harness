import { afterEach, expect, it, vi } from "vitest"
import { ApiError } from "./client"
import {
  createPlansClient,
  orderTicketsByStage,
  planDeliverRequestId,
  planRunNextRequestId,
} from "./plans"

const token = "a".repeat(64)
const specSha = "b".repeat(64)
const planSha = "c".repeat(64)
const otherSha = "d".repeat(64)
const commitSha = "e".repeat(40)
const runId = "00000000-0000-4000-8000-000000000001"
const integRunId = "00000000-0000-4000-8000-000000000002"
const evidenceId = "00000000-0000-4000-8000-000000000003"
const request = vi.fn<typeof fetch>()

const generation = {
  change_id: "A.legacy",
  spec_version: "1.0.0",
  spec_sha256: specSha,
  approval_revision: 1,
  plan_sha256: planSha,
}

const ticketObj = (id: string, depends_on: string[] = []) => ({
  id,
  objective: `Implementar ${id}`,
  coverage: [{ task_id: "T1", criterion_id: "C1" }],
  depends_on,
  checks: ["pytest"],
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

it("lists plans with cursor pagination supporting dots and approve-input", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({
        plans: [
          {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            revision: 1,
            active_plan_sha256: planSha,
          },
        ],
        next_after_change_id: "A.legacy",
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        plans: [
          {
            change_id: "approve-input",
            spec_version: "1",
            spec_sha256: otherSha,
            revision: 2,
            active_plan_sha256: null,
          },
        ],
        next_after_change_id: null,
      })
    )

  const client = createPlansClient(token)
  const signal = new AbortController().signal
  const page1 = await client.list(null, signal)
  const page2 = await client.list(page1.next_after_change_id, signal)

  expect(page1.plans[0]?.change_id).toBe("A.legacy")
  expect(page2.plans[0]?.active_plan_sha256).toBeNull()
  expect(request.mock.calls.map(([url]) => url)).toEqual([
    "/api/plans?limit=10",
    "/api/plans?limit=10&after_change_id=A.legacy",
  ])
})

it("reads head, plan, snapshot, integration-run, attempts, delivery, and git status", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({
        head: {
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          revision: 1,
          active_plan_sha256: planSha,
        },
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        plan: {
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          tickets: [ticketObj("T2", ["T1"]), ticketObj("T1")],
        },
        plan_sha256: planSha,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        snapshot: {
          head: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            revision: 1,
            active_plan_sha256: planSha,
          },
          plan: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            tickets: [ticketObj("T2", ["T1"]), ticketObj("T1")],
          },
          plan_sha256: planSha,
          tickets: [
            {
              ticket: ticketObj("T2", ["T1"]),
              run: runObj(runId, "IN_PROGRESS", 1),
              contract: { ticket_id: "T2" },
              contract_sha256: specSha,
              acceptance: null,
              attempts: [
                {
                  id: 1,
                  run_id: runId,
                  run_revision: 1,
                  attempt_number: 1,
                  request_id: "att-1",
                  adapter: "pi",
                  outcome: "TEST_FAILED",
                  phase: "verify_step",
                  summary: "Falhou check " + token,
                  evidence_sha256: null,
                  failed_checks: ["pytest"],
                  duration_seconds: 1.42,
                  created_at: "2026-12-16T10:01:00Z",
                },
              ],
            },
          ],
          integration: {
            change_id: "A.legacy",
            spec_version: "1.0.0",
            spec_sha256: specSha,
            approval_revision: 1,
            plan_sha256: planSha,
            integration_run_id: integRunId,
            request_id: "integ-1",
            created_at: "2026-12-16T10:02:00Z",
            run: runObj(integRunId, "DONE", 2),
          },
        },
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        integration: null,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        attempts: [
          {
            id: 2,
            run_id: runId,
            run_revision: 1,
            attempt_number: 2,
            request_id: "att-2",
            adapter: "opencode",
            outcome: "VERIFIED_PASS",
            phase: "post_verify_integrity",
            summary: "Tudo certo",
            evidence_sha256: otherSha,
            failed_checks: [],
            duration_seconds: 0.75,
            created_at: "2026-12-16T10:03:00Z",
          },
        ],
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        run: runObj(integRunId, "DONE", 2),
        delivery: {
          run_id: integRunId,
          run_state: "DONE",
          run_revision: 2,
          delivery_stage: "ACCEPTED",
          current_artifact_digest: specSha,
          artifact_intact: true,
          latest_promotion_evidence_id: evidenceId,
          latest_at: {},
          latest_smoke: {},
          at_passed: true,
          smoke_passed: true,
          has_stale_evidences: false,
          has_unknown_pendencies: false,
          can_deliver: true,
          environment_verified: "debian-13",
          delivery_mode: "preview-protected-demo",
          unverified_targets: [],
        },
        block_explanation: null,
        delivery_explanation: {
          what_happened: "Pronto para entrega",
          safe_next_action: "Registrar entrega",
        },
        previews: [],
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        git_status: {
          state: "ACTIVE",
          change_id: "A.legacy",
          spec_version: "1.0.0",
          spec_sha256: specSha,
          approval_revision: 1,
          plan_sha256: planSha,
          plan_id: specSha,
          runs_id: otherSha,
          origin_ref: "refs/heads/main",
          plan_ref: "refs/heads/udh/plan/abc",
          record_ref: null,
          base_commit_sha: commitSha,
          tip_commit_sha: commitSha,
          head_ref: "refs/heads/udh/plan/abc",
          head_commit_sha: commitSha,
          worktree_clean: true,
          commits: [commitSha],
          commits_truncated: true,
          changed_files: [
            { path: "src/app.py", status: "M", additions: 10, deletions: 2 },
            {
              path: "assets/logo.png",
              status: "A",
              additions: null,
              deletions: null,
            },
          ],
          files_truncated: true,
          files_changed: 2,
          total_additions: 10,
          total_deletions: 2,
        },
      })
    )

  const client = createPlansClient(token)
  const signal = new AbortController().signal

  const head = await client.head("A.legacy", signal)
  expect(head.revision).toBe(1)

  const planData = await client.plan("A.legacy", signal, {
    spec_version: "1.0.0",
    spec_sha256: specSha,
  })
  expect(
    orderTicketsByStage(planData.plan.tickets, (t) => t).map(
      ({ item, stage }) => [item.id, stage]
    )
  ).toEqual([
    ["T1", 1],
    ["T2", 2],
  ])

  const snap = await client.snapshot(generation, signal)
  expect(snap.tickets[0]?.attempts[0]?.summary).toBe("Falhou check [oculto]")

  expect(
    await client.integrationRun(
      {
        change_id: "A.legacy",
        spec_version: "1.0.0",
        spec_sha256: specSha,
        approval_revision: 1,
      },
      signal
    )
  ).toBeNull()

  const attempts = await client.attempts(runId, signal)
  expect(attempts[0]?.duration_seconds).toBe(0.75)

  const delivery = await client.integrationDelivery(integRunId, signal)
  expect(delivery.delivery.can_deliver).toBe(true)

  const git = await client.gitStatus(generation, signal)
  expect(git.state).toBe("ACTIVE")
  expect(git.changed_files[1]?.additions).toBeNull()
  expect(git.commits_truncated).toBe(true)
  expect(git.files_truncated).toBe(true)
})

it("rejects unsafe revision integers, mismatched IDs, and invokes onRefused on 401/403", async () => {
  vi.stubGlobal("fetch", request)
  const onRefused = vi.fn()
  const client = createPlansClient(token, onRefused)
  const signal = new AbortController().signal

  request.mockResolvedValueOnce(
    Response.json({
      head: {
        change_id: "A.legacy",
        spec_version: "1.0.0",
        spec_sha256: specSha,
        revision: Number.MAX_SAFE_INTEGER + 1,
        active_plan_sha256: null,
      },
    })
  )
  await expect(client.head("A.legacy", signal)).rejects.toMatchObject({
    status: null,
    explanation: {
      what_happened: expect.stringContaining("segurança"),
    },
  })

  request.mockResolvedValueOnce(
    Response.json({
      head: {
        change_id: "other-plan",
        spec_version: "1.0.0",
        spec_sha256: specSha,
        revision: 1,
        active_plan_sha256: null,
      },
    })
  )
  await expect(client.head("A.legacy", signal)).rejects.toBeInstanceOf(ApiError)

  request.mockResolvedValueOnce(
    Response.json(
      {
        reason_code: "MANAGED_LOCAL_GIT_DISABLED",
        explanation: {
          what_happened: "Git local gerenciado desabilitado.",
          safe_next_action: "Inicie com --managed-local-git.",
        },
      },
      { status: 409 }
    )
  )
  await expect(client.gitStatus(generation, signal)).rejects.toMatchObject({
    status: 409,
    reasonCode: "MANAGED_LOCAL_GIT_DISABLED",
  })

  request.mockResolvedValueOnce(Response.json({}, { status: 403 }))
  await expect(client.list(null, signal)).rejects.toMatchObject({ status: 403 })
  expect(onRefused).toHaveBeenCalledTimes(1)
})

it("sends runNext, deliver, promoteGit, and abandonGit once with same-origin policy and handles idempotency/409", async () => {
  vi.stubGlobal("fetch", request)
  const client = createPlansClient(token)
  const signal = new AbortController().signal

  const reqId = planRunNextRequestId(generation)
  expect(reqId).toMatch(
    new RegExp(`^plan:A\\.legacy:1:${planSha}:[0-9a-f-]{36}$`)
  )
  expect(reqId.length).toBeLessThanOrEqual(256)

  const deliverId = planDeliverRequestId(integRunId)
  expect(deliverId).toMatch(
    new RegExp(`^plan-deliver:${integRunId}:[0-9a-f-]{36}$`)
  )

  const deliveryPayload = {
    run_id: integRunId,
    run_state: "DONE",
    run_revision: 3,
    delivery_stage: "DELIVERED",
    current_artifact_digest: specSha,
    artifact_intact: true,
    latest_promotion_evidence_id: evidenceId,
    latest_at: {},
    latest_smoke: {},
    at_passed: true,
    smoke_passed: true,
    has_stale_evidences: false,
    has_unknown_pendencies: false,
    can_deliver: false,
    environment_verified: "debian-13",
    delivery_mode: "preview-protected-demo",
    unverified_targets: [],
  }

  request
    .mockResolvedValueOnce(Response.json({ job: { job_id: "j-1" } }))
    .mockResolvedValueOnce(
      Response.json({
        completion: {
          sequence: 1,
          run_id: integRunId,
          revision: 3,
          operation: "deliver",
          kind: "transition",
          to_state: "DONE",
          request_id: deliverId,
          created_at: "2026-12-16T10:10:00Z",
          actor_route: "/api/runs/deliver",
          schema_version: 13,
        },
        delivery: deliveryPayload,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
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
          f05_evidence_id: evidenceId,
          smoke_evidence_id: evidenceId,
          delivery: deliveryPayload,
        },
      })
    )
    .mockResolvedValueOnce(
      Response.json({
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
          ticket_states: { T1: "DONE" },
          integration_state: null,
        },
      })
    )

  await client.runNext(generation, reqId, signal)
  const delivered = await client.deliver(integRunId, 2, deliverId, signal)
  expect(delivered.delivery.delivery_stage).toBe("DELIVERED")
  const promo = await client.promoteGit(generation, signal)
  expect(promo.status).toBe("ALREADY_PROMOTED")
  const aband = await client.abandonGit(generation, signal)
  expect(aband.status).toBe("ABANDONED")

  for (const [, init] of request.mock.calls) {
    expect(init).toMatchObject({
      method: "POST",
      referrerPolicy: "same-origin",
      credentials: "omit",
    })
  }

  request.mockRejectedValueOnce(new TypeError("network lost"))
  await expect(client.runNext(generation, reqId, signal)).rejects.toMatchObject(
    {
      status: null,
    }
  )
  expect(request).toHaveBeenCalledTimes(5)

  await expect(
    client.deliver(integRunId, Number.MAX_SAFE_INTEGER + 1, deliverId, signal)
  ).rejects.toBeInstanceOf(ApiError)
  expect(request).toHaveBeenCalledTimes(5)
})
