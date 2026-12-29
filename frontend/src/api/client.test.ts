import { afterEach, expect, it, vi } from "vitest"

import { ApiError, createClient, isSessionRefusalError } from "./client"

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
      referrerPolicy: "no-referrer",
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

it("rejects path traversal, double slashes, percent-encoding, backslashes, fragments, control chars, and embedded tokens before calling fetch", async () => {
  vi.stubGlobal("fetch", request)
  const specialToken = "tok+raw/val=secret_9876543210"
  const encodedToken = encodeURIComponent(specialToken)
  const client = createClient(specialToken)

  const invalidPaths = [
    "/api/../etc",
    "/api/runs/../../settings/providers",
    "/api/runs/.",
    "/api/runs/..",
    "/api//overview",
    "/api/runs%2f1",
    "/api/runs/a%2e%2e/b",
    "/api/runs\\1",
    "/api/overview#frag",
    "/api/overview\u0000",
    "/api/overview\r\n",
    "/api/overview\u007f",
    "/api/overview/",
    "http://127.0.0.1:8787/api/overview",
    "/settings/providers",
    `/api/overview?token=${specialToken}`,
    `/api/overview?token=${encodedToken}`,
  ]

  for (const badPath of invalidPaths) {
    await expect(
      client.get(badPath),
      `expected rejection for ${JSON.stringify(badPath)}`
    ).rejects.toMatchObject({
      status: null,
      message: "Caminho de API inválido.",
    })
  }
  expect(request).not.toHaveBeenCalled()
})

it("keeps token private, detects raw and URL-encoded tokens via containsToken, and redacts error.message, invalid reasonCode, and all explanation fields", async () => {
  vi.stubGlobal("fetch", request)
  const specialToken = "tok+raw/val=secret_9876543210"
  const encodedToken = encodeURIComponent(specialToken)
  const client = createClient(specialToken)

  expect("token" in client).toBe(false)
  expect(Object.keys(client)).not.toContain("token")
  expect(client.containsToken(specialToken)).toBe(true)
  expect(client.containsToken(`url?q=${encodedToken}`)).toBe(true)
  expect(client.containsToken("safe-string")).toBe(false)

  request.mockResolvedValueOnce(
    Response.json(
      {
        error: `Falha contendo ${specialToken} e ${encodedToken}`,
        reason_code: "invalid reason code!",
        explanation: {
          what_happened: `Aconteceu ${specialToken}`,
          why_it_matters: `Importa ${encodedToken}`,
          what_was_verified: `Verificado ${specialToken}`,
          safe_next_action: `Ação ${encodedToken}`,
          category: `CAT_${specialToken}`,
          category_label: `Label ${encodedToken}`,
          severity: `sev-${specialToken}`,
          unblock_note: `Nota ${encodedToken}`,
          reason_code: "lowercase_bad",
          allows_bypass: false,
        },
      },
      { status: 403 }
    )
  )

  let caught: unknown = null
  try {
    await client.get("/api/overview")
  } catch (err) {
    caught = err
  }

  expect(caught).toBeInstanceOf(ApiError)
  const apiErr = caught as ApiError
  expect(apiErr.status).toBe(403)
  expect(apiErr.reasonCode).toBeNull()
  expect(apiErr.message).toBe("Falha contendo [oculto] e [oculto]")
  expect(apiErr.explanation).toEqual({
    what_happened: "Aconteceu [oculto]",
    why_it_matters: "Importa [oculto]",
    what_was_verified: "Verificado [oculto]",
    safe_next_action: "Ação [oculto]",
    category: "CAT_[oculto]",
    category_label: "Label [oculto]",
    severity: "sev-[oculto]",
    unblock_note: "Nota [oculto]",
    allows_bypass: false,
  })
  expect(JSON.stringify(apiErr.explanation)).not.toContain(specialToken)
  expect(JSON.stringify(apiErr.explanation)).not.toContain(encodedToken)

  // Uppercase token echoed inside reason_code must also be stripped
  const upperToken = "SECRET_UPPER_TOKEN_123456"
  const upperClient = createClient(upperToken)
  request.mockResolvedValueOnce(
    Response.json(
      {
        error: "Erro",
        reason_code: `ERR_${upperToken}`,
        explanation: {
          reason_code: `EXP_${upperToken}`,
          what_happened: "Detalhe",
        },
      },
      { status: 400 }
    )
  )
  await expect(upperClient.get("/api/overview")).rejects.toMatchObject({
    status: 400,
    reasonCode: null,
    explanation: {
      what_happened: "Detalhe",
    },
  })
})

it("uses referrerPolicy no-referrer for GET and same-origin for POST, PUT, and DELETE", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(() => Promise.resolve(Response.json({ ok: true })))

  const client = createClient(fixture)
  await client.get("/api/overview")
  await client.post("/api/runs", { spec_id: "s1" })
  await client.put("/api/settings/providers/local_discovery", { port: 11434 })
  await client.del("/api/settings/providers/local_discovery", {})

  expect(request).toHaveBeenCalledTimes(4)
  const [getInit, postInit, putInit, delInit] = request.mock.calls.map(
    ([, init]) => init
  )

  expect(getInit).toMatchObject({
    method: "GET",
    referrerPolicy: "no-referrer",
    mode: "same-origin",
    credentials: "omit",
    redirect: "error",
    cache: "no-store",
  })
  for (const [method, init] of [
    ["POST", postInit],
    ["PUT", putInit],
    ["DELETE", delInit],
  ] as const) {
    expect(init).toMatchObject({
      method,
      referrerPolicy: "same-origin",
      mode: "same-origin",
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-UDH-Token": fixture,
      },
    })
  }
})

it("distinguishes caller AbortError from timeout and warns about unknown Core outcome on mutation timeouts", async () => {
  vi.stubGlobal("fetch", request)
  const client = createClient(fixture)

  request.mockImplementation(
    (_input, init) =>
      new Promise<Response>((_resolve, reject) => {
        const sig = init?.signal
        if (sig?.aborted) {
          reject(sig.reason)
          return
        }
        sig?.addEventListener("abort", () => {
          reject(sig.reason)
        })
      })
  )

  // Caller abort -> isAbort: true, isTimeout: false
  const caller = new AbortController()
  const abortedPromise = client.get("/api/overview", caller.signal, 5_000)
  caller.abort()
  await expect(abortedPromise).rejects.toMatchObject({
    status: null,
    reasonCode: "REQUEST_ABORTED",
    isAbort: true,
    isTimeout: false,
  })

  // GET timeout -> isTimeout: true, isAbort: false, REQUEST_TIMEOUT
  await expect(
    client.get("/api/overview", undefined, 15)
  ).rejects.toMatchObject({
    status: null,
    reasonCode: "REQUEST_TIMEOUT",
    isAbort: false,
    isTimeout: true,
  })

  // Mutation timeout -> isTimeout: true, MUTATION_TIMEOUT_UNKNOWN + unknown-outcome warning
  let mutationErr: unknown = null
  try {
    await client.post("/api/runs", { spec_id: "s1" }, undefined, 15)
  } catch (err) {
    mutationErr = err
  }
  expect(mutationErr).toBeInstanceOf(ApiError)
  const err = mutationErr as ApiError
  expect(err.isTimeout).toBe(true)
  expect(err.isAbort).toBe(false)
  expect(err.reasonCode).toBe("MUTATION_TIMEOUT_UNKNOWN")
  expect(err.message).toMatch(/resultado no Core é desconhecido/i)

  // isSessionRefusalError classification
  expect(
    isSessionRefusalError(new ApiError(401, {}, "Unauth", "TOKEN_REQUIRED"))
  ).toBe(true)
  expect(
    isSessionRefusalError(new ApiError(403, {}, "Invalid", "TOKEN_INVALID"))
  ).toBe(true)
  expect(
    isSessionRefusalError(new ApiError(403, {}, "Origin", "ORIGIN_DENIED"))
  ).toBe(true)
  expect(
    isSessionRefusalError(
      new ApiError(403, {}, "Domain", "PROTECTED_ACCESS_DENIED")
    )
  ).toBe(false)
  expect(
    isSessionRefusalError(
      new ApiError(403, {}, "PDF", "PDF_ENCRYPTED_FORBIDDEN")
    )
  ).toBe(false)
})
