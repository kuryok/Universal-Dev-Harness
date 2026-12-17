import { afterEach, expect, it, vi } from "vitest"
import { createPlanJobsClient, parsePlanJobResponse } from "./plan-jobs"

const token = "secret-token"
const specSha = "b".repeat(64)
const planSha = "c".repeat(64)
const otherPlanSha = "d".repeat(64)
const commitSha = "e".repeat(40)
const uuid1 = "00000000-0000-4000-8000-000000000001"
const uuid2 = "00000000-0000-4000-8000-000000000002"
const runId = "00000000-0000-4000-8000-000000000003"
const evId = "00000000-0000-4000-8000-000000000004"

const generation = {
  change_id: "A.legacy",
  spec_version: "1.0.0",
  spec_sha256: specSha,
  approval_revision: 1,
  plan_sha256: planSha,
}

const identity = `plan:A.legacy:1:${planSha}:${uuid1}`

const rawJob = (overrides: Record<string, unknown> = {}) => ({
  job_id: "job-plan-1",
  kind: "PLAN_RUN_NEXT",
  status: "RUNNING",
  request_id: identity,
  run_id: null,
  cancel_requested: false,
  created_at: "2026-12-16T10:00:00Z",
  started_at: null,
  finished_at: null,
  result: null,
  error: null,
  ...overrides,
})

const validResult = (overrides: Record<string, unknown> = {}) => ({
  status: "AWAITING_INDEPENDENT_REVIEW",
  change_id: "A.legacy",
  spec_version: "1.0.0",
  spec_sha256: specSha,
  approval_revision: 1,
  plan_sha256: planSha,
  reason_code: "AWAITING_INDEPENDENT_REVIEW",
  requires_independent_review: true,
  ticket_id: "T1",
  run_id: runId,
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
    what_happened: "Ticket T1 executado " + token,
    safe_next_action: "Realize revisão independente F-02.",
  },
  ...overrides,
})

const request = vi.fn<typeof fetch>()
afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it.each(["QUEUED", "RUNNING", "FAILED", "CANCELLED"])(
  "accepts correlated PLAN_RUN_NEXT job in state %s",
  (status) => {
    const parsed = parsePlanJobResponse({ job: rawJob({ status }) }, generation)
    expect(parsed.status).toBe(status)
  }
)

it("parses direct PlanRunNextResult on SUCCEEDED and redacts token", () => {
  const parsed = parsePlanJobResponse(
    {
      job: rawJob({
        status: "SUCCEEDED",
        result: validResult(),
      }),
    },
    generation,
    (text) => text.replaceAll(token, "[oculto]"),
    token
  )
  expect(parsed.result?.status).toBe("AWAITING_INDEPENDENT_REVIEW")
  expect(parsed.result?.requires_independent_review).toBe(true)
  expect(parsed.result?.explanation?.what_happened).toBe(
    "Ticket T1 executado [oculto]"
  )
})

it("rejects mismatched generation, non-null run_id, and missing SUCCEEDED result", () => {
  expect(() =>
    parsePlanJobResponse(
      { job: rawJob({ request_id: `plan:A.legacy:2:${planSha}:${uuid1}` }) },
      generation
    )
  ).toThrow()
  expect(() =>
    parsePlanJobResponse(
      {
        job: rawJob({ request_id: `plan:A.legacy:1:${otherPlanSha}:${uuid1}` }),
      },
      generation
    )
  ).toThrow()
  expect(() =>
    parsePlanJobResponse({ job: rawJob({ run_id: runId }) }, generation)
  ).toThrow()
  expect(() =>
    parsePlanJobResponse({ job: rawJob({ status: "SUCCEEDED" }) }, generation)
  ).toThrow()
  expect(() =>
    parsePlanJobResponse(
      {
        job: rawJob({
          status: "SUCCEEDED",
          result: validResult({ plan_sha256: otherPlanSha }),
        }),
      },
      generation
    )
  ).toThrow()
})

it("preserves reasonCode and redacted explanation on FAILED jobs", () => {
  const parsed = parsePlanJobResponse(
    {
      job: rawJob({
        status: "FAILED",
        error: {
          error: "Conflito",
          reason_code: "HANDOFF_INTEGRITY_VIOLATION",
          explanation: {
            what_happened: "Falha " + token,
            safe_next_action: "Verifique o workspace.",
          },
        },
      }),
    },
    generation,
    (text) => text.replaceAll(token, "[oculto]"),
    token
  )
  expect(parsed.error?.reasonCode).toBe("HANDOFF_INTEGRITY_VIOLATION")
  expect(parsed.error?.explanation.what_happened).toBe("Falha [oculto]")
})

it("recovers only PLAN_RUN_NEXT jobs for the active plan generation across pages", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({
        jobs: [
          rawJob({
            job_id: "other-gen",
            request_id: `plan:A.legacy:2:${planSha}:${uuid2}`,
          }),
        ],
        limit: 50,
        offset: 0,
        total: 51,
        has_more: true,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        jobs: [rawJob({ job_id: "match-1" })],
        limit: 50,
        offset: 50,
        total: 51,
        has_more: false,
      })
    )

  const jobs = await createPlanJobsClient(token).recover(
    generation,
    new AbortController().signal
  )
  expect(jobs.map((j) => j.job_id)).toEqual(["match-1"])
  expect(request.mock.calls.map(([u]) => u)).toEqual([
    "/api/jobs?kind=PLAN_RUN_NEXT&limit=50&offset=0",
    "/api/jobs?kind=PLAN_RUN_NEXT&limit=50&offset=50",
  ])
})
