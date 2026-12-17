import { afterEach, expect, it, vi } from "vitest"

import { createClient } from "./client"

const fixture = "a".repeat(64)
const id = "00000000-0000-4000-8000-000000000001"
const request = vi.fn<typeof fetch>()

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("sends only same-origin GET requests with the UDH header", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({
        health: {
          status_label: "Pronto",
          checks_total: 4,
          checks_ready: 4,
          alerts: [],
        },
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        runs: [],
        limit: 10,
        offset: 10,
        has_more: false,
        total: 10,
      })
    )
    .mockResolvedValueOnce(
      Response.json({
        run: {
          run_id: id,
          spec_id: "sample",
          spec_version: "1",
          state: "PENDING",
          created_at: "2026-12-12",
        },
        delivery: { delivery_stage: "PENDING" },
      })
    )

  const client = createClient(fixture)
  const signal = new AbortController().signal
  await client.overview(signal)
  await client.runs(10, 10, signal)
  await client.detail(id, signal)

  expect(request.mock.calls.map(([path]) => path)).toEqual([
    "/api/overview",
    "/api/runs?limit=10&offset=10",
    "/api/runs/" + id,
  ])
  for (const [, options] of request.mock.calls) {
    expect(options).toMatchObject({
      method: "GET",
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      headers: { "X-UDH-Token": fixture },
    })
  }
  await expect(client.detail("//example.invalid", signal)).rejects.toThrow()
  expect(request).toHaveBeenCalledTimes(3)
})

it("preserves the status, reasonCode, and safe ADR-025 fields without echoing the token", async () => {
  vi.stubGlobal("fetch", request)
  request.mockResolvedValueOnce(
    Response.json(
      {
        reason_code: "RUN_NOT_FOUND",
        explanation: {
          what_happened: "A execução sumiu",
          safe_next_action: fixture,
        },
      },
      { status: 404 }
    )
  )

  await expect(
    createClient(fixture).detail(id, new AbortController().signal)
  ).rejects.toMatchObject({
    status: 404,
    reasonCode: "RUN_NOT_FOUND",
    explanation: {
      what_happened: "A execução sumiu",
      safe_next_action: "[oculto]",
    },
  })
})

it("allows dot inside valid path segments and blocks traversal, empty segments, and encoded paths", async () => {
  const { createTransport } = await import("./client")
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({ ok: true })))
  const transport = createTransport(fixture)
  const signal = new AbortController().signal

  await transport.request("/api/plans/A.legacy/head", signal)
  await transport.request(
    "/api/plans/plan.v1/snapshot?spec_version=1.0.0&spec_sha256=" +
      "b".repeat(64),
    signal
  )
  await transport.request("/api/plans/approve-input", signal)
  expect(request).toHaveBeenCalledTimes(3)

  for (const invalidPath of [
    "/api/plans/..",
    "/api/plans/.",
    "/api/plans/a..b/head",
    "/api/plans//head",
    "/api/plans/A.legacy/",
    "/api/plans/%2e%2e/head",
    "/api/plans/a\\b",
    "/api/plans/a\nb",
    "/api/plans?",
    "/api/plans?a=1?b=2",
    "https://example.invalid/api/plans",
  ]) {
    await expect(transport.request(invalidPath, signal)).rejects.toMatchObject({
      status: null,
    })
  }
  expect(request).toHaveBeenCalledTimes(3)
})

it("sanitizes invalid or token-leaking reason_code values on ApiError", async () => {
  const { createTransport } = await import("./client")
  const secretToken = "SECRET_TOKEN_XYZ"
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json(
        {
          reason_code: "MANAGED_LOCAL_GIT_DISABLED",
          explanation: { what_happened: "Desabilitado" },
        },
        { status: 409 }
      )
    )
    .mockResolvedValueOnce(
      Response.json(
        {
          reason_code: secretToken,
          explanation: { what_happened: "Erro" },
        },
        { status: 409 }
      )
    )
    .mockResolvedValueOnce(
      Response.json(
        {
          reason_code: "invalid lowercase code",
          explanation: { what_happened: "Erro" },
        },
        { status: 400 }
      )
    )

  const transport = createTransport(secretToken)
  const signal = new AbortController().signal

  await expect(
    transport.request("/api/plans/alpha/git", signal)
  ).rejects.toMatchObject({
    status: 409,
    reasonCode: "MANAGED_LOCAL_GIT_DISABLED",
  })
  await expect(
    transport.request("/api/plans/alpha/git", signal)
  ).rejects.toMatchObject({
    status: 409,
    reasonCode: null,
  })
  await expect(
    transport.request("/api/plans/alpha/git", signal)
  ).rejects.toMatchObject({
    status: 400,
    reasonCode: null,
  })
})

it("sends a JSON mutation once and treats a lost response as unknown", async () => {
  const { createTransport } = await import("./client")
  vi.stubGlobal("fetch", request)
  request.mockRejectedValueOnce(new TypeError(fixture))
  await expect(
    createTransport(fixture).request(
      "/api/discovery/sessions",
      new AbortController().signal,
      { idea: "Agenda" }
    )
  ).rejects.toMatchObject({ status: null })
  expect(request).toHaveBeenCalledTimes(1)
  expect(request.mock.calls[0]?.[1]).toMatchObject({
    method: "POST",
    referrerPolicy: "same-origin",
    credentials: "omit",
    redirect: "error",
    mode: "same-origin",
    headers: { "Content-Type": "application/json", "X-UDH-Token": fixture },
    body: JSON.stringify({ idea: "Agenda" }),
  })
})
