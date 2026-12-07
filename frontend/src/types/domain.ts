/**
 * Central domain types for the WeaverAI Platform frontend.
 *
 * These describe the JSON shapes the backend returns over the wire (FastAPI /
 * Pydantic responses), which are not always 1:1 with the SQLAlchemy models in
 * `backend/app/models.py`. Fields the UI does not rely on are intentionally
 * loose or omitted; many endpoints return extra keys captured via index
 * signatures where the shape is genuinely dynamic.
 */

/** The four installable catalogs that share the same per-component API surface. */
export type Catalog = 'components' | 'common-bs' | 'gateway' | 'databases'

/** Management component type segment used by the file/image management API. */
export type ManagementType = 'app' | 'common-bs' | 'gateway' | 'core'

export type RoleName = 'admin' | 'viewer'

export type InstallationState =
  'pending' | 'installing' | 'completed' | 'failed' | 'cancelled'

export type InferenceStatus =
  'pending' | 'deploying' | 'running' | 'failed' | 'deleting' | 'stopped'

// ----------------------------------------------------------------------------
// Cluster
// ----------------------------------------------------------------------------

export interface Cluster {
  id: number
  name: string
  api_url: string
  is_connected: boolean
  wizard_completed?: boolean
  kube_version?: string | null
  default_image_registry?: string | null
  apps_bundle_version?: string | null
  created_at?: string
}

export interface GatewayInfo {
  hostname?: string | null
  ip?: string | null
  [key: string]: unknown
}

// ----------------------------------------------------------------------------
// Components / catalog
// ----------------------------------------------------------------------------

export interface CatalogComponent {
  name: string
  version?: string
  description?: string | null
  category?: string
  status?: string
  installed?: boolean
  /** Some endpoints return a boolean, others a stringified bool — treat loosely. */
  has_ui?: boolean | string
  namespace?: string | null
  app_name?: string
  main_ui_route?: string | null
  ui_httproute_name?: string | null
  httproute_hostname?: string | null
  installation_state?: InstallationState | null
  /** Vaultwarden item link: admin override, else catalog default. */
  credentials_url?: string | null
  credentials_url_source?: 'override' | 'catalog' | null
  [key: string]: unknown
}

export interface Pod {
  name: string
  /** Waiting/terminated reason, e.g. CrashLoopBackOff (pod phase stays Running). */
  reason?: string | null
  namespace?: string | null
  status?: string
  ready?: string | boolean
  restarts?: number
  age?: string
  node?: string | null
  cpu_usage?: string | null
  memory_usage?: string | null
  [key: string]: unknown
}

export interface PodDiagnosisContainer {
  name: string
  init: boolean
  state: 'waiting' | 'running' | 'terminated' | 'unknown'
  reason?: string | null
  message?: string | null
  exit_code?: number | null
  ready: boolean
  restart_count: number
  image?: string | null
}

export interface PodDiagnosisEvent {
  type: string
  reason: string
  message: string
  count: number
  last_seen?: string | null
}

/** Why a pod is not ready: `kubectl describe` in structured, plain-language form. */
export interface PodDiagnosis {
  pod: string
  namespace: string
  phase?: string
  headline: string
  hint?: string | null
  detail: string
  reason?: string | null
  containers: PodDiagnosisContainer[]
  conditions: {
    type: string
    status: string
    reason?: string | null
    message?: string | null
  }[]
  events: PodDiagnosisEvent[]
}

export interface DeploymentInfo {
  ready?: boolean
  replicas?: number
  available?: number
  updated?: number
  namespace?: string | null
  pods?: Pod[]
  [key: string]: unknown
}

export interface InstallationStatus {
  name?: string
  state?: InstallationState
  progress?: number
  logs?: string
  error?: string | null
  [key: string]: unknown
}

/** A streamed SSE installation update (`/installations/{name}/stream`). */
export interface InstallationUpdate {
  type?: 'progress' | 'log' | 'complete' | 'error' | string
  state?: InstallationState
  progress?: number
  message?: string
  logs?: string
  [key: string]: unknown
}

/** Options accepted by every catalog `install*` call. */
export interface InstallOptions {
  main_ui_route?: string
  /** Legacy alias for {@link InstallOptions.main_ui_route}. */
  ui_httproute_name?: string
  reinstall_upgrade?: boolean
}

/** A single declared pipeline variable surfaced by the variables endpoint. */
export interface ComponentVariable {
  name: string
  default?: unknown
  description?: string
  required?: boolean
  type?: string
  options?: unknown[]
  [key: string]: unknown
}

// ----------------------------------------------------------------------------
// Inference
// ----------------------------------------------------------------------------

export interface InferenceDeployment {
  id?: number
  name: string
  model_name: string
  model_source?: string
  namespace?: string
  replicas?: number
  gpu_resource?: string
  gpu_count?: number
  status?: InferenceStatus
  api_endpoint?: string | null
  external_endpoint?: string | null
  add_to_gateway?: boolean
  error_message?: string | null
  created_at?: string
  /** False for cluster-only workloads discovered via Monitoring labels. */
  platform_managed?: boolean
  [key: string]: unknown
}

/** Free-form payload sent to deploy/update inference endpoints. */
export type InferenceDeploymentConfig = Record<string, unknown>

export interface ModelGalleryVerification {
  status: 'verified' | 'verified_with_warnings' | 'rejected' | string
  errors: string[]
  warnings: string[]
}

export interface ModelGalleryMetadata {
  model_type?: string | null
  architectures?: string[]
  hidden_size?: number | null
  num_hidden_layers?: number | null
  max_position_embeddings?: number | null
  torch_dtype?: string | null
  weight_bytes?: number | null
  estimated_params?: number | null
}

export interface GalleryModelFit {
  status: 'fits' | 'tight' | 'no_fit' | 'unknown' | string
  reason?: string | null
  estimated_vram_bytes?: number | null
}

export interface ModelGalleryEntry {
  name: string
  directory_name: string
  host_path: string
  has_config: boolean
  has_weights: boolean
  weight_files: string[]
  size_bytes?: number | null
  valid: boolean
  validation_errors: string[]
  verification?: ModelGalleryVerification | null
  metadata?: ModelGalleryMetadata | null
  fit?: GalleryModelFit | null
  deployments?: string[]
}

export interface ModelGalleryResponse {
  node: string
  base_path: string
  models: ModelGalleryEntry[]
  disk_total_bytes?: number | null
  disk_free_bytes?: number | null
}

export interface GatewayModel {
  model_name: string
  provider?: string | null
  backing_model?: string | null
  api_base?: string | null
  mode?: string | null
}

export interface GatewayCatalogField {
  key: string
  label: string
  required: boolean
  secret: boolean
  placeholder: string
}

export interface GatewayCatalogModel {
  id: string
  mode: string
}

export interface GatewayCatalogProvider {
  id: string
  label: string
  fields: GatewayCatalogField[]
  models: GatewayCatalogModel[]
  allow_custom_model: boolean
}

export interface GatewayLimits {
  max_budget?: number | null
  budget_duration?: string | null
  rpm?: number | null
  tpm?: number | null
}

export interface GatewayModelEntry extends GatewayModel {
  model_id: string | null
  max_budget?: number | null
  budget_duration?: string | null
  rpm?: number | null
  tpm?: number | null
  has_api_key: boolean
  db_model?: boolean | null
}

export interface GatewayModelCreate {
  display_name: string
  provider: string
  model: string
  credentials: Record<string, string>
  limits: GatewayLimits
  mode?: string
}

export interface GatewayModelUpdate {
  credentials?: Record<string, string>
  limits?: GatewayLimits
}

export interface GatewayTestResult {
  ok: boolean | null
  message: string
}

export interface ModelGalleryVllmImageResponse {
  node: string
  image: string
  present: boolean
}

export interface NodeGpuResourceCapacity {
  resource: string
  allocatable: number
  allocated: number
  free: number
}

export interface NodeGpuCapacity {
  node: string
  has_gpu: boolean
  resources: NodeGpuResourceCapacity[]
}

export interface ModelGalleryNodeCapacityResponse {
  nodes: NodeGpuCapacity[]
}

export interface GalleryDeployConfig {
  name: string
  model_source: 'gallery'
  gallery_model_name: string
  target_node: string
  namespace?: string
  replicas?: number
  cpu_request?: string
  cpu_limit?: string
  memory_request?: string
  memory_limit?: string
  gpu_resource?: string
  gpu_count?: number
  extra_args?: string
  env_vars?: string
  add_to_gateway?: boolean
  inference_runtime?: string
  create_external_access?: boolean
  external_hostname?: string
  deployment_profile?: string
  gpu_pinning_enabled?: boolean
  gpu_device_index?: number
  gpu_device_uuid?: string
  cdi_device?: string
  runtime_class_name?: string
}

export type DeploymentProfileGroup =
  'by-size' | 'by-context' | 'general' | 'long-context'

export interface DeploymentProfileItem {
  key: string
  label: string
  description: string
  good_for: string
  band?: string | null
  group?: DeploymentProfileGroup
  cpu_request: string
  cpu_limit: string
  memory_request: string
  memory_limit: string
  gpu_count: number
  gpu_memory_utilization?: number | null
  max_model_len: number
  /** `max_model_len` clamped to the model's native window when known. */
  effective_max_model_len?: number
  context_capped?: boolean
  tensor_parallel_size: number
  extra_args: string
  available: boolean
  unavailable_reason?: string | null
  recommended: boolean
}

export interface DeploymentProfilesResponse {
  profiles: DeploymentProfileItem[]
  recommended?: string | null
  committed_utilization?: number
  /** Model's native context window if the caller supplied it. */
  model_context?: number | null
  metadata?: Record<string, unknown>
}

export interface GpuDeviceProcess {
  pid: number
  used_memory_mib: number
}

export interface GpuDevice {
  index: number
  uuid: string
  name: string
  memory_used_mib: number
  memory_total_mib: number
  memory_free_mib: number
  cdi_device?: string | null
  processes: GpuDeviceProcess[]
  committed_utilization: number
}

export interface NodeGpuDevicesResponse {
  node: string
  time_slicing_enabled: boolean
  devices: GpuDevice[]
  error?: string | null
}

export type InferenceMonitoringHealth =
  'healthy' | 'starting' | 'degraded' | 'unhealthy' | 'stopped'

export type InferenceMonitoringRuntime =
  'vllm_generate' | 'vllm_embed' | 'whisper' | 'llama_cpp' | 'unknown' | string

export interface InferencePodMetrics {
  name: string
  scrape_ok: boolean
  scrape_error?: string | null
  metrics_unavailable?: string | null
  prompt_tokens_total?: number | null
  generation_tokens_total?: number | null
  prompt_tps?: number | null
  generation_tps?: number | null
  requests_running?: number | null
  requests_waiting?: number | null
  gpu_cache_usage_pct?: number | null
  ttft_p95_ms?: number | null
  e2e_p95_ms?: number | null
  queue_wait_p95_ms?: number | null
  latency_window_seconds?: number | null
  latency_sample_count?: number | null
  success_rate?: number | null
  kv_cache_tokens_used?: number | null
  kv_cache_tokens_total?: number | null
  kv_cache_gpu_blocks?: number | null
  kv_cache_block_size?: number | null
  gpu_memory_used_mib?: number | null
  gpu_memory_total_mib?: number | null
}

export interface InferenceModelIssue {
  id?: number | null
  kind: string
  summary: string
  started_at: string
  ended_at?: string | null
  ongoing: boolean
  acknowledged_at?: string | null
  acknowledged_by?: string | null
  acknowledge_note?: string | null
  namespace?: string | null
  name?: string | null
}

export interface InferenceMetricPoint {
  sampled_at: string
  generation_tps?: number | null
  prompt_tps?: number | null
  gpu_cache_usage_pct?: number | null
  ttft_p95_ms?: number | null
  success_rate?: number | null
  requests_waiting?: number | null
  gpu_memory_used_mib?: number | null
}

export interface InferenceModelGpuMetrics {
  node?: string | null
  index?: number | null
  uuid?: string | null
  name?: string | null
  sharing_mode?: string | null
  utilization_pct?: number | null
  memory_used_mib?: number | null
  memory_total_mib?: number | null
}

export interface InferenceModelMetrics {
  name: string
  namespace: string
  runtime: InferenceMonitoringRuntime
  health: InferenceMonitoringHealth
  health_detail: string
  replicas_desired: number
  replicas_ready: number
  restarts: number
  gpu_resource?: string | null
  gpu_count?: number | null
  max_context_tokens?: number | null
  external_hostname?: string | null
  prompt_tps?: number | null
  generation_tps?: number | null
  requests_running?: number | null
  requests_waiting?: number | null
  gpu_cache_usage_pct_avg?: number | null
  gpu_cache_usage_pct_max?: number | null
  ttft_p95_ms?: number | null
  e2e_p95_ms?: number | null
  queue_wait_p95_ms?: number | null
  latency_window_seconds?: number | null
  latency_sample_count?: number | null
  success_rate?: number | null
  kv_cache_tokens_used?: number | null
  kv_cache_tokens_total?: number | null
  kv_cache_gpu_blocks?: number | null
  kv_cache_block_size?: number | null
  gpu_memory_used_mib?: number | null
  gpu_memory_total_mib?: number | null
  gpu?: InferenceModelGpuMetrics | null
  performance_issues?: InferenceModelIssue[]
  performance_issue?: InferenceModelIssue | null
  history?: InferenceMetricPoint[]
  pods: InferencePodMetrics[]
  sampled_at: string
  baseline?: {
    generation_tps?: number | null
    prompt_tps?: number | null
    gpu_cache_usage_pct?: number | null
    ttft_p95_ms?: number | null
    success_rate?: number | null
    requests_waiting?: number | null
    gpu_memory_used_mib?: number | null
  } | null
  metric_status?: {
    ttft_p95_ms?: string
    generation_tps?: string
    prompt_tps?: string
    requests_waiting?: string
    success_rate?: string
    gpu_cache_usage_pct?: string
  } | null
}

export interface InferenceMonitoringSnapshot {
  models: InferenceModelMetrics[]
  sampled_at: string
  cache_hit?: boolean
}

export interface InferenceMonitoringSummaryBucket {
  start: string
  finished: number
  aborted: number
  worst_ttft_p95_ms?: number | null
}

export interface InferenceMonitoringSummary {
  total: number
  aborted: number
  worst_ttft_p95_ms?: number | null
  window_hours: number
  buckets: InferenceMonitoringSummaryBucket[]
  empty: boolean
}

export interface MonitoringAttentionItem {
  source: 'issue' | 'import' | 'deploy' | string
  id?: number | null
  name: string
  summary: string
  started_at?: string | null
  status: string
  kind?: string | null
  operation_id?: number | null
  issue_id?: number | null
  deployment_name?: string | null
}

export interface ModelImportOperation {
  id: number
  job_name?: string | null
  namespace: string
  target_node: string
  gallery_model_name: string
  filename?: string | null
  size_bytes?: number | null
  bucket?: string | null
  object_key?: string | null
  phase: string
  /** 0-100 while extracting on the node; null otherwise. */
  progress_percent?: number | null
  status: string
  error?: string | null
  started_at: string
  finished_at?: string | null
  dismissed_at?: string | null
  created_by?: string | null
}

export interface InferenceMonitoringRule {
  key: string
  label: string
  description: string
  unit: string
  comparison: 'above' | 'below'
  enabled: boolean
  threshold: number
  default_enabled: boolean
  default_threshold: number
  min_threshold: number
  max_threshold: number
}

export interface InferenceMonitoringSubscription {
  namespace: string
  name: string
  rule_keys: string[]
}

export interface InferenceMonitoringRulesResponse {
  rules: InferenceMonitoringRule[]
  email?: string
  smtp_configured?: boolean
  subscriptions?: InferenceMonitoringSubscription[]
}

export interface InferenceMonitoringRuleUpdate {
  key: string
  enabled: boolean
  threshold?: number | null
}

export interface InferenceMonitoringRulesUpdate {
  rules: InferenceMonitoringRuleUpdate[]
  email?: string | null
  subscriptions?: InferenceMonitoringSubscription[]
}

export interface GpuResource {
  resource: string
  count?: number
  used?: number
  available?: number
  [key: string]: unknown
}

export interface GpuResourceItem {
  resource: string
  allocatable: number
  nodes: string[]
}

export interface GpuResourcesResponse {
  available: boolean
  resources: GpuResourceItem[]
}

// ----------------------------------------------------------------------------
// Backups & dumps
// ----------------------------------------------------------------------------

export type BackupStatus =
  'pending' | 'running' | 'completed' | 'partial' | 'failed'

export interface BackupTarget {
  id: number
  name: string
  type: 'garage' | 'external_s3'
  endpoint: string
  bucket: string
  region?: string
  is_default?: boolean
  [key: string]: unknown
}

export interface AppBackup {
  id: number
  app_name: string
  namespace?: string
  velero_backup_name: string
  mode?: 'fs' | 'csi'
  status?: BackupStatus
  size_bytes?: number | null
  created_at?: string
  [key: string]: unknown
}

export interface BackupSchedule {
  id: number
  app_name: string
  namespace?: string
  cron: string
  mode?: 'fs' | 'csi'
  enabled?: boolean
  last_run?: string | null
  [key: string]: unknown
}

export interface RestoreJob {
  id: number
  source_backup_name: string
  status?: BackupStatus
  mode?: 'in_place' | 'imported' | 'cross_cluster'
  created_at?: string
  [key: string]: unknown
}

export type DumpMethod = 'db' | 'native'

export type DumpJobStatus = 'pending' | 'running' | 'completed' | 'failed'

export interface DatabaseDump {
  id: number
  db_name: string
  method?: DumpMethod
  engine: string
  namespace?: string
  status?: DumpJobStatus
  size_bytes?: number | null
  ext?: string | null
  target_id?: number | null
  object_key?: string | null
  error?: string | null
  is_imported?: boolean
  started_at?: string | null
  completed_at?: string | null
  created_at?: string
  [key: string]: unknown
}

export interface DatabaseDumpRestore {
  id: number
  dump_id?: number | null
  db_name: string
  method?: DumpMethod
  engine?: string
  namespace?: string
  status?: DumpJobStatus
  logs?: string | null
  started_at?: string | null
  completed_at?: string | null
  created_at?: string
  [key: string]: unknown
}

/** A dump target as listed by GET /api/database-dumps/dumpable. */
export interface DumpableTarget {
  db_name: string
  method: DumpMethod
  engine: string
  namespace: string
  label?: string | null
  // statically resolved locator (no cluster calls)
  release_name?: string | null
  label_selector?: string | null
  container?: string | null
  sqlite_db_path?: string | null
  secret_name?: string | null
  has_override?: boolean
}

export interface BackupCapabilities {
  velero_installed?: boolean
  csi_available?: boolean
  volume_snapshot_classes?: string[]
  s3_ready?: boolean
  s3_reason?: string | null
}

// --- unified backup history (App Backup + Database Dump combined view) ------

export type BackupKind = 'app_backup' | 'db_dump'

/** One row of the merged Backups history table — an `AppBackup` or a
 *  `DatabaseDump` normalized to a common shape so both kinds can share one
 *  table/sort/filter. `source` keeps the original object for action handlers
 *  (download/restore/delete/diagnose) that need kind-specific fields. */
export interface UnifiedBackupRow {
  kind: BackupKind
  id: number
  name: string
  subtype?: string | null
  engine?: string | null
  status?: string
  size_bytes?: number | null
  error?: string | null
  timestamp?: string | null
  is_imported?: boolean
  source: AppBackup | DatabaseDump
}

/** One row of the merged restore-jobs table — a `RestoreJob` or a
 *  `DatabaseDumpRestore` normalized the same way as `UnifiedBackupRow`. */
export interface UnifiedRestoreRow {
  kind: BackupKind
  id: number
  name: string
  subtype?: string | null
  engine?: string | null
  status?: string
  logs?: string | null
  timestamp?: string | null
  source: RestoreJob | DatabaseDumpRestore
}

// --- dump target configuration (diagnose + override) ------------------------

/** Where a resolved config field's effective value came from. */
export type DumpFieldSource =
  | 'driver-default'
  | 'component-row'
  | 'install-variables'
  | 'override'
  | 'live-probe'
  | 'fallback'

/** One resolved field: effective value, provenance, and the inherited default. */
export interface DumpConfigField {
  value: string | null
  source: DumpFieldSource
  /** What would apply if the override were cleared; null when identical. */
  default_value?: string | null
  /** Human-readable provenance, for a tooltip. */
  detail?: string | null
}

export type DumpDiagnosisVerdict =
  'resolved' | 'no_pod' | 'ambiguous' | 'no_cluster' | 'not_dumpable' | 'error'

export interface DumpPodMatch {
  name: string
  phase: string
  containers: string[]
  node?: string | null
  ready?: boolean | null
}

export interface DumpNearMissEntry {
  name: string
  pod_count: number
}

/** What does exist in the namespace, when the selector matched nothing. */
export interface DumpNearMiss {
  helm_releases: DumpNearMissEntry[]
  instance_labels: DumpNearMissEntry[]
  pod_count_in_namespace: number
}

export interface DumpCredentialsInfo {
  secret_name?: string | null
  secret_found: boolean
  keys_resolved: string[]
  keys_missing: string[]
  /** Credentials come from the app's own env, not a k8s secret (open-webui). */
  from_app_env: boolean
  password_present: boolean
  error?: string | null
}

export interface DumpPostgresConfig {
  host: DumpConfigField
  port: DumpConfigField
  dbname: DumpConfigField
  user: DumpConfigField
}

/** A stored override, as returned (the password is never sent back). */
export interface DumpConfigOverrideResponse {
  id: number
  db_name: string
  method: DumpMethod
  release_name?: string | null
  namespace?: string | null
  label_selector?: string | null
  container?: string | null
  engine?: string | null
  sqlite_db_path?: string | null
  pg_host?: string | null
  pg_port?: string | null
  pg_dbname?: string | null
  pg_user?: string | null
  pg_password_set?: boolean
  secret_name?: string | null
  secret_keys?: Record<string, string>
  notes?: string | null
  updated_by?: string | null
  created_at?: string | null
  updated_at?: string | null
}

/** The editable override payload. Keys match `overridden_fields` exactly. */
export interface DumpConfigOverrideRequest {
  release_name?: string | null
  namespace?: string | null
  label_selector?: string | null
  container?: string | null
  engine?: string | null
  sqlite_db_path?: string | null
  pg_host?: string | null
  pg_port?: string | null
  pg_dbname?: string | null
  pg_user?: string | null
  pg_password?: string | null
  keep_pg_password?: boolean
  secret_name?: string | null
  secret_keys?: Record<string, string> | null
  notes?: string | null
}

export type DumpOverrideField = keyof DumpConfigOverrideRequest

export interface DumpConfigDiagnosis {
  db_name: string
  method: DumpMethod
  verdict: DumpDiagnosisVerdict
  /** Verbatim the text a dump would fail with. Render in full. */
  message?: string | null
  cluster_connected: boolean
  probed: boolean
  probe_error?: string | null
  probed_at?: string | null

  engine: string
  engine_source: string
  ext?: string | null
  installed: boolean
  restart_after_restore?: boolean

  release_name: DumpConfigField
  namespace: DumpConfigField
  label_selector: DumpConfigField
  container: DumpConfigField
  workload_selector?: string | null

  sqlite_db_path?: DumpConfigField | null
  postgres?: DumpPostgresConfig | null

  pod?: string | null
  pod_namespace?: string | null
  match_count: number
  matched_pods: DumpPodMatch[]
  credentials?: DumpCredentialsInfo | null
  near_miss?: DumpNearMiss | null

  dump_command?: string | null
  restore_command?: string | null
  secrets_redacted: boolean

  has_override: boolean
  override?: DumpConfigOverrideResponse | null
  overridden_fields: DumpOverrideField[]
  warnings: string[]
  errors: string[]
}

/** Admin-only reveal payload. */
export interface DumpTargetSecrets {
  db_name: string
  method: DumpMethod
  password?: string | null
  password_source: string
  creds: Record<string, string>
  dump_command?: string | null
  restore_command?: string | null
  probed: boolean
  probe_error?: string | null
}

// ----------------------------------------------------------------------------
// Users / roles / auth
// ----------------------------------------------------------------------------

export interface Role {
  id: number
  name: RoleName | string
}

export interface User {
  id: number
  username: string
  email?: string | null
  is_active?: boolean
  role?: RoleName | string
  role_id?: number
  created_at?: string
}

/** `/api/auth/config` — drives OIDC vs local auth. */
export interface AuthConfig {
  auth_enabled: boolean
  /** Keycloak fields, present only when auth_enabled is true. */
  keycloak_url?: string
  realm?: string
  client_id?: string
  [key: string]: unknown
}

/** Shape returned by `useAuth()`, satisfied by both the OIDC and local providers. */
export interface AuthUser {
  username?: string
  access_token?: string
  id_token?: string
  expired?: boolean
  profile?: {
    name?: string
    email?: string
    preferred_username?: string
    realm_access?: { roles?: string[] }
    [key: string]: unknown
  }
  [key: string]: unknown
}

/** `/api/config` — feature flags + platform metadata. */
export interface AppConfig {
  backup_enabled: boolean
  skills_enabled?: boolean
  skills_marketplace_enabled?: boolean
  apps_section_enabled?: boolean
  sidebar_collapse_enabled?: boolean
  global_search_enabled?: boolean
  contextual_help_enabled?: boolean
  assistant_enabled?: boolean
  apppilot_enabled?: boolean
  platform_version?: string
  vaultwarden_url?: string
  [key: string]: unknown
}

// ----------------------------------------------------------------------------
// Skills (Anthropic Agent Skills)
// ----------------------------------------------------------------------------

export type SkillSourceType = 'upload' | 'marketplace' | 'seed'

export interface SkillFileEntry {
  path: string
  size: number
  is_dir: boolean
}

export interface Skill {
  name: string
  description: string
  latest_version: string
  versions: string[]
  tags: string[]
  source_type: SkillSourceType
  display_name?: string | null
  attached_count: number
  published_by?: string | null
  published_at?: string | null
}

export interface SkillAttachment {
  instance_id: number
  instance_name: string
  skill_name: string
  pinned_version?: string | null
  resolved_version?: string | null
  enabled: boolean
  attached_by?: string | null
  attached_at?: string | null
}

export interface SkillDetail extends Skill {
  version: string
  frontmatter: Record<string, unknown>
  overlay: Record<string, unknown>
  source_repo_url?: string | null
  source_ref?: string | null
  source_path?: string | null
  file_count: number
  total_bytes: number
  attachments: SkillAttachment[]
}

export interface SkillVersionItem {
  version: string
  published_at?: string | null
  published_by?: string | null
  source_type: SkillSourceType
  file_count: number
  total_bytes: number
}

/** Result of staging a bundle — what the pre-import review screen renders. */
export interface SkillPreview {
  staging_token: string
  name: string
  version: string
  description: string
  frontmatter: Record<string, unknown>
  overlay: Record<string, unknown>
  file_tree: SkillFileEntry[]
  skill_md: string
  skill_md_truncated: boolean
  file_count: number
  total_bytes: number
  warnings: string[]
  source: Record<string, unknown>
}

export interface SkillFileContent {
  path: string
  version: string
  content: string
  size: number
  truncated: boolean
  binary: boolean
}

export interface SkillSource {
  id: number
  name: string
  repo_url: string
  provider: string
  ref: string
  subdir?: string | null
  enabled: boolean
  curated: boolean
  last_synced_at?: string | null
  last_error?: string | null
}

export interface SkillMarketplaceEntry {
  source_id: number
  path: string
  name: string
  description?: string | null
  version?: string | null
  tags: string[]
  installable: boolean
  reason?: string | null
  installed_version?: string | null
}

export interface SkillMarketplaceStatus {
  enabled: boolean
  online: boolean
  sources_count: number
  last_error?: string | null
}

export interface OwuiInstance {
  id: number
  name: string
  base_url?: string | null
  namespace?: string | null
  has_api_key: boolean
  tool_id: string
  tool_synced_at?: string | null
  last_error?: string | null
  attached_count: number
}

export interface SkillBridgeStatus {
  owui_installed: boolean
  instances: OwuiInstance[]
}

// ----------------------------------------------------------------------------
// Management file browser
// ----------------------------------------------------------------------------

export interface ComponentFileEntry {
  name: string
  path?: string
  is_dir?: boolean
  size?: number
  [key: string]: unknown
}

// ----------------------------------------------------------------------------
// Platform Assistant (`/api/assistant/*`, admin-only)
// ----------------------------------------------------------------------------

export interface AssistantSettings {
  id: number
  model_name: string | null
  system_prompt_extra: string | null
  /** Custom OpenAI-compatible base URL; null falls back to the in-cluster LiteLLM gateway. */
  api_base?: string | null
  /** Whether a custom API key is stored — the raw key is never returned. */
  has_api_key: boolean
  /** Sparse `{domain_key: bool}` overrides layered on top of each domain's
   * own `default_enabled` (see `AssistantToolDomainInfo`). A domain key
   * absent here means "use the registry default". */
  tool_domain_overrides: Record<string, boolean>
  /** Sparse `{tool_name: bool}` overrides that win over the tool's domain
   * resolution, regardless of direction (force a tool on in a disabled
   * domain, or off in an enabled one). */
  tool_overrides: Record<string, boolean>
  /** Whether the `mcp_store_*` tool domain is enabled — also reflected as
   * the "mcp_store" key in `tool_domain_overrides` when explicitly set;
   * kept as its own field for backward compatibility with the original
   * narrower toggle. */
  mcp_store_enabled: boolean
  updated_at: string | null
}

/** One entry in `GET /api/assistant/tool-catalog`'s `domains` list — a
 * `mcp/` tool-name-prefix grouping with its resolved (settings-applied)
 * enabled state. */
export interface AssistantToolDomainInfo {
  key: string
  label: string
  description: string
  default_enabled: boolean
  /** Resolved against the admin's current settings — trust this, don't
   * recompute a `default_enabled` fallback client-side. */
  enabled: boolean
  tool_names: string[]
  tool_count: number
}

/** `GET /api/assistant/tool-catalog` response — powers the Tool Domains tab
 * and the setup wizard's domain picker. */
export interface AssistantToolCatalog {
  domains: AssistantToolDomainInfo[]
  /** Always-included synthetic/infra tools (e.g. `docs_search`) that have no
   * domain toggle at all. */
  always_on_tools: string[]
  total_tool_count: number
  included_tool_count: number
  max_tools: number
  truncated: boolean
  dropped_domain_keys: string[]
}

/** One entry in `GET /api/assistant/skills` — every known skill (not just
 * enabled ones), with `enabled` reflecting the current assistant allowlist. */
export interface AssistantSkillEnablement {
  skill_name: string
  display_name: string | null
  description: string | null
  enabled: boolean
  enabled_by: string | null
  enabled_at: string | null
}

export interface AssistantConversation {
  id: number
  user_id: string
  title: string | null
  created_at: string
  updated_at: string
}

export type AssistantMessageRole = 'user' | 'assistant' | 'tool'

export interface AssistantMessage {
  id: number
  conversation_id: number
  role: AssistantMessageRole
  content: string | null
  tool_calls_json: string | null
  tool_call_id: string | null
  created_at: string
}

export type AssistantActionStatus =
  'pending' | 'approved' | 'rejected' | 'executed' | 'failed'

export interface AssistantAction {
  id: number
  message_id: number
  tool_name: string
  arguments_json: string
  status: AssistantActionStatus
  result_json: string | null
  proposed_at: string
  decided_at: string | null
  executed_at: string | null
}

export interface AssistantConversationDetail {
  conversation: AssistantConversation
  messages: AssistantMessage[]
  actions: AssistantAction[]
}

/** A streamed SSE event from `/api/assistant/conversations/{id}/stream`. */
export type AssistantStreamEvent =
  | { type: 'message'; message: AssistantMessage }
  | { type: 'action'; action: AssistantAction }
  | { type: 'idle' }

// ----------------------------------------------------------------------------
// Platform Assistant standing background tasks (`/api/assistant/tasks/*`)
// ----------------------------------------------------------------------------

export type AssistantTaskClaimStatus = 'idle' | 'running'

/** `AssistantTaskResponse` — a standing task that re-fires `prompt` into its
 * own dedicated conversation on `interval_seconds`, independent of any open
 * chat. */
export interface AssistantTask {
  id: number
  name: string
  prompt: string
  conversation_id: number
  created_by_user_id: number
  interval_seconds: number
  enabled: boolean
  next_run_at: string
  claim_status: AssistantTaskClaimStatus | string
  last_run_at: string | null
  /** Free-text status, e.g. `succeeded` | `failed` | `skipped_pending_approval`. */
  last_run_status: string | null
  last_error: string | null
  run_count: number
  has_service_token: boolean
  created_at: string
  updated_at: string | null
}

// ----------------------------------------------------------------------------
// n8n workflow control (`/api/n8n/*`, instance settings only)
// ----------------------------------------------------------------------------

/** `N8nInstanceOut` — never carries the API key itself, only whether one is
 * configured. */
export interface N8nInstance {
  id: number
  name: string
  base_url?: string | null
  namespace?: string | null
  has_api_key: boolean
  last_error?: string | null
  created_at?: string | null
}
