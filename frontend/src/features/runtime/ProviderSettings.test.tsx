import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import { createClient } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import type { ProviderId, ProviderRecord } from "@/api/types"
import { ProviderSettings } from "@/features/runtime/ProviderSettings"

const token = "a".repeat(64)
const oauthSessionId = "00000000-0000-4000-8000-000000000091"
const oauthSessionId2 = "00000000-0000-4000-8000-000000000092"
const validState = "c".repeat(64)
const validChallenge = "A".repeat(43)
const validAuthorizeUrl = `https://openrouter.ai/auth?${new URLSearchParams({
  callback_url: `http://127.0.0.1:8765/auth/openrouter/callback/${validState}`,
  code_challenge: validChallenge,
  code_challenge_method: "S256",
}).toString()}`

const request = vi.fn<typeof fetch>()

function ok(body: unknown, status = 200) {
  return Response.json(body, { status })
}

function makeApi() {
  vi.stubGlobal("fetch", request)
  return createUdhApi(createClient(token))
}

function makeSevenProviders(
  overrides: Partial<Record<ProviderId, Partial<ProviderRecord>>> = {}
): ProviderRecord[] {
  const base: ProviderRecord[] = [
    {
      provider_id: "local_discovery",
      label: "Descoberta Local (Ollama loopback)",
      mode: "local",
      host: "127.0.0.1",
      configured: true,
      enabled: true,
      auth_mode: "none",
      has_secret: false,
      port: 11434,
      default_model: "llama3.2",
      availability: "AVAILABLE",
      updated_at: "2026-12-29T10:00:00Z",
      last_tested_at: "2026-12-29T10:01:00Z",
      last_reason_code: "PROVIDER_READY",
      last_verified_models_count: 2,
      oauth_supported: false,
      allow_paid_usage: false,
      budget: null,
    },
    {
      provider_id: "openrouter_free",
      label: "OpenRouter Free",
      mode: "cloud_free",
      host: "openrouter.ai",
      configured: false,
      enabled: false,
      auth_mode: "none",
      has_secret: false,
      port: null,
      default_model: null,
      availability: "NOT_CONFIGURED",
      updated_at: null,
      last_tested_at: null,
      last_reason_code: null,
      last_verified_models_count: null,
      oauth_supported: true,
      allow_paid_usage: false,
      budget: null,
    },
    {
      provider_id: "opencode_zen_free",
      label: "OpenCode Zen Free",
      mode: "cloud_free",
      host: "opencode.ai",
      configured: false,
      enabled: false,
      auth_mode: "none",
      has_secret: false,
      port: null,
      default_model: null,
      availability: "NOT_CONFIGURED",
      updated_at: null,
      last_tested_at: null,
      last_reason_code: null,
      last_verified_models_count: null,
      oauth_supported: false,
      allow_paid_usage: false,
      budget: null,
    },
    {
      provider_id: "openrouter",
      label: "OpenRouter",
      mode: "cloud_paid",
      host: "openrouter.ai",
      configured: false,
      enabled: false,
      auth_mode: "none",
      has_secret: false,
      port: null,
      default_model: null,
      availability: "NOT_CONFIGURED",
      updated_at: null,
      last_tested_at: null,
      last_reason_code: null,
      last_verified_models_count: null,
      oauth_supported: true,
      allow_paid_usage: false,
      budget: {
        max_calls_per_run: 16,
        max_output_tokens: 4096,
        max_total_tokens_per_run: 200000,
        max_cost_usd_per_run: 1,
      },
    },
    {
      provider_id: "openai",
      label: "OpenAI",
      mode: "cloud_paid",
      host: "api.openai.com",
      configured: true,
      enabled: true,
      auth_mode: "api_key",
      has_secret: true,
      port: null,
      default_model: "gpt-4o-mini",
      availability: "UNVERIFIED",
      updated_at: "2026-12-29T10:00:00Z",
      last_tested_at: null,
      last_reason_code: "PROVIDER_COST_LIMIT_UNSUPPORTED",
      last_verified_models_count: null,
      oauth_supported: false,
      allow_paid_usage: true,
      budget: {
        max_calls_per_run: 12,
        max_output_tokens: 2048,
        max_total_tokens_per_run: 100000,
        max_cost_usd_per_run: 5,
      },
    },
    {
      provider_id: "anthropic",
      label: "Anthropic",
      mode: "cloud_paid",
      host: "api.anthropic.com",
      configured: false,
      enabled: false,
      auth_mode: "none",
      has_secret: false,
      port: null,
      default_model: null,
      availability: "NOT_CONFIGURED",
      updated_at: null,
      last_tested_at: null,
      last_reason_code: null,
      last_verified_models_count: null,
      oauth_supported: false,
      allow_paid_usage: false,
      budget: {
        max_calls_per_run: 16,
        max_output_tokens: 4096,
        max_total_tokens_per_run: 200000,
        max_cost_usd_per_run: null,
      },
    },
    {
      provider_id: "gemini",
      label: "Google Gemini",
      mode: "cloud_paid",
      host: "generativelanguage.googleapis.com",
      configured: false,
      enabled: false,
      auth_mode: "none",
      has_secret: false,
      port: null,
      default_model: null,
      availability: "NOT_CONFIGURED",
      updated_at: null,
      last_tested_at: null,
      last_reason_code: null,
      last_verified_models_count: null,
      oauth_supported: false,
      allow_paid_usage: false,
      budget: {
        max_calls_per_run: 16,
        max_output_tokens: 4096,
        max_total_tokens_per_run: 200000,
        max_cost_usd_per_run: null,
      },
    },
  ]

  return base.map((item) =>
    overrides[item.provider_id]
      ? { ...item, ...overrides[item.provider_id] }
      : item
  )
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  request.mockReset()
})

it("lists all 7 providers with status metadata, selects via list or dropdown, and clears api_key on switch", async () => {
  const providers = makeSevenProviders()
  request.mockImplementation((input) => {
    if (String(input) === "/api/settings/providers") {
      return Promise.resolve(ok({ providers, vault_status: "READY" }))
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} />)

  expect(
    await screen.findByText("Descoberta Local (Ollama loopback)")
  ).toBeInTheDocument()
  expect(screen.getByText("OpenRouter Free")).toBeInTheDocument()
  expect(screen.getByText("OpenCode Zen Free")).toBeInTheDocument()
  expect(screen.getByText("OpenRouter")).toBeInTheDocument()
  expect(screen.getByText("OpenAI")).toBeInTheDocument()
  expect(screen.getByText("Anthropic")).toBeInTheDocument()
  expect(screen.getByText("Google Gemini")).toBeInTheDocument()
  expect(screen.getByText("PROVIDER_READY")).toBeInTheDocument()
  expect(
    screen.getByText("PROVIDER_COST_LIMIT_UNSUPPORTED")
  ).toBeInTheDocument()

  // Type an API key on openrouter_free, then switch provider via card click -> key must clear immediately
  const apiKeyInput = screen.getByLabelText("Chave de API") as HTMLInputElement
  expect(apiKeyInput.type).toBe("password")
  expect(apiKeyInput.autocomplete).toBe("off")
  fireEvent.change(apiKeyInput, { target: { value: "sk-or-temp-123456" } })
  expect(apiKeyInput.value).toBe("sk-or-temp-123456")

  fireEvent.click(screen.getByRole("button", { name: /^OpenAI\b/i }))
  expect((screen.getByLabelText("Provedor") as HTMLSelectElement).value).toBe(
    "openai"
  )
  expect(
    (screen.getByLabelText("Chave de API") as HTMLInputElement).value
  ).toBe("")
  expect(
    (screen.getByLabelText("Modelo padrão") as HTMLInputElement).value
  ).toBe("gpt-4o-mini")
})

it("sends strictly conditional payloads for local_discovery, openrouter_free, and opencode_zen_free without leaking keys across modes", async () => {
  let current = makeSevenProviders({
    openrouter_free: {
      configured: true,
      enabled: true,
      auth_mode: "api_key",
      has_secret: true,
      default_model: "meta/llama:free",
      availability: "UNVERIFIED",
    },
    opencode_zen_free: {
      configured: true,
      enabled: true,
      auth_mode: "api_key",
      has_secret: true,
      default_model: "big-pickle-free",
      availability: "UNVERIFIED",
    },
  })
  const sentPuts: Array<{ url: string; body: Record<string, unknown> }> = []

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(ok({ providers: current, vault_status: "READY" }))
    }
    if (url.startsWith("/api/settings/providers/") && method === "PUT") {
      const pid = url.split("/").pop() as ProviderId
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      sentPuts.push({ url, body })
      const prev = current.find((p) => p.provider_id === pid)!
      const next: ProviderRecord = {
        ...prev,
        configured: true,
        enabled: true,
        has_secret:
          pid === "local_discovery"
            ? false
            : Boolean(body.api_key) || prev.has_secret,
        port:
          pid === "local_discovery" && typeof body.port === "number"
            ? body.port
            : prev.port,
        default_model:
          "default_model" in body
            ? (body.default_model as string | null)
            : prev.default_model,
        availability: "UNVERIFIED",
      }
      current = current.map((p) => (p.provider_id === pid ? next : p))
      return Promise.resolve(ok({ provider: next }))
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} />)
  await screen.findByText("Descoberta Local (Ollama loopback)")

  // 1) openrouter_free already has secret -> updating default_model omits blank api_key
  fireEvent.change(screen.getByLabelText("Modelo padrão"), {
    target: { value: "qwen/qwen3:free" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  await screen.findByText(/Provedor configurado no cofre/i)
  expect(sentPuts[0]).toEqual({
    url: "/api/settings/providers/openrouter_free",
    body: { default_model: "qwen/qwen3:free" },
  })

  // 2) local_discovery: validate invalid port first, then clear existing default_model -> default_model: null
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "local_discovery" },
  })
  fireEvent.change(screen.getByLabelText(/Porta local/i), {
    target: { value: "70000" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  expect(screen.getByLabelText(/Porta local/i)).toHaveAttribute(
    "aria-invalid",
    "true"
  )
  expect(sentPuts).toHaveLength(1)

  fireEvent.change(screen.getByLabelText(/Porta local/i), {
    target: { value: "11435" },
  })
  fireEvent.change(screen.getByLabelText("Modelo padrão"), {
    target: { value: "" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  await waitFor(() => expect(sentPuts).toHaveLength(2))
  expect(sentPuts[1]).toEqual({
    url: "/api/settings/providers/local_discovery",
    body: { port: 11435, default_model: null },
  })

  // 3) opencode_zen_free configured with api_key: checkbox initializes unchecked so updating model preserves api_key!
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "opencode_zen_free" },
  })
  const pubCheck = screen.getByLabelText(
    /Usar token público gratuito/i
  ) as HTMLInputElement
  expect(pubCheck.checked).toBe(false)
  fireEvent.change(screen.getByLabelText("Modelo padrão"), {
    target: { value: "minimax-m2.5-free" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  await waitFor(() => expect(sentPuts).toHaveLength(3))
  expect(sentPuts[2]).toEqual({
    url: "/api/settings/providers/opencode_zen_free",
    body: { default_model: "minimax-m2.5-free" },
  })

  // 4) opencode_zen_free with personal api_key filled -> NEVER sends use_public_token and clears api_key after save
  fireEvent.change(screen.getByLabelText("Chave de API"), {
    target: { value: "zen-personal-key-1234" },
  })
  expect(
    screen.queryByLabelText(/Usar token público gratuito/i)
  ).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  await waitFor(() => expect(sentPuts).toHaveLength(4))
  expect(sentPuts[3]).toEqual({
    url: "/api/settings/providers/opencode_zen_free",
    body: {
      api_key: "zen-personal-key-1234",
      default_model: "minimax-m2.5-free",
    },
  })
  expect(
    (screen.getByLabelText("Chave de API") as HTMLInputElement).value
  ).toBe("")
})

it("validates paid budgets, displays --allow-paid-llm and USD notices, and removes legacy USD cap on non-metered providers", async () => {
  let current = makeSevenProviders()
  const sentPuts: Array<{ url: string; body: Record<string, unknown> }> = []

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(ok({ providers: current, vault_status: "READY" }))
    }
    if (url.startsWith("/api/settings/providers/") && method === "PUT") {
      const pid = url.split("/").pop() as ProviderId
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      sentPuts.push({ url, body })
      const prev = current.find((p) => p.provider_id === pid)!
      const next: ProviderRecord = {
        ...prev,
        configured: true,
        has_secret: Boolean(body.api_key) || prev.has_secret,
        allow_paid_usage:
          typeof body.allow_paid_usage === "boolean"
            ? body.allow_paid_usage
            : prev.allow_paid_usage,
        budget: prev.budget
          ? {
              max_calls_per_run:
                typeof body.max_calls_per_run === "number"
                  ? body.max_calls_per_run
                  : prev.budget.max_calls_per_run,
              max_output_tokens:
                typeof body.max_output_tokens === "number"
                  ? body.max_output_tokens
                  : prev.budget.max_output_tokens,
              max_total_tokens_per_run:
                typeof body.max_total_tokens_per_run === "number"
                  ? body.max_total_tokens_per_run
                  : prev.budget.max_total_tokens_per_run,
              max_cost_usd_per_run:
                "max_cost_usd_per_run" in body
                  ? (body.max_cost_usd_per_run as number | null)
                  : prev.budget.max_cost_usd_per_run,
            }
          : null,
      }
      current = current.map((p) => (p.provider_id === pid ? next : p))
      return Promise.resolve(ok({ provider: next }))
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} />)
  await screen.findByText("OpenRouter")

  // Free provider does NOT render paid fields
  expect(
    screen.queryByLabelText(/Autorizar uso pago no cofre local/i)
  ).not.toBeInTheDocument()

  // Switch to paid openrouter
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openrouter" },
  })
  expect(
    screen.getByText(/não substitui a opção de inicialização/i)
  ).toBeInTheDocument()
  expect(screen.getAllByText(/--allow-paid-llm/i).length).toBeGreaterThan(0)
  expect(
    screen.getByText(/não é uma estimativa prévia da cobrança/i)
  ).toBeInTheDocument()

  // Missing API key + out-of-range limits must block submission with aria-invalid
  fireEvent.change(screen.getByLabelText(/Máximo de chamadas por execução/i), {
    target: { value: "99" },
  })
  fireEvent.change(screen.getByLabelText(/Máximo de tokens de saída/i), {
    target: { value: "10" },
  })
  fireEvent.change(
    screen.getByLabelText(/Máximo de tokens totais por execução/i),
    { target: { value: "500" } }
  )
  fireEvent.change(
    screen.getByLabelText(/Teto acumulado em USD por execução/i),
    { target: { value: "50" } }
  )
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))

  expect(screen.getByLabelText("Chave de API")).toHaveAttribute(
    "aria-invalid",
    "true"
  )
  expect(
    screen.getByLabelText(/Máximo de chamadas por execução/i)
  ).toHaveAttribute("aria-invalid", "true")
  expect(screen.getByLabelText(/Máximo de tokens de saída/i)).toHaveAttribute(
    "aria-invalid",
    "true"
  )
  expect(
    screen.getByLabelText(/Máximo de tokens totais por execução/i)
  ).toHaveAttribute("aria-invalid", "true")
  expect(
    screen.getByLabelText(/Teto acumulado em USD por execução/i)
  ).toHaveAttribute("aria-invalid", "true")
  expect(sentPuts).toHaveLength(0)

  // Fix values, clear USD cap -> null, enable consent, save
  fireEvent.change(screen.getByLabelText("Chave de API"), {
    target: { value: "sk-or-paid-12345678" },
  })
  fireEvent.click(screen.getByLabelText(/Autorizar uso pago no cofre local/i))
  fireEvent.change(screen.getByLabelText(/Máximo de chamadas por execução/i), {
    target: { value: "10" },
  })
  fireEvent.change(screen.getByLabelText(/Máximo de tokens de saída/i), {
    target: { value: "2048" },
  })
  fireEvent.change(
    screen.getByLabelText(/Máximo de tokens totais por execução/i),
    { target: { value: "80000" } }
  )
  fireEvent.change(
    screen.getByLabelText(/Teto acumulado em USD por execução/i),
    { target: { value: "" } }
  )
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))

  await waitFor(() => expect(sentPuts).toHaveLength(1))
  expect(sentPuts[0]).toEqual({
    url: "/api/settings/providers/openrouter",
    body: {
      api_key: "sk-or-paid-12345678",
      allow_paid_usage: true,
      max_calls_per_run: 10,
      max_output_tokens: 2048,
      max_total_tokens_per_run: 80000,
      max_cost_usd_per_run: null,
    },
  })

  // Switch to openai (has legacy USD cap = 5): USD input is NOT editable; warning + explicit removal button sends { max_cost_usd_per_run: null }
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openai" },
  })
  expect(
    screen.queryByLabelText(/Teto acumulado em USD por execução/i)
  ).not.toBeInTheDocument()
  expect(
    screen.getByText(/Teto legado em USD incompatível/i)
  ).toBeInTheDocument()

  // Normal save on openai does NOT send max_cost_usd_per_run or blank api_key
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))
  await waitFor(() => expect(sentPuts).toHaveLength(2))
  expect(sentPuts[1].url).toBe("/api/settings/providers/openai")
  expect(sentPuts[1].body).not.toHaveProperty("max_cost_usd_per_run")
  expect(sentPuts[1].body).not.toHaveProperty("api_key")

  // Explicit legacy USD removal sends { max_cost_usd_per_run: null }
  fireEvent.click(
    screen.getByRole("button", { name: /Remover teto legado em USD/i })
  )
  await waitFor(() => expect(sentPuts).toHaveLength(3))
  expect(sentPuts[2]).toEqual({
    url: "/api/settings/providers/openai",
    body: { max_cost_usd_per_run: null },
  })
  await waitFor(() =>
    expect(
      screen.queryByText(/Teto legado em USD incompatível/i)
    ).not.toBeInTheDocument()
  )
})

it("renders structured test diagnostics without raw dumps and confirms before deleting a provider", async () => {
  let current = makeSevenProviders()
  const deleteCalls: string[] = []

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(ok({ providers: current, vault_status: "READY" }))
    }
    if (url === "/api/settings/providers/openai/test" && method === "POST") {
      const updated: ProviderRecord = {
        ...current.find((p) => p.provider_id === "openai")!,
        availability: "INDISPONÍVEL",
        last_reason_code: "PROVIDER_AUTH_FAILED",
      }
      current = current.map((p) => (p.provider_id === "openai" ? updated : p))
      return Promise.resolve(
        ok({
          provider: updated,
          ok: false,
          availability: "INDISPONÍVEL",
          reason_code: "PROVIDER_AUTH_FAILED",
          checked_model: "gpt-4o-mini",
          models_count: 0,
          sample_models: [],
          explanation: {
            what_happened: "Autenticação recusada pelo provedor (HTTP 401).",
            safe_next_action: "Verifique a chave configurada.",
          },
        })
      )
    }
    if (url === "/api/settings/providers/openai" && method === "DELETE") {
      deleteCalls.push(url)
      const reset: ProviderRecord = {
        ...current.find((p) => p.provider_id === "openai")!,
        configured: false,
        enabled: false,
        auth_mode: "none",
        has_secret: false,
        default_model: null,
        availability: "NOT_CONFIGURED",
        allow_paid_usage: false,
        last_reason_code: null,
      }
      current = current.map((p) => (p.provider_id === "openai" ? reset : p))
      return Promise.resolve(ok({ provider: reset, deleted: true }))
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} />)
  await screen.findByText("OpenAI")

  // Explicit test
  fireEvent.click(screen.getByRole("button", { name: "Testar openai" }))
  expect(
    await screen.findByText(/Autenticação recusada pelo provedor/i)
  ).toBeInTheDocument()
  expect(screen.getByText(/Modelo testado: gpt-4o-mini/i)).toBeInTheDocument()
  expect(screen.queryByText(/"sample_models"/)).not.toBeInTheDocument()

  // Delete requires confirmation dialog
  fireEvent.click(screen.getByRole("button", { name: "Remover openai" }))
  const dialog = await screen.findByRole("dialog")
  expect(
    within(dialog).getByText(/Confirmar remoção de provedor/i)
  ).toBeInTheDocument()

  // Cancel does not call DELETE
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancelar" }))
  expect(deleteCalls).toHaveLength(0)

  // Confirm executes DELETE and updates list
  fireEvent.click(screen.getByRole("button", { name: "Remover openai" }))
  const dialog2 = await screen.findByRole("dialog")
  fireEvent.click(
    within(dialog2).getByRole("button", { name: "Confirmar remoção" })
  )
  await waitFor(() =>
    expect(deleteCalls).toEqual(["/api/settings/providers/openai"])
  )
  expect(
    await screen.findByText(/Provedor openai removido do cofre/i)
  ).toBeInTheDocument()
})

it("queries general and free catalogs on demand, fills default_model without auto-saving, and ignores stale catalog responses on provider switch", async () => {
  const providers = makeSevenProviders()
  const calledUrls: string[] = []
  let resolveSlowCatalog: ((resp: Response) => void) | null = null

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    calledUrls.push(`${method} ${url}`)

    if (url === "/api/settings/providers") {
      return Promise.resolve(ok({ providers, vault_status: "READY" }))
    }
    if (url === "/api/models/free?provider=openrouter_free") {
      return Promise.resolve(
        ok({
          provider_id: "openrouter_free",
          ok: true,
          reason_code: "PROVIDER_READY",
          models: ["meta-llama/llama-3.3:free", "qwen/qwen3:free"],
          models_count: 2,
          explanation: null,
        })
      )
    }
    if (url === "/api/models?provider=openrouter_free") {
      return new Promise<Response>((resolve) => {
        resolveSlowCatalog = resolve
      })
    }
    if (url === "/api/models?provider=anthropic") {
      return Promise.resolve(
        ok({
          provider_id: "anthropic",
          mode: "cloud_paid",
          ok: false,
          reason_code: "PROVIDER_NOT_CONFIGURED",
          models: [],
          models_count: 0,
          explanation: {
            what_happened: "Provedor anthropic ainda não configurado.",
          },
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} />)
  await screen.findByText("OpenRouter Free")

  // Free provider shows both buttons
  fireEvent.click(
    screen.getByRole("button", { name: "Consultar modelos gratuitos" })
  )
  const modelBtn = await screen.findByRole("button", {
    name: "meta-llama/llama-3.3:free",
  })
  fireEvent.click(modelBtn)

  // Selecting a model fills default_model WITHOUT calling PUT
  expect(
    (screen.getByLabelText("Modelo padrão") as HTMLInputElement).value
  ).toBe("meta-llama/llama-3.3:free")
  expect(calledUrls.some((c) => c.startsWith("PUT "))).toBe(false)

  // Start slow general catalog for openrouter_free, then quickly switch to anthropic
  fireEvent.click(screen.getByRole("button", { name: "Consultar catálogo" }))
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "anthropic" },
  })

  // Paid provider must NOT expose free models button
  expect(
    screen.queryByRole("button", { name: "Consultar modelos gratuitos" })
  ).not.toBeInTheDocument()

  // Resolve slow openrouter_free response after switching -> must be ignored!
  await act(async () => {
    resolveSlowCatalog?.(
      ok({
        provider_id: "openrouter_free",
        mode: "cloud_free",
        ok: true,
        reason_code: "PROVIDER_READY",
        models: ["stale-model:free"],
        models_count: 1,
        explanation: null,
      })
    )
    await Promise.resolve()
  })
  expect(screen.queryByText("stale-model:free")).not.toBeInTheDocument()

  // Query general catalog on paid anthropic -> shows structured error diagnostic
  fireEvent.click(screen.getByRole("button", { name: "Consultar catálogo" }))
  expect(
    await screen.findByText(/Provedor anthropic ainda não configurado/i)
  ).toBeInTheDocument()
  expect(calledUrls).toContain("GET /api/models?provider=anthropic")
  expect(
    calledUrls.some((c) => c.includes("/api/models/free?provider=anthropic"))
  ).toBe(false)

  // Empty catalog response shows EmptyNotice
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "gemini" },
  })
  request.mockImplementationOnce(() =>
    Promise.resolve(
      ok({
        provider_id: "gemini",
        mode: "cloud_paid",
        ok: true,
        reason_code: "PROVIDER_READY",
        models: [],
        models_count: 0,
        explanation: null,
      })
    )
  )
  fireEvent.click(screen.getByRole("button", { name: "Consultar catálogo" }))
  expect(
    await screen.findByText(/Nenhum modelo encontrado/i)
  ).toBeInTheDocument()
})

it("handles OpenRouter OAuth visibility, paid consent, explicit link preservation across PENDING polls, COMPLETED update, and no window.open", async () => {
  let current = makeSevenProviders()
  let pollCount = 0
  let releaseSecondPoll: (() => void) | null = null
  const calls: Array<{ method: string; url: string; body?: string }> = []
  const openSpy = vi.spyOn(window, "open").mockImplementation(() => null)

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    calls.push({
      method,
      url,
      body: typeof init?.body === "string" ? init.body : undefined,
    })

    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(ok({ providers: current, vault_status: "READY" }))
    }
    if (
      url === "/api/settings/providers/openrouter_free/oauth/start" &&
      method === "POST"
    ) {
      return Promise.resolve(
        ok({
          session_id: oauthSessionId,
          provider_id: "openrouter_free",
          status: "PENDING",
          authorize_url: validAuthorizeUrl,
          expires_in_seconds: 300,
          reason_code: null,
          provider: current.find((p) => p.provider_id === "openrouter_free"),
        })
      )
    }
    if (
      url ===
        `/api/settings/providers/openrouter_free/oauth/${oauthSessionId}` &&
      method === "GET"
    ) {
      pollCount += 1
      if (pollCount === 1) {
        return Promise.resolve(
          ok({
            session_id: oauthSessionId,
            provider_id: "openrouter_free",
            status: "PENDING",
            authorize_url: null,
            expires_in_seconds: 280,
            reason_code: null,
            provider: current.find((p) => p.provider_id === "openrouter_free"),
          })
        )
      }
      const connected: ProviderRecord = {
        ...current.find((p) => p.provider_id === "openrouter_free")!,
        configured: true,
        enabled: true,
        auth_mode: "oauth_pkce",
        has_secret: true,
        availability: "UNVERIFIED",
      }
      return new Promise<Response>((resolve) => {
        releaseSecondPoll = () => {
          current = current.map((p) =>
            p.provider_id === "openrouter_free" ? connected : p
          )
          resolve(
            ok({
              session_id: oauthSessionId,
              provider_id: "openrouter_free",
              status: "COMPLETED",
              authorize_url: null,
              expires_in_seconds: 0,
              reason_code: "OAUTH_CONNECTED",
              provider: connected,
            })
          )
        }
      })
    }
    if (
      url === "/api/settings/providers/openrouter/oauth/start" &&
      method === "POST"
    ) {
      return Promise.resolve(
        ok({
          session_id: oauthSessionId2,
          provider_id: "openrouter",
          status: "PENDING",
          authorize_url: validAuthorizeUrl,
          expires_in_seconds: 300,
          reason_code: null,
          provider: current.find((p) => p.provider_id === "openrouter"),
        })
      )
    }
    if (
      url === `/api/settings/providers/openrouter/oauth/${oauthSessionId2}` &&
      method === "GET"
    ) {
      return Promise.resolve(
        ok({
          session_id: oauthSessionId2,
          provider_id: "openrouter",
          status: "PENDING",
          authorize_url: null,
          expires_in_seconds: 290,
          reason_code: null,
          provider: current.find((p) => p.provider_id === "openrouter"),
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} pollIntervalMs={15} />)
  await screen.findByText("OpenRouter Free")

  // OAuth hidden for non-OpenRouter providers
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openai" },
  })
  expect(
    screen.queryByRole("button", { name: /Conectar OpenRouter/i })
  ).not.toBeInTheDocument()

  // Switch back to openrouter_free -> start OAuth with {}
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openrouter_free" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Conectar OpenRouter/i }))

  const authLink = await screen.findByRole("link", {
    name: /Abrir autorização no OpenRouter/i,
  })
  expect(authLink).toHaveAttribute("href", validAuthorizeUrl)
  expect(authLink).toHaveAttribute("target", "_blank")
  expect(authLink).toHaveAttribute("rel", "noopener noreferrer")
  expect(openSpy).not.toHaveBeenCalled()

  // First poll returns PENDING with authorize_url: null -> link MUST stay visible!
  await waitFor(() => expect(pollCount).toBe(2))
  expect(
    screen.getByRole("link", { name: /Abrir autorização no OpenRouter/i })
  ).toHaveAttribute("href", validAuthorizeUrl)

  // Second poll returns COMPLETED -> link cleared and vault updated
  await act(async () => {
    releaseSecondPoll?.()
    await Promise.resolve()
  })
  expect(
    await screen.findByText(/Conexão concluída \(COMPLETED\)/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("link", { name: /Abrir autorização no OpenRouter/i })
  ).not.toBeInTheDocument()
  expect(
    calls.find((c) => c.url.endsWith("/openrouter_free/oauth/start"))?.body
  ).toBe("{}")

  // Paid openrouter: requires explicit checkbox, sends { confirm_paid_usage: true }, never calls PUT first
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openrouter" },
  })
  const connectPaidBtn = screen.getByRole("button", {
    name: /Conectar OpenRouter/i,
  })
  expect(connectPaidBtn).toBeDisabled()
  fireEvent.click(
    screen.getByLabelText(/Confirmar uso pago para conectar via OAuth/i)
  )
  expect(connectPaidBtn).toBeEnabled()
  fireEvent.click(connectPaidBtn)

  await screen.findByRole("link", { name: /Abrir autorização no OpenRouter/i })
  expect(calls.some((c) => c.method === "PUT")).toBe(false)
  expect(
    calls.find((c) => c.url.endsWith("/openrouter/oauth/start"))?.body
  ).toBe('{"confirm_paid_usage":true}')
  openSpy.mockRestore()
})

it("rejects untrusted or secret-leaking authorize_url without rendering link or starting polling", async () => {
  const providers = makeSevenProviders()
  let pollCalls = 0
  let startCount = 0

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers") {
      return Promise.resolve(ok({ providers, vault_status: "READY" }))
    }
    if (url.endsWith("/oauth/start") && method === "POST") {
      startCount += 1
      const badUrl =
        startCount === 1
          ? `https://evil.example/auth?callback_url=http%3A%2F%2F127.0.0.1%3A8765%2Fauth%2Fopenrouter%2Fcallback%2F${validState}&code_challenge=${validChallenge}&code_challenge_method=S256`
          : startCount === 2
            ? `https://openrouter.ai/auth?callback_url=http%3A%2F%2F127.0.0.1%3A8765%2Fauth%2Fopenrouter%2Fcallback%2F${token}&code_challenge=${validChallenge}&code_challenge_method=S256`
            : `https://openrouter.ai/auth?callback_url=http%3A%2F%2F127.0.0.1%3A8765%2Fauth%2Fopenrouter%2Fcallback%2F${validState}&code_challenge=${"B".repeat(20)}sk-typed-key-12345${"C".repeat(10)}&code_challenge_method=S256`
      return Promise.resolve(
        ok({
          session_id: oauthSessionId,
          provider_id: "openrouter_free",
          status: "PENDING",
          authorize_url: badUrl,
          expires_in_seconds: 300,
          reason_code: null,
          provider: providers[1],
        })
      )
    }
    if (url.includes("/oauth/")) {
      pollCalls += 1
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} pollIntervalMs={10} />)
  await screen.findByText("OpenRouter Free")

  // 1) Wrong origin rejected
  fireEvent.click(screen.getByRole("button", { name: /Conectar OpenRouter/i }))
  expect(
    await screen.findByText(/URL de autorização recusada/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("link", { name: /Abrir autorização no OpenRouter/i })
  ).not.toBeInTheDocument()

  // 2) Retry returns URL containing UDH session token -> also rejected
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(
    await screen.findByText(/dado sensível da sessão ou chave/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("link", { name: /Abrir autorização no OpenRouter/i })
  ).not.toBeInTheDocument()

  // 3) Retry returns URL containing api_key typed in memory -> also rejected
  fireEvent.change(screen.getByLabelText("Chave de API"), {
    target: { value: "sk-typed-key-12345" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(
    await screen.findByText(/dado sensível da sessão ou chave/i)
  ).toBeInTheDocument()
  expect(
    screen.queryByRole("link", { name: /Abrir autorização no OpenRouter/i })
  ).not.toBeInTheDocument()

  await new Promise((r) => setTimeout(r, 40))
  expect(pollCalls).toBe(0)
})

it("handles OAuth FAILED, EXPIRED, 401/403 session refusal, 503 recovery, and stops polling on provider switch/unmount", async () => {
  const providers = makeSevenProviders()
  let scenario: "failed" | "expired" | "auth403" | "busy503" | "slowSwitch" =
    "failed"
  let resolveSlowPoll: ((resp: Response) => void) | null = null
  let pollCountAfterSwitch = 0

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers") {
      return Promise.resolve(ok({ providers, vault_status: "READY" }))
    }
    if (url.endsWith("/oauth/start") && method === "POST") {
      if (scenario === "busy503") {
        return Promise.resolve(
          ok(
            {
              error: "Limite de sessões OAuth pendentes atingido.",
              reason_code: "OAUTH_SESSION_LIMIT",
            },
            503
          )
        )
      }
      return Promise.resolve(
        ok({
          session_id: oauthSessionId,
          provider_id: "openrouter_free",
          status: "PENDING",
          authorize_url: validAuthorizeUrl,
          expires_in_seconds: 300,
          reason_code: null,
          provider: providers[1],
        })
      )
    }
    if (url.includes(`/oauth/${oauthSessionId}`) && method === "GET") {
      if (scenario === "failed") {
        return Promise.resolve(
          ok({
            session_id: oauthSessionId,
            provider_id: "openrouter_free",
            status: "FAILED",
            authorize_url: null,
            expires_in_seconds: 0,
            reason_code: "OAUTH_CANCELLED",
            provider: providers[1],
          })
        )
      }
      if (scenario === "expired") {
        return Promise.resolve(
          ok({
            session_id: oauthSessionId,
            provider_id: "openrouter_free",
            status: "EXPIRED",
            authorize_url: null,
            expires_in_seconds: 0,
            reason_code: "OAUTH_SESSION_EXPIRED",
            provider: providers[1],
          })
        )
      }
      if (scenario === "auth403") {
        return Promise.resolve(
          ok({ error: "Token inválido.", reason_code: "FORBIDDEN" }, 403)
        )
      }
      pollCountAfterSwitch += 1
      return new Promise<Response>((resolve) => {
        resolveSlowPoll = resolve
      })
    }
    return Promise.resolve(ok({}))
  })

  const { unmount } = render(
    <ProviderSettings api={makeApi()} pollIntervalMs={10} />
  )
  await screen.findByText("OpenRouter Free")

  // FAILED
  fireEvent.click(screen.getByRole("button", { name: /Conectar OpenRouter/i }))
  expect(
    await screen.findByText(/Autorização falhou \(FAILED\)/i)
  ).toBeInTheDocument()
  expect(screen.getByText(/OAUTH_CANCELLED/i)).toBeInTheDocument()

  // EXPIRED via retry button
  scenario = "expired"
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(
    await screen.findByText(/Sessão OAuth expirada \(EXPIRED\)/i)
  ).toBeInTheDocument()
  expect(screen.getByText(/OAUTH_SESSION_EXPIRED/i)).toBeInTheDocument()

  // 503 recoverable error
  scenario = "busy503"
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(
    await screen.findByText(/atingiu o limite de conexões/i)
  ).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /Tentar novamente/i })
  ).toBeInTheDocument()

  // 403 session refusal stops polling without retry
  scenario = "auth403"
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(await screen.findByText(/A sessão foi recusada/i)).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /Tentar novamente/i })
  ).not.toBeInTheDocument()

  // Switching provider while poll is in flight ignores stale response and stops polling
  scenario = "slowSwitch"
  fireEvent.click(screen.getByRole("button", { name: /Conectar OpenRouter/i }))
  await screen.findByRole("link", { name: /Abrir autorização no OpenRouter/i })
  await waitFor(() => expect(pollCountAfterSwitch).toBe(1))

  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openrouter" },
  })
  await act(async () => {
    resolveSlowPoll?.(
      ok({
        session_id: oauthSessionId,
        provider_id: "openrouter_free",
        status: "COMPLETED",
        authorize_url: null,
        expires_in_seconds: 0,
        reason_code: "OAUTH_CONNECTED",
        provider: providers[1],
      })
    )
    await Promise.resolve()
  })
  expect(
    screen.queryByText(/Conexão concluída \(COMPLETED\)/i)
  ).not.toBeInTheDocument()

  // Unmount cleanly stops any further timers/polls
  unmount()
  await new Promise((r) => setTimeout(r, 30))
  expect(pollCountAfterSwitch).toBe(1)
})

it("hides OAuth when oauth_supported is false and handles 409 conflict and 401 unauthorized cleanly", async () => {
  const providersNoOAuth = makeSevenProviders({
    openrouter_free: { oauth_supported: false },
  })
  request.mockImplementation((input) => {
    if (String(input) === "/api/settings/providers") {
      return Promise.resolve(
        ok({ providers: providersNoOAuth, vault_status: "READY" })
      )
    }
    return Promise.resolve(ok({}))
  })

  const { unmount } = render(<ProviderSettings api={makeApi()} />)
  await screen.findByText("OpenRouter Free")
  expect(
    screen.queryByRole("button", { name: /Conectar OpenRouter/i })
  ).not.toBeInTheDocument()
  unmount()

  // Now test 409 (recoverable) -> 401 (session refused, stops polling)
  const providersWithOAuth = makeSevenProviders()
  let mode: "conflict409" | "unauth401" = "conflict409"
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === "/api/settings/providers") {
      return Promise.resolve(
        ok({ providers: providersWithOAuth, vault_status: "READY" })
      )
    }
    if (url.endsWith("/oauth/start") && method === "POST") {
      return Promise.resolve(
        ok({
          session_id: oauthSessionId,
          provider_id: "openrouter_free",
          status: "PENDING",
          authorize_url: validAuthorizeUrl,
          expires_in_seconds: 300,
          reason_code: null,
          provider: providersWithOAuth[1],
        })
      )
    }
    if (url.includes(`/oauth/${oauthSessionId}`) && method === "GET") {
      if (mode === "conflict409") {
        return Promise.resolve(
          ok(
            {
              error: "A configuração do provedor mudou durante a autorização.",
              reason_code: "OAUTH_PROVIDER_CHANGED",
            },
            409
          )
        )
      }
      return Promise.resolve(
        ok({ error: "Sessão ausente.", reason_code: "UNAUTHORIZED" }, 401)
      )
    }
    return Promise.resolve(ok({}))
  })

  render(<ProviderSettings api={makeApi()} pollIntervalMs={10} />)
  await screen.findByText("OpenRouter Free")

  fireEvent.click(screen.getByRole("button", { name: /Conectar OpenRouter/i }))
  expect(await screen.findByText(/OAUTH_PROVIDER_CHANGED/i)).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /Tentar novamente/i })
  ).toBeInTheDocument()

  mode = "unauth401"
  fireEvent.click(screen.getByRole("button", { name: /Tentar novamente/i }))
  expect(await screen.findByText(/A sessão foi recusada/i)).toBeInTheDocument()
  expect(
    screen.queryByRole("button", { name: /Tentar novamente/i })
  ).not.toBeInTheDocument()
})
