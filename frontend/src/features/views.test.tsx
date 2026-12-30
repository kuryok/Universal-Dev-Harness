import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import { createClient } from "@/api/client"
import { createUdhApi } from "@/api/endpoints"
import { DeliveryView } from "@/features/delivery/DeliveryView"
import { DiscoveryView } from "@/features/discovery/DiscoveryView"
import { KnowledgeView } from "@/features/knowledge/KnowledgeView"
import { PlansView } from "@/features/plans/PlansView"
import { RunDetailPanel } from "@/features/runs/RunDetailPanel"
import { RuntimeView } from "@/features/runtime/RuntimeView"

const token = "a".repeat(64)
const runId = "00000000-0000-4000-8000-000000000001"
const sessionId = "00000000-0000-4000-8000-000000000020"
const digest = "b".repeat(64)
const evPromoted = "00000000-0000-4000-8000-000000000101"
const evExecutor = "00000000-0000-4000-8000-000000000102"
const request = vi.fn<typeof fetch>()

function ok(body: unknown, status = 200) {
  return Response.json(body, { status })
}

function makeApi() {
  vi.stubGlobal("fetch", request)
  return createUdhApi(createClient(token))
}

afterEach(() => {
  vi.unstubAllGlobals()
  request.mockReset()
})

it("PlansView handles materialize -> reconcile -> snapshot fallback -> git status", async () => {
  let materialized = false
  let reconciled = false
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url.includes("after_change_id=c-one")) {
      return Promise.resolve(
        ok({
          plans: [
            {
              change_id: "c-two",
              spec_version: "1",
              spec_sha256: digest,
              revision: 1,
              active_plan_sha256: null,
            },
          ],
          next_after_change_id: null,
        })
      )
    }
    if (url.startsWith("/api/plans?limit=30")) {
      return Promise.resolve(
        ok({
          plans: [
            {
              change_id: "c-one",
              spec_version: "1",
              spec_sha256: digest,
              revision: 1,
              active_plan_sha256: reconciled ? digest : null,
            },
          ],
          next_after_change_id: "c-one",
        })
      )
    }
    if (url === "/api/plans/c-one/head") {
      return Promise.resolve(
        ok({
          head: {
            change_id: "c-one",
            spec_version: "1",
            spec_sha256: digest,
            revision: 1,
            active_plan_sha256: reconciled ? digest : null,
          },
        })
      )
    }
    if (url === "/api/plans/c-one/materialize" && method === "POST") {
      materialized = true
      return Promise.resolve(
        ok({
          plan: {
            change_id: "c-one",
            spec_version: "1",
            spec_sha256: digest,
            tickets: [
              {
                id: "T1",
                objective: "Criar base",
                coverage: [{ task_id: "T1", criterion_id: "C1" }],
                depends_on: [],
                checks: ["check"],
              },
            ],
          },
          plan_sha256: digest,
        })
      )
    }
    if (url === "/api/plans/c-one/reconcile" && method === "POST") {
      reconciled = true
      return Promise.resolve(
        ok({
          head: {
            change_id: "c-one",
            spec_version: "1",
            spec_sha256: digest,
            revision: 1,
            active_plan_sha256: digest,
          },
        })
      )
    }
    if (url.startsWith("/api/plans/c-one?")) {
      if (!materialized) {
        return Promise.resolve(ok({ error: "not found" }, 404))
      }
      return Promise.resolve(
        ok({
          plan: {
            change_id: "c-one",
            spec_version: "1",
            spec_sha256: digest,
            tickets: [
              {
                id: "T1",
                objective: "Criar base",
                coverage: [{ task_id: "T1", criterion_id: "C1" }],
                depends_on: [],
                checks: ["check"],
              },
            ],
          },
          plan_sha256: digest,
        })
      )
    }
    if (url.startsWith("/api/plans/c-one/snapshot?")) {
      return Promise.resolve(ok({ error: "no runs yet" }, 409))
    }
    if (url.startsWith("/api/plans/c-one/git?")) {
      return Promise.resolve(
        ok({
          git_status: {
            state: "ACTIVE",
            change_id: "c-one",
            spec_version: "1",
            spec_sha256: digest,
            approval_revision: 1,
            plan_sha256: digest,
            plan_id: digest,
            runs_id: digest,
            origin_ref: "refs/heads/main",
            plan_ref: "refs/heads/udh/plan/c-one",
            record_ref: null,
            base_commit_sha: "d".repeat(40),
            tip_commit_sha: "d".repeat(40),
            head_ref: "refs/heads/udh/plan/c-one",
            head_commit_sha: "d".repeat(40),
            worktree_clean: true,
            commits: [],
            commits_truncated: false,
            changed_files: [],
            files_truncated: false,
            files_changed: 2,
            total_additions: 10,
            total_deletions: 1,
          },
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  render(
    <PlansView
      api={api}
      uiMode="engineering"
      onTrackJob={vi.fn()}
      onOpenRun={vi.fn()}
    />
  )

  fireEvent.click(await screen.findByRole("button", { name: /Carregar mais/i }))
  expect(
    await screen.findByRole("button", { name: /c-two/i })
  ).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /c-one/i }))
  fireEvent.click(
    await screen.findByRole("button", { name: /Materializar plano/i })
  )
  fireEvent.click(
    await screen.findByRole("button", { name: /Reconciliar plano/i })
  )

  expect(await screen.findByText("Criar base")).toBeInTheDocument()
  expect(screen.getByRole("button", { name: /Promover branch/i })).toBeEnabled()
  expect(
    screen.getByRole("button", { name: /Abandonar branch/i })
  ).toBeEnabled()
})

it("DiscoveryView validates spec snapshot using canonical artifacts shape", async () => {
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url.startsWith("/api/discovery/sessions")) {
      return Promise.resolve(
        ok({
          sessions: [
            {
              session_id: sessionId,
              change_id: "sample",
              revision: 0,
              status: "DISCOVERY",
              rounds: 0,
              open_gaps_count: 0,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url === "/api/specs/validate" && method === "POST") {
      const payload = JSON.parse(String(init?.body)) as {
        artifacts: Record<string, unknown>
        expected_snapshot_sha256: string
      }
      expect(Object.keys(payload.artifacts).sort()).toEqual([
        "proposal",
        "specs",
        "tasks",
      ])
      expect(payload.artifacts.specs).toHaveProperty("core")
      expect(payload.expected_snapshot_sha256).toMatch(/^[0-9a-f]{64}$/)
      return Promise.resolve(
        ok(
          {
            job: {
              job_id: "00000000-0000-4000-8000-000000000050",
              kind: "SPEC_VALIDATE",
              status: "QUEUED",
              request_id: "r1",
              run_id: null,
              created_at: "2026-12-17T10:00:00Z",
            },
          },
          202
        )
      )
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  const onTrackJob = vi.fn()
  const { rerender } = render(
    <DiscoveryView api={api} uiMode="guided" onTrackJob={onTrackJob} />
  )
  await screen.findByRole("button", { name: /sample/i })
  expect(
    screen.queryByRole("button", { name: /Validar OpenSpec/i })
  ).not.toBeInTheDocument()
  rerender(
    <DiscoveryView api={api} uiMode="engineering" onTrackJob={onTrackJob} />
  )
  fireEvent.click(
    await screen.findByRole("button", { name: /Validar OpenSpec/i })
  )
  fireEvent.change(screen.getByLabelText(/Change ID/i), {
    target: { value: "meu-change" },
  })
  fireEvent.click(
    screen.getByRole("button", { name: /Validar snapshot \(202\)/i })
  )

  await waitFor(() => expect(onTrackJob).toHaveBeenCalledTimes(1))
})

it.each([
  "PI_INCOMPLETE",
  "JSON_MISSING",
  "JSON_INVALID",
  "JSON_FENCED",
  "JSON_SHAPE",
  "ARTIFACT_FIELDS",
  "ARTIFACT_TYPE",
  "SPEC_COUNT",
  "SPEC_SLUG",
  "ARTIFACT_SIZE",
  "SNAPSHOT_SIZE",
  "DELTA_FORBIDDEN",
])("DiscoveryView mostra a rejeição %s do job", async (suffix) => {
  request.mockResolvedValue(
    ok({ sessions: [], total: 0, limit: 50, offset: 0, has_more: false })
  )
  const code = "DISCOVERY_" + suffix
  render(
    <DiscoveryView
      api={makeApi()}
      uiMode="guided"
      onTrackJob={vi.fn()}
      lastSettledJob={{
        job_id: "00000000-0000-4000-8000-000000000060",
        kind: "DISCOVERY_DRAFT",
        status: "FAILED",
        request_id: "req-fail",
        run_id: null,
        created_at: "2026-12-30T10:00:00Z",
        error: { reason_code: code, error: "Rascunho recusado." },
      }}
    />
  )
  expect(
    await screen.findByText(code + ": Rascunho recusado.")
  ).toBeInTheDocument()
})

it("DiscoveryView oferece uma nova chamada somente quando o Core autoriza", async () => {
  const session = {
    session_id: sessionId,
    change_id: "recuperar",
    revision: 9,
    status: "DISCOVERY",
    rounds: 1,
    discovery_attempts: 1,
    draft_attempts: 1,
    draft_retry_allowed: true,
    ready_for_document_review: true,
    open_gaps: [],
    open_gaps_count: 0,
  }
  request.mockImplementation((input) =>
    Promise.resolve(
      ok(
        String(input).includes("?limit=")
          ? {
              sessions: [session],
              total: 1,
              limit: 50,
              offset: 0,
              has_more: false,
            }
          : { session }
      )
    )
  )
  render(<DiscoveryView api={makeApi()} uiMode="guided" onTrackJob={vi.fn()} />)
  fireEvent.click(await screen.findByRole("button", { name: /recuperar/i }))
  expect(
    await screen.findByRole("button", {
      name: /Tentar gerar rascunho novamente/i,
    })
  ).toBeEnabled()
  expect(screen.getByText(/nova chamada ao provedor/i)).toBeInTheDocument()
})

it("DiscoveryView disables Gerar perguntas and explains when 3 attempts were used", async () => {
  request.mockImplementation((input) => {
    const url = String(input)
    if (url === "/api/discovery/sessions?limit=50") {
      return Promise.resolve(
        ok({
          sessions: [
            {
              session_id: sessionId,
              change_id: "esgotada",
              revision: 3,
              status: "DISCOVERY",
              rounds: 0,
              discovery_attempts: 3,
              draft_attempts: 0,
              open_gaps_count: 0,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url === `/api/discovery/sessions/${sessionId}`) {
      return Promise.resolve(
        ok({
          session: {
            session_id: sessionId,
            change_id: "esgotada",
            idea: "Teste",
            revision: 3,
            status: "DISCOVERY",
            rounds: 0,
            discovery_attempts: 3,
            draft_attempts: 0,
            open_gaps: [],
            open_gaps_count: 0,
            ready_for_document_review: false,
          },
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  render(<DiscoveryView api={makeApi()} uiMode="guided" onTrackJob={vi.fn()} />)

  fireEvent.click(await screen.findByRole("button", { name: /esgotada/i }))
  expect(await screen.findByText(/Tentativas: 3\/3/i)).toBeInTheDocument()
  expect(
    await screen.findByText(/Limite de 3 tentativas atingido nesta sessão/i)
  ).toBeInTheDocument()
  expect(
    screen.getByRole("button", { name: /Gerar perguntas \(202\)/i })
  ).toBeDisabled()
})

it("RuntimeView configures opencode_zen_free with use_public_token=true when api_key is empty", async () => {
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url.startsWith("/api/doctor")) {
      return Promise.resolve(
        ok({
          raw: {
            overall_status: "READY",
            checks: [
              {
                id: "podman",
                status: "READY",
                reason_code: "PODMAN_ROOTLESS_READY",
                message: "Podman rootless operacional.",
              },
            ],
          },
          health: {
            overall_status: "READY",
            status_label: "Pronto",
            checks_total: 1,
            checks_ready: 1,
            alerts: [],
          },
        })
      )
    }
    if (url === "/api/adapters") {
      return Promise.resolve(
        ok({
          overall_status: "READY",
          canonical_order: ["pi"],
          conformant_adapters: ["pi"],
          adapters: [
            {
              adapter: "pi",
              conformant: true,
              preferred_default: true,
              conformance_details: {},
            },
          ],
          selected_adapter: {
            selected_adapter: "pi",
            reason_code: "ADAPTER_PRIMARY_SELECTED",
            candidates: ["pi"],
            fallback_used: false,
          },
          selection_error: null,
        })
      )
    }
    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(ok({ providers: [], vault_status: "READY" }))
    }
    if (
      url === "/api/settings/providers/opencode_zen_free" &&
      method === "PUT"
    ) {
      expect(JSON.parse(String(init?.body))).toEqual({
        use_public_token: true,
      })
      return Promise.resolve(
        ok({
          provider: {
            provider_id: "opencode_zen_free",
            availability: "UNVERIFIED",
          },
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  render(
    <RuntimeView
      api={api}
      jobs={[]}
      events={[]}
      onTrackJob={vi.fn()}
      onRefreshJobs={vi.fn().mockResolvedValue(undefined)}
      onCancelJob={vi.fn().mockResolvedValue(undefined)}
    />
  )

  fireEvent.change(await screen.findByLabelText(/Provedor/i), {
    target: { value: "opencode_zen_free" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar provedor/i }))

  expect(
    await screen.findByText(/Provedor configurado no cofre/i)
  ).toBeInTheDocument()
})

it("RuntimeView integrates ProviderSettings for paid providers and catalog lookup without breaking Doctor or Jobs", async () => {
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url.startsWith("/api/doctor")) {
      return Promise.resolve(
        ok({
          raw: {
            overall_status: "READY",
            checks: [
              {
                id: "podman",
                status: "READY",
                reason_code: "PODMAN_ROOTLESS_READY",
                message: "Podman rootless operacional.",
              },
            ],
          },
          health: {
            overall_status: "READY",
            status_label: "Pronto",
            checks_total: 1,
            checks_ready: 1,
            alerts: [],
          },
        })
      )
    }
    if (url === "/api/adapters") {
      return Promise.resolve(
        ok({
          overall_status: "READY",
          canonical_order: ["pi"],
          conformant_adapters: ["pi"],
          adapters: [
            {
              adapter: "pi",
              conformant: true,
              preferred_default: true,
              conformance_details: {},
            },
          ],
          selected_adapter: "pi",
          selection_error: null,
        })
      )
    }
    if (url === "/api/settings/providers" && method === "GET") {
      return Promise.resolve(
        ok({
          vault_status: "READY",
          providers: [
            {
              provider_id: "openrouter",
              label: "OpenRouter",
              mode: "cloud_paid",
              host: "openrouter.ai",
              configured: true,
              enabled: true,
              auth_mode: "api_key",
              has_secret: true,
              port: null,
              default_model: "openai/gpt-4o-mini",
              availability: "AVAILABLE",
              updated_at: "2026-12-29T10:00:00Z",
              last_tested_at: null,
              last_reason_code: "PROVIDER_READY",
              last_verified_models_count: 1,
              oauth_supported: true,
              allow_paid_usage: true,
              budget: {
                max_calls_per_run: 16,
                max_output_tokens: 4096,
                max_total_tokens_per_run: 200000,
                max_cost_usd_per_run: 1,
              },
            },
          ],
        })
      )
    }
    if (url === "/api/models?provider=openrouter" && method === "GET") {
      return Promise.resolve(
        ok({
          provider_id: "openrouter",
          mode: "cloud_paid",
          ok: true,
          reason_code: "PROVIDER_READY",
          models: ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet"],
          models_count: 2,
          explanation: null,
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  render(
    <RuntimeView
      api={makeApi()}
      jobs={[]}
      events={[]}
      onTrackJob={vi.fn()}
      onRefreshJobs={vi.fn().mockResolvedValue(undefined)}
      onCancelJob={vi.fn().mockResolvedValue(undefined)}
    />
  )

  expect(await screen.findByText("OpenRouter")).toBeInTheDocument()
  expect(screen.getByText(/Podman rootless operacional/i)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText("Provedor"), {
    target: { value: "openrouter" },
  })
  expect(
    screen.getByRole("button", { name: /Conectar OpenRouter/i })
  ).toBeDisabled()
  fireEvent.click(screen.getByRole("button", { name: "Consultar catálogo" }))
  expect(
    await screen.findByRole("button", { name: "anthropic/claude-3.5-sonnet" })
  ).toBeInTheDocument()
})

it("RunDetailPanel picks TRUSTED_EXECUTOR evidence for completeRun and renders KnowledgeView relative_path", async () => {
  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    if (url === `/api/runs/${runId}` && method === "GET") {
      return Promise.resolve(
        ok({
          run: {
            run_id: runId,
            spec_id: "demo",
            spec_version: "1",
            state: "IN_PROGRESS",
            revision: 1,
            created_at: "2026-12-17T10:00:00Z",
            events: [],
            checkpoints: [],
            evidence_refs: [
              {
                evidence_id: evPromoted,
                kind: "PROMOTION",
                verdict: "PASS",
                collector_route: "TRUSTED_STORE",
                request_id: "r1",
                summary_ref: "s1",
                evidence_sha256: digest,
              },
              {
                evidence_id: evExecutor,
                kind: "AT_RESULT",
                verdict: "PASS",
                collector_route: "TRUSTED_EXECUTOR",
                request_id: "r2",
                summary_ref: "s2",
                evidence_sha256: digest,
                artifact_digest: digest,
              },
            ],
          },
          delivery: {
            delivery_stage: "TESTED",
            can_deliver: false,
            current_artifact_digest: digest,
            at_passed: true,
            latest_at: {
              evidence_id: evExecutor,
              artifact_digest: digest,
              verified: true,
              verdict: "PASS",
            },
          },
          block_explanation: null,
          delivery_explanation: null,
          previews: [],
        })
      )
    }
    if (url === `/api/runs/${runId}/complete` && method === "POST") {
      const body = JSON.parse(String(init?.body)) as { evidence_id: string }
      expect(body.evidence_id).toBe(evExecutor)
      return Promise.resolve(ok({ completion: {}, run: { run_id: runId } }))
    }
    if (url === "/api/docs") {
      return Promise.resolve(
        ok({
          docs: [
            {
              relative_path: "guide.md",
              media_type: "text/markdown",
              size_bytes: 512,
              sha256: digest,
              supported: true,
              reason_code: null,
            },
          ],
          trust_boundary: { trust_level: "untrusted" },
        })
      )
    }
    if (url === "/api/protected-apps") {
      return Promise.resolve(ok({ apps: [] }))
    }
    if (url === "/api/deliveries") {
      return Promise.resolve(ok({ deliveries: [] }))
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  render(
    <>
      <RunDetailPanel
        api={api}
        id={runId}
        uiMode="guided"
        onTrackJob={vi.fn()}
        onMutated={vi.fn()}
      />
      <KnowledgeView api={api} />
      <DeliveryView api={api} onTrackJob={vi.fn()} />
    </>
  )

  fireEvent.click(await screen.findByRole("button", { name: /^Concluir$/i }))
  expect(
    await screen.findByText(/Execução concluída \(DONE\)/i)
  ).toBeInTheDocument()
  expect(
    await screen.findByRole("button", { name: /guide\.md/i })
  ).toBeInTheDocument()
})

it("wires dependencies contract (.py entrypoints), reconcile, delivery mutations, batch docs, integration-run, and jobs create/inspect", async () => {
  const deliveryId = "00000000-0000-4000-8000-000000000077"
  const jobId = "00000000-0000-4000-8000-000000000088"
  const attemptId = "00000000-0000-4000-8000-000000000099"
  const called: string[] = []

  request.mockImplementation((input, init) => {
    const url = String(input)
    const method = init?.method ?? "GET"
    called.push(`${method} ${url}`)

    if (url === `/api/runs/${runId}` && method === "GET") {
      return Promise.resolve(
        ok({
          run: {
            run_id: runId,
            spec_id: "dep-app",
            spec_version: "1",
            state: "PENDING",
            revision: 0,
            created_at: "2026-12-28T10:00:00Z",
            events: [],
            checkpoints: [],
            evidence_refs: [],
          },
          delivery: { delivery_stage: "PENDING", can_deliver: false },
          block_explanation: null,
          delivery_explanation: null,
          previews: [],
        })
      )
    }
    if (url === `/api/runs/${runId}/dependencies` && method === "GET") {
      return Promise.resolve(
        ok({
          dependencies: {
            run_id: runId,
            run_revision: 0,
            opted_in: false,
            contract: null,
            script_approvals: [],
            decisions: [],
            operations: [],
            pending_operation: { attempt_id: attemptId, phase: "PREPARE" },
          },
        })
      )
    }
    if (
      url === `/api/runs/${runId}/dependencies/contract` &&
      method === "POST"
    ) {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      expect(body.build_entrypoint).toBe("build_app.py")
      expect(body.artifact_entrypoint).toBe("run_app.py")
      expect(body.stack_profile).toBe("python3-wheels-web-v1")
      expect(body.developer_adapter).toBe("pi")
      return Promise.resolve(ok({ contract: body }))
    }
    if (
      url === `/api/runs/${runId}/dependencies/reconcile` &&
      method === "POST"
    ) {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      expect(body.attempt_id).toBe(attemptId)
      expect(body.reconciliation_key).toBe("rec-1")
      return Promise.resolve(ok({ replayed: false, operation: {} }))
    }
    if (url === "/api/protected-apps" && method === "GET") {
      return Promise.resolve(
        ok({
          apps: [
            {
              app_id: "app-one",
              run_id: runId,
              artifact_digest: digest,
              revision: 1,
              status: "INSTALLED",
              data_status: "PRESENT",
              stack_profile: "python3-stdlib-web-v1",
            },
          ],
        })
      )
    }
    if (url === "/api/protected-apps/app-one" && method === "GET") {
      return Promise.resolve(
        ok({
          app: {
            app_id: "app-one",
            run_id: runId,
            artifact_digest: digest,
            revision: 1,
            status: "INSTALLED",
            data_status: "PRESENT",
          },
        })
      )
    }
    if (url === "/api/deliveries" && method === "GET") {
      return Promise.resolve(
        ok({
          deliveries: [
            {
              delivery_id: deliveryId,
              run_id: runId,
              modality: "protected",
              status: "DELIVERED",
              revision: 1,
              artifact_digest: digest,
            },
          ],
        })
      )
    }
    if (url === `/api/deliveries/${deliveryId}` && method === "GET") {
      return Promise.resolve(
        ok({
          delivery: {
            delivery_id: deliveryId,
            run_id: runId,
            modality: "protected",
            status: "DELIVERED",
            revision: 1,
            artifact_digest: digest,
          },
        })
      )
    }
    if (url === `/api/deliveries/${deliveryId}/events` && method === "GET") {
      return Promise.resolve(
        ok({ events: [{ operation: "RECORD_DELIVERED" }] })
      )
    }
    if (url === "/api/docs" && method === "GET") {
      return Promise.resolve(
        ok({
          docs: [
            {
              relative_path: "a.md",
              media_type: "text/markdown",
              size_bytes: 120,
              sha256: digest,
              supported: true,
              reason_code: null,
            },
          ],
          trust_boundary: { trust_level: "untrusted" },
        })
      )
    }
    if (url === "/api/docs/read-batch" && method === "POST") {
      return Promise.resolve(
        ok({
          excerpts: [
            {
              relative_path: "a.md",
              media_type: "text/markdown",
              sha256: digest,
              size_bytes: 120,
              total_lines: 1,
              line_start: 1,
              line_end: 1,
              section: null,
              content: "Conteudo lote",
              content_chars: 13,
              truncated: false,
              trust_boundary: { trust_level: "untrusted" },
            },
          ],
          total_chars: 13,
          trust_boundary: { trust_level: "untrusted" },
        })
      )
    }
    if (url.startsWith("/api/doctor")) {
      return Promise.resolve(
        ok({
          raw: { overall_status: "READY", checks: [] },
          health: {
            overall_status: "READY",
            status_label: "Pronto",
            checks_total: 1,
            checks_ready: 1,
            alerts: [],
          },
        })
      )
    }
    if (url === "/api/adapters") {
      return Promise.resolve(
        ok({
          overall_status: "READY",
          canonical_order: ["pi"],
          conformant_adapters: ["pi"],
          adapters: [],
          selected_adapter: "pi",
          selection_error: null,
        })
      )
    }
    if (url === "/api/settings/providers") {
      return Promise.resolve(ok({ providers: [], vault_status: "READY" }))
    }
    if (url === `/api/jobs/${jobId}` && method === "GET") {
      return Promise.resolve(
        ok({
          job: {
            job_id: jobId,
            kind: "DOCTOR_CONFORMANCE",
            status: "SUCCEEDED",
            request_id: "j1",
            run_id: null,
            created_at: "2026-12-28T10:00:00Z",
          },
        })
      )
    }
    if (url === "/api/jobs" && method === "POST") {
      return Promise.resolve(
        ok(
          {
            job: {
              job_id: jobId,
              kind: "DOCTOR_CONFORMANCE",
              status: "QUEUED",
              request_id: "j2",
              run_id: null,
              created_at: "2026-12-28T10:00:00Z",
            },
          },
          202
        )
      )
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  const onTrackJob = vi.fn()
  render(
    <>
      <RunDetailPanel
        api={api}
        id={runId}
        uiMode="engineering"
        onTrackJob={onTrackJob}
        onMutated={vi.fn()}
      />
      <DeliveryView api={api} onTrackJob={onTrackJob} />
      <KnowledgeView api={api} />
      <RuntimeView
        api={api}
        jobs={[
          {
            job_id: jobId,
            kind: "DOCTOR_CONFORMANCE",
            status: "SUCCEEDED",
            request_id: "j1",
            run_id: null,
            created_at: "2026-12-28T10:00:00Z",
          },
        ]}
        events={[]}
        onTrackJob={onTrackJob}
        onRefreshJobs={vi.fn().mockResolvedValue(undefined)}
        onCancelJob={vi.fn().mockResolvedValue(undefined)}
      />
    </>
  )

  fireEvent.click(await screen.findByRole("tab", { name: /Dependências/i }))
  fireEvent.change(await screen.findByPlaceholderText(/target_commit_sha/i), {
    target: { value: "a".repeat(40) },
  })
  fireEvent.click(screen.getByRole("button", { name: /Salvar contrato/i }))
  await waitFor(() =>
    expect(called).toContain(`POST /api/runs/${runId}/dependencies/contract`)
  )

  fireEvent.change(screen.getByPlaceholderText("reconciliation_key"), {
    target: { value: "rec-1" },
  })
  fireEvent.click(screen.getByRole("button", { name: /Reconciliar operação/i }))
  await waitFor(() =>
    expect(called).toContain(`POST /api/runs/${runId}/dependencies/reconcile`)
  )

  fireEvent.click(await screen.findByRole("button", { name: /^Detalhes$/i }))
  await waitFor(() =>
    expect(called).toContain("GET /api/protected-apps/app-one")
  )

  fireEvent.click(
    await screen.findByLabelText(/Selecionar a\.md para leitura em lote/i)
  )
  fireEvent.click(screen.getByRole("button", { name: /Ler lote \(1\)/i }))
  expect(await screen.findByText("Conteudo lote")).toBeInTheDocument()

  fireEvent.click(screen.getByRole("button", { name: /^Inspecionar$/i }))
  await waitFor(() => expect(called).toContain(`GET /api/jobs/${jobId}`))

  fireEvent.click(screen.getByRole("button", { name: /Enfileirar job/i }))
  fireEvent.click(screen.getByRole("button", { name: /Enfileirar \(202\)/i }))
  await waitFor(() => expect(onTrackJob).toHaveBeenCalledTimes(1))
})

it("handles invalid JSON gracefully in PlansView and surfaces failed discovery jobs and handoff lock in DiscoveryView", async () => {
  request.mockImplementation((input) => {
    const url = String(input)
    if (url.startsWith("/api/plans?limit=30")) {
      return Promise.resolve(ok({ plans: [], next_after_change_id: null }))
    }
    if (url.startsWith("/api/discovery/sessions?limit=50")) {
      return Promise.resolve(
        ok({
          sessions: [
            {
              session_id: sessionId,
              change_id: "spec-ready-demo",
              revision: 4,
              status: "SPEC_READY",
              rounds: 1,
              discovery_attempts: 1,
              draft_attempts: 1,
              open_gaps_count: 0,
              ready_for_document_review: true,
              has_draft: true,
              has_approval: true,
              has_handoff: true,
              snapshot_sha256: digest,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url === `/api/discovery/sessions/${sessionId}`) {
      return Promise.resolve(
        ok({
          session: {
            session_id: sessionId,
            change_id: "spec-ready-demo",
            revision: 4,
            status: "SPEC_READY",
            rounds: 1,
            discovery_attempts: 1,
            draft_attempts: 1,
            open_gaps: [],
            ready_for_document_review: true,
            snapshot_sha256: digest,
            draft: {
              proposal: "# P",
              tasks: "- [ ] 1",
              specs: { core: "# S" },
            },
            approval: { revision: "r2", sha256: digest, ref: "ok" },
            handoff: { snapshot_sha256: digest },
          },
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  const api = makeApi()
  render(
    <>
      <PlansView
        api={api}
        uiMode="engineering"
        onTrackJob={vi.fn()}
        onOpenRun={vi.fn()}
      />
      <DiscoveryView
        api={api}
        uiMode="guided"
        onTrackJob={vi.fn()}
        lastSettledJob={{
          job_id: "00000000-0000-4000-8000-000000000060",
          kind: "DISCOVERY_ROUND",
          status: "FAILED",
          request_id: "req-fail",
          run_id: null,
          created_at: "2026-12-28T10:00:00Z",
          error: {
            reason_code: "DISCOVERY_UNCONFIGURED",
            error: "Configure a descoberta no servidor.",
          },
        }}
      />
    </>
  )

  expect(
    await screen.findByText(/Último job de descoberta \(DISCOVERY_ROUND\)/i)
  ).toBeInTheDocument()
  expect(
    screen.getByText(/DISCOVERY_UNCONFIGURED: Configure a descoberta/i)
  ).toBeInTheDocument()

  fireEvent.click(
    await screen.findByRole("button", { name: /spec-ready-demo/i })
  )
  expect(
    await screen.findByRole("button", { name: /Handoff SPEC \(202\)/i })
  ).toBeDisabled()
  expect(
    screen.getByRole("button", { name: /Gerar rascunho \(202\)/i })
  ).toBeDisabled()

  fireEvent.click(
    screen.getByRole("button", { name: /Aprovar entrada de plano/i })
  )
  fireEvent.change(screen.getByPlaceholderText(/UUID da sessão/i), {
    target: { value: sessionId },
  })
  fireEvent.change(screen.getByLabelText(/tasks \(JSON object/i), {
    target: { value: "{invalid-json" },
  })
  fireEvent.click(screen.getByRole("button", { name: /^Aprovar entrada$/i }))
  expect(
    await screen.findByText(/JSON inválido nos campos tasks ou task_details/i)
  ).toBeInTheDocument()
})

it("useJobTracker reports newly tracked settled job instead of older historical jobs", async () => {
  const { renderHook, act } = await import("@testing-library/react")
  const { useJobTracker } = await import("@/hooks/use-job-tracker")

  const oldJobId = "00000000-0000-4000-8000-000000000201"
  const newJobId = "00000000-0000-4000-8000-000000000202"

  request.mockImplementation((input) => {
    const url = String(input)
    if (url.startsWith("/api/jobs?")) {
      return Promise.resolve(
        ok({
          jobs: [
            {
              job_id: newJobId,
              kind: "SPEC_VALIDATE",
              status: "SUCCEEDED",
              request_id: "r-new",
              run_id: null,
              created_at: "2026-12-29T10:05:00Z",
            },
            {
              job_id: oldJobId,
              kind: "DISCOVERY_ROUND",
              status: "FAILED",
              request_id: "r-old",
              run_id: null,
              created_at: "2026-12-29T10:00:00Z",
            },
          ],
          total: 2,
          limit: 30,
          offset: 0,
          has_more: false,
        })
      )
    }
    if (url.startsWith("/api/events?")) {
      return Promise.resolve(
        ok({
          events: [],
          latest_seq: 0,
          oldest_seq: null,
          has_more: false,
          truncated: false,
        })
      )
    }
    return Promise.resolve(ok({}))
  })

  const settled: string[] = []
  const api = makeApi()
  const { result } = renderHook(() =>
    useJobTracker(api, (job) => settled.push(job.job_id))
  )

  act(() => {
    result.current.trackJob({
      job_id: newJobId,
      kind: "SPEC_VALIDATE",
      status: "QUEUED",
      request_id: "r-new",
      run_id: null,
      created_at: "2026-12-29T10:05:00Z",
    })
  })

  await act(async () => {
    await result.current.refreshJobs()
  })

  expect(settled).toEqual([newJobId])
})
