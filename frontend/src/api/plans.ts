import {
  ApiError,
  createTransport,
  natural,
  parseExplanation,
  record,
  RUN_ID,
  type Explanation,
} from "./client"

export const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/
export const SHA256 = /^[0-9a-f]{64}$/
export const COMMIT_SHA = /^[0-9a-f]{40}$/
export const UUID = RUN_ID

export const RUN_STATES = ["PENDING", "IN_PROGRESS", "BLOCKED", "DONE"] as const
export type RunState = (typeof RUN_STATES)[number]

export const DELIVERY_STAGES = [
  "PENDING",
  "IMPLEMENTED",
  "TESTED",
  "ACCEPTED",
  "DELIVERED",
] as const
export type DeliveryStage = (typeof DELIVERY_STAGES)[number]

export const ATTEMPT_OUTCOMES = [
  "VERIFIED_PASS",
  "VERIFIED_PASS_OVER_BUDGET",
  "TEST_FAILED",
  "ATTEMPT_TIMEOUT",
  "AGENT_POLICY_VIOLATION",
  "AGENT_INTEGRITY_VIOLATION",
  "AGENT_EXECUTION_ERROR",
  "PROTECTED_TEST_TAMPERING",
  "VERIFIER_CONTRACT_VIOLATION",
  "VERIFIER_POLICY_VIOLATION",
] as const
export type AttemptOutcome = (typeof ATTEMPT_OUTCOMES)[number]

export const ATTEMPT_PHASES = [
  "pre_agent_integrity",
  "agent_step",
  "post_agent_integrity",
  "verify_step",
  "post_verify_integrity",
] as const
export type AttemptPhase = (typeof ATTEMPT_PHASES)[number]

export const GIT_STATES = [
  "NOT_STARTED",
  "ACTIVE",
  "PROMOTED",
  "ABANDONED",
  "OTHER_PLAN_ACTIVE",
] as const
export type PlanGitState = (typeof GIT_STATES)[number]

export const GIT_FILE_STATUSES = ["A", "M", "D", "T"] as const
export type PlanGitFileStatus = (typeof GIT_FILE_STATUSES)[number]

export type PlanHead = {
  change_id: string
  spec_version: string
  spec_sha256: string
  revision: number
  active_plan_sha256: string | null
}

export type PlanGeneration = {
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
}

export type PlanListPage = {
  plans: PlanHead[]
  next_after_change_id: string | null
}

export type ManagedTicketCoverage = {
  task_id: string
  criterion_id: string
}

export type ManagedTicket = {
  id: string
  objective: string
  coverage: ManagedTicketCoverage[]
  depends_on: string[]
  checks: string[]
}

export type TicketPlan = {
  change_id: string
  spec_version: string
  spec_sha256: string
  tickets: ManagedTicket[]
}

export type TicketPlanData = {
  plan: TicketPlan
  plan_sha256: string
}

export type ManagedTicketAttempt = {
  id: number
  run_id: string
  run_revision: number
  attempt_number: number
  request_id: string
  adapter: string
  outcome: AttemptOutcome
  phase: AttemptPhase
  summary: string
  evidence_sha256: string | null
  failed_checks: string[]
  duration_seconds: number
  created_at: string
}

export type PlanRunSummary = {
  run_id: string
  request_id: string
  spec_id: string
  spec_version: string
  state: RunState
  created_at: string
  revision: number | null
  ticket_id: string | null
}

export type ManagedTicketAcceptanceSummary = {
  run_id: string
  ticket_id: string
  run_revision: number
  commit_sha: string
  artifact_digest: string
  created_at: string
  snapshot_sha256: string
}

export type PlanSnapshotTicket = {
  ticket: ManagedTicket
  run: PlanRunSummary
  contract_sha256: string
  acceptance: ManagedTicketAcceptanceSummary | null
  attempts: ManagedTicketAttempt[]
}

export type PlanIntegrationRun = {
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
  integration_run_id: string
  request_id: string
  created_at: string
  run: PlanRunSummary
}

export type PlanSnapshot = {
  head: PlanHead
  plan: TicketPlan
  plan_sha256: string
  tickets: PlanSnapshotTicket[]
  integration: PlanIntegrationRun | null
}

export type DeliverySummary = {
  run_id: string
  run_state: RunState
  run_revision: number
  delivery_stage: DeliveryStage
  current_artifact_digest: string | null
  artifact_intact: boolean
  at_passed: boolean
  smoke_passed: boolean
  has_stale_evidences: boolean
  has_unknown_pendencies: boolean
  can_deliver: boolean
  environment_verified: string | null
  delivery_mode: string
  unverified_targets: string[]
}

export type IntegrationDeliveryDetail = {
  run: PlanRunSummary
  delivery: DeliverySummary
  block_explanation: Explanation
  delivery_explanation: Explanation
}

export type PlanGitChangedFile = {
  path: string
  status: PlanGitFileStatus
  additions: number | null
  deletions: number | null
}

export const PLAN_RUN_NEXT_STATUSES = [
  "PLAN_BLOCKED",
  "AWAITING_INDEPENDENT_REVIEW",
  "READY_FOR_DELIVERY",
  "DELIVERED",
] as const
export type PlanRunNextStatus = (typeof PLAN_RUN_NEXT_STATUSES)[number]

export type PlanRunNextResult = {
  status: PlanRunNextStatus
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
  reason_code: string
  requires_independent_review: boolean
  ticket_id: string | null
  run_id: string | null
  run_revision: number | null
  adapter: string | null
  attempts: ManagedTicketAttempt[]
  at_evidence_id: string | null
  at_evidence_sha256: string | null
  integration_run_id: string | null
  integration_run_revision: number | null
  artifact_digest: string | null
  commit_sha: string | null
  f05_evidence_id: string | null
  smoke_evidence_id: string | null
  delivery: DeliverySummary | null
  explanation: Explanation | null
}

export type DeliverResult = {
  completion: {
    run_id: string
    revision: number
    to_state: RunState
  }
  delivery: DeliverySummary
}

export type PlanGitPromotion = {
  status: "PROMOTED" | "ALREADY_PROMOTED"
  reason_code: "PLAN_BRANCH_PROMOTED" | "PLAN_BRANCH_ALREADY_PROMOTED"
  already_promoted: boolean
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
  origin_ref: string
  plan_ref: string
  promoted_ref: string
  base_commit_sha: string
  promoted_commit_sha: string
  integration_run_id: string
  integration_run_revision: number
  artifact_digest: string
  f05_evidence_id: string
  smoke_evidence_id: string
  delivery: DeliverySummary
}

export type PlanGitAbandonment = {
  status: "ABANDONED" | "ALREADY_ABANDONED"
  reason_code: "PLAN_BRANCH_ABANDONED" | "PLAN_BRANCH_ALREADY_ABANDONED"
  already_abandoned: boolean
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
  origin_ref: string
  plan_ref: string
  abandoned_ref: string
  base_commit_sha: string
  abandoned_commit_sha: string
  ticket_states: Record<string, RunState>
  integration_state: RunState | null
}

export type PlanGitStatus = {
  state: PlanGitState
  change_id: string
  spec_version: string
  spec_sha256: string
  approval_revision: number
  plan_sha256: string
  plan_id: string
  runs_id: string
  origin_ref: string | null
  plan_ref: string
  record_ref: string | null
  base_commit_sha: string | null
  tip_commit_sha: string | null
  head_ref: string | null
  head_commit_sha: string | null
  worktree_clean: boolean | null
  commits: string[]
  commits_truncated: boolean
  changed_files: PlanGitChangedFile[]
  files_truncated: boolean
  files_changed: number
  total_additions: number
  total_deletions: number
}

function requireValid(valid: unknown): asserts valid {
  if (!valid) throw new ApiError(null)
}

function text(value: unknown): value is string {
  return typeof value === "string"
}

function validId(value: unknown): value is string {
  return text(value) && IDENTIFIER.test(value) && !value.includes("..")
}

function positiveInt(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 1
}

function isOneOf<const T extends readonly string[]>(
  allowed: T,
  value: unknown
): value is T[number] {
  return text(value) && allowed.includes(value)
}

export function requireSafeRevision(value: unknown, min: 0 | 1): number {
  if (typeof value === "number" && !Number.isSafeInteger(value)) {
    throw new ApiError(null, {
      what_happened:
        "A revisão recebida não pode ser representada com segurança nesta interface. Nenhuma ação pode ser enviada; verifique a compatibilidade com o Core.",
    })
  }
  if (typeof value !== "number" || value < min) throw new ApiError(null)
  return value
}

function parseHead(value: unknown): PlanHead {
  requireValid(record(value))
  const revision = requireSafeRevision(value.revision, 1)
  requireValid(
    validId(value.change_id) &&
      validId(value.spec_version) &&
      text(value.spec_sha256) &&
      SHA256.test(value.spec_sha256) &&
      (value.active_plan_sha256 === null ||
        (text(value.active_plan_sha256) &&
          SHA256.test(value.active_plan_sha256)))
  )
  return {
    change_id: value.change_id,
    spec_version: value.spec_version,
    spec_sha256: value.spec_sha256,
    revision,
    active_plan_sha256: value.active_plan_sha256,
  }
}

function parseTicket(value: unknown): ManagedTicket {
  requireValid(record(value))
  requireValid(
    validId(value.id) &&
      text(value.objective) &&
      value.objective.length > 0 &&
      Array.isArray(value.coverage) &&
      value.coverage.length > 0 &&
      value.coverage.every(
        (c) => record(c) && validId(c.task_id) && validId(c.criterion_id)
      ) &&
      Array.isArray(value.depends_on) &&
      value.depends_on.every(validId) &&
      Array.isArray(value.checks) &&
      value.checks.length > 0 &&
      value.checks.every((chk) => text(chk) && chk.length > 0)
  )
  return value as unknown as ManagedTicket
}

function parseTicketPlan(value: unknown): TicketPlan {
  requireValid(record(value))
  requireValid(
    validId(value.change_id) &&
      validId(value.spec_version) &&
      text(value.spec_sha256) &&
      SHA256.test(value.spec_sha256) &&
      Array.isArray(value.tickets) &&
      value.tickets.length > 0
  )
  return {
    change_id: value.change_id,
    spec_version: value.spec_version,
    spec_sha256: value.spec_sha256,
    tickets: value.tickets.map(parseTicket),
  }
}

function parseRunSummary(value: unknown): PlanRunSummary {
  requireValid(record(value))
  const revision =
    value.revision === undefined || value.revision === null
      ? null
      : requireSafeRevision(value.revision, 0)
  requireValid(
    text(value.run_id) &&
      UUID.test(value.run_id) &&
      text(value.request_id) &&
      text(value.spec_id) &&
      text(value.spec_version) &&
      isOneOf(RUN_STATES, value.state) &&
      text(value.created_at) &&
      Array.isArray(value.events) &&
      (value.ticket_id === undefined ||
        value.ticket_id === null ||
        text(value.ticket_id))
  )
  return {
    run_id: value.run_id,
    request_id: value.request_id,
    spec_id: value.spec_id,
    spec_version: value.spec_version,
    state: value.state,
    created_at: value.created_at,
    revision,
    ticket_id:
      value.ticket_id === undefined ? null : (value.ticket_id as string | null),
  }
}

export function parseManagedTicketAttempt(
  value: unknown,
  redact: (text: string) => string
): ManagedTicketAttempt {
  requireValid(record(value))
  const id = requireSafeRevision(value.id, 1)
  const runRevision = requireSafeRevision(value.run_revision, 1)
  requireValid(
    text(value.run_id) &&
      UUID.test(value.run_id) &&
      positiveInt(value.attempt_number) &&
      value.attempt_number >= 1 &&
      value.attempt_number <= 5 &&
      text(value.request_id) &&
      value.request_id.length > 0 &&
      text(value.adapter) &&
      value.adapter.length > 0 &&
      isOneOf(ATTEMPT_OUTCOMES, value.outcome) &&
      isOneOf(ATTEMPT_PHASES, value.phase) &&
      text(value.summary) &&
      (value.evidence_sha256 === null ||
        (text(value.evidence_sha256) && SHA256.test(value.evidence_sha256))) &&
      Array.isArray(value.failed_checks) &&
      value.failed_checks.every(text) &&
      typeof value.duration_seconds === "number" &&
      Number.isFinite(value.duration_seconds) &&
      value.duration_seconds >= 0 &&
      text(value.created_at)
  )
  return {
    id,
    run_id: value.run_id,
    run_revision: runRevision,
    attempt_number: value.attempt_number,
    request_id: value.request_id,
    adapter: redact(value.adapter),
    outcome: value.outcome,
    phase: value.phase,
    summary: redact(value.summary),
    evidence_sha256: value.evidence_sha256,
    failed_checks: value.failed_checks.map(redact),
    duration_seconds: value.duration_seconds,
    created_at: value.created_at,
  }
}

function parseAcceptance(value: unknown): ManagedTicketAcceptanceSummary {
  requireValid(record(value))
  const runRevision = requireSafeRevision(value.run_revision, 1)
  requireSafeRevision(value.approval_revision, 1)
  requireValid(
    validId(value.change_id) &&
      validId(value.spec_version) &&
      text(value.spec_sha256) &&
      SHA256.test(value.spec_sha256) &&
      text(value.plan_sha256) &&
      SHA256.test(value.plan_sha256) &&
      text(value.run_id) &&
      UUID.test(value.run_id) &&
      validId(value.ticket_id) &&
      text(value.commit_sha) &&
      COMMIT_SHA.test(value.commit_sha) &&
      text(value.artifact_digest) &&
      SHA256.test(value.artifact_digest) &&
      text(value.created_at) &&
      text(value.snapshot_sha256) &&
      SHA256.test(value.snapshot_sha256)
  )
  return {
    run_id: value.run_id,
    ticket_id: value.ticket_id,
    run_revision: runRevision,
    commit_sha: value.commit_sha,
    artifact_digest: value.artifact_digest,
    created_at: value.created_at,
    snapshot_sha256: value.snapshot_sha256,
  }
}

function parseIntegrationRun(value: unknown): PlanIntegrationRun {
  requireValid(record(value))
  const approvalRevision = requireSafeRevision(value.approval_revision, 1)
  const run = parseRunSummary(value.run)
  requireValid(
    validId(value.change_id) &&
      validId(value.spec_version) &&
      text(value.spec_sha256) &&
      SHA256.test(value.spec_sha256) &&
      text(value.plan_sha256) &&
      SHA256.test(value.plan_sha256) &&
      text(value.integration_run_id) &&
      UUID.test(value.integration_run_id) &&
      run.run_id === value.integration_run_id &&
      text(value.request_id) &&
      value.request_id.length > 0 &&
      text(value.created_at)
  )
  return {
    change_id: value.change_id,
    spec_version: value.spec_version,
    spec_sha256: value.spec_sha256,
    approval_revision: approvalRevision,
    plan_sha256: value.plan_sha256,
    integration_run_id: value.integration_run_id,
    request_id: value.request_id,
    created_at: value.created_at,
    run,
  }
}

export function parseDeliverySummary(
  value: unknown,
  redact: (text: string) => string = (t) => t
): DeliverySummary {
  requireValid(record(value))
  const runRevision = requireSafeRevision(value.run_revision, 0)
  requireValid(
    text(value.run_id) &&
      UUID.test(value.run_id) &&
      isOneOf(RUN_STATES, value.run_state) &&
      isOneOf(DELIVERY_STAGES, value.delivery_stage) &&
      (value.current_artifact_digest === null ||
        text(value.current_artifact_digest)) &&
      typeof value.artifact_intact === "boolean" &&
      typeof value.at_passed === "boolean" &&
      typeof value.smoke_passed === "boolean" &&
      typeof value.has_stale_evidences === "boolean" &&
      typeof value.has_unknown_pendencies === "boolean" &&
      typeof value.can_deliver === "boolean" &&
      (value.environment_verified === null ||
        text(value.environment_verified)) &&
      text(value.delivery_mode) &&
      Array.isArray(value.unverified_targets) &&
      value.unverified_targets.every(text)
  )
  return {
    run_id: value.run_id,
    run_state: value.run_state,
    run_revision: runRevision,
    delivery_stage: value.delivery_stage,
    current_artifact_digest:
      value.current_artifact_digest === null
        ? null
        : redact(value.current_artifact_digest),
    artifact_intact: value.artifact_intact,
    at_passed: value.at_passed,
    smoke_passed: value.smoke_passed,
    has_stale_evidences: value.has_stale_evidences,
    has_unknown_pendencies: value.has_unknown_pendencies,
    can_deliver: value.can_deliver,
    environment_verified:
      value.environment_verified === null
        ? null
        : redact(value.environment_verified),
    delivery_mode: redact(value.delivery_mode),
    unverified_targets: value.unverified_targets.map(redact),
  }
}

function parseGitChangedFile(
  value: unknown,
  redact: (text: string) => string
): PlanGitChangedFile {
  requireValid(record(value))
  requireValid(
    text(value.path) &&
      value.path.length > 0 &&
      isOneOf(GIT_FILE_STATUSES, value.status) &&
      (value.additions === null || natural(value.additions)) &&
      (value.deletions === null || natural(value.deletions))
  )
  return {
    path: redact(value.path),
    status: value.status,
    additions: value.additions,
    deletions: value.deletions,
  }
}

function parseGitStatus(
  value: unknown,
  gen: PlanGeneration,
  redact: (text: string) => string
): PlanGitStatus {
  requireValid(record(value))
  const approvalRevision = requireSafeRevision(value.approval_revision, 1)
  requireValid(
    isOneOf(GIT_STATES, value.state) &&
      value.change_id === gen.change_id &&
      value.spec_version === gen.spec_version &&
      value.spec_sha256 === gen.spec_sha256 &&
      approvalRevision === gen.approval_revision &&
      value.plan_sha256 === gen.plan_sha256 &&
      text(value.plan_id) &&
      SHA256.test(value.plan_id) &&
      text(value.runs_id) &&
      SHA256.test(value.runs_id) &&
      (value.origin_ref === null || text(value.origin_ref)) &&
      text(value.plan_ref) &&
      value.plan_ref.length > 0 &&
      (value.record_ref === null || text(value.record_ref)) &&
      (value.base_commit_sha === null ||
        (text(value.base_commit_sha) &&
          COMMIT_SHA.test(value.base_commit_sha))) &&
      (value.tip_commit_sha === null ||
        (text(value.tip_commit_sha) &&
          COMMIT_SHA.test(value.tip_commit_sha))) &&
      (value.head_ref === null || text(value.head_ref)) &&
      (value.head_commit_sha === null ||
        (text(value.head_commit_sha) &&
          COMMIT_SHA.test(value.head_commit_sha))) &&
      (value.worktree_clean === null ||
        typeof value.worktree_clean === "boolean") &&
      Array.isArray(value.commits) &&
      value.commits.every((sha) => text(sha) && COMMIT_SHA.test(sha)) &&
      typeof value.commits_truncated === "boolean" &&
      Array.isArray(value.changed_files) &&
      typeof value.files_truncated === "boolean" &&
      natural(value.files_changed) &&
      natural(value.total_additions) &&
      natural(value.total_deletions)
  )
  return {
    state: value.state,
    change_id: value.change_id,
    spec_version: value.spec_version,
    spec_sha256: value.spec_sha256,
    approval_revision: approvalRevision,
    plan_sha256: value.plan_sha256,
    plan_id: value.plan_id,
    runs_id: value.runs_id,
    origin_ref: value.origin_ref === null ? null : redact(value.origin_ref),
    plan_ref: redact(value.plan_ref),
    record_ref: value.record_ref === null ? null : redact(value.record_ref),
    base_commit_sha: value.base_commit_sha,
    tip_commit_sha: value.tip_commit_sha,
    head_ref: value.head_ref === null ? null : redact(value.head_ref),
    head_commit_sha: value.head_commit_sha,
    worktree_clean: value.worktree_clean,
    commits: value.commits,
    commits_truncated: value.commits_truncated,
    changed_files: value.changed_files.map((item) =>
      parseGitChangedFile(item, redact)
    ),
    files_truncated: value.files_truncated,
    files_changed: value.files_changed,
    total_additions: value.total_additions,
    total_deletions: value.total_deletions,
  }
}

export function orderTicketsByStage<T>(
  items: readonly T[],
  getTicket: (item: T) => { id: string; depends_on: readonly string[] }
): Array<{ item: T; stage: number }> {
  const byId = new Map<string, { item: T; deps: readonly string[] }>()
  for (const item of items) {
    const ticket = getTicket(item)
    byId.set(ticket.id, { item, deps: ticket.depends_on })
  }
  const memo = new Map<string, number>()
  const visiting = new Set<string>()

  function stageOf(id: string): number {
    const cached = memo.get(id)
    if (cached !== undefined) return cached
    if (visiting.has(id)) return 1
    visiting.add(id)
    const entry = byId.get(id)
    let stage = 1
    if (entry) {
      for (const dep of entry.deps) {
        if (byId.has(dep)) stage = Math.max(stage, stageOf(dep) + 1)
      }
    }
    visiting.delete(id)
    memo.set(id, stage)
    return stage
  }

  return items
    .map((item, index) => ({
      item,
      index,
      stage: stageOf(getTicket(item).id),
    }))
    .sort((a, b) => a.stage - b.stage || a.index - b.index)
    .map(({ item, stage }) => ({ item, stage }))
}

function generationQuery(gen: PlanGeneration): string {
  const params = new URLSearchParams({
    spec_version: gen.spec_version,
    spec_sha256: gen.spec_sha256,
    approval_revision: String(gen.approval_revision),
    plan_sha256: gen.plan_sha256,
  })
  return params.toString()
}

function requireGeneration(gen: PlanGeneration) {
  requireValid(
    validId(gen.change_id) &&
      validId(gen.spec_version) &&
      SHA256.test(gen.spec_sha256) &&
      positiveInt(gen.approval_revision) &&
      SHA256.test(gen.plan_sha256)
  )
}

export function planRunNextRequestId(gen: PlanGeneration): string {
  requireGeneration(gen)
  const identity = `plan:${gen.change_id}:${gen.approval_revision}:${gen.plan_sha256}:${crypto.randomUUID()}`
  requireValid(identity.length <= 256)
  return identity
}

export function planDeliverRequestId(runId: string): string {
  requireValid(UUID.test(runId))
  return `plan-deliver:${runId}:${crypto.randomUUID()}`
}

function nullableUuid(value: unknown): value is string | null {
  return value === null || (text(value) && UUID.test(value))
}

function nullableSha256(value: unknown): value is string | null {
  return value === null || (text(value) && SHA256.test(value))
}

export function parsePlanRunNextResult(
  value: unknown,
  expectedGen: PlanGeneration,
  redact: (text: string) => string = (t) => t
): PlanRunNextResult {
  requireValid(record(value))
  const approvalRevision = requireSafeRevision(value.approval_revision, 1)
  const runRevision =
    value.run_revision === null
      ? null
      : requireSafeRevision(value.run_revision, 0)
  const integrationRunRevision =
    value.integration_run_revision === null
      ? null
      : requireSafeRevision(value.integration_run_revision, 0)
  requireValid(
    isOneOf(PLAN_RUN_NEXT_STATUSES, value.status) &&
      value.change_id === expectedGen.change_id &&
      value.spec_version === expectedGen.spec_version &&
      value.spec_sha256 === expectedGen.spec_sha256 &&
      approvalRevision === expectedGen.approval_revision &&
      value.plan_sha256 === expectedGen.plan_sha256 &&
      text(value.reason_code) &&
      typeof value.requires_independent_review === "boolean" &&
      (value.ticket_id === null || validId(value.ticket_id)) &&
      nullableUuid(value.run_id) &&
      (value.adapter === null || text(value.adapter)) &&
      Array.isArray(value.attempts) &&
      nullableUuid(value.at_evidence_id) &&
      nullableSha256(value.at_evidence_sha256) &&
      nullableUuid(value.integration_run_id) &&
      nullableSha256(value.artifact_digest) &&
      (value.commit_sha === null ||
        (text(value.commit_sha) && COMMIT_SHA.test(value.commit_sha))) &&
      nullableUuid(value.f05_evidence_id) &&
      nullableUuid(value.smoke_evidence_id) &&
      (value.delivery === null || record(value.delivery)) &&
      (value.explanation === null || record(value.explanation))
  )
  return {
    status: value.status,
    change_id: value.change_id as string,
    spec_version: value.spec_version as string,
    spec_sha256: value.spec_sha256 as string,
    approval_revision: approvalRevision,
    plan_sha256: value.plan_sha256 as string,
    reason_code: redact(value.reason_code as string),
    requires_independent_review: value.requires_independent_review as boolean,
    ticket_id: value.ticket_id as string | null,
    run_id: value.run_id as string | null,
    run_revision: runRevision,
    adapter: value.adapter === null ? null : redact(value.adapter as string),
    attempts: (value.attempts as unknown[]).map((a) =>
      parseManagedTicketAttempt(a, redact)
    ),
    at_evidence_id: value.at_evidence_id as string | null,
    at_evidence_sha256: value.at_evidence_sha256 as string | null,
    integration_run_id: value.integration_run_id as string | null,
    integration_run_revision: integrationRunRevision,
    artifact_digest: value.artifact_digest as string | null,
    commit_sha: value.commit_sha as string | null,
    f05_evidence_id: value.f05_evidence_id as string | null,
    smoke_evidence_id: value.smoke_evidence_id as string | null,
    delivery:
      value.delivery === null
        ? null
        : parseDeliverySummary(value.delivery, redact),
    explanation:
      value.explanation === null
        ? null
        : parseExplanation(value.explanation, redact),
  }
}

function generationPayload(gen: PlanGeneration) {
  return {
    spec_version: gen.spec_version,
    spec_sha256: gen.spec_sha256,
    approval_revision: gen.approval_revision,
    plan_sha256: gen.plan_sha256,
  }
}

export function createPlansClient(token: string, onRefused?: () => void) {
  const transport = createTransport(token, onRefused)

  return {
    redact: transport.redact,

    async list(
      afterChangeId: string | null,
      signal: AbortSignal,
      limit = 10
    ): Promise<PlanListPage> {
      requireValid(positiveInt(limit) && limit <= 100)
      const params = new URLSearchParams({ limit: String(limit) })
      if (afterChangeId !== null) {
        requireValid(validId(afterChangeId))
        params.set("after_change_id", afterChangeId)
      }
      const body = await transport.request(
        `/api/plans?${params.toString()}`,
        signal
      )
      requireValid(
        record(body) &&
          Array.isArray(body.plans) &&
          (body.next_after_change_id === null ||
            validId(body.next_after_change_id))
      )
      return {
        plans: body.plans.map(parseHead),
        next_after_change_id: body.next_after_change_id,
      }
    },

    async head(changeId: string, signal: AbortSignal): Promise<PlanHead> {
      requireValid(validId(changeId))
      const body = await transport.request(
        `/api/plans/${changeId}/head`,
        signal
      )
      requireValid(record(body))
      const head = parseHead(body.head)
      requireValid(head.change_id === changeId)
      return head
    },

    async plan(
      changeId: string,
      signal: AbortSignal,
      ref?: { spec_version: string; spec_sha256: string }
    ): Promise<TicketPlanData> {
      requireValid(validId(changeId))
      let path = `/api/plans/${changeId}`
      if (ref) {
        requireValid(validId(ref.spec_version) && SHA256.test(ref.spec_sha256))
        const params = new URLSearchParams({
          spec_version: ref.spec_version,
          spec_sha256: ref.spec_sha256,
        })
        path += `?${params.toString()}`
      }
      const body = await transport.request(path, signal)
      requireValid(
        record(body) && text(body.plan_sha256) && SHA256.test(body.plan_sha256)
      )
      const plan = parseTicketPlan(body.plan)
      requireValid(plan.change_id === changeId)
      if (ref) {
        requireValid(
          plan.spec_version === ref.spec_version &&
            plan.spec_sha256 === ref.spec_sha256
        )
      }
      return { plan, plan_sha256: body.plan_sha256 }
    },

    async snapshot(
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanSnapshot> {
      requireGeneration(gen)
      const body = await transport.request(
        `/api/plans/${gen.change_id}/snapshot?${generationQuery(gen)}`,
        signal
      )
      requireValid(record(body) && record(body.snapshot))
      const snap = body.snapshot
      const head = parseHead(snap.head)
      const plan = parseTicketPlan(snap.plan)
      requireValid(
        text(snap.plan_sha256) &&
          SHA256.test(snap.plan_sha256) &&
          head.change_id === gen.change_id &&
          head.spec_version === gen.spec_version &&
          head.spec_sha256 === gen.spec_sha256 &&
          head.revision === gen.approval_revision &&
          snap.plan_sha256 === gen.plan_sha256 &&
          plan.change_id === gen.change_id &&
          Array.isArray(snap.tickets)
      )
      const tickets: PlanSnapshotTicket[] = snap.tickets.map((entry) => {
        requireValid(record(entry))
        const ticket = parseTicket(entry.ticket)
        const run = parseRunSummary(entry.run)
        requireValid(
          record(entry.contract) &&
            text(entry.contract_sha256) &&
            SHA256.test(entry.contract_sha256) &&
            Array.isArray(entry.attempts)
        )
        const acceptance =
          entry.acceptance === null ? null : parseAcceptance(entry.acceptance)
        return {
          ticket,
          run,
          contract_sha256: entry.contract_sha256,
          acceptance,
          attempts: entry.attempts.map((a) =>
            parseManagedTicketAttempt(a, transport.redact)
          ),
        }
      })
      const integration =
        snap.integration === null ? null : parseIntegrationRun(snap.integration)
      return {
        head,
        plan,
        plan_sha256: snap.plan_sha256,
        tickets,
        integration,
      }
    },

    async integrationRun(
      gen: Omit<PlanGeneration, "plan_sha256">,
      signal: AbortSignal
    ): Promise<PlanIntegrationRun | null> {
      requireValid(
        validId(gen.change_id) &&
          validId(gen.spec_version) &&
          SHA256.test(gen.spec_sha256) &&
          positiveInt(gen.approval_revision)
      )
      const params = new URLSearchParams({
        spec_version: gen.spec_version,
        spec_sha256: gen.spec_sha256,
        approval_revision: String(gen.approval_revision),
      })
      const body = await transport.request(
        `/api/plans/${gen.change_id}/integration-run?${params.toString()}`,
        signal
      )
      requireValid(record(body))
      if (body.integration === null) return null
      const integration = parseIntegrationRun(body.integration)
      requireValid(
        integration.change_id === gen.change_id &&
          integration.spec_version === gen.spec_version &&
          integration.spec_sha256 === gen.spec_sha256 &&
          integration.approval_revision === gen.approval_revision
      )
      return integration
    },

    async attempts(
      runId: string,
      signal: AbortSignal,
      runRevision?: number
    ): Promise<ManagedTicketAttempt[]> {
      requireValid(UUID.test(runId))
      let path = `/api/runs/${runId}/attempts`
      if (runRevision !== undefined) {
        requireValid(positiveInt(runRevision))
        path += `?run_revision=${runRevision}`
      }
      const body = await transport.request(path, signal)
      requireValid(record(body) && Array.isArray(body.attempts))
      const parsed = body.attempts.map((a) =>
        parseManagedTicketAttempt(a, transport.redact)
      )
      requireValid(parsed.every((a) => a.run_id === runId))
      return parsed
    },

    async integrationDelivery(
      runId: string,
      signal: AbortSignal
    ): Promise<IntegrationDeliveryDetail> {
      requireValid(UUID.test(runId))
      const body = await transport.request(`/api/runs/${runId}`, signal)
      requireValid(record(body))
      const run = parseRunSummary(body.run)
      const delivery = parseDeliverySummary(body.delivery, transport.redact)
      requireValid(run.run_id === runId && delivery.run_id === runId)
      return {
        run,
        delivery,
        block_explanation: parseExplanation(
          body.block_explanation,
          transport.redact
        ),
        delivery_explanation: parseExplanation(
          body.delivery_explanation,
          transport.redact
        ),
      }
    },

    async gitStatus(
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanGitStatus> {
      requireGeneration(gen)
      const body = await transport.request(
        `/api/plans/${gen.change_id}/git?${generationQuery(gen)}`,
        signal
      )
      requireValid(record(body))
      return parseGitStatus(body.git_status, gen, transport.redact)
    },

    async runNext(
      gen: PlanGeneration,
      requestId: string,
      signal: AbortSignal
    ): Promise<unknown> {
      requireGeneration(gen)
      const prefix = `plan:${gen.change_id}:${gen.approval_revision}:${gen.plan_sha256}:`
      requireValid(
        requestId.startsWith(prefix) &&
          UUID.test(requestId.slice(prefix.length)) &&
          requestId.length <= 256
      )
      return transport.request(`/api/plans/${gen.change_id}/run-next`, signal, {
        ...generationPayload(gen),
        request_id: requestId,
      })
    },

    async deliver(
      runId: string,
      expectedRevision: number,
      requestId: string,
      signal: AbortSignal
    ): Promise<DeliverResult> {
      requireValid(UUID.test(runId))
      const rev = requireSafeRevision(expectedRevision, 0)
      const prefix = `plan-deliver:${runId}:`
      requireValid(
        requestId.startsWith(prefix) &&
          UUID.test(requestId.slice(prefix.length))
      )
      const body = await transport.request(
        `/api/runs/${runId}/deliver`,
        signal,
        {
          expected_revision: rev,
          request_id: requestId,
        }
      )
      requireValid(record(body) && record(body.completion))
      const completionRevision = requireSafeRevision(
        body.completion.revision,
        0
      )
      const delivery = parseDeliverySummary(body.delivery, transport.redact)
      requireValid(
        body.completion.run_id === runId &&
          isOneOf(RUN_STATES, body.completion.to_state) &&
          delivery.run_id === runId
      )
      return {
        completion: {
          run_id: runId,
          revision: completionRevision,
          to_state: body.completion.to_state,
        },
        delivery,
      }
    },

    async promoteGit(
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanGitPromotion> {
      requireGeneration(gen)
      const body = await transport.request(
        `/api/plans/${gen.change_id}/git/promote`,
        signal,
        generationPayload(gen)
      )
      requireValid(record(body) && record(body.promotion))
      const p = body.promotion
      const approvalRevision = requireSafeRevision(p.approval_revision, 1)
      const integrationRunRevision = requireSafeRevision(
        p.integration_run_revision,
        0
      )
      const delivery = parseDeliverySummary(p.delivery, transport.redact)
      requireValid(
        isOneOf(["PROMOTED", "ALREADY_PROMOTED"] as const, p.status) &&
          isOneOf(
            ["PLAN_BRANCH_PROMOTED", "PLAN_BRANCH_ALREADY_PROMOTED"] as const,
            p.reason_code
          ) &&
          typeof p.already_promoted === "boolean" &&
          p.change_id === gen.change_id &&
          p.spec_version === gen.spec_version &&
          p.spec_sha256 === gen.spec_sha256 &&
          approvalRevision === gen.approval_revision &&
          p.plan_sha256 === gen.plan_sha256 &&
          text(p.origin_ref) &&
          text(p.plan_ref) &&
          text(p.promoted_ref) &&
          text(p.base_commit_sha) &&
          COMMIT_SHA.test(p.base_commit_sha) &&
          text(p.promoted_commit_sha) &&
          COMMIT_SHA.test(p.promoted_commit_sha) &&
          text(p.integration_run_id) &&
          UUID.test(p.integration_run_id) &&
          text(p.artifact_digest) &&
          SHA256.test(p.artifact_digest) &&
          text(p.f05_evidence_id) &&
          UUID.test(p.f05_evidence_id) &&
          text(p.smoke_evidence_id) &&
          UUID.test(p.smoke_evidence_id)
      )
      return {
        status: p.status,
        reason_code: p.reason_code,
        already_promoted: p.already_promoted,
        change_id: p.change_id,
        spec_version: p.spec_version,
        spec_sha256: p.spec_sha256,
        approval_revision: approvalRevision,
        plan_sha256: p.plan_sha256,
        origin_ref: transport.redact(p.origin_ref),
        plan_ref: transport.redact(p.plan_ref),
        promoted_ref: transport.redact(p.promoted_ref),
        base_commit_sha: p.base_commit_sha,
        promoted_commit_sha: p.promoted_commit_sha,
        integration_run_id: p.integration_run_id,
        integration_run_revision: integrationRunRevision,
        artifact_digest: p.artifact_digest,
        f05_evidence_id: p.f05_evidence_id,
        smoke_evidence_id: p.smoke_evidence_id,
        delivery,
      }
    },

    async abandonGit(
      gen: PlanGeneration,
      signal: AbortSignal
    ): Promise<PlanGitAbandonment> {
      requireGeneration(gen)
      const body = await transport.request(
        `/api/plans/${gen.change_id}/git/abandon`,
        signal,
        generationPayload(gen)
      )
      requireValid(record(body) && record(body.abandonment))
      const a = body.abandonment
      const approvalRevision = requireSafeRevision(a.approval_revision, 1)
      requireValid(
        isOneOf(["ABANDONED", "ALREADY_ABANDONED"] as const, a.status) &&
          isOneOf(
            ["PLAN_BRANCH_ABANDONED", "PLAN_BRANCH_ALREADY_ABANDONED"] as const,
            a.reason_code
          ) &&
          typeof a.already_abandoned === "boolean" &&
          a.change_id === gen.change_id &&
          a.spec_version === gen.spec_version &&
          a.spec_sha256 === gen.spec_sha256 &&
          approvalRevision === gen.approval_revision &&
          a.plan_sha256 === gen.plan_sha256 &&
          text(a.origin_ref) &&
          text(a.plan_ref) &&
          text(a.abandoned_ref) &&
          text(a.base_commit_sha) &&
          COMMIT_SHA.test(a.base_commit_sha) &&
          text(a.abandoned_commit_sha) &&
          COMMIT_SHA.test(a.abandoned_commit_sha) &&
          record(a.ticket_states) &&
          Object.values(a.ticket_states).every((s) => isOneOf(RUN_STATES, s)) &&
          (a.integration_state === null ||
            isOneOf(RUN_STATES, a.integration_state))
      )
      return {
        status: a.status,
        reason_code: a.reason_code,
        already_abandoned: a.already_abandoned,
        change_id: a.change_id,
        spec_version: a.spec_version,
        spec_sha256: a.spec_sha256,
        approval_revision: approvalRevision,
        plan_sha256: a.plan_sha256,
        origin_ref: transport.redact(a.origin_ref),
        plan_ref: transport.redact(a.plan_ref),
        abandoned_ref: transport.redact(a.abandoned_ref),
        base_commit_sha: a.base_commit_sha,
        abandoned_commit_sha: a.abandoned_commit_sha,
        ticket_states: a.ticket_states as Record<string, RunState>,
        integration_state: a.integration_state,
      }
    },
  }
}

export type PlansClient = ReturnType<typeof createPlansClient>
