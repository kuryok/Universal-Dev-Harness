import { afterEach, expect, it, vi } from "vitest"
import { createDiscoveryClient, answerDigest, parseSession } from "./discovery"

const id = "00000000-0000-4000-8000-000000000001"
const token = "test-session-token"
const request = vi.fn<typeof fetch>()
const signal = () => new AbortController().signal
const session = () => ({
  session_id: id,
  change_id: "agenda",
  revision: 0,
  status: "DISCOVERY",
  rounds: 0,
  discovery_attempts: 0,
  draft_attempts: 0,
  ready_for_document_review: false,
  snapshot_sha256: null,
  open_gaps: [],
  draft: null,
  approval: null,
  handoff: null,
})
afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("creates and reads the server session and uses the actual pagination envelope", async () => {
  vi.stubGlobal("fetch", request)
  request
    .mockResolvedValueOnce(
      Response.json({ session: session() }, { status: 201 })
    )
    .mockResolvedValueOnce(Response.json({ session: session() }))
    .mockResolvedValueOnce(
      Response.json({
        sessions: [],
        total: 0,
        limit: 10,
        offset: 0,
        has_more: false,
      })
    )
  const api = createDiscoveryClient(token)
  expect(
    (await api.create({ change_id: "agenda", idea: "Uma agenda" }, signal()))
      .session_id
  ).toBe(id)
  expect((await api.get(id, signal())).status).toBe("DISCOVERY")
  expect((await api.list(0, signal())).total).toBe(0)
  expect(request.mock.calls.map(([path]) => path)).toEqual([
    "/api/discovery/sessions",
    `/api/discovery/sessions/${id}`,
    "/api/discovery/sessions?limit=10&offset=0",
  ])
})
it("rejects unsafe revisions, enums and foreign resource identifiers before writing", async () => {
  expect(() =>
    parseSession({ ...session(), revision: 9007199254740992 })
  ).toThrow()
  expect(() => parseSession({ ...session(), status: "APPROVED" })).toThrow()
  vi.stubGlobal("fetch", request)
  await expect(
    createDiscoveryClient(token).answer(
      "//evil.invalid",
      0,
      "g1",
      "Sim",
      signal()
    )
  ).rejects.toThrow()
  expect(request).not.toHaveBeenCalled()
})
it("hashes the exact UTF-8 saved answer, including accents and line breaks", async () => {
  expect(await answerDigest("Olá\nSim ")).toBe(
    "cd23a8e49e7ed0ee5c95022230cd8a182580d6047fd5ed38d8b194457be694a1"
  )
})
it.each([400, 401, 403, 404, 409, 413, 503])(
  "preserves failure status %i without repeating a mutation",
  async (status) => {
    vi.stubGlobal("fetch", request)
    request.mockResolvedValueOnce(
      Response.json(
        {
          reason_code: "DISCOVERY_UNCONFIGURED",
          explanation: { what_happened: token },
        },
        { status }
      )
    )
    await expect(
      createDiscoveryClient(token).answer(id, 3, "g1", "Sim", signal())
    ).rejects.toMatchObject({
      status,
      explanation: { what_happened: "[oculto]" },
    })
    expect(request).toHaveBeenCalledTimes(1)
  }
)
it("binds approval and confirmation to the displayed revision and exact hash", async () => {
  vi.stubGlobal("fetch", request)
  request.mockImplementation(async () => Response.json({ session: session() }))
  const api = createDiscoveryClient(token)
  const digest = "b".repeat(64)
  await api.confirm(id, 4, "g1", digest, signal())
  await api.approve(id, 5, digest, "pessoa-local", signal())
  expect(JSON.parse(String(request.mock.calls[0]?.[1]?.body))).toEqual({
    expected_revision: 4,
    gap_id: "g1",
    answer_sha256: digest,
  })
  expect(JSON.parse(String(request.mock.calls[1]?.[1]?.body))).toEqual({
    expected_revision: 5,
    snapshot_sha256: digest,
    approval_ref: "pessoa-local",
  })
})
