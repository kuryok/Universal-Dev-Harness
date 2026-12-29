import { afterEach, expect, it, vi } from "vitest"

import { createClient } from "./client"
import { createUdhApi } from "./endpoints"

const token = "b".repeat(64)
const runId = "00000000-0000-4000-8000-000000000010"
const sessionId = "00000000-0000-4000-8000-000000000020"
const deliveryId = "00000000-0000-4000-8000-000000000030"
const jobId = "00000000-0000-4000-8000-000000000040"
const request = vi.fn<typeof fetch>()

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("maps core, discovery, plans, delivery, dependencies, knowledge and jobs endpoints with same-origin headers", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() =>
    Promise.resolve(Response.json({ ok: true }, { status: 200 }))
  )

  const api = createUdhApi(createClient(token))

  await api.core.doctor({ includeDb: true, includeProviders: false })
  await api.core.runConformance({ adapter: "pi", request_id: "r1" })
  await api.core.startRun(runId, 0, "r2")
  await api.discovery.createSession({ change_id: "c1", idea: "app" })
  await api.discovery.startRound(sessionId, 1, "r3")
  await api.plans.listPlans({ limit: 10 })
  await api.plans.runNext("c1", {
    spec_version: "1",
    spec_sha256: "c".repeat(64),
    approval_revision: 1,
    plan_sha256: "d".repeat(64),
    request_id: "r4",
  })
  await api.delivery.listProtectedApps()
  await api.delivery.getDeliveryGuide(deliveryId)
  await api.dependencies.get(runId)
  await api.knowledge.listDocs()
  await api.knowledge.listSkills("DISCOVER")
  await api.jobs.cancelJob(jobId)

  expect(request.mock.calls.map(([p]) => p)).toEqual([
    "/api/doctor?include_db=true&include_providers=false",
    "/api/doctor/conformance",
    `/api/runs/${runId}/start`,
    "/api/discovery/sessions",
    `/api/discovery/sessions/${sessionId}/discover`,
    "/api/plans?limit=10",
    "/api/plans/c1/run-next",
    "/api/protected-apps",
    `/api/deliveries/${deliveryId}/guide`,
    `/api/runs/${runId}/dependencies`,
    "/api/docs",
    "/api/skills?phase=DISCOVER",
    `/api/jobs/${jobId}/cancel`,
  ])

  for (const [, opts] of request.mock.calls) {
    expect(opts).toMatchObject({
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      headers: { "X-UDH-Token": token },
    })
  }
})
