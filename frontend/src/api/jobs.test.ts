import { afterEach, expect, it, vi } from "vitest"
import { createJobsClient, parseJobResponse } from "./jobs"
const id = "00000000-0000-4000-8000-000000000001"
const uuid = "00000000-0000-4000-8000-000000000002"
const identity = `discovery:${id}:discover:${uuid}`
const job = (request_id = identity) => ({
  job_id: "job-1",
  kind: "DISCOVERY_ROUND",
  status: "RUNNING",
  request_id,
  run_id: null,
  cancel_requested: false,
  created_at: "2026-12-14",
  started_at: null,
  finished_at: null,
  result: null,
  error: null,
})
const request = vi.fn<typeof fetch>()
afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})
it("recovers only jobs correlated to the selected session and follows pagination", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({
        jobs: [job(`discovery:${uuid}:discover:${uuid}`)],
        limit: 50,
        offset: 0,
        total: 51,
        has_more: true,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        jobs: [job()],
        limit: 50,
        offset: 50,
        total: 51,
        has_more: false,
      })
    )
    .mockImplementation(async () =>
      Response.json({
        jobs: [],
        limit: 50,
        offset: 0,
        total: 0,
        has_more: false,
      })
    )
  expect(
    await createJobsClient("fixture").recover(id, new AbortController().signal)
  ).toHaveLength(1)
  expect(request.mock.calls[1]?.[0]).toContain("offset=50")
})
it.each(["QUEUED", "RUNNING", "FAILED", "CANCELLED"])(
  "accepts a correlated %s job",
  (status) => {
    expect(parseJobResponse({ job: { ...job(), status } }, id).status).toBe(
      status
    )
  }
)
it("rejects mismatched identities, unknown states and incomplete success", () => {
  expect(() =>
    parseJobResponse({ job: job(`discovery:${uuid}:discover:${uuid}`) }, id)
  ).toThrow()
  expect(() =>
    parseJobResponse({ job: { ...job(), status: "COMPLETE" } }, id)
  ).toThrow()
  expect(() =>
    parseJobResponse({ job: { ...job(), status: "SUCCEEDED" } }, id)
  ).toThrow()
})

it("accepts success only with a complete session result for the same resource", () => {
  const session = {
    session_id: id,
    change_id: "agenda",
    revision: 2,
    status: "DISCOVERY",
    rounds: 1,
    discovery_attempts: 1,
    draft_attempts: 0,
    ready_for_document_review: true,
    snapshot_sha256: null,
    open_gaps: [],
    draft: null,
    approval: null,
    handoff: null,
  }
  expect(
    parseJobResponse(
      { job: { ...job(), status: "SUCCEEDED", result: { session } } },
      id
    ).result?.revision
  ).toBe(2)
  expect(() =>
    parseJobResponse(
      {
        job: {
          ...job(),
          status: "SUCCEEDED",
          result: { session: { ...session, session_id: uuid } },
        },
      },
      id
    )
  ).toThrow()
})

it("preserves the Core explanation of a failed job while redacting the session token", () => {
  const failed = {
    ...job(),
    status: "FAILED",
    error: {
      error: "Configuração ausente",
      reason_code: "OPENSPEC_CLI_UNCONFIGURED",
      explanation: {
        what_happened: "CLI indisponível",
        safe_next_action: "Configure o OpenSpec. fixture-secret",
      },
    },
  }
  const parsed = parseJobResponse({ job: failed }, id, (text) =>
    text.replaceAll("fixture-secret", "[oculto]")
  )
  expect(parsed.error?.explanation).toEqual({
    what_happened: "CLI indisponível",
    safe_next_action: "Configure o OpenSpec. [oculto]",
  })
})
