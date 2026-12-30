import { afterEach, expect, it, vi } from "vitest"

import { ApiError, createClient } from "./client"
import { createUdhApi } from "./endpoints"
import { validateOpenRouterAuthorizeUrl } from "./endpoints/core"
import {
  validatePreviewLaunchUrl,
  validateProtectedAccessUrl,
} from "./endpoints/delivery"

const token = "b".repeat(64)
const runId = "00000000-0000-4000-8000-000000000010"
const sessionId = "00000000-0000-4000-8000-000000000020"
const deliveryId = "00000000-0000-4000-8000-000000000030"
const jobId = "00000000-0000-4000-8000-000000000040"
const hex24 = "0123456789abcdef01234567"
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

it("queries the general and free catalogs and scopes OAuth to the local provider endpoints", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({})))

  const { core } = createUdhApi(createClient(token))
  await core.listModels("anthropic")
  await core.freeModels("openrouter_free")
  await core.startProviderOAuth("openrouter_free")
  await core.startProviderOAuth("openrouter_free", true)
  await core.startProviderOAuth("openrouter")
  await core.startProviderOAuth("openrouter", false)
  await core.startProviderOAuth("openrouter", true)
  await core.getProviderOAuthSession("openrouter", sessionId)

  expect(
    request.mock.calls.map(([path, init]) => [init?.method, path, init?.body])
  ).toEqual([
    ["GET", "/api/models?provider=anthropic", undefined],
    ["GET", "/api/models/free?provider=openrouter_free", undefined],
    ["POST", "/api/settings/providers/openrouter_free/oauth/start", "{}"],
    ["POST", "/api/settings/providers/openrouter_free/oauth/start", "{}"],
    ["POST", "/api/settings/providers/openrouter/oauth/start", "{}"],
    ["POST", "/api/settings/providers/openrouter/oauth/start", "{}"],
    [
      "POST",
      "/api/settings/providers/openrouter/oauth/start",
      '{"confirm_paid_usage":true}',
    ],
    ["GET", `/api/settings/providers/openrouter/oauth/${sessionId}`, undefined],
  ])
  for (const [, opts] of request.mock.calls) {
    expect(opts).toMatchObject({
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
      headers: { "X-UDH-Token": token },
    })
  }
})

it("sends typed provider configuration, test, and delete payloads", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({})))

  const { core } = createUdhApi(createClient(token))
  await core.configureProvider("local_discovery", {
    port: 11434,
    default_model: "llama3.2",
  })
  await core.configureProvider("openrouter", {
    api_key: "sk-or-v1-testkey123",
    allow_paid_usage: true,
    max_calls_per_run: 8,
    max_output_tokens: 2048,
    max_total_tokens_per_run: 50000,
    max_cost_usd_per_run: 2.5,
  })
  await core.configureProvider("openai", { max_cost_usd_per_run: null })
  await core.testProvider("openai", "gpt-4o-mini")
  await core.testProvider("local_discovery")
  await core.deleteProvider("openai")

  expect(
    request.mock.calls.map(([path, init]) => [init?.method, path, init?.body])
  ).toEqual([
    [
      "PUT",
      "/api/settings/providers/local_discovery",
      '{"port":11434,"default_model":"llama3.2"}',
    ],
    [
      "PUT",
      "/api/settings/providers/openrouter",
      '{"api_key":"sk-or-v1-testkey123","allow_paid_usage":true,"max_calls_per_run":8,"max_output_tokens":2048,"max_total_tokens_per_run":50000,"max_cost_usd_per_run":2.5}',
    ],
    ["PUT", "/api/settings/providers/openai", '{"max_cost_usd_per_run":null}'],
    ["POST", "/api/settings/providers/openai/test", '{"model":"gpt-4o-mini"}'],
    ["POST", "/api/settings/providers/local_discovery/test", "{}"],
    ["DELETE", "/api/settings/providers/openai", "{}"],
  ])
})

it("strictly validates OpenRouter OAuth authorize_url and rejects forged or secret-bearing URLs", () => {
  const state = "a".repeat(64)
  const challenge = "A".repeat(43)
  const callback = `http://127.0.0.1:8765/auth/openrouter/callback/${state}`
  const buildUrl = (
    base: string,
    params: Record<string, string> = {
      callback_url: callback,
      code_challenge: challenge,
      code_challenge_method: "S256",
    }
  ) => `${base}?${new URLSearchParams(params).toString()}`

  const valid = validateOpenRouterAuthorizeUrl(
    buildUrl("https://openrouter.ai/auth"),
    {
      expectedOrigin: "http://127.0.0.1:8765",
      forbiddenSecrets: [token, "sk-or-secret-key-999"],
    }
  )
  expect(valid.ok).toBe(true)

  const invalidCases = [
    null,
    "",
    "javascript:alert(1)",
    buildUrl("http://openrouter.ai/auth"),
    buildUrl("https://evil.example/auth"),
    buildUrl("https://openrouter.ai.evil.example/auth"),
    buildUrl("https://openrouter.ai/auth/other"),
    buildUrl("https://user:pass@openrouter.ai/auth"),
    buildUrl("https://@openrouter.ai/auth"),
    `${buildUrl("https://openrouter.ai/auth")}#frag`,
    `${buildUrl("https://openrouter.ai/auth")}#`,
    buildUrl("https://openrouter.ai/auth", {
      callback_url: callback,
      code_challenge: challenge,
      code_challenge_method: "plain",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: callback,
      code_challenge: "too-short",
      code_challenge_method: "S256",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: callback,
      code_challenge: challenge,
      code_challenge_method: "S256",
      extra: "1",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: `https://evil.example/auth/openrouter/callback/${state}`,
      code_challenge: challenge,
      code_challenge_method: "S256",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: `http://127.0.0.1:8765/auth/openrouter/callback/${state}?foo=bar`,
      code_challenge: challenge,
      code_challenge_method: "S256",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: `http://127.0.0.1:9999/auth/openrouter/callback/${state}`,
      code_challenge: challenge,
      code_challenge_method: "S256",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: `http://127.0.0.1:8765/auth/openrouter/callback/${token}`,
      code_challenge: challenge,
      code_challenge_method: "S256",
    }),
    buildUrl("https://openrouter.ai/auth", {
      callback_url: callback,
      code_challenge: `${"B".repeat(20)}sk-or-secret-key-999${"C".repeat(10)}`,
      code_challenge_method: "S256",
    }),
  ]

  for (const candidate of invalidCases) {
    const result = validateOpenRouterAuthorizeUrl(candidate, {
      expectedOrigin: "http://127.0.0.1:8765",
      forbiddenSecrets: [token, "sk-or-secret-key-999"],
    })
    expect(result.ok, `expected rejection for ${String(candidate)}`).toBe(false)
  }
})

it("strictly validates preview launch_url (B3.6) and rejects adversarial or secret-bearing URLs", () => {
  const client = createClient(token)
  const grant = "G".repeat(32)
  const opts = {
    expectedOrigin: "http://127.0.0.1:8787",
    containsSecret: client.containsToken,
  }

  const validUrl = `http://p-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`
  expect(validatePreviewLaunchUrl(validUrl, opts)).toEqual({
    ok: true,
    url: validUrl,
  })

  const invalidCases = [
    null,
    "",
    ` ${validUrl}`,
    "javascript:alert(1)",
    `https://p-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://127.0.0.1:8787/_udh_preview_auth?grant=${grant}`,
    `http://a-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://p-1234.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://p-0123456789abcdef0123456z.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://p-${hex24}0.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://p-${hex24}.localhost.evil.test:8787/_udh_preview_auth?grant=${grant}`,
    `http://p-${hex24}.localhost/_udh_preview_auth?grant=${grant}`,
    `http://p-${hex24}.localhost:9999/_udh_preview_auth?grant=${grant}`,
    `http://user:pass@p-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `http://@p-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `${validUrl}#frag`,
    `${validUrl}#`,
    `http://p-${hex24}.localhost:8787\\_udh_preview_auth?grant=${grant}`,
    `http://p-${hex24}.localhost:8787/_udh/auth?grant=${grant}`,
    `${validUrl}&extra=1`,
    `${validUrl}&grant=${grant}`,
    `http://p-${hex24}.localhost:8787/_udh_preview_auth?grant=short`,
    `${validUrl}\r\n`,
    `http://p-${hex24}.localhost:8787/_udh_preview_auth?grant=${token}`,
  ]

  for (const candidate of invalidCases) {
    const res = validatePreviewLaunchUrl(candidate, opts)
    expect(res.ok, `expected preview rejection for ${String(candidate)}`).toBe(
      false
    )
  }
})

it("strictly validates protected app access_url (B3.8) and rejects adversarial or secret-bearing URLs", () => {
  const client = createClient(token)
  const grant = "A".repeat(32)
  const opts = {
    expectedOrigin: "http://127.0.0.1:8787",
    containsSecret: client.containsToken,
  }

  const validUrl = `http://a-${hex24}.localhost:8787/_udh/auth?grant=${grant}`
  expect(validateProtectedAccessUrl(validUrl, opts)).toEqual({
    ok: true,
    url: validUrl,
  })

  const invalidCases = [
    null,
    "",
    `${validUrl} `,
    "javascript:alert(1)",
    `https://a-${hex24}.localhost:8787/_udh/auth?grant=${grant}`,
    `http://127.0.0.1:8787/_udh/auth?grant=${grant}`,
    `http://p-${hex24}.localhost:8787/_udh/auth?grant=${grant}`,
    `http://a-short.localhost:8787/_udh/auth?grant=${grant}`,
    `http://a-${hex24}.localhost.evil.test:8787/_udh/auth?grant=${grant}`,
    `http://a-${hex24}.localhost/_udh/auth?grant=${grant}`,
    `http://a-${hex24}.localhost:9999/_udh/auth?grant=${grant}`,
    `http://user:pass@a-${hex24}.localhost:8787/_udh/auth?grant=${grant}`,
    `http://@a-${hex24}.localhost:8787/_udh/auth?grant=${grant}`,
    `${validUrl}#frag`,
    `http://a-${hex24}.localhost:8787\\_udh/auth?grant=${grant}`,
    `http://a-${hex24}.localhost:8787/_udh_preview_auth?grant=${grant}`,
    `${validUrl}&extra=1`,
    `${validUrl}&grant=${grant}`,
    `http://a-${hex24}.localhost:8787/_udh/auth?grant=short`,
    `${validUrl}\u0000`,
    `http://a-${hex24}.localhost:8787/_udh/auth?grant=${token}`,
  ]

  for (const candidate of invalidCases) {
    const res = validateProtectedAccessUrl(candidate, opts)
    expect(
      res.ok,
      `expected protected access rejection for ${String(candidate)}`
    ).toBe(false)
  }
})

it("rejects invalid UUIDs, hex24 preview IDs, traversal segments, and unsafe revisions before calling fetch", async () => {
  vi.stubGlobal("fetch", request)
  const api = createUdhApi(createClient(token))

  const calls: Array<() => unknown> = [
    // runId
    () => api.core.startRun("../../settings/providers", 0),
    () => api.core.verifyRun("not-a-uuid"),
    () => api.dependencies.get("../runs"),
    () => api.delivery.startPreview("bad/run"),
    () =>
      api.delivery.exportDelivery("../../settings/providers", "a".repeat(64)),
    () => api.plans.getRunContract("00000000-0000-4000-8000-INVALID00001"),
    // sessionId
    () => api.discovery.getSession("../../settings/providers"),
    () => api.discovery.startRound("bad-session", 0),
    () => api.core.getProviderOAuthSession("openrouter", "../bad"),
    () =>
      api.plans.approveInput({
        session_id: "not-uuid",
        tasks: {},
        task_details: {},
      }),
    // deliveryId
    () => api.delivery.getDelivery("../../settings/providers"),
    () => api.delivery.getDeliveryEvents("bad-delivery"),
    () => api.delivery.getDeliveryGuide("a/b"),
    () =>
      api.delivery.markDeliveryStale("bad-id", {
        expected_revision: 1,
        reason_code: "STALE",
        detail: "d",
      }),
    // jobId
    () => api.jobs.getJob("../../settings/providers"),
    () => api.jobs.cancelJob("not-a-job-uuid"),
    () => api.jobs.createJob({ kind: "VERIFY_RUN", run_id: "../bad" }),
    // previewId (must be 24 lowercase hex)
    () => api.delivery.issuePreviewGrant("../../settings/providers"),
    () => api.delivery.stopPreview(runId),
    () => api.delivery.issuePreviewGrant("0123456789abcdef0123456"),
    () => api.delivery.stopPreview(hex24.toUpperCase()),
    // segments & revisions
    () => api.delivery.getProtectedApp("../escape"),
    () => api.plans.getHead("../../escape"),
    () => api.knowledge.getSkill("../skill", "DISCOVER"),
    () => api.core.startRun(runId, -1),
    () => api.delivery.removeProtectedApp("my-app", 1.5),
  ]

  for (const invoke of calls) {
    expect(() => invoke()).toThrow(ApiError)
  }
  expect(request).not.toHaveBeenCalled()
})

it("maps discovery change-request endpoints and validates UUIDs/revisions before calling fetch", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({})))
  const api = createUdhApi(createClient(token))
  const crId = "00000000-0000-4000-8000-000000000090"
  const snap = "e".repeat(64)

  await api.discovery.createChangeRequest(
    sessionId,
    3,
    snap,
    "Ajustar requisito.",
    "req-cr-1"
  )
  await api.discovery.withdrawChangeRequest(
    sessionId,
    4,
    snap,
    crId,
    "req-wd-1"
  )

  expect(
    request.mock.calls.map(([path, init]) => [init?.method, path, init?.body])
  ).toEqual([
    [
      "POST",
      `/api/discovery/sessions/${sessionId}/change-requests`,
      JSON.stringify({
        request_id: "req-cr-1",
        expected_revision: 3,
        snapshot_sha256: snap,
        reason: "Ajustar requisito.",
      }),
    ],
    [
      "POST",
      `/api/discovery/sessions/${sessionId}/change-requests/withdraw`,
      JSON.stringify({
        request_id: "req-wd-1",
        expected_revision: 4,
        snapshot_sha256: snap,
        change_request_id: crId,
      }),
    ],
  ])

  for (const [, opts] of request.mock.calls) {
    expect(opts).toMatchObject({
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      headers: { "X-UDH-Token": token },
    })
  }

  request.mockReset()
  expect(() =>
    api.discovery.createChangeRequest("bad-session", 1, snap, "Motivo")
  ).toThrow(ApiError)
  expect(() =>
    api.discovery.createChangeRequest(sessionId, -1, snap, "Motivo")
  ).toThrow(ApiError)
  expect(() =>
    api.discovery.withdrawChangeRequest(sessionId, 1, snap, "bad-cr-id")
  ).toThrow(ApiError)
  expect(request).not.toHaveBeenCalled()

  request.mockImplementation(() => Promise.resolve(Response.json({})))
  await api.discovery.startDraftRevision(sessionId, 5, snap, crId, "req-rev-1")
  expect(request.mock.calls).toHaveLength(1)
  expect(request.mock.calls[0][0]).toBe(
    `/api/discovery/sessions/${sessionId}/change-requests/revise`
  )
  expect(request.mock.calls[0][1]).toMatchObject({
    method: "POST",
    mode: "same-origin",
    credentials: "omit",
    redirect: "error",
    headers: { "X-UDH-Token": token },
    body: JSON.stringify({
      request_id: "req-rev-1",
      expected_revision: 5,
      snapshot_sha256: snap,
      change_request_id: crId,
    }),
  })
  request.mockReset()
  expect(() => api.discovery.startDraftRevision("bad", 1, snap, crId)).toThrow(
    ApiError
  )
  expect(() =>
    api.discovery.startDraftRevision(sessionId, -1, snap, crId)
  ).toThrow(ApiError)
  expect(() =>
    api.discovery.startDraftRevision(sessionId, 1, snap, "bad-cr-id")
  ).toThrow(ApiError)
  expect(request).not.toHaveBeenCalled()
})

it("maps project endpoints with same-origin headers and rejects invalid project IDs locally", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({})))
  const projId = "00000000-0000-4000-8000-000000000077"
  const api = createUdhApi(createClient(token))

  await api.projects.list()
  await api.projects.create({
    name: "Projeto B",
    description: "Isolado",
    request_id: "req-proj-b",
  })
  await api.projects.get("default")
  await api.projects.get(projId)
  await api.projects.select(projId)

  expect(
    request.mock.calls.map(([path, init]) => [init?.method, path, init?.body])
  ).toEqual([
    ["GET", "/api/projects", undefined],
    [
      "POST",
      "/api/projects",
      JSON.stringify({
        name: "Projeto B",
        description: "Isolado",
        request_id: "req-proj-b",
      }),
    ],
    ["GET", "/api/projects/default", undefined],
    ["GET", `/api/projects/${projId}`, undefined],
    ["POST", `/api/projects/${projId}/select`, "{}"],
  ])

  for (const [, opts] of request.mock.calls) {
    expect(opts).toMatchObject({
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      headers: { "X-UDH-Token": token },
    })
  }

  request.mockReset()
  for (const badId of ["../etc", "bad-id", "DEFAULT", "a/b"]) {
    expect(() => api.projects.get(badId)).toThrow(ApiError)
    expect(() => api.projects.select(badId)).toThrow(ApiError)
  }
  expect(request).not.toHaveBeenCalled()
})
