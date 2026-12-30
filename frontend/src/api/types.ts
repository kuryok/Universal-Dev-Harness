export type Explanation = {
  category?: string
  category_label?: string
  reason_code?: string
  severity?: string
  what_happened?: string
  why_it_matters?: string
  what_was_verified?: string
  safe_next_action?: string
  allows_bypass?: boolean
  unblock_note?: string | null
}

export type Health = {
  overall_status?: "READY" | "READY_WITH_LIMITS" | "NOT_READY" | string
  status_label: string
  checks_total: number
  checks_ready: number
  alerts: Explanation[]
}

export type RunSummary = {
  run_id: string
  spec_id: string
  spec_version: string
  created_at: string
  state: string
  ticket_id?: string | null
  mode?: string | null
  revision?: number
}

export type EvidenceRef = {
  evidence_id: string
  run_id?: string
  kind: string
  verdict: string
  collector_route: string
  request_id: string
  summary_ref: string
  evidence_sha256: string
  artifact_digest?: string | null
  at_version?: string | null
  commit_sha?: string | null
  created_at?: string
}

export type CheckpointRecord = {
  checkpoint_id?: string
  sequence?: number
  revision?: number
  run_revision?: number
  last_confirmed_step?: string
  base_commit_sha?: string | null
  head_commit_sha?: string | null
  worktree_snapshot_sha256?: string | null
  unknown_pendencies?: unknown[]
  created_at?: string
}

export type RunFull = RunSummary & {
  request_id?: string
  events?: Array<Record<string, unknown>>
  evidence_refs?: EvidenceRef[]
  checkpoints?: CheckpointRecord[]
  has_passing_evidence?: boolean
  has_unknown_pendencies?: boolean
}

export type DeliverySummary = {
  run_id?: string
  run_state?: string
  run_revision?: number
  delivery_stage: string
  current_artifact_digest?: string | null
  artifact_intact?: boolean
  latest_promotion_evidence_id?: string | null
  latest_at?: Record<string, unknown> | null
  latest_smoke?: Record<string, unknown> | null
  at_passed?: boolean
  smoke_passed?: boolean
  has_stale_evidences?: boolean
  has_unknown_pendencies?: boolean
  can_deliver?: boolean
  environment_verified?: string | null
  delivery_mode?: string
  unverified_targets?: string[]
}

export type PreviewSession = {
  preview_id: string
  run_id: string
  artifact_digest: string
  hostname: string
  embed_mode: "tab" | "iframe" | string
  grant?: string
  ttl_seconds?: number
  created_at?: string
  expires_at?: string
  running?: boolean
  data_label?: string
  launch_url?: string
}

export type Page = {
  runs: RunSummary[]
  limit: number
  offset: number
  total: number
  has_more: boolean
}

export type Detail = {
  run: RunFull
  delivery_stage: string
  delivery?: DeliverySummary
  block_explanation: Explanation
  delivery_explanation: Explanation
  previews?: PreviewSession[]
}

export type OverviewFull = {
  health: Health
  counts: Record<string, number>
  runs: RunSummary[]
  has_default_at: boolean
  has_trusted_smoke_checks: boolean
}

export type DoctorResponse = {
  raw: {
    overall_status: string
    checks: Array<{
      id: string
      status: string
      message?: string
      summary?: string
      reason_code?: string
      next_action?: string
      details?: Record<string, unknown>
    }>
    [key: string]: unknown
  }
  health: Health
}

export type AdapterInfo = {
  adapter: string
  conformant: boolean
  preferred_default: boolean
  conformance_details: Record<string, unknown>
}

export type SelectedAdapterInfo = {
  selected_adapter: string | null
  reason_code?: string
  candidates?: string[]
  fallback_used?: boolean
}

export type AdaptersResponse = {
  overall_status: string
  canonical_order: string[]
  conformant_adapters: string[]
  adapters: AdapterInfo[]
  selected_adapter: string | SelectedAdapterInfo | null
  selection_error: { reason_code: string; message: string } | null
}

export type FreeProviderId =
  "local_discovery" | "openrouter_free" | "opencode_zen_free"

export type PaidProviderId = "openrouter" | "openai" | "anthropic" | "gemini"

export type ProviderId = FreeProviderId | PaidProviderId

export type OAuthProviderId = "openrouter_free" | "openrouter"

export type ProviderMode = "local" | "cloud_free" | "cloud_paid"

export type ProviderAuthMode = "none" | "public" | "api_key" | "oauth_pkce"

export type ProviderAvailability =
  "NOT_CONFIGURED" | "UNVERIFIED" | "AVAILABLE" | "INDISPONÍVEL"

export type ProviderBudget = {
  max_calls_per_run: number
  max_output_tokens: number
  max_total_tokens_per_run: number
  max_cost_usd_per_run: number | null
}

export type ProviderRecord = {
  provider_id: ProviderId
  label?: string
  mode?: ProviderMode
  host?: string
  configured?: boolean
  enabled?: boolean
  auth_mode?: ProviderAuthMode
  has_secret?: boolean
  port?: number | null
  default_model?: string | null
  availability: ProviderAvailability
  updated_at?: string | null
  last_tested_at?: string | null
  last_reason_code?: string | null
  last_verified_models_count?: number | null
  oauth_supported?: boolean
  allow_paid_usage?: boolean
  budget?: ProviderBudget | null
}

export type ProviderListResponse = {
  providers: ProviderRecord[]
  vault_status: "READY" | string
}

export type ConfigureLocalDiscoveryRequest = {
  port?: number
  default_model?: string | null
  enabled?: boolean
}

export type ConfigureOpenRouterFreeRequest = {
  api_key?: string
  default_model?: string | null
  enabled?: boolean
}

export type ConfigureOpenCodeZenFreeRequest =
  | {
      api_key: string
      use_public_token?: false
      default_model?: string | null
      enabled?: boolean
    }
  | {
      api_key?: never
      use_public_token?: boolean
      default_model?: string | null
      enabled?: boolean
    }

export type ConfigureOpenRouterPaidRequest = {
  api_key?: string
  default_model?: string | null
  enabled?: boolean
  allow_paid_usage?: boolean
  max_calls_per_run?: number
  max_output_tokens?: number
  max_total_tokens_per_run?: number
  max_cost_usd_per_run?: number | null
}

export type ConfigureNonMeteredPaidRequest = {
  api_key?: string
  default_model?: string | null
  enabled?: boolean
  allow_paid_usage?: boolean
  max_calls_per_run?: number
  max_output_tokens?: number
  max_total_tokens_per_run?: number
  max_cost_usd_per_run?: null
}

export type ConfigureProviderRequestMap = {
  local_discovery: ConfigureLocalDiscoveryRequest
  openrouter_free: ConfigureOpenRouterFreeRequest
  opencode_zen_free: ConfigureOpenCodeZenFreeRequest
  openrouter: ConfigureOpenRouterPaidRequest
  openai: ConfigureNonMeteredPaidRequest
  anthropic: ConfigureNonMeteredPaidRequest
  gemini: ConfigureNonMeteredPaidRequest
}

export type ConfigureProviderRequest<P extends ProviderId = ProviderId> =
  ConfigureProviderRequestMap[P]

export type ProviderResponse = {
  provider: ProviderRecord
}

export type DeleteProviderResponse = {
  provider: ProviderRecord
  deleted: boolean
}

export type ProviderTestResponse = {
  provider: ProviderRecord
  ok: boolean
  availability: ProviderAvailability
  reason_code: string
  checked_model: string | null
  models_count: number
  sample_models: string[]
  explanation: Explanation | null
}

export type ModelsResponse = {
  provider_id: ProviderId
  mode: ProviderMode
  ok: boolean
  reason_code: string
  models: string[]
  models_count: number
  explanation: Explanation | null
}

export type FreeModelsResponse = {
  provider_id: FreeProviderId
  ok: boolean
  reason_code: string
  models: string[]
  models_count: number
  explanation: Explanation | null
}

export type ProviderOAuthStatus = "PENDING" | "COMPLETED" | "FAILED" | "EXPIRED"

export type ProviderOAuthSessionResponse = {
  session_id: string
  provider_id: OAuthProviderId
  status: ProviderOAuthStatus
  authorize_url: string | null
  expires_in_seconds: number
  reason_code: string | null
  provider: ProviderRecord
}

export type JobRecord = {
  job_id: string
  kind: string
  status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED" | string
  request_id: string
  run_id: string | null
  cancel_requested?: boolean
  created_at: string
  started_at?: string | null
  finished_at?: string | null
  result?: unknown
  error?: {
    error?: string
    reason_code?: string
    message?: string
    explanation?: Explanation
  } | null
}

export type JobEventRecord = {
  seq: number
  event_type: string
  created_at: string
  job_id: string
  job_kind: string
  job_status: string
  run_id: string | null
  reason_code: string | null
  summary: string
}

export type DiscoveryGap = {
  id: string
  impact?: string
  reason?: string
  question: string
  answer?: string | null
  confirmed_answer_sha256?: string | null
}

export type DiscoveryDraft = {
  proposal?: string
  tasks?: string
  specs?: Record<string, string>
  design?: string
  [key: string]: unknown
}

export type DiscoveryChangeRequestStatus = "OPEN" | "WITHDRAWN" | "RESOLVED"

export type DiscoveryChangeRequest = {
  change_request_id: string
  snapshot_sha256: string
  reason: string
  status: DiscoveryChangeRequestStatus
  resolved_snapshot_sha256?: string | null
}

export type DiscoverySessionRecord = {
  session_id: string
  change_id: string
  context?: string
  status: "DISCOVERY" | "DRAFT" | "SPEC_READY" | string
  revision: number
  rounds?: number
  discovery_attempts?: number
  draft_attempts?: number
  draft_retry_allowed?: boolean
  draft_revision_attempts?: number
  open_gaps?: DiscoveryGap[]
  open_gaps_count?: number
  ready_for_document_review?: boolean
  has_draft?: boolean
  has_approval?: boolean
  has_handoff?: boolean
  snapshot_sha256?: string | null
  approval?: {
    revision: string
    sha256: string
    ref?: string
    approval_ref?: string
  } | null
  handoff?: { snapshot_sha256: string; [key: string]: unknown } | null
  draft?: DiscoveryDraft | null
  change_requests?: DiscoveryChangeRequest[]
}

export type PlanRunNextResult = {
  status:
    | "PLAN_BLOCKED"
    | "AWAITING_INDEPENDENT_REVIEW"
    | "READY_FOR_DELIVERY"
    | "DELIVERED"
    | string
  change_id?: string
  spec_version?: string
  spec_sha256?: string
  approval_revision?: number
  plan_sha256?: string
  reason_code: string
  requires_independent_review: boolean
  ticket_id: string | null
  run_id: string | null
  run_revision?: number | null
  adapter?: string | null
  attempts?: Array<Record<string, unknown>>
  at_evidence_id?: string | null
  at_evidence_sha256?: string | null
  integration_run_id?: string | null
  integration_run_revision?: number | null
  artifact_digest?: string | null
  commit_sha?: string | null
  f05_evidence_id?: string | null
  smoke_evidence_id?: string | null
  delivery?: DeliverySummary | null
  explanation?: Explanation | null
}

export type PlanHead = {
  change_id: string
  spec_version: string
  spec_sha256: string
  revision: number
  active_plan_sha256: string | null
}

export type TicketPlanEntry = {
  id: string
  objective: string
  coverage: Array<{ task_id: string; criterion_id: string }>
  depends_on: string[]
  checks: string[]
}

export type TicketPlan = {
  change_id: string
  spec_version: string
  spec_sha256: string
  tickets: TicketPlanEntry[]
}

export type PlanTicketSnapshot = {
  ticket: TicketPlanEntry
  run: RunFull
  contract: Record<string, unknown>
  contract_sha256: string
  acceptance: Record<string, unknown> | null
  attempts: Array<Record<string, unknown>>
}

export type PlanSnapshot = {
  head: PlanHead
  plan: TicketPlan
  plan_sha256: string
  tickets: PlanTicketSnapshot[]
  integration: ({ run: RunFull } & Record<string, unknown>) | null
}

export type PlanGitChangedFile = {
  path: string
  status: string
  additions: number | null
  deletions: number | null
}

export type PlanGitStatus = {
  state:
    | "NOT_STARTED"
    | "ACTIVE"
    | "PROMOTED"
    | "ABANDONED"
    | "OTHER_PLAN_ACTIVE"
    | string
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

export type ProtectedAppRecord = {
  app_id: string
  run_id: string
  artifact_digest: string
  revision: number
  status: string
  data_status: string
  stack_profile?: string
  running?: boolean
  data_label?: string
  created_at?: string
  updated_at?: string
  [key: string]: unknown
}

export type ModalityDeliveryRecord = {
  delivery_id: string
  run_id: string
  modality: "protected" | "exported" | string
  status: string
  revision: number
  artifact_digest: string
  protected_app_id?: string | null
  bundle_ref?: string | null
  guide_sha256?: string | null
  target_environment?: string | null
  created_at?: string
  [key: string]: unknown
}

export type DependencyView = {
  run_id: string
  run_revision: number
  opted_in: boolean
  expose_package_list?: boolean
  contract: {
    build_contract: {
      target_commit_sha: string
      requirements_path: string
      build_entrypoint: string
      artifact_entrypoint: string
      stack_profile: string
      user_mode: "beginner" | "advanced" | string
      developer_adapter: string
    }
    [key: string]: unknown
  } | null
  script_approvals: Array<Record<string, unknown>>
  decisions: Array<{
    decision_id: string
    verdict: string
    reason_code: string
    effective_mode: string
    requested_mode: string
    mode_elevated: boolean
    expose_package_list: boolean
    packages?: unknown[]
    explanation?: Explanation
    [key: string]: unknown
  }>
  operations: Array<{
    attempt_id: string
    phase: string
    verdict: string
    reason_code: string
    artifact_digest?: string
    created_at?: string
    [key: string]: unknown
  }>
  pending_operation: Record<string, unknown> | null
}

export type TrustBoundary = {
  trust_level: string
  source_kind?: string
  source?: string
  warning?: string
  [key: string]: unknown
}

export type PurgeConfirmation = {
  app_id?: string
  data_volume_id?: string
  expected_revision: number
  confirmation_phrase: string
  confirmation_sha256: string
  warning: string
  [key: string]: unknown
}

export type DocCatalogEntry = {
  relative_path: string
  media_type: string | null
  size_bytes: number
  sha256: string | null
  supported: boolean
  reason_code: string | null
}

export type DocExcerpt = {
  relative_path: string
  media_type: string
  sha256: string
  size_bytes: number
  total_lines: number | null
  line_start: number | null
  line_end: number | null
  section: string | null
  content: string
  content_chars: number
  truncated: boolean
  trust_boundary: TrustBoundary
  total_pages?: number | null
  page_start?: number | null
  page_end?: number | null
  page_spans?: Array<Record<string, unknown>>
}

export type SkillCatalogEntry = {
  skill_id: string
  relative_path: string
  sha256: string
  phases: string[]
  stack_profiles: string[] | null
  reference_pins: Array<{ relative_path: string; sha256: string }>
}

export type ProjectCapabilities = {
  has_workspace: boolean
  has_git_dir: boolean
  has_docs_root: boolean
  has_protected_data_root: boolean
  has_exports_root: boolean
  discovery_enabled: boolean
}

export type ProjectRecord = {
  project_id: string
  name: string
  description: string
  managed: boolean
  active: boolean
  created_at: string | null
  schema_version: number | null
  capabilities: ProjectCapabilities
}

export type ProjectsListResponse = {
  multi_project_enabled: boolean
  active_project_id: string
  projects: ProjectRecord[]
  total: number
}

export type ProjectDetailResponse = {
  project: ProjectRecord
  multi_project_enabled: boolean
  active_project_id: string
}

export type CreateProjectResponse = {
  project: ProjectRecord
  active_project_id: string
}

export type SelectProjectResponse = {
  project: ProjectRecord
  active_project_id: string
  switched: boolean
}
