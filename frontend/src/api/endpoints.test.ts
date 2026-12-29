import { afterEach, expect, it, vi } from "vitest"

import { createClient } from "./client"
import { createUdhApi } from "./endpoints"
import { validateOpenRouterAuthorizeUrl } from "./endpoints/core"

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
