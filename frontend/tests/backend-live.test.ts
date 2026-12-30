// @vitest-environment node
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process"
import {
  existsSync,
  mkdtempSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

import { afterAll, beforeAll, describe, expect, it } from "vitest"

import { ApiError, createClient } from "../src/api/client"
import { createUdhApi, type UdhApi } from "../src/api/endpoints"
import { validateOpenRouterAuthorizeUrl } from "../src/api/endpoints/core"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, "..", "..")

type LiveBackend = {
  proc: ChildProcessWithoutNullStreams
  baseUrl: string
  token: string
  rootDir: string
  commitSha: string
  managedRunId: string
  hasDiscovery: boolean
}

async function resolveOpenspecCli(): Promise<string | null> {
  const fromEnv = process.env.UDH_TEST_OPENSPEC
  if (fromEnv && existsSync(fromEnv)) return fromEnv
  try {
    const found = await runCmd("which", ["openspec"], REPO_ROOT)
    if (found && existsSync(found)) return found
  } catch {
    /* openspec optional in offline environments */
  }
  return null
}

async function runCmd(
  cmd: string,
  args: string[],
  cwd: string
): Promise<string> {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, {
      cwd,
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
    })
    let out = ""
    let err = ""
    child.stdout.on("data", (d: Buffer) => {
      out += d.toString("utf-8")
    })
    child.stderr.on("data", (d: Buffer) => {
      err += d.toString("utf-8")
    })
    child.on("close", (code: number | null) => {
      if (code === 0) resolve(out.trim())
      else
        reject(new Error(`${cmd} ${args.join(" ")} failed (${code}): ${err}`))
    })
  })
}

async function startLiveBackend(): Promise<LiveBackend> {
  const rootDir = mkdtempSync(path.join(tmpdir(), "udh-fe-live-"))
  const dbPath = path.join(rootDir, "udh.sqlite")
  const storeDir = path.join(rootDir, "trust_store")
  const workspaceDir = path.join(rootDir, "workspace")
  const docsDir = path.join(rootDir, "docs")
  const gitDir = path.join(rootDir, "git_dir")
  const protectedDir = path.join(rootDir, "protected_data")
  const exportsDir = path.join(rootDir, "exports")
  const atDir = path.join(rootDir, "at_suite")

  mkdirSync(workspaceDir)
  mkdirSync(docsDir)
  mkdirSync(protectedDir, { mode: 0o700 })
  mkdirSync(exportsDir)
  mkdirSync(atDir)

  writeFileSync(path.join(workspaceDir, "app.py"), 'print("ok")\n', "utf-8")
  writeFileSync(path.join(workspaceDir, "requirements.txt"), "", "utf-8")
  writeFileSync(
    path.join(workspaceDir, "build_app.py"),
    'print("build")\n',
    "utf-8"
  )
  writeFileSync(
    path.join(workspaceDir, "run_app.py"),
    'print("run")\n',
    "utf-8"
  )
  writeFileSync(
    path.join(atDir, "test_sample.py"),
    "import unittest\nclass Example(unittest.TestCase):\n    def test_ok(self): pass\n",
    "utf-8"
  )
  writeFileSync(
    path.join(docsDir, "guide.md"),
    "# Guia UDH\nLinha 2 de teste.\n\n## Uso Seguro\nConteudo exclusivo da secao segura.\n",
    "utf-8"
  )
  writeFileSync(
    path.join(docsDir, "notes.txt"),
    "Nota complementar para leitura em lote.\n",
    "utf-8"
  )

  // Seed external git worktree + v13 DB + reconciled plan + managed ticket run with sealed B4.2 contract
  const seedScript = `
import hashlib, json
from pathlib import Path
from udh.core.service import CoreService
from udh.core.store import SQLiteStore
from udh.core.trust_store import TrustStore
from udh.execution.handoff import init_core_worktree

git_dir = Path(${JSON.stringify(gitDir)})
ws_dir = Path(${JSON.stringify(workspaceDir)})
db_path = Path(${JSON.stringify(dbPath)})
store_dir = Path(${JSON.stringify(storeDir)})
at_dir = Path(${JSON.stringify(atDir)})

wt = init_core_worktree(git_dir, ws_dir, initial_message="base")
core = CoreService(SQLiteStore(db_path))
core.initialize(schema_version=13)
trust = TrustStore(store_dir)

spec_sha = "a" * 64
spec = {
    "change_id": "live-plan",
    "spec_version": "1",
    "spec_sha256": spec_sha,
    "tasks": {"T1": ["C1"]},
    "task_details": {
        "T1": {
            "mode": "direct",
            "depends_on": [],
            "objective": "Implementar tarefa ao vivo",
            "checks": ["Rodar teste de aceite"],
        }
    },
}
ref = {"change_id": "live-plan", "spec_version": "1", "spec_sha256": spec_sha}
core.approve_ticket_input(spec)
mat = core.materialize_ticket_plan(ref, expected_revision=1)
core.reconcile_ticket_plan(ref, expected_revision=1, plan_sha256=mat["plan_sha256"])

at_ver = trust.seal_at_suite(at_dir)["at_version"]
manifest_sha = hashlib.sha256(
    (trust.root / "sealed_at" / at_ver[7:] / "manifest.json").read_bytes()
).hexdigest()

managed = core.create_managed_ticket_run(
    ref,
    approval_revision=1,
    plan_sha256=mat["plan_sha256"],
    ticket_id="T1",
    request_id="seed-managed-run",
    mode="FAST",
)
core.register_managed_ticket_contract(
    managed.run_id,
    expected_revision=0,
    trust_store=trust,
    contract={
        "approval_ref": "seed-approval",
        "at_version": at_ver,
        "at_manifest_sha256": manifest_sha,
        "context_ids": [],
        "allowed_context_ids": [],
        "unresolved_gaps": [],
        "coverage": [
            {
                "task_id": "T1",
                "criterion_id": "C1",
                "test_ids": ["test_sample.Example.test_ok"],
            }
        ],
    },
)
print(json.dumps({"commit_sha": wt["base_commit_sha"], "managed_run_id": managed.run_id}))
`
  const seeded = JSON.parse(
    await runCmd("python3", ["-c", seedScript], REPO_ROOT)
  ) as { commit_sha: string; managed_run_id: string }

  const openspecCli = await resolveOpenspecCli()
  const webArgs = [
    "web",
    "--db",
    dbPath,
    "--store",
    storeDir,
    "--port",
    "0",
    "--frontend-dist",
    path.join(REPO_ROOT, "frontend", "dist"),
    "--workspace",
    workspaceDir,
    "--docs-root",
    docsDir,
    "--git-dir",
    gitDir,
    "--managed-local-git",
    "--protected-data-root",
    protectedDir,
    "--exports-root",
    exportsDir,
  ]
  if (openspecCli) {
    webArgs.push(
      "--openspec-cli",
      openspecCli,
      "--discovery-backend",
      "local_discovery",
      "--discovery-model",
      "llama3.2"
    )
  }

  const proc = spawn(path.join(REPO_ROOT, "bin", "udh"), webArgs, {
    cwd: REPO_ROOT,
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
  })

  const ready = await new Promise<{ baseUrl: string; token: string }>(
    (resolve, reject) => {
      let stdoutBuf = ""
      let stderrBuf = ""
      const timer = setTimeout(() => {
        reject(
          new Error(
            `Timeout iniciando bin/udh web. stdout=${stdoutBuf} stderr=${stderrBuf}`
          )
        )
      }, 15_000)

      proc.stdout.on("data", (chunk: Buffer) => {
        stdoutBuf += chunk.toString("utf-8")
        const match = stdoutBuf.match(
          /(http:\/\/127\.0\.0\.1:\d+)\/#token=([^\s]+)/
        )
        if (match) {
          clearTimeout(timer)
          resolve({ baseUrl: match[1], token: match[2] })
        }
      })
      proc.stderr.on("data", (chunk: Buffer) => {
        stderrBuf += chunk.toString("utf-8")
      })
      proc.on("exit", (code: number | null) => {
        clearTimeout(timer)
        reject(new Error(`bin/udh web encerrou cedo (${code}): ${stderrBuf}`))
      })
    }
  )

  return {
    proc,
    ...ready,
    rootDir,
    commitSha: seeded.commit_sha,
    managedRunId: seeded.managed_run_id,
    hasDiscovery: Boolean(openspecCli),
  }
}

describe("Live Backend <-> Frontend Coupling (real Python GuidedWebServer over loopback HTTP)", () => {
  let backend: LiveBackend
  let api: UdhApi
  let liveHttpCalls = 0
  const origFetch = globalThis.fetch

  beforeAll(async () => {
    backend = await startLiveBackend()
    globalThis.fetch = ((
      input: Parameters<typeof fetch>[0],
      init?: RequestInit
    ) => {
      liveHttpCalls += 1
      const rawUrl = typeof input === "string" ? input : String(input)
      const fullUrl = rawUrl.startsWith("/")
        ? `${backend.baseUrl}${rawUrl}`
        : rawUrl
      const headers = new Headers(init?.headers)
      headers.set("Origin", backend.baseUrl)
      headers.set("Sec-Fetch-Site", "same-origin")
      return origFetch(fullUrl, { ...init, headers })
    }) as typeof fetch
    api = createUdhApi(createClient(backend.token))
  }, 25_000)

  afterAll(async () => {
    globalThis.fetch = origFetch
    if (backend?.proc && backend.proc.exitCode === null) {
      await new Promise<void>((resolve) => {
        backend.proc.once("exit", () => resolve())
        backend.proc.kill("SIGTERM")
        setTimeout(() => {
          if (backend.proc.exitCode === null) backend.proc.kill("SIGKILL")
          resolve()
        }, 5_000)
      })
    }
    if (backend?.rootDir) {
      rmSync(backend.rootDir, { recursive: true, force: true })
    }
  })

  it("serves built frontend/dist via --frontend-dist with strict B1.7 CSP, assets, and fail-closed auth", async () => {
    const res = await origFetch(`${backend.baseUrl}/`)
    expect(res.status).toBe(200)
    const html = await res.text()
    expect(html).toContain('<div id="root"></div>')
    expect(html).toContain("/theme-init.js")
    expect(html).not.toContain(backend.token)
    const csp = res.headers.get("content-security-policy") ?? ""
    expect(csp).toContain("script-src 'self'")
    expect(csp).toContain("style-src 'self'")
    expect(csp).toContain("object-src 'none'")
    expect(csp).toContain("frame-ancestors 'none'")
    expect(res.headers.get("x-content-type-options")).toBe("nosniff")
    expect(res.headers.get("cache-control")).toBe("no-store")

    const themeRes = await origFetch(`${backend.baseUrl}/theme-init.js`)
    expect(themeRes.status).toBe(200)
    expect(themeRes.headers.get("content-type")).toContain("javascript")

    expect(html).toContain("/favicon.svg")
    const faviconRes = await origFetch(`${backend.baseUrl}/favicon.svg`)
    expect(faviconRes.status).toBe(200)
    expect(faviconRes.headers.get("content-type")).toContain("image/svg+xml")
    expect(faviconRes.headers.get("x-content-type-options")).toBe("nosniff")
    expect(await faviconRes.text()).toContain("<svg")

    const assetMatches = Array.from(
      html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g),
      (m) => m[1]
    )
    expect(assetMatches.length).toBeGreaterThanOrEqual(2)
    for (const assetPath of assetMatches) {
      const assetRes = await origFetch(`${backend.baseUrl}${assetPath}`)
      expect(assetRes.status).toBe(200)
      expect(assetRes.headers.get("x-content-type-options")).toBe("nosniff")
    }

    const unauth = await origFetch(`${backend.baseUrl}/api/overview`)
    expect(unauth.status).toBe(401)

    const badToken = await origFetch(`${backend.baseUrl}/api/overview`, {
      headers: { "X-UDH-Token": "0".repeat(32) },
    })
    expect(badToken.status).toBe(403)

    const badOrigin = await origFetch(`${backend.baseUrl}/api/overview`, {
      headers: {
        "X-UDH-Token": backend.token,
        Origin: "http://evil.example",
      },
    })
    expect(badOrigin.status).toBe(403)

    const crossSite = await origFetch(`${backend.baseUrl}/api/overview`, {
      headers: {
        "X-UDH-Token": backend.token,
        "Sec-Fetch-Site": "cross-site",
      },
    })
    expect(crossSite.status).toBe(403)
  })

  it("verifies 100% OpenAPI operation parity in frontend/src/api", () => {
    const spec = JSON.parse(
      readFileSync(
        path.join(REPO_ROOT, "contracts", "udh-api.openapi.json"),
        "utf-8"
      )
    ) as {
      info: { version: string }
      paths: Record<string, Record<string, { operationId?: string }>>
    }

    const apiRoot = path.join(REPO_ROOT, "frontend", "src", "api")
    const sourceFiles = [
      path.join(apiRoot, "client.ts"),
      ...readdirSync(path.join(apiRoot, "endpoints"))
        .filter((name) => name.endsWith(".ts") && !name.endsWith(".test.ts"))
        .map((name) => path.join(apiRoot, "endpoints", name)),
    ]
    const apiCode = sourceFiles
      .map((file) => readFileSync(file, "utf-8"))
      .join("\n")

    const methodMap: Record<string, string> = {
      get: "GET",
      post: "POST",
      put: "PUT",
      del: "DELETE",
    }
    const clientOps = new Set<string>([
      "GET /api/overview",
      "GET /api/runs",
      "GET /api/runs/{param}",
      "GET /api/plans/{param}",
    ])

    const callRe =
      /client\.(get|post|put|del)(?:<[\s\S]*?>)?\(\s*([`'"])(.*?)\2/g
    for (const match of apiCode.matchAll(callRe)) {
      const httpMethod = methodMap[match[1]]
      const rawPath = match[3].split("?")[0]
      let normalized = rawPath.replace(/\$\{[^}]+\}/g, "{param}")
      if (
        rawPath.endsWith("}") &&
        !/\/\$\{[^}]+\}$/.test(rawPath) &&
        normalized.endsWith("{param}")
      ) {
        normalized = normalized.slice(0, -"{param}".length)
      }
      clientOps.add(`${httpMethod} ${normalized}`)
    }

    const uncovered: string[] = []
    let totalOps = 0
    for (const [routePath, pathItem] of Object.entries(spec.paths)) {
      const normalizedRoute = routePath.replace(/\{[^}]+\}/g, "{param}")
      for (const method of ["get", "post", "put", "delete", "patch"]) {
        if (!(method in pathItem)) continue
        totalOps += 1
        // GET /api/plans/approve-input is the legacy regex alias of GET /api/plans/{change_id}
        if (method === "get" && routePath === "/api/plans/approve-input") {
          continue
        }
        const key = `${method.toUpperCase()} ${normalizedRoute}`
        if (!clientOps.has(key)) {
          uncovered.push(`${method.toUpperCase()} ${routePath}`)
        }
      }
    }

    expect(spec.info.version).toBe("1.6.0")
    expect(totalOps).toBe(105)
    expect(uncovered).toEqual([])
  })

  it("executes real coupled Core, Knowledge, Providers, Plans, Delivery, Jobs and Dependencies flows", async () => {
    const ov = await api.client.overviewFull()
    expect(ov.health.checks_total).toBeGreaterThan(0)
    expect(ov.counts.PENDING).toBe(1)

    const doc = await api.core.doctor({ includeDb: true })
    expect(doc.raw.checks.some((c) => c.id === "database")).toBe(true)

    const adapters = await api.core.adapters()
    expect(adapters.canonical_order).toEqual(["pi", "opencode"])
    const adaptersPref = await api.core.adapters("pi")
    expect(adaptersPref.canonical_order).toEqual(["pi", "opencode"])

    // Managed ticket run: Plans head/plan/snapshot/git/integration-run + Dependencies contract opt-in (v13)
    const plans = await api.plans.listPlans({ limit: 10 })
    expect(plans.plans.map((p) => p.change_id)).toEqual(["live-plan"])
    const headRes = await api.plans.getHead("live-plan")
    const head = headRes.head
    expect(head.active_plan_sha256).toBeTruthy()
    const planRes = await api.plans.getPlan("live-plan", {
      spec_version: head.spec_version,
      spec_sha256: head.spec_sha256,
    })
    expect(planRes.plan.tickets).toHaveLength(1)
    const gen = {
      spec_version: head.spec_version,
      spec_sha256: head.spec_sha256,
      approval_revision: head.revision,
      plan_sha256: head.active_plan_sha256!,
    }
    const snap = await api.plans.getSnapshot("live-plan", gen)
    expect(snap.snapshot.tickets).toHaveLength(1)
    const gitStatus = await api.plans.getGitStatus("live-plan", gen)
    expect(gitStatus.git_status.state).toBe("NOT_STARTED")
    const integ = await api.plans.getIntegrationRun("live-plan", {
      spec_version: head.spec_version,
      spec_sha256: head.spec_sha256,
      approval_revision: head.revision,
    })
    expect(integ.integration).toBeNull()

    const contractRes = await api.plans.getRunContract(backend.managedRunId)
    expect(contractRes.contract).toBeTruthy()
    const attemptsRes = await api.plans.getRunAttempts(backend.managedRunId)
    expect(attemptsRes.attempts).toEqual([])
    const reviewCtx = await api.plans.readReviewContext(backend.managedRunId, {
      queries: [{ rel_path: "guide.md", line_start: 1, line_end: 5 }],
    })
    expect(reviewCtx.context).toBeTruthy()

    const depBefore = await api.dependencies.get(backend.managedRunId)
    expect(depBefore.dependencies.opted_in).toBe(false)
    const depContract = await api.dependencies.registerContract(
      backend.managedRunId,
      {
        expected_revision: 0,
        target_commit_sha: backend.commitSha,
        requirements_path: "requirements.txt",
        build_entrypoint: "build_app.py",
        artifact_entrypoint: "run_app.py",
        stack_profile: "python3-wheels-web-v1",
        user_mode: "beginner",
        developer_adapter: "pi",
      }
    )
    expect(depContract.contract).toBeTruthy()
    const depAfter = await api.dependencies.get(backend.managedRunId)
    expect(depAfter.dependencies.opted_in).toBe(true)

    // Standard run lifecycle: Create -> List with filters -> Detail -> Start -> Checkpoint -> Promote -> Evidence -> Policy -> Block -> Unblock
    const created = await api.core.createRun({
      spec_id: "coupled-spec",
      spec_version: "1.0",
      ticket_id: "T-LIVE",
      mode: "STANDARD",
    })
    const runId = created.run.run_id
    const page = await api.client.runs(10, 0, undefined, {
      state: "PENDING",
      spec_id: "coupled-spec",
      ticket_id: "T-LIVE",
    })
    expect(page.total).toBe(1)
    expect(page.runs[0].run_id).toBe(runId)

    await api.core.startRun(runId, 0)
    const cp = await api.core.recordCheckpoint(runId, {
      expected_revision: 1,
      last_confirmed_step: "smoke-coupled",
    })
    expect(cp.checkpoint).toBeTruthy()

    const promo = await api.core.promoteRun(runId)
    expect(promo.evidence.evidence_id).toBeTruthy()
    const ev = await api.core.runEvidence(runId, promo.evidence.evidence_id)
    expect(ev.evidence_ref.evidence_id).toBe(promo.evidence.evidence_id)
    const pol = await api.core.runPolicy(runId, "READ_RUN", "pi")
    expect(pol.policy).toBeTruthy()
    const polOpencode = await api.core.runPolicy(
      runId,
      "TRANSITION_RUN",
      "opencode"
    )
    expect(polOpencode.policy).toBeTruthy()

    await api.core.blockRun(runId, {
      expected_revision: 1,
      reason: "Pausa controlada",
      category: "ADMIN_PAUSE",
    })
    await api.core.unblockRun(runId, 2, "Retomada auditada")
    const detailAfter = await api.client.detail(runId)
    expect(detailAfter.run.state).toBe("PENDING")

    // Knowledge: listDocs, readDoc, readDocsBatch, listSkills, getSkill
    const docsList = await api.knowledge.listDocs()
    expect(docsList.docs.map((d) => d.relative_path)).toEqual([
      "guide.md",
      "notes.txt",
    ])
    const excerpt = await api.knowledge.readDoc({
      rel_path: "guide.md",
      line_start: 1,
      line_end: 5,
    })
    expect(excerpt.excerpt.content).toContain("# Guia UDH")
    const sectionExcerpt = await api.knowledge.readDoc({
      rel_path: "guide.md",
      section: "Uso Seguro",
    })
    expect(sectionExcerpt.excerpt.section).toBe("Uso Seguro")
    expect(sectionExcerpt.excerpt.content).toContain(
      "Conteudo exclusivo da secao segura."
    )
    expect(sectionExcerpt.excerpt.content).not.toContain("Linha 2 de teste.")
    const batch = await api.knowledge.readDocsBatch([
      { rel_path: "guide.md", line_start: 1, line_end: 5 },
      { rel_path: "notes.txt", line_start: 1, line_end: 5 },
    ])
    expect((batch as { excerpts: unknown[] }).excerpts).toHaveLength(2)

    // Client-side path traversal refusal MUST NOT touch the live Core server
    const callsBeforeTraversal = liveHttpCalls
    await expect(
      api.client.get("/api/runs/../../settings/providers")
    ).rejects.toMatchObject({ status: null })
    expect(() => api.plans.getHead("../../settings/providers")).toThrow(
      ApiError
    )
    expect(liveHttpCalls).toBe(callsBeforeTraversal)

    const skills = await api.knowledge.listSkills("DISCOVER")
    expect(skills.skills.length).toBeGreaterThan(0)
    const loadedSkill = await api.knowledge.getSkill(
      skills.skills[0].skill_id,
      "DISCOVER"
    )
    expect(loadedSkill.skill.text.length).toBeGreaterThan(0)

    // Providers vault (B1.5): list 7 providers -> configure free & paid -> models offline -> OAuth PKCE start/get -> delete
    const provs = await api.core.listProviders()
    expect(provs.vault_status).toBe("READY")
    expect(provs.providers.map((p) => p.provider_id)).toEqual([
      "local_discovery",
      "openrouter_free",
      "opencode_zen_free",
      "openrouter",
      "openai",
      "anthropic",
      "gemini",
    ])
    const cfg = await api.core.configureProvider("local_discovery", {
      port: 11434,
    })
    expect(cfg.provider.provider_id).toBe("local_discovery")
    const cfgZen = await api.core.configureProvider("opencode_zen_free", {
      use_public_token: true,
    })
    expect(cfgZen.provider.provider_id).toBe("opencode_zen_free")
    const cfgPaid = await api.core.configureProvider("openrouter", {
      api_key: "sk-or-live-test-12345678",
      allow_paid_usage: true,
      max_calls_per_run: 8,
      max_output_tokens: 2048,
      max_total_tokens_per_run: 50000,
      max_cost_usd_per_run: 2.5,
    })
    expect(cfgPaid.provider.has_secret).toBe(true)
    expect(cfgPaid.provider.allow_paid_usage).toBe(true)
    expect(cfgPaid.provider.budget?.max_cost_usd_per_run).toBe(2.5)
    const updatedPaid = await api.core.configureProvider("openrouter", {
      default_model: "openai/gpt-4o-mini",
    })
    expect(updatedPaid.provider.has_secret).toBe(true)
    expect(updatedPaid.provider.default_model).toBe("openai/gpt-4o-mini")

    const unconfiguredModels = await api.core.listModels("anthropic")
    expect(unconfiguredModels.provider_id).toBe("anthropic")
    expect(unconfiguredModels.mode).toBe("cloud_paid")
    expect(unconfiguredModels.ok).toBe(false)
    expect(unconfiguredModels.reason_code).toBe("PROVIDER_NOT_CONFIGURED")

    const unconfiguredFree = await api.core.freeModels("openrouter_free")
    expect(unconfiguredFree.provider_id).toBe("openrouter_free")
    expect(unconfiguredFree.ok).toBe(false)
    expect(unconfiguredFree.reason_code).toBe("PROVIDER_NOT_CONFIGURED")

    const oauthFree = await api.core.startProviderOAuth("openrouter_free")
    expect(oauthFree.status).toBe("PENDING")
    expect(
      validateOpenRouterAuthorizeUrl(oauthFree.authorize_url, {
        expectedOrigin: backend.baseUrl,
        forbiddenSecrets: [backend.token],
      }).ok
    ).toBe(true)
    const oauthPoll = await api.core.getProviderOAuthSession(
      "openrouter_free",
      oauthFree.session_id
    )
    expect(oauthPoll.status).toBe("PENDING")
    expect(oauthPoll.authorize_url).toBeNull()

    const oauthPaid = await api.core.startProviderOAuth("openrouter", true)
    expect(oauthPaid.status).toBe("PENDING")
    expect(oauthPaid.provider_id).toBe("openrouter")
    expect(
      validateOpenRouterAuthorizeUrl(oauthPaid.authorize_url, {
        expectedOrigin: backend.baseUrl,
        forbiddenSecrets: [backend.token],
      }).ok
    ).toBe(true)

    const delPaid = await api.core.deleteProvider("openrouter")
    expect(delPaid.deleted).toBe(true)
    await api.core.deleteProvider("opencode_zen_free")
    await api.core.deleteProvider("local_discovery")

    // Protected Apps, Deliveries & Jobs (including live 202 createJob + getJob)
    const apps = await api.delivery.listProtectedApps()
    expect(apps.apps).toEqual([])
    const delivs = await api.delivery.listDeliveries()
    expect(delivs.deliveries).toEqual([])

    const createdJob = await api.jobs.createJob({
      kind: "DOCTOR_CONFORMANCE",
      payload: { adapter: "pi", include_db: false },
    })
    expect(createdJob.job.job_id).toBeTruthy()
    const fetchedJob = await api.jobs.getJob(createdJob.job.job_id)
    expect(fetchedJob.job.job_id).toBe(createdJob.job.job_id)

    const jobsList = await api.jobs.listJobs({ limit: 10 })
    expect(jobsList.jobs.length).toBeGreaterThanOrEqual(1)
    const eventsList = await api.jobs.listEvents({ since_seq: 0, limit: 10 })
    expect(eventsList.events.length).toBeGreaterThanOrEqual(1)

    // Discovery sessions & OpenSpec snapshot validation (when OpenSpec CLI is available)
    if (backend.hasDiscovery) {
      const createdSession = await api.discovery.createSession({
        change_id: "live-discovery",
        idea: "Sistema simples de controle de tarefas pessoais offline.",
        context: "Uso individual local.",
      })
      expect(createdSession.session.change_id).toBe("live-discovery")
      const listedSessions = await api.discovery.listSessions({
        change_id: "live-discovery",
      })
      expect(listedSessions.sessions).toHaveLength(1)
      const shownSession = await api.discovery.getSession(
        createdSession.session.session_id
      )
      expect(shownSession.session.status).toBe("DISCOVERY")
      expect(shownSession.session.change_requests).toEqual([])
      expect(shownSession.session.draft_revision_attempts).toBe(0)
      await expect(
        api.discovery.createChangeRequest(
          createdSession.session.session_id,
          shownSession.session.revision,
          "a".repeat(64),
          "Sem rascunho ainda."
        )
      ).rejects.toMatchObject({ status: 409 })
      await expect(
        api.jobs.createJob({
          kind: "DISCOVERY_DRAFT_REVISION",
          payload: {},
        })
      ).rejects.toMatchObject({ status: 400 })
      const revJob = await api.discovery.startDraftRevision(
        createdSession.session.session_id,
        shownSession.session.revision,
        "a".repeat(64),
        "00000000-0000-4000-8000-000000000099"
      )
      expect(revJob.job.kind).toBe("DISCOVERY_DRAFT_REVISION")
    }

    // Legacy projects endpoints
    const legacyProjects = await api.projects.list()
    expect(legacyProjects.multi_project_enabled).toBe(false)
    expect(legacyProjects.active_project_id).toBe("default")
    expect(legacyProjects.total).toBe(1)
    const legacyProjectDetail = await api.projects.get("default")
    expect(legacyProjectDetail.project.managed).toBe(false)
    await expect(
      api.projects.create({ name: "Sem raiz", request_id: "live-legacy-p" })
    ).rejects.toMatchObject({ status: 409 })
    await expect(api.projects.select("default")).rejects.toMatchObject({
      status: 409,
    })

    // Fail-closed 404 from real Core
    await expect(
      api.client.detail("00000000-0000-4000-8000-000000000099")
    ).rejects.toBeInstanceOf(ApiError)
  })

  it("isolates projects and switches safely against real udh web --projects-root", async () => {
    const rootDir = mkdtempSync(path.join(tmpdir(), "udh-fe-projects-"))
    const projectsRoot = path.join(rootDir, "projects_root")
    mkdirSync(projectsRoot)
    const proc = spawn(
      "python3",
      ["-m", "udh.app", "web", "--projects-root", projectsRoot, "--port", "0"],
      {
        cwd: REPO_ROOT,
        env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
      }
    )
    try {
      const readyUrl = await new Promise<string>((resolve, reject) => {
        let out = ""
        let err = ""
        const timer = setTimeout(
          () => reject(new Error(`Timeout starting projects server: ${err}`)),
          10000
        )
        proc.stdout.on("data", (d: Buffer) => {
          out += d.toString("utf-8")
          const m = /http:\/\/127\.0\.0\.1:\d+\/#token=[^\s]+/.exec(out)
          if (m) {
            clearTimeout(timer)
            resolve(m[0])
          }
        })
        proc.stderr.on("data", (d: Buffer) => {
          err += d.toString("utf-8")
        })
        proc.on("exit", (code) => {
          clearTimeout(timer)
          reject(new Error(`Server exited early (${code}): ${err}`))
        })
      })
      const [baseUrl, token] = readyUrl.split("/#token=")
      const prevFetch = globalThis.fetch
      globalThis.fetch = ((input, init) => {
        const rawUrl = typeof input === "string" ? input : String(input)
        const fullUrl = rawUrl.startsWith("/") ? `${baseUrl}${rawUrl}` : rawUrl
        const headers = new Headers(init?.headers)
        headers.set("Origin", baseUrl)
        headers.set("Sec-Fetch-Site", "same-origin")
        return origFetch(fullUrl, { ...init, headers })
      }) as typeof fetch
      const projClient = createClient(token)
      const projApi = createUdhApi(projClient)

      try {
        const initial = await projApi.projects.list()
        expect(initial.multi_project_enabled).toBe(true)
        expect(initial.total).toBe(1)
        const projA = initial.active_project_id

        const created = await projApi.projects.create({
          name: "Projeto Live B",
          description: "Segundo projeto isolado",
          request_id: "live-proj-b",
        })
        const projB = created.project.project_id
        expect(created.active_project_id).toBe(projA)

        await projApi.core.createRun({
          spec_id: "spec-a",
          spec_version: "1",
          request_id: "live-run-a",
        })

        const swB = await projApi.projects.select(projB)
        expect(swB.switched).toBe(true)
        expect(swB.active_project_id).toBe(projB)
        const runsB = await projClient.runs(10, 0)
        expect(runsB.total).toBe(0)

        await projApi.core.createRun({
          spec_id: "spec-b",
          spec_version: "1",
          request_id: "live-run-b",
        })

        const swA = await projApi.projects.select(projA)
        expect(swA.switched).toBe(true)
        const runsA = await projClient.runs(10, 0)
        expect(runsA.total).toBe(1)
        expect(runsA.runs[0]?.spec_id).toBe("spec-a")
      } finally {
        globalThis.fetch = prevFetch
      }
    } finally {
      proc.kill("SIGTERM")
      await new Promise((resolve) => proc.once("exit", resolve))
      rmSync(rootDir, { recursive: true, force: true })
    }
  })
})
