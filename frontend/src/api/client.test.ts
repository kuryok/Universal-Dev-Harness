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

it("preserves the status and safe ADR-025 fields without echoing the token", async () => {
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
    explanation: {
      what_happened: "A execução sumiu",
      safe_next_action: "[oculto]",
    },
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
