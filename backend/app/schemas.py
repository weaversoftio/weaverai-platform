import re
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator
from datetime import datetime
from typing import Optional, List, Dict, Any, Literal


# Kubernetes resource quantities. CPU accepts whole/decimal cores or millicores
# ("2", "0.5", "500m"); memory accepts a number with an optional binary/decimal
# suffix ("6Gi", "512Mi", "1Ti"). Validated up front so a typo 422s instead of
# failing later inside ``kubectl apply``.
_K8S_CPU_RE = re.compile(r"^\d+(\.\d+)?m?$")
_K8S_MEMORY_RE = re.compile(r"^\d+(\.\d+)?(Ki|Mi|Gi|Ti|Pi|Ei|k|M|G|T|P|E)?$")
_BINARY_SUFFIX = {"Ki": 1024, "Mi": 1024 ** 2, "Gi": 1024 ** 3, "Ti": 1024 ** 4, "Pi": 1024 ** 5, "Ei": 1024 ** 6}
_DECIMAL_SUFFIX = {"k": 10 ** 3, "M": 10 ** 6, "G": 10 ** 9, "T": 10 ** 12, "P": 10 ** 15, "E": 10 ** 18}


def _cpu_quantity_to_millicores(value: str) -> float:
    return float(value[:-1]) if value.endswith("m") else float(value) * 1000


def _memory_quantity_to_bytes(value: str) -> float:
    match = _K8S_MEMORY_RE.match(value)
    assert match is not None  # callers validate the format first
    suffix = match.group(2) or ""
    scale = _BINARY_SUFFIX.get(suffix) or _DECIMAL_SUFFIX.get(suffix) or 1
    return float(value[: len(value) - len(suffix)]) * scale


def _validate_cpu_quantity(field: str, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not _K8S_CPU_RE.match(text):
        raise ValueError(
            f"{field} must be a Kubernetes CPU quantity such as '2', '0.5' or '500m' (got {value!r})"
        )
    return text


def _validate_memory_quantity(field: str, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not _K8S_MEMORY_RE.match(text):
        raise ValueError(
            f"{field} must be a Kubernetes memory quantity such as '6Gi', '512Mi' or '1Ti' (got {value!r})"
        )
    return text


class ClusterCreate(BaseModel):
    name: str
    api_url: str
    token: str


class ClusterConnectionTest(BaseModel):
    api_url: str
    token: str


class ClusterResponse(BaseModel):
    id: int
    name: str
    api_url: str
    is_connected: bool
    wizard_completed: Optional[bool] = False
    apps_bundle_version: Optional[str] = None
    apps_bundle_applied_at: Optional[datetime] = None
    default_image_registry: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class RegistryCredentialCreate(BaseModel):
    name: str
    registry_host: str
    username: str
    password: str
    tls_verify: bool = True


class RegistryCredentialResponse(BaseModel):
    id: int
    name: str
    registry_host: str
    username: str
    tls_verify: bool
    created_at: datetime

    class Config:
        from_attributes = True


class RegistrySyncRequest(BaseModel):
    namespaces: List[str] = Field(
        default_factory=lambda: ["platform", "gpu-operator"]
    )


class ClusterConnectionResult(BaseModel):
    success: bool
    message: str
    cluster_id: Optional[int] = None


class CatalogHttpRouteEntry(BaseModel):
    name: str
    hostnames: List[str] = Field(default_factory=list)
    source_file: str


class CatalogHttpRoutesResponse(BaseModel):
    routes: List[CatalogHttpRouteEntry] = Field(default_factory=list)


class ComponentCategoryEntry(BaseModel):
    key: str
    title: str
    description: str


class ComponentResponse(BaseModel):
    name: str
    category: Optional[str] = None
    app_name: Optional[str] = None  # Display name from pipeline.yaml
    version: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None  # Relative path to logo file or URL
    credentials_url: Optional[str] = None  # Vaultwarden item link (override > catalog default)
    credentials_url_source: Optional[str] = None  # "override" | "catalog" | None
    status: Optional[str] = None  # installed/uninstalled/available
    installed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    installation_state: Optional[str] = None  # pending, installing, completed, failed, cancelled
    installation_progress: Optional[int] = None  # 0-100
    httproute_hostname: Optional[str] = None  # Hostname from HTTPRoute (for external access)
    ui_httproute_name: Optional[str] = None  # Deprecated: use main_ui_route (same value)
    main_ui_route: Optional[str] = None  # K8s HTTPRoute metadata.name for main UI / sidebar iframe
    has_ui: Optional[bool] = False  # Whether the component has a web UI
    namespace: Optional[str] = None  # Namespace where component is installed

    class Config:
        from_attributes = True


class ComponentClaimRequest(BaseModel):
    # None = fall back to the admin-configured platform default namespace
    # (see services.platform_settings_service.get_default_namespace).
    namespace: Optional[str] = None
    helm_release_names: Optional[List[str]] = None  # None = auto-detect from pipeline.yaml *_RELEASE / RELEASE_NAME defaults
    main_ui_route: Optional[str] = None  # None = auto-detect single catalog route


class ComponentInstallRequest(BaseModel):
    variables: dict  # Dictionary of variable values
    main_ui_route: Optional[str] = None  # Which HTTPRoute is the main UI (required when catalog has 2+ routes and has_ui)
    ui_httproute_name: Optional[str] = None  # Backward compatible alias for main_ui_route
    # When True, require component already installed in cluster; run install pipeline as upgrade (helm upgrade --install) without uninstalling.
    reinstall_upgrade: bool = False


class SuccessMessage(BaseModel):
    """Generic ``{success, message}`` result for action endpoints."""
    success: bool
    message: str


class ComponentInstallResult(BaseModel):
    success: bool
    message: str
    logs: Optional[str] = None
    component_id: Optional[int] = None
    service_account_token: Optional[str] = None


class InstallationStatusResponse(BaseModel):
    state: Optional[str] = None  # pending, installing, completed, failed, cancelled
    progress: int = 0  # 0-100
    logs: str = ""
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    error: Optional[str] = None


class InstallationStartResponse(BaseModel):
    success: bool
    message: str
    component_name: str
    status_endpoint: str


class CredentialsUrlUpdate(BaseModel):
    """Set (https URL) or clear (null/empty) the app's Credentials link."""
    url: Optional[str] = None


class CredentialsUrlResponse(BaseModel):
    credentials_url: Optional[str] = None
    credentials_url_source: Optional[str] = None


class MainUiRouteUpdateRequest(BaseModel):
    """Which catalog HTTPRoute powers the main UI / sidebar iframe."""
    main_ui_route: str


class MainUiRouteUpdateResponse(BaseModel):
    success: bool
    message: str
    main_ui_route: Optional[str] = None
    httproute_hostname: Optional[str] = None


class ComponentVariableDefinition(BaseModel):
    description: Optional[str] = None
    default: Optional[str] = None
    required: Optional[bool] = True
    type: Optional[str] = "string"  # string, number, boolean, etc.


class ComponentVariablesResponse(BaseModel):
    pipeline_vars: dict  # Dictionary of variable definitions from pipeline.yaml
    values_yaml: Optional[str] = None  # Raw values.yaml content as string
    has_ui: Optional[bool] = False  # Whether the component has a web UI


class ServicePortInfo(BaseModel):
    port: int
    targetPort: Optional[Any] = None  # Can be int or string
    protocol: str = "TCP"
    name: Optional[str] = None


class ServiceInfo(BaseModel):
    name: str
    ports: List[ServicePortInfo]
    labels: Optional[Dict[str, str]] = None


class ComponentServicesResponse(BaseModel):
    services: List[ServiceInfo]


class CreateHttpRouteRequest(BaseModel):
    service_name: str
    service_port: int
    hostname: Optional[str] = None


class CreateHttpRouteResponse(BaseModel):
    success: bool
    message: str
    hostname: Optional[str] = None


class UpdateValuesRequest(BaseModel):
    values_yaml: str  # The updated values.yaml content


class ClusterInfo(BaseModel):
    id: int
    name: str
    api_url: str
    is_connected: bool
    created_at: datetime
    version: Optional[str] = None


class PodCounts(BaseModel):
    total: int
    running: int
    pending: int
    failed: int
    succeeded: int


class Metrics(BaseModel):
    node_count: int
    pod_counts: PodCounts
    namespace_count: int


class ResourceUsage(BaseModel):
    cpu: Dict[str, float]  # requests, limits, capacity, allocatable
    memory: Dict[str, float]  # requests, limits, capacity, allocatable (in bytes)


class NodeCpuMemory(BaseModel):
    capacity: float
    allocatable: float


class NodeResourceRow(BaseModel):
    name: str
    cpu: NodeCpuMemory
    memory: NodeCpuMemory


class InfrastructureComponentStatus(BaseModel):
    name: str
    installed: bool
    status: str  # "green", "yellow", or "red"
    message: str
    pods: List[Dict[str, Any]] = []
    pod_counts: Optional[Dict[str, int]] = None


class ClusterOverviewResponse(BaseModel):
    cluster_info: ClusterInfo
    metrics: Metrics
    resources: ResourceUsage
    node_resources: List[NodeResourceRow] = []
    components: List[ComponentResponse]
    infrastructure_components: List[InfrastructureComponentStatus] = []
    operators: List[InfrastructureComponentStatus] = []


class PodInfo(BaseModel):
    name: str
    status: str  # Running, Pending, Failed, Succeeded, etc.
    ready: str  # "1/1" format
    restarts: int
    age: str  # Human-readable age
    namespace: str
    reason: Optional[str] = None  # Waiting/terminated reason, e.g. CrashLoopBackOff


class ComponentDeploymentInfo(BaseModel):
    namespace: Optional[str] = None
    pods: List[PodInfo] = []
    deployment_status: Optional[str] = None  # Available, Progressing, etc.
    message: Optional[str] = None


class InfrastructureComponent(BaseModel):
    name: str
    installed: bool
    directory: Optional[str] = None


class InfrastructureComponentsListResponse(BaseModel):
    components: List[InfrastructureComponent]


class InstallInfrastructureComponentsRequest(BaseModel):
    component_names: List[str]
    variables: Optional[Dict[str, Dict[str, str]]] = None


class UpdateHeadlampHostnameRequest(BaseModel):
    hostname: str  # Map component_name to its variables


class InstallInfrastructureComponentResult(BaseModel):
    component_name: str
    success: bool
    message: str


class InstallInfrastructureComponentsResponse(BaseModel):
    results: List[InstallInfrastructureComponentResult]


# ---- Inference Deployment Schemas ----

class InferenceDeployRequest(BaseModel):
    name: str
    model_name: Optional[str] = None
    model_source: Optional[str] = "remote"  # remote | local | gallery
    gallery_model_name: Optional[str] = None
    target_node: Optional[str] = None
    local_model_path: Optional[str] = None
    hf_repo_id: Optional[str] = None
    model_pvc_name: Optional[str] = None
    namespace: str = "inference"
    replicas: int = Field(1, ge=0, le=100)
    gpu_resource: Optional[str] = "nvidia.com/gpu"  # K8s resource name (e.g. nvidia.com/gpu, nvidia.com/mig-1g.5gb)
    gpu_count: int = Field(1, ge=0, le=64)  # How many of the gpu_resource to request
    cpu_request: Optional[str] = "2"
    cpu_limit: Optional[str] = "10"
    memory_request: Optional[str] = "6Gi"
    memory_limit: Optional[str] = "20Gi"
    storage_size: Optional[str] = "50Gi"
    request_auth_token: Optional[str] = None
    add_to_gateway: Optional[bool] = False
    context_window: Optional[int] = 8192
    extra_args: Optional[str] = None
    env_vars: Optional[str] = None  # Extra container env vars, one KEY=VALUE per line
    vllm_image: Optional[str] = "vllm/vllm-openai:latest"
    inference_runtime: Optional[str] = "vllm"  # vllm | llama_cpp | whisper
    inject_llama_context: Optional[bool] = False
    inject_llama_n_gpu_layers: Optional[bool] = False
    n_gpu_layers: Optional[int] = None
    inject_max_model_len: Optional[bool] = False  # vLLM: pass --max-model-len when True
    inject_gpu_memory_utilization: Optional[bool] = False
    gpu_memory_utilization: Optional[str] = None
    container_port: Optional[int] = Field(8000, ge=1, le=65535)
    service_port: Optional[int] = Field(8000, ge=1, le=65535)
    health_path: Optional[str] = "/health"
    liveness_initial_delay_seconds: Optional[int] = 1800
    liveness_period_seconds: Optional[int] = 30
    liveness_failure_threshold: Optional[int] = 3
    readiness_initial_delay_seconds: Optional[int] = 30
    readiness_period_seconds: Optional[int] = 10
    readiness_failure_threshold: Optional[int] = 3
    shm_size_limit: Optional[str] = "4Gi"
    create_external_access: Optional[bool] = False
    external_hostname: Optional[str] = None
    deployment_profile: Optional[str] = None
    gpu_pinning_enabled: Optional[bool] = False
    gpu_device_index: Optional[int] = None
    gpu_device_uuid: Optional[str] = None
    cdi_device: Optional[str] = None
    runtime_class_name: Optional[str] = None

    @field_validator("cpu_request", "cpu_limit")
    @classmethod
    def _cpu_quantity(cls, value: Optional[str], info) -> Optional[str]:
        return _validate_cpu_quantity(info.field_name, value)

    @field_validator("memory_request", "memory_limit")
    @classmethod
    def _memory_quantity(cls, value: Optional[str], info) -> Optional[str]:
        return _validate_memory_quantity(info.field_name, value)

    @model_validator(mode="after")
    def _requests_within_limits(self) -> "InferenceDeployRequest":
        # Only compare values the caller actually sent: a lone ``memory_limit``
        # of 512Mi must not 422 against the 6Gi *default* request. When one side
        # is omitted the service layer falls back to a profile / sane default.
        sent = self.model_fields_set
        if {"cpu_request", "cpu_limit"} <= sent and self.cpu_request and self.cpu_limit:
            if _cpu_quantity_to_millicores(self.cpu_request) > _cpu_quantity_to_millicores(self.cpu_limit):
                raise ValueError(
                    f"cpu_request ({self.cpu_request}) must not exceed cpu_limit ({self.cpu_limit})"
                )
        if {"memory_request", "memory_limit"} <= sent and self.memory_request and self.memory_limit:
            if _memory_quantity_to_bytes(self.memory_request) > _memory_quantity_to_bytes(self.memory_limit):
                raise ValueError(
                    f"memory_request ({self.memory_request}) must not exceed memory_limit ({self.memory_limit})"
                )
        return self


class InferenceDeployResponse(BaseModel):
    id: Optional[int] = None
    name: str
    model_name: str
    model_source: str = "remote"
    target_node: Optional[str] = None
    local_model_path: Optional[str] = None
    hf_repo_id: Optional[str] = None
    model_pvc_name: Optional[str] = None
    namespace: str
    replicas: int
    gpu_resource: Optional[str] = "nvidia.com/gpu"
    gpu_count: int = 0
    cpu_request: Optional[str] = None
    cpu_limit: Optional[str] = None
    memory_request: Optional[str] = None
    memory_limit: Optional[str] = None
    storage_size: Optional[str] = None
    add_to_gateway: bool = False
    context_window: int = 8192
    extra_args: Optional[str] = None
    env_vars: Optional[str] = None
    vllm_image: str = ""
    inference_runtime: str = "vllm"
    inject_llama_context: bool = False
    inject_llama_n_gpu_layers: bool = False
    n_gpu_layers: Optional[int] = None
    inject_max_model_len: bool = False
    container_port: int = 8000
    service_port: int = 8000
    status: str
    deployment_logs: Optional[str] = None
    error_message: Optional[str] = None
    # Transient: HTTPRoute create failed while the Deployment itself succeeded.
    # Not a DB column — set on the deploy response only (do not reuse error_message).
    external_access_error: Optional[str] = None
    api_endpoint: Optional[str] = None
    external_endpoint: Optional[str] = None
    deployment_profile: Optional[str] = None
    gpu_pinning_enabled: bool = False
    gpu_device_index: Optional[int] = None
    gpu_device_uuid: Optional[str] = None
    cdi_device: Optional[str] = None
    runtime_class_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    # True when backed by an InferenceDeployment DB row (platform Deploy).
    # False for cluster-only workloads discovered via Monitoring labels.
    platform_managed: bool = True

    class Config:
        from_attributes = True


class InferenceHttpRouteRequest(BaseModel):
    """Optional hostname override when creating/updating an inference HTTPRoute."""

    hostname: Optional[str] = None


class InferenceUpdateRequest(BaseModel):
    replicas: Optional[int] = None
    gpu_resource: Optional[str] = None
    gpu_count: Optional[int] = None
    cpu_request: Optional[str] = None
    cpu_limit: Optional[str] = None
    memory_request: Optional[str] = None
    memory_limit: Optional[str] = None
    request_auth_token: Optional[str] = None
    add_to_gateway: Optional[bool] = None
    context_window: Optional[int] = None
    model_source: Optional[str] = None
    target_node: Optional[str] = None
    local_model_path: Optional[str] = None
    hf_repo_id: Optional[str] = None
    model_pvc_name: Optional[str] = None
    extra_args: Optional[str] = None
    env_vars: Optional[str] = None
    vllm_image: Optional[str] = None
    inference_runtime: Optional[str] = None
    inject_llama_context: Optional[bool] = None
    inject_llama_n_gpu_layers: Optional[bool] = None
    n_gpu_layers: Optional[int] = None
    inject_max_model_len: Optional[bool] = None
    container_port: Optional[int] = None
    service_port: Optional[int] = None
    health_path: Optional[str] = None
    liveness_initial_delay_seconds: Optional[int] = None
    liveness_period_seconds: Optional[int] = None
    liveness_failure_threshold: Optional[int] = None
    readiness_initial_delay_seconds: Optional[int] = None
    readiness_period_seconds: Optional[int] = None
    readiness_failure_threshold: Optional[int] = None
    shm_size_limit: Optional[str] = None


class InferencePodMetrics(BaseModel):
    name: str
    scrape_ok: bool
    scrape_error: Optional[str] = None
    metrics_unavailable: Optional[str] = None
    prompt_tokens_total: Optional[float] = None
    generation_tokens_total: Optional[float] = None
    prompt_tps: Optional[float] = None
    generation_tps: Optional[float] = None
    requests_running: Optional[float] = None
    requests_waiting: Optional[float] = None
    gpu_cache_usage_pct: Optional[float] = None
    ttft_p95_ms: Optional[float] = None
    e2e_p95_ms: Optional[float] = None
    queue_wait_p95_ms: Optional[float] = None
    latency_window_seconds: Optional[float] = None
    latency_sample_count: Optional[int] = None
    success_rate: Optional[float] = None
    kv_cache_tokens_used: Optional[int] = None
    kv_cache_tokens_total: Optional[int] = None
    kv_cache_gpu_blocks: Optional[int] = None
    kv_cache_block_size: Optional[int] = None
    gpu_memory_used_mib: Optional[float] = None
    gpu_memory_total_mib: Optional[float] = None


class InferenceModelIssue(BaseModel):
    id: Optional[int] = None
    kind: str
    summary: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    ongoing: bool = True
    acknowledged_at: Optional[datetime] = None
    acknowledged_by: Optional[str] = None
    acknowledge_note: Optional[str] = None
    namespace: Optional[str] = None
    name: Optional[str] = None


class InferenceMetricBaseline(BaseModel):
    generation_tps: Optional[float] = None
    prompt_tps: Optional[float] = None
    gpu_cache_usage_pct: Optional[float] = None
    ttft_p95_ms: Optional[float] = None
    success_rate: Optional[float] = None
    requests_waiting: Optional[float] = None
    gpu_memory_used_mib: Optional[float] = None


class InferenceMetricStatusBand(BaseModel):
    ttft_p95_ms: str = "ok"
    generation_tps: str = "ok"
    prompt_tps: str = "ok"
    requests_waiting: str = "ok"
    success_rate: str = "ok"
    gpu_cache_usage_pct: str = "ok"


class InferenceMetricPoint(BaseModel):
    sampled_at: datetime
    generation_tps: Optional[float] = None
    prompt_tps: Optional[float] = None
    gpu_cache_usage_pct: Optional[float] = None
    ttft_p95_ms: Optional[float] = None
    success_rate: Optional[float] = None
    requests_waiting: Optional[float] = None
    gpu_memory_used_mib: Optional[float] = None
    requests_finished_total: Optional[float] = None
    requests_aborted_total: Optional[float] = None


class InferenceModelGpuMetrics(BaseModel):
    """Physical GPU identity + DCGM telemetry for one Serving model card."""

    node: Optional[str] = None
    index: Optional[int] = None
    uuid: Optional[str] = None
    name: Optional[str] = None
    sharing_mode: Optional[str] = None
    utilization_pct: Optional[float] = None
    memory_used_mib: Optional[float] = None
    memory_total_mib: Optional[float] = None


class InferenceModelMetrics(BaseModel):
    name: str
    namespace: str
    runtime: str
    health: str
    health_detail: str
    replicas_desired: int
    replicas_ready: int
    restarts: int = 0
    gpu_resource: Optional[str] = None
    gpu_count: Optional[float] = None
    max_context_tokens: Optional[int] = None
    external_hostname: Optional[str] = None
    prompt_tps: Optional[float] = None
    generation_tps: Optional[float] = None
    requests_running: Optional[float] = None
    requests_waiting: Optional[float] = None
    gpu_cache_usage_pct_avg: Optional[float] = None
    gpu_cache_usage_pct_max: Optional[float] = None
    ttft_p95_ms: Optional[float] = None
    e2e_p95_ms: Optional[float] = None
    queue_wait_p95_ms: Optional[float] = None
    latency_window_seconds: Optional[float] = None
    latency_sample_count: Optional[int] = None
    success_rate: Optional[float] = None
    requests_finished_total: Optional[float] = None
    requests_aborted_total: Optional[float] = None
    kv_cache_tokens_used: Optional[int] = None
    kv_cache_tokens_total: Optional[int] = None
    kv_cache_gpu_blocks: Optional[int] = None
    kv_cache_block_size: Optional[int] = None
    gpu_memory_used_mib: Optional[float] = None
    gpu_memory_total_mib: Optional[float] = None
    gpu: Optional[InferenceModelGpuMetrics] = None
    performance_issues: List[InferenceModelIssue] = []
    performance_issue: Optional[InferenceModelIssue] = None
    history: List[InferenceMetricPoint] = []
    pods: List[InferencePodMetrics] = []
    sampled_at: datetime
    baseline: Optional[InferenceMetricBaseline] = None
    metric_status: Optional[InferenceMetricStatusBand] = None


class InferenceMonitoringSnapshot(BaseModel):
    models: List[InferenceModelMetrics] = []
    sampled_at: datetime
    cache_hit: bool = False


class InferenceMonitoringSummaryBucket(BaseModel):
    start: datetime
    finished: float = 0.0
    aborted: float = 0.0
    worst_ttft_p95_ms: Optional[float] = None


class InferenceMonitoringSummary(BaseModel):
    total: float = 0.0
    aborted: float = 0.0
    worst_ttft_p95_ms: Optional[float] = None
    window_hours: int
    buckets: List[InferenceMonitoringSummaryBucket] = Field(default_factory=list)
    empty: bool = True


class MonitoringAttentionItem(BaseModel):
    source: str  # issue | import | deploy
    id: Optional[int] = None
    name: str
    summary: str
    started_at: Optional[datetime] = None
    status: str
    kind: Optional[str] = None
    operation_id: Optional[int] = None
    issue_id: Optional[int] = None
    deployment_name: Optional[str] = None


class InferenceMonitoringAttentionResponse(BaseModel):
    items: List[MonitoringAttentionItem] = Field(default_factory=list)


class InferenceMonitoringRule(BaseModel):
    """One serving alert rule as shown in the Alert rules window: what it
    watches, whether it's on, and the threshold that counts as a bottleneck."""

    key: str
    label: str
    description: str
    unit: str  # ms | tok/s | requests | percent
    comparison: str  # above | below
    enabled: bool
    threshold: float
    default_enabled: bool
    default_threshold: float
    min_threshold: float
    max_threshold: float


class InferenceMonitoringSubscription(BaseModel):
    namespace: str
    name: str
    rule_keys: List[str] = []


class InferenceMonitoringRulesResponse(BaseModel):
    rules: List[InferenceMonitoringRule] = []
    email: str = ""
    smtp_configured: bool = False
    subscriptions: List[InferenceMonitoringSubscription] = []


class InferenceMonitoringRuleUpdate(BaseModel):
    key: str
    enabled: bool
    threshold: Optional[float] = None


class InferenceMonitoringRulesUpdate(BaseModel):
    rules: List[InferenceMonitoringRuleUpdate] = []
    email: Optional[str] = None
    subscriptions: Optional[List[InferenceMonitoringSubscription]] = None


class InferenceMonitoringIssueListResponse(BaseModel):
    issues: List[InferenceModelIssue] = []


class InferenceMonitoringAcknowledgeRequest(BaseModel):
    note: Optional[str] = None


class InferenceStatusResponse(BaseModel):
    name: str
    status: str
    display_status: Optional[str] = None
    namespace: str
    model_name: str
    replicas: int
    desired_replicas: int = 0
    current_replicas: int = 0
    ready_replicas: int = 0
    gpu_resource: Optional[str] = "nvidia.com/gpu"
    gpu_count: int
    api_endpoint: Optional[str] = None
    external_endpoint: Optional[str] = None
    pods: List[PodInfo] = []
    deployment_status: Optional[str] = None
    message: Optional[str] = None


# ===================== Backup & Restore =====================

class BackupStorageTargetCreate(BaseModel):
    name: str
    type: str = "garage"  # garage | external_s3
    endpoint: str
    bucket: str
    region: str = "garage"
    access_key: Optional[str] = None
    secret_key: Optional[str] = None
    is_default: bool = False


class BackupStorageTargetUpdate(BaseModel):
    """Partial update — omitted fields are left unchanged. An empty string for
    access_key/secret_key is ignored (use it to edit other fields without
    resending credentials); there is no way to clear stored credentials via
    this endpoint short of deleting and recreating the target."""
    name: Optional[str] = None
    type: Optional[str] = None
    endpoint: Optional[str] = None
    bucket: Optional[str] = None
    region: Optional[str] = None
    access_key: Optional[str] = None
    secret_key: Optional[str] = None
    is_default: Optional[bool] = None


class BackupStorageTargetResponse(BaseModel):
    id: int
    name: str
    type: str
    endpoint: str
    bucket: str
    region: str
    is_default: bool
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ===================== Model Upload (direct-to-S3 "magic link") =====================

class ModelUploadTarget(BaseModel):
    id: int
    name: str
    type: str
    is_default: bool


class ModelUploadCapabilitiesResponse(BaseModel):
    s3_ready: bool
    s3_reason: str
    targets: List[ModelUploadTarget] = []
    direct_archive_enabled: bool = False
    direct_archive_max_bytes: int = 0
    ephemeral_s3_configured: bool = False
    ephemeral_s3_reason: str = ""


class ModelUploadPresignRequest(BaseModel):
    filename: str = Field(..., min_length=1)
    size_bytes: int = Field(..., gt=0)
    target_id: Optional[int] = None
    # When True, sign against PlatformSettings gallery ephemeral bucket (not backups).
    destination: Optional[str] = None  # "gallery" | omit for legacy backups path
    gallery_model_name: Optional[str] = None
    target_node: Optional[str] = None


class PresignedPart(BaseModel):
    part_number: int
    url: str


class ModelUploadPresignResponse(BaseModel):
    mode: str  # single | multipart
    bucket: str
    object_key: str
    target_id: Optional[int] = None
    operation_id: Optional[int] = None
    url: Optional[str] = None
    upload_id: Optional[str] = None
    part_size_bytes: Optional[int] = None
    parts: Optional[List[PresignedPart]] = None
    expires_in_seconds: int


class CompletedPart(BaseModel):
    part_number: int
    etag: str


class ModelUploadCompleteMultipartRequest(BaseModel):
    bucket: str
    object_key: str
    upload_id: str
    target_id: Optional[int] = None
    destination: Optional[str] = None  # "gallery" uses ephemeral target
    parts: List[CompletedPart]


class ModelUploadAbortMultipartRequest(BaseModel):
    bucket: str
    object_key: str
    upload_id: str
    target_id: Optional[int] = None
    destination: Optional[str] = None  # "gallery" uses ephemeral target


class GalleryModelVerification(BaseModel):
    status: str = "verified"  # verified | verified_with_warnings | rejected
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class GalleryModelMetadata(BaseModel):
    model_type: Optional[str] = None
    architectures: List[str] = Field(default_factory=list)
    hidden_size: Optional[int] = None
    num_hidden_layers: Optional[int] = None
    max_position_embeddings: Optional[int] = None
    torch_dtype: Optional[str] = None
    weight_bytes: Optional[int] = None
    estimated_params: Optional[int] = None


class GalleryModelFit(BaseModel):
    status: str = "unknown"  # fits | tight | no_fit | unknown
    reason: Optional[str] = None
    estimated_vram_bytes: Optional[int] = None


class ModelGalleryEntry(BaseModel):
    name: str
    directory_name: str
    host_path: str
    has_config: bool = False
    has_weights: bool = False
    weight_files: List[str] = Field(default_factory=list)
    size_bytes: Optional[int] = None
    valid: bool = False
    validation_errors: List[str] = Field(default_factory=list)
    verification: Optional[GalleryModelVerification] = None
    metadata: Optional[GalleryModelMetadata] = None
    fit: Optional[GalleryModelFit] = None
    deployments: List[str] = Field(default_factory=list)


class ModelGalleryResponse(BaseModel):
    node: str
    base_path: str
    models: List[ModelGalleryEntry] = Field(default_factory=list)
    disk_total_bytes: Optional[int] = None
    disk_free_bytes: Optional[int] = None


class ModelGalleryDeleteResponse(BaseModel):
    success: bool = True
    message: str
    node: str
    directory_name: str
    deleted_path: str


class ModelGalleryVllmImageResponse(BaseModel):
    node: str
    image: str
    present: bool


class NodeGpuResourceCapacity(BaseModel):
    resource: str
    allocatable: int
    allocated: int
    free: int


class NodeGpuCapacity(BaseModel):
    node: str
    has_gpu: bool
    resources: List[NodeGpuResourceCapacity] = Field(default_factory=list)


class ModelGalleryNodeCapacityResponse(BaseModel):
    nodes: List[NodeGpuCapacity] = Field(default_factory=list)


class DeploymentProfileItem(BaseModel):
    key: str
    label: str
    description: str
    good_for: str
    band: Optional[str] = None
    group: str = "by-size"  # "by-size" | "by-context" (legacy: general | long-context)
    cpu_request: str
    cpu_limit: str
    memory_request: str
    memory_limit: str
    gpu_count: int
    gpu_memory_utilization: Optional[float] = None
    max_model_len: int
    # ``max_model_len`` clamped to the model's native window when known.
    effective_max_model_len: int
    context_capped: bool = False
    tensor_parallel_size: int
    extra_args: str
    available: bool = True
    unavailable_reason: Optional[str] = None
    recommended: bool = False


class DeploymentProfilesResponse(BaseModel):
    profiles: List[DeploymentProfileItem] = Field(default_factory=list)
    recommended: Optional[str] = None
    committed_utilization: float = 0.0
    # Model's native context window (``max_position_embeddings``) if the
    # caller supplied it; drives per-profile clamping and availability.
    model_context: Optional[int] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class GpuDeviceProcess(BaseModel):
    pid: int
    used_memory_mib: int


class GpuDevice(BaseModel):
    index: int
    uuid: str
    name: str
    memory_used_mib: int
    memory_total_mib: int
    memory_free_mib: int
    cdi_device: Optional[str] = None
    processes: List[GpuDeviceProcess] = Field(default_factory=list)
    committed_utilization: float = 0.0


class NodeGpuDevicesResponse(BaseModel):
    node: str
    time_slicing_enabled: bool = False
    devices: List[GpuDevice] = Field(default_factory=list)
    error: Optional[str] = None


class ModelImportRequest(BaseModel):
    bucket: str
    object_key: str
    target_id: Optional[int] = None
    name: str = Field(..., min_length=1)
    namespace: str = "inference"
    destination_kind: str  # pvc | hostpath | gallery
    storage_size: Optional[str] = "50Gi"
    storage_class_name: Optional[str] = None
    target_node: Optional[str] = None
    # Gallery ephemeral path: API owns delete (Job must not DELETE_SOURCE).
    delete_source_after_import: bool = True
    chown_uid: int = 1000
    chown_gid: int = 1000
    operation_id: Optional[int] = None


class ModelImportResponse(BaseModel):
    success: bool
    message: str
    job_name: str
    destination_path: str
    pvc_name: Optional[str] = None
    operation_id: Optional[int] = None
    status: Optional[str] = None
    model_name: Optional[str] = None


class ModelImportOperationResponse(BaseModel):
    id: int
    job_name: Optional[str] = None
    namespace: str
    target_node: str
    gallery_model_name: str
    filename: Optional[str] = None
    size_bytes: Optional[int] = None
    bucket: Optional[str] = None
    object_key: Optional[str] = None
    phase: str
    progress_percent: Optional[int] = None
    status: str
    error: Optional[str] = None
    started_at: datetime
    finished_at: Optional[datetime] = None
    dismissed_at: Optional[datetime] = None
    created_by: Optional[str] = None

    class Config:
        from_attributes = True


class ModelImportOperationListResponse(BaseModel):
    operations: List[ModelImportOperationResponse] = Field(default_factory=list)


class ModelImportProgressUpdate(BaseModel):
    """Browser-reported upload progress while phase is still uploading."""

    progress_percent: int = Field(..., ge=0, le=100)


class ModelImportRetryResponse(BaseModel):
    needs_reupload: bool = True
    target_node: str
    gallery_model_name: str
    operation_id: int


class CreateBackupRequest(BaseModel):
    app_name: str
    mode: str = "fs"  # fs | csi
    target_id: Optional[int] = None


class AppBackupResponse(BaseModel):
    id: int
    app_name: str
    namespace: str
    label_selector: Optional[str] = None
    velero_backup_name: str
    mode: str
    target_id: Optional[int] = None
    status: str
    size_bytes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    schedule_id: Optional[int] = None
    is_imported: bool
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class BackupScheduleCreate(BaseModel):
    app_name: str
    cron: str
    mode: str = "fs"
    target_id: Optional[int] = None
    ttl: Optional[str] = "720h0m0s"


class BackupScheduleUpdate(BaseModel):
    cron: Optional[str] = None
    enabled: Optional[bool] = None
    ttl: Optional[str] = None


class BackupScheduleResponse(BaseModel):
    id: int
    app_name: str
    namespace: str
    label_selector: Optional[str] = None
    cron: str
    mode: str
    target_id: Optional[int] = None
    ttl: Optional[str] = None
    enabled: bool
    last_run: Optional[datetime] = None
    velero_schedule_name: str
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CreateRestoreRequest(BaseModel):
    source_backup_name: str
    target_namespace: Optional[str] = None
    mode: str = "in_place"  # in_place | imported | cross_cluster
    target_cluster_id: Optional[int] = None


class RestoreJobResponse(BaseModel):
    id: int
    source_backup_name: str
    velero_restore_name: Optional[str] = None
    target_namespace: Optional[str] = None
    target_cluster_id: Optional[int] = None
    mode: str
    status: str
    logs: Optional[str] = None
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class BackupCapabilities(BaseModel):
    velero_installed: bool
    csi_available: bool
    volume_snapshot_classes: List[str] = []
    s3_ready: bool = False
    s3_reason: Optional[str] = None


class BackupActionResponse(BaseModel):
    success: bool
    message: str


# ===================== Database Dumps (logical) =====================

class DumpableTarget(BaseModel):
    """An installed database/app that has a logical-dump driver."""
    db_name: str
    method: str = "db"  # "db" (engine dump) | "native" (app's own backup tool)
    engine: str
    namespace: str
    label: Optional[str] = None  # human-friendly app_name
    # Statically resolved locator (no cluster calls) — lets a client show where a
    # target points without a second request. See DumpConfigDiagnosis for the
    # probed version.
    release_name: Optional[str] = None
    label_selector: Optional[str] = None
    container: Optional[str] = None
    sqlite_db_path: Optional[str] = None
    secret_name: Optional[str] = None
    has_override: bool = False


class CreateDumpRequest(BaseModel):
    db_name: str
    method: str = "db"
    target_id: Optional[int] = None


class DatabaseDumpResponse(BaseModel):
    id: int
    db_name: str
    method: str = "db"
    engine: str
    namespace: str
    target_id: Optional[int] = None
    object_key: Optional[str] = None
    ext: Optional[str] = None
    status: str
    size_bytes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    is_imported: bool
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CreateDumpRestoreRequest(BaseModel):
    dump_id: int
    target_db: Optional[str] = None  # default: restore in-place to the dump's db


class DatabaseDumpRestoreResponse(BaseModel):
    id: int
    dump_id: Optional[int] = None
    object_key: Optional[str] = None
    db_name: str
    method: str = "db"
    engine: str
    namespace: str
    target_id: Optional[int] = None
    status: str
    logs: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ===================== Dump target configuration (diagnose + override) =====================

class DumpConfigField(BaseModel):
    """One resolved config value, plus how it was decided.

    ``source`` is one of ``driver-default``, ``component-row``,
    ``install-variables``, ``override``, ``live-probe``, ``fallback``.
    ``default_value`` is what would apply if the override were cleared (null when
    identical) — a client uses it as the edit-form placeholder.
    """
    value: Optional[str] = None
    source: str = "driver-default"
    default_value: Optional[str] = None
    detail: Optional[str] = None


class DumpPodMatch(BaseModel):
    """A pod matched by the dump target's label selector."""
    name: str
    phase: str = "Unknown"
    containers: List[str] = []
    node: Optional[str] = None
    ready: Optional[bool] = None


class DumpNearMissEntry(BaseModel):
    name: str
    pod_count: int = 0


class DumpNearMiss(BaseModel):
    """What *does* exist in the namespace, when the selector matched nothing."""
    helm_releases: List[DumpNearMissEntry] = []
    instance_labels: List[DumpNearMissEntry] = []
    pod_count_in_namespace: int = 0


class DumpCredentialsInfo(BaseModel):
    """Where the engine credentials came from — never the credentials."""
    secret_name: Optional[str] = None
    secret_found: bool = False
    keys_resolved: List[str] = []
    keys_missing: List[str] = []
    from_app_env: bool = False   # open-webui reads its own DATABASE_* env
    password_present: bool = False
    error: Optional[str] = None


class DumpPostgresConfig(BaseModel):
    host: DumpConfigField = DumpConfigField()
    port: DumpConfigField = DumpConfigField()
    dbname: DumpConfigField = DumpConfigField()
    user: DumpConfigField = DumpConfigField()


class DumpConfigOverrideResponse(BaseModel):
    """A stored override, redacted (the password is never returned)."""
    id: int
    db_name: str
    method: str = "db"
    release_name: Optional[str] = None
    namespace: Optional[str] = None
    label_selector: Optional[str] = None
    container: Optional[str] = None
    engine: Optional[str] = None
    sqlite_db_path: Optional[str] = None
    pg_host: Optional[str] = None
    pg_port: Optional[str] = None
    pg_dbname: Optional[str] = None
    pg_user: Optional[str] = None
    pg_password_set: bool = False
    secret_name: Optional[str] = None
    secret_keys: Dict[str, str] = {}
    notes: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class DumpConfigDiagnosis(BaseModel):
    """Everything a dump for one target resolves to, and whether it will work.

    The single response behind the UI's dump-target panel: the resolved locator
    with per-field provenance, what the cluster actually has, and — when the
    selector matched nothing — what else is in the namespace.
    """
    db_name: str
    method: str = "db"
    verdict: str = "resolved"   # resolved|no_pod|ambiguous|no_cluster|not_dumpable|error
    message: Optional[str] = None   # verbatim the text a dump would fail with
    cluster_connected: bool = False
    probed: bool = False
    probe_error: Optional[str] = None
    probed_at: Optional[datetime] = None

    engine: str = ""
    engine_source: str = "registry"   # registry|DATABASE_URL|DATABASE_ENV|default-sqlite|no-pod|override
    ext: Optional[str] = None
    installed: bool = False
    restart_after_restore: bool = False

    # resolved locator, with provenance
    release_name: DumpConfigField = DumpConfigField()
    namespace: DumpConfigField = DumpConfigField()
    label_selector: DumpConfigField = DumpConfigField()
    container: DumpConfigField = DumpConfigField()
    workload_selector: Optional[str] = None

    # only the block matching `engine` is populated
    sqlite_db_path: Optional[DumpConfigField] = None
    postgres: Optional[DumpPostgresConfig] = None

    # live cluster state
    pod: Optional[str] = None
    pod_namespace: Optional[str] = None
    match_count: int = 0
    matched_pods: List[DumpPodMatch] = []
    credentials: Optional[DumpCredentialsInfo] = None
    near_miss: Optional[DumpNearMiss] = None

    # commands, with credentials scrubbed
    dump_command: Optional[str] = None
    restore_command: Optional[str] = None
    secrets_redacted: bool = True

    has_override: bool = False
    override: Optional[DumpConfigOverrideResponse] = None
    overridden_fields: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []


class DumpConfigOverrideRequest(BaseModel):
    """Full replacement of a target's override — omitted fields are cleared.

    An empty string is normalized to null ("use the resolved default"), so a
    client can clear one field by submitting it blank.
    """
    release_name: Optional[str] = None
    namespace: Optional[str] = None
    label_selector: Optional[str] = None
    container: Optional[str] = None
    engine: Optional[str] = None
    sqlite_db_path: Optional[str] = None
    pg_host: Optional[str] = None
    pg_port: Optional[str] = None
    pg_dbname: Optional[str] = None
    pg_user: Optional[str] = None
    pg_password: Optional[str] = None    # write-only; never returned
    keep_pg_password: bool = False       # preserve the stored password as-is
    secret_name: Optional[str] = None
    secret_keys: Optional[Dict[str, str]] = None
    notes: Optional[str] = None


class DumpConfigReveal(BaseModel):
    """Admin-only: the unredacted credentials for a dump target."""
    db_name: str
    method: str = "db"
    password: Optional[str] = None
    password_source: str = "none"   # secret|override|pod-env|defaults|none
    creds: Dict[str, str] = {}
    dump_command: Optional[str] = None
    restore_command: Optional[str] = None
    probed: bool = False
    probe_error: Optional[str] = None


# ===================== App Config Backups (ConfigMaps + Secrets) =====================

class ConfigBackupableTarget(BaseModel):
    """An installed app whose Kubernetes config (ConfigMaps + Secrets) can be backed up."""
    app_name: str
    namespace: str
    label: Optional[str] = None  # human-friendly label


class CreateConfigBackupRequest(BaseModel):
    app_name: str
    target_id: Optional[int] = None


class AppConfigBackupResponse(BaseModel):
    id: int
    app_name: str
    namespace: str
    label_selector: Optional[str] = None
    target_id: Optional[int] = None
    object_key: Optional[str] = None
    ext: Optional[str] = None
    resource_count: Optional[int] = None
    status: str
    size_bytes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    is_imported: bool
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CreateConfigRestoreRequest(BaseModel):
    backup_id: int
    target_namespace: Optional[str] = None  # default: restore in-place to the backup's namespace


class AppConfigRestoreResponse(BaseModel):
    id: int
    backup_id: Optional[int] = None
    object_key: Optional[str] = None
    app_name: str
    namespace: str
    target_id: Optional[int] = None
    status: str
    logs: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ---- MCP Store Schemas ----

class McpPublishRequest(BaseModel):
    name: str
    version: str
    manifest: Dict[str, Any]


class McpPublishExternalRequest(BaseModel):
    name: str
    version: str
    upstream_url: str
    upstream_secret_ref: Optional[str] = None
    upstream_auth_header: Optional[str] = "Authorization"
    manifest: Dict[str, Any] = {}


class McpEntryListItem(BaseModel):
    name: str
    latest_version: str
    kind: str
    transport: str
    tags: List[str]
    public: bool
    has_install: bool


class McpEntryDetail(BaseModel):
    name: str
    version: str  # alias for latest_version, convenience field
    latest_version: str
    versions: List[str]
    kind: str
    transport: str
    manifest: Dict[str, Any]
    install: Optional[Dict[str, Any]] = None
    tools: List[Dict[str, Any]] = []


class McpInstallStatus(BaseModel):
    entry_name: str
    version: str
    namespace: str
    status: str
    proxy_url: Optional[str] = None
    upgrade_available: bool
    tools: List[Dict[str, Any]] = []


# ---- MCP Registry (public discovery) Schemas ----

class McpRegistryInstallOption(BaseModel):
    source_type: str
    transport: Optional[str] = None
    installable: bool
    reason: Optional[str] = None


class McpRegistryServer(BaseModel):
    server_name: str
    description: Optional[str] = None
    version: Optional[str] = None
    repository_url: Optional[str] = None
    website_url: Optional[str] = None
    suggested_name: str
    options: List[McpRegistryInstallOption]


class McpRegistrySearchResponse(BaseModel):
    servers: List[McpRegistryServer]
    next_cursor: Optional[str] = None


class McpRegistryImportRequest(BaseModel):
    server_name: str
    version: Optional[str] = None
    option_index: int
    name: Optional[str] = None
    auto_install: bool = False


# ---- Skills Schemas ----

class SkillFileEntry(BaseModel):
    path: str
    size: int = 0
    is_dir: bool = False


class SkillListItem(BaseModel):
    name: str
    description: str
    latest_version: str
    versions: List[str] = []
    tags: List[str] = []
    source_type: str
    display_name: Optional[str] = None
    attached_count: int = 0
    published_by: Optional[str] = None
    published_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class SkillDetail(BaseModel):
    name: str
    description: str
    version: str
    latest_version: str
    versions: List[str] = []
    frontmatter: Dict[str, Any] = {}
    overlay: Dict[str, Any] = {}
    tags: List[str] = []
    source_type: str
    source_repo_url: Optional[str] = None
    source_ref: Optional[str] = None
    source_path: Optional[str] = None
    file_count: int = 0
    total_bytes: int = 0
    published_by: Optional[str] = None
    published_at: Optional[datetime] = None
    attachments: List[Dict[str, Any]] = []


class SkillVersionItem(BaseModel):
    version: str
    published_at: Optional[datetime] = None
    published_by: Optional[str] = None
    source_type: str
    file_count: int = 0
    total_bytes: int = 0

    class Config:
        from_attributes = True


class SkillPreview(BaseModel):
    """What the pre-import review screen renders before an admin confirms."""

    staging_token: str
    name: str
    version: str
    description: str
    frontmatter: Dict[str, Any] = {}
    overlay: Dict[str, Any] = {}
    file_tree: List[SkillFileEntry] = []
    skill_md: str = ""
    skill_md_truncated: bool = False
    file_count: int = 0
    total_bytes: int = 0
    warnings: List[str] = []
    source: Dict[str, Any] = {}


class SkillImportRequest(BaseModel):
    staging_token: str
    name: Optional[str] = None
    version: Optional[str] = None
    overlay: Optional[Dict[str, Any]] = None


class SkillOverlayUpdate(BaseModel):
    overlay: Dict[str, Any]


class SkillFileContent(BaseModel):
    path: str
    version: str
    content: str = ""
    size: int = 0
    truncated: bool = False
    binary: bool = False


class SkillSourceRepoOut(BaseModel):
    id: int
    name: str
    repo_url: str
    provider: str
    ref: str
    subdir: Optional[str] = None
    enabled: bool
    curated: bool
    last_synced_at: Optional[datetime] = None
    last_error: Optional[str] = None

    class Config:
        from_attributes = True


class SkillSourceRepoCreate(BaseModel):
    name: str
    repo_url: str
    provider: str = "github"
    ref: str = "main"
    subdir: Optional[str] = None


class SkillSourceRepoUpdate(BaseModel):
    name: Optional[str] = None
    ref: Optional[str] = None
    subdir: Optional[str] = None
    enabled: Optional[bool] = None


class SkillMarketplaceEntry(BaseModel):
    source_id: int
    path: str
    name: str
    description: Optional[str] = None
    version: Optional[str] = None
    tags: List[str] = []
    installable: bool = True
    reason: Optional[str] = None
    installed_version: Optional[str] = None


class SkillMarketplaceStatus(BaseModel):
    enabled: bool
    online: bool
    sources_count: int = 0
    last_error: Optional[str] = None


class SkillMarketplacePreviewRequest(BaseModel):
    source_id: int
    path: str


class OwuiInstanceOut(BaseModel):
    """Never carries the API key — only whether one is configured."""

    id: int
    name: str
    base_url: Optional[str] = None
    namespace: Optional[str] = None
    has_api_key: bool = False
    tool_id: str
    tool_synced_at: Optional[datetime] = None
    last_error: Optional[str] = None
    attached_count: int = 0


class OwuiInstanceCreate(BaseModel):
    name: str = "open-webui"
    base_url: Optional[str] = None
    namespace: Optional[str] = None
    api_key: Optional[str] = None


class OwuiBootstrapKeyRequest(BaseModel):
    email: str
    password: str


class N8nInstanceOut(BaseModel):
    """Never carries the API key — only whether one is configured."""

    id: int
    name: str
    base_url: Optional[str] = None
    namespace: Optional[str] = None
    has_api_key: bool = False
    last_error: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class N8nInstanceCreate(BaseModel):
    name: str = "n8n"
    base_url: Optional[str] = None
    namespace: Optional[str] = None
    api_key: Optional[str] = None


class SkillAttachmentOut(BaseModel):
    instance_id: int
    instance_name: str
    skill_name: str
    pinned_version: Optional[str] = None
    resolved_version: Optional[str] = None
    enabled: bool = True
    attached_by: Optional[str] = None
    attached_at: Optional[datetime] = None


class SkillAttachRequest(BaseModel):
    skill_name: str
    pinned_version: Optional[str] = None


class SkillBridgeStatus(BaseModel):
    owui_installed: bool
    instances: List[OwuiInstanceOut] = []


# ---- Skills: agent-facing (called by the pushed Open WebUI tool) ----

class AgentSkillListItem(BaseModel):
    name: str
    version: str
    description: str


class AgentSkillList(BaseModel):
    skills: List[AgentSkillListItem] = []


class AgentSkillDetail(BaseModel):
    name: str
    version: str
    description: str
    skill_md: str
    truncated: bool = False
    files: List[SkillFileEntry] = []


class ReleaseChange(BaseModel):
    type: str  # added | changed | fixed | removed
    text: str


class ReleaseEntry(BaseModel):
    version: str
    date: str
    title: str
    highlights: List[str] = []
    changes: List[ReleaseChange] = []


class ReleaseNotesResponse(BaseModel):
    current_version: str
    releases: List[ReleaseEntry] = []


# --- Platform Assistant -------------------------------------------------------


class AssistantModelsResponse(BaseModel):
    models: List[Dict[str, Any]] = []


class GatewayModel(BaseModel):
    model_name: str
    provider: Optional[str] = None
    backing_model: Optional[str] = None
    api_base: Optional[str] = None
    mode: Optional[str] = None


class GatewayModelsResponse(BaseModel):
    models: List[GatewayModel] = []


class GatewayLimits(BaseModel):
    max_budget: Optional[float] = Field(default=None, ge=0)
    budget_duration: Optional[str] = Field(default=None, pattern=r"^\d+(s|m|h|d|mo)$")
    rpm: Optional[int] = Field(default=None, ge=1)
    tpm: Optional[int] = Field(default=None, ge=1)


_DISPLAY_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:\-]*$"


class GatewayModelCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=128, pattern=_DISPLAY_NAME_PATTERN)
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=256)
    credentials: Dict[str, str] = {}
    limits: GatewayLimits = GatewayLimits()
    mode: Optional[str] = Field(default=None, max_length=64)


class GatewayModelUpdate(BaseModel):
    # Rename is not supported (LiteLLM's /model/update only merges litellm_params).
    # Blank values are ignored so an untouched secret field keeps the stored secret.
    credentials: Optional[Dict[str, str]] = None
    limits: Optional[GatewayLimits] = None


class GatewayModelEntry(BaseModel):
    model_id: Optional[str] = None
    model_name: str
    provider: Optional[str] = None
    backing_model: Optional[str] = None
    api_base: Optional[str] = None
    mode: Optional[str] = None
    max_budget: Optional[float] = None
    budget_duration: Optional[str] = None
    rpm: Optional[int] = None
    tpm: Optional[int] = None
    has_api_key: bool = False
    db_model: Optional[bool] = None


class GatewayModelEntriesResponse(BaseModel):
    models: List[GatewayModelEntry] = []


class GatewayModelCreated(BaseModel):
    model_id: Optional[str] = None
    model_name: str


class GatewayTestResult(BaseModel):
    ok: Optional[bool] = None  # None = this gateway version cannot test connections
    message: str


class GatewayCatalogField(BaseModel):
    key: str
    label: str
    required: bool = False
    secret: bool = False
    placeholder: str = ""


class GatewayCatalogModel(BaseModel):
    id: str
    mode: str


class GatewayCatalogProvider(BaseModel):
    id: str
    label: str
    fields: List[GatewayCatalogField] = []
    models: List[GatewayCatalogModel] = []
    allow_custom_model: bool = True


class GatewayCatalogResponse(BaseModel):
    providers: List[GatewayCatalogProvider] = []


class AssistantSettingsUpdate(BaseModel):
    model_name: Optional[str] = None
    system_prompt_extra: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = None
    # Omitted = don't touch; present = full replace (the UI always sends the
    # complete map from its last GET -- avoids "what does providing one key
    # but not another mean" ambiguity a partial-merge PATCH would create).
    tool_domain_overrides: Optional[Dict[str, bool]] = None
    tool_overrides: Optional[Dict[str, bool]] = None
    mcp_store_enabled: Optional[bool] = None


class AssistantSettingsResponse(BaseModel):
    id: int
    model_name: Optional[str] = None
    system_prompt_extra: Optional[str] = None
    api_base: Optional[str] = None
    has_api_key: bool = False
    tool_domain_overrides: Dict[str, bool] = {}
    tool_overrides: Dict[str, bool] = {}
    mcp_store_enabled: bool = False
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class PlatformSettingsUpdate(BaseModel):
    default_namespace: str
    gallery_ephemeral_bucket: Optional[str] = None
    gallery_ephemeral_endpoint: Optional[str] = None
    gallery_ephemeral_public_endpoint: Optional[str] = None
    gallery_ephemeral_region: Optional[str] = None
    gallery_ephemeral_access_key: Optional[str] = None
    # Write-only: omit or blank keeps the stored secret.
    gallery_ephemeral_secret_key: Optional[str] = None
    gallery_import_image: Optional[str] = None
    gallery_import_image_pull_policy: Optional[str] = None
    gallery_import_cpu_request: Optional[str] = None
    gallery_import_cpu_limit: Optional[str] = None
    gallery_import_memory_request: Optional[str] = None
    gallery_import_memory_limit: Optional[str] = None
    gallery_import_ttl_seconds: Optional[int] = None
    gallery_import_pod_template_yaml: Optional[str] = None
    gallery_import_script: Optional[str] = None
    gallery_import_keep_overlay_command: Optional[bool] = None
    gallery_ctr_image: Optional[str] = None
    gallery_ctr_image_pull_policy: Optional[str] = None
    gallery_vllm_source_image: Optional[str] = None
    gallery_vllm_cpu_source_image: Optional[str] = None


class PlatformSettingsResponse(BaseModel):
    default_namespace: str
    gallery_ephemeral_bucket: Optional[str] = None
    gallery_ephemeral_endpoint: Optional[str] = None
    gallery_ephemeral_public_endpoint: Optional[str] = None
    gallery_ephemeral_region: Optional[str] = None
    gallery_ephemeral_access_key: Optional[str] = None
    gallery_ephemeral_secret_key_configured: bool = False
    gallery_import_image: Optional[str] = None
    gallery_import_image_pull_policy: Optional[str] = None
    gallery_import_cpu_request: Optional[str] = None
    gallery_import_cpu_limit: Optional[str] = None
    gallery_import_memory_request: Optional[str] = None
    gallery_import_memory_limit: Optional[str] = None
    gallery_import_ttl_seconds: Optional[int] = None
    gallery_import_pod_template_yaml: Optional[str] = None
    gallery_import_script: Optional[str] = None
    gallery_import_keep_overlay_command: bool = False
    # Built-in air-gap-safe script (read-only hint for the Management editor).
    gallery_import_default_script: Optional[str] = None
    gallery_ctr_image: Optional[str] = None
    gallery_ctr_image_pull_policy: Optional[str] = None
    gallery_vllm_source_image: Optional[str] = None
    gallery_vllm_cpu_source_image: Optional[str] = None
    # Config/env defaults for UI placeholders when overrides are unset.
    gallery_ctr_default_image: Optional[str] = None
    gallery_vllm_default_source_image: Optional[str] = None
    gallery_vllm_default_cpu_source_image: Optional[str] = None

    class Config:
        from_attributes = True


class PlatformSettingsTestConnectionRequest(BaseModel):
    """Optional overrides for an unsaved form; blank fields use stored settings."""

    gallery_ephemeral_bucket: Optional[str] = None
    gallery_ephemeral_endpoint: Optional[str] = None
    gallery_ephemeral_region: Optional[str] = None
    gallery_ephemeral_access_key: Optional[str] = None
    gallery_ephemeral_secret_key: Optional[str] = None


class PlatformSettingsTestConnectionResponse(BaseModel):
    ok: bool
    message: str


class AssistantToolDomainInfo(BaseModel):
    key: str
    label: str
    description: str
    default_enabled: bool
    enabled: bool  # resolved against current settings
    tool_names: List[str] = []
    tool_count: int = 0


class AssistantToolCatalogResponse(BaseModel):
    domains: List[AssistantToolDomainInfo] = []
    always_on_tools: List[str] = []
    total_tool_count: int = 0
    included_tool_count: int = 0
    max_tools: int = 0
    truncated: bool = False
    dropped_domain_keys: List[str] = []


class AssistantSkillEnablementOut(BaseModel):
    skill_name: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    enabled: bool
    enabled_by: Optional[str] = None
    enabled_at: Optional[datetime] = None


class AssistantSkillEnablementUpdate(BaseModel):
    skill_names: List[str] = []  # full replace


class AssistantConversationResponse(BaseModel):
    id: int
    user_id: int
    title: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AssistantMessageResponse(BaseModel):
    id: int
    conversation_id: int
    role: str
    content: Optional[str] = None
    tool_calls_json: Optional[str] = None
    tool_call_id: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class AssistantActionResponse(BaseModel):
    id: int
    message_id: int
    tool_name: str
    arguments_json: str
    status: str
    result_json: Optional[str] = None
    proposed_at: datetime
    decided_by_user_id: Optional[int] = None
    decided_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AssistantConversationDetail(BaseModel):
    conversation: AssistantConversationResponse
    messages: List[AssistantMessageResponse] = []
    actions: List[AssistantActionResponse] = []


class AssistantMessageCreate(BaseModel):
    content: str


class AssistantConversationDeleteResponse(BaseModel):
    success: bool = True


# --- Platform Assistant standing background tasks -----------------------------


class AssistantTaskCreate(BaseModel):
    name: str
    prompt: str
    interval_seconds: int


class AssistantTaskUpdate(BaseModel):
    name: Optional[str] = None
    prompt: Optional[str] = None
    interval_seconds: Optional[int] = None
    enabled: Optional[bool] = None  # toggling this is how pause/resume works -- no separate endpoint


class AssistantTaskResponse(BaseModel):
    id: int
    name: str
    prompt: str
    conversation_id: int
    created_by_user_id: int
    interval_seconds: int
    enabled: bool
    next_run_at: datetime
    claim_status: str
    last_run_at: Optional[datetime] = None
    last_run_status: Optional[str] = None
    last_error: Optional[str] = None
    run_count: int = 0
    # Never expose service_token_encrypted itself -- mirrors
    # AssistantSettingsResponse.has_api_key / OwuiInstanceOut.has_api_key.
    has_service_token: bool = False
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class AssistantTaskListResponse(BaseModel):
    tasks: List[AssistantTaskResponse] = []


class AssistantTaskDeleteResponse(BaseModel):
    success: bool = True


class AppDeployEventResponse(BaseModel):
    id: int
    app_name: str
    kind: str
    action: str
    actor: str
    actor_role: str
    via: str
    image_repo: Optional[str] = None
    image_tag: Optional[str] = None
    chart_version: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class AppHistoryResponse(BaseModel):
    app_name: str
    events: List[AppDeployEventResponse] = []


_EMAIL_RE = re.compile(r"^[^\s@<>\",;]+@[^\s@<>\",;]+\.[^\s@<>\",;]+$")
# C0 controls and DEL. Tab, LF and CR are excluded on purpose: single-line fields
# reject LF/CR separately, and multi-line message fields may keep them.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


MAX_FEEDBACK_RECIPIENTS = 10


class FeedbackRecipientsUpdate(BaseModel):
    """Admin-set recipients of feedback notification mail. An empty list falls back to the
    ``FEEDBACK_NOTIFY_TO`` environment variable."""

    model_config = ConfigDict(extra="forbid")

    recipients: List[str] = Field(default_factory=list)

    @field_validator("recipients")
    @classmethod
    def _valid_recipients(cls, values: List[str]) -> List[str]:
        cleaned: List[str] = []
        for raw in values:
            value = raw.strip()
            if not value:
                continue
            if len(value) > 254 or _CONTROL_RE.search(value) or "\r" in value or "\n" in value:
                raise ValueError(f"invalid email address: {value[:40]}")
            if not _EMAIL_RE.match(value):
                raise ValueError(f"invalid email address: {value}")
            if value.lower() not in {c.lower() for c in cleaned}:
                cleaned.append(value)
        if len(cleaned) > MAX_FEEDBACK_RECIPIENTS:
            raise ValueError(f"at most {MAX_FEEDBACK_RECIPIENTS} recipients")
        return cleaned


class FeedbackRecipientsResponse(BaseModel):
    recipients: List[str] = []
    # "database" (saved here), "environment" (FEEDBACK_NOTIFY_TO) or "none".
    source: str = "none"
    smtp_configured: bool = False


class FeedbackContext(BaseModel):
    """Optional page/version/browser the dialog attaches (single line each)."""

    model_config = ConfigDict(extra="forbid")

    page: str = Field(default="", max_length=200)
    version: str = Field(default="", max_length=40)
    browser: str = Field(default="", max_length=200)

    @field_validator("page", "version", "browser", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("page", "version", "browser")
    @classmethod
    def _clean(cls, value: str) -> str:
        if "\r" in value or "\n" in value or _CONTROL_RE.search(value):
            raise ValueError("line breaks and control characters are not allowed")
        return value


class FeedbackCreate(BaseModel):
    """Body of ``POST /api/feedback``. Identity is taken from the token, not the body."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["bug", "idea", "question"]
    message: str = Field(min_length=1, max_length=2000)
    reply_email: str = Field(min_length=3, max_length=254)
    context: Optional[FeedbackContext] = None

    @field_validator("message", "reply_email", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("message")
    @classmethod
    def _message_clean(cls, value: str) -> str:
        if _CONTROL_RE.search(value):
            raise ValueError("control characters are not allowed")
        return value

    @field_validator("reply_email")
    @classmethod
    def _email_clean(cls, value: str) -> str:
        if "\r" in value or "\n" in value or _CONTROL_RE.search(value):
            raise ValueError("line breaks are not allowed")
        if not _EMAIL_RE.match(value):
            raise ValueError("invalid email address")
        return value


class FeedbackAccepted(BaseModel):
    status: str = "received"


class FeedbackAdminItem(BaseModel):
    id: int
    type: str
    message: str
    username: str
    role: str
    reply_email: str
    context: Optional[dict] = None
    status: str
    email_sent: bool
    created_at: datetime


class FeedbackListResponse(BaseModel):
    items: List[FeedbackAdminItem] = []


class FeedbackStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["new", "replied", "closed"]


class VolumeInfo(BaseModel):
    name: str
    namespace: str
    release: Optional[str] = None
    size: Optional[str] = None
    status: Optional[str] = None
    storage_class: Optional[str] = None
    created_at: Optional[str] = None
    in_use_by: List[str] = []


class AppVolumesResponse(BaseModel):
    app: str
    release: str
    namespace: str
    volumes: List[VolumeInfo] = []


class UnusedVolumesResponse(BaseModel):
    volumes: List[VolumeInfo] = []


# --- SBOM Security Center (/api/sbom) -------------------------------------------


class SbomStatusResponse(BaseModel):
    trivy_available: bool
    trivy_version: Optional[str] = None
    trivy_operator_installed: bool
    registry_host: str
    osv_api_url: str


class SbomSeverityCounts(BaseModel):
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    unknown: int = 0


class SbomVulnerabilityTotals(SbomSeverityCounts):
    total: int = 0


class SbomScanStateResponse(BaseModel):
    status: str  # idle | running
    trigger: Optional[str] = None  # scheduled | manual
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    next_run_at: Optional[datetime] = None
    last_result: Optional[str] = None  # completed | failed
    interval_hours: float
    schedule_enabled: bool
    documents_total: int = 0
    documents_done: int = 0
    documents_failed: int = 0
    new_vulnerabilities: int = 0
    new_secrets: int = 0
    new_k8s_findings: int = 0
    error: Optional[str] = None


class SbomSummaryResponse(BaseModel):
    products: int
    components: int
    vulnerabilities: SbomVulnerabilityTotals
    secrets: SbomVulnerabilityTotals = Field(default_factory=SbomVulnerabilityTotals)
    fixable: int
    verified_fixes: int
    last_analyzed_at: Optional[datetime] = None


class SbomDocumentSummary(BaseModel):
    id: int
    source: str
    product: str
    version: str
    image_ref: Optional[str] = None
    namespaces: List[str] = Field(default_factory=list)
    status: str
    error: Optional[str] = None
    component_count: int
    counts: SbomSeverityCounts
    fixable_count: int
    created_at: datetime
    analyzed_at: Optional[datetime] = None
    secret_count: int = 0  # leaked credentials, excluding ignored ones
    secrets_status: Optional[str] = None  # null (not scanned) | ready | error
    secrets_scanned_at: Optional[datetime] = None


class SbomComponent(BaseModel):
    name: str
    version: Optional[str] = None
    purl: Optional[str] = None
    ecosystem: str
    type: str
    licenses: List[str] = Field(default_factory=list)


class SbomFix(BaseModel):
    fix_available: bool
    required_version: Optional[str] = None
    recommended_version: Optional[str] = None
    verified: bool = False
    latest_version: Optional[str] = None
    latest_clean: Optional[bool] = None
    same_major: bool = True
    verification_note: Optional[str] = None


class SbomFinding(BaseModel):
    id: str
    aliases: List[str] = Field(default_factory=list)
    severity: str
    summary: Optional[str] = None
    url: Optional[str] = None
    ecosystem: str
    package: str
    installed_version: str
    fix: SbomFix


class SbomDocumentDetail(SbomDocumentSummary):
    components: List[SbomComponent] = Field(default_factory=list)
    findings: List[SbomFinding] = Field(default_factory=list)


class SbomQueuedCount(BaseModel):
    queued: int


class SbomQueuedDocuments(BaseModel):
    queued: List[SbomDocumentSummary]


class SbomRegistryImage(BaseModel):
    repository: str
    tags: List[str]
    ref_latest: str


class SbomRegistryImagesResponse(BaseModel):
    registry_host: str
    images: List[SbomRegistryImage]
    error: Optional[str] = None


class SbomRegistryScanRequest(BaseModel):
    images: List[str] = Field(..., min_length=1, max_length=50)


class SbomProductRef(BaseModel):
    id: int
    product: str
    version: str


class SbomFixIssue(BaseModel):
    id: str
    aliases: List[str] = Field(default_factory=list)
    severity: str
    summary: Optional[str] = None
    url: Optional[str] = None


class SbomFixRow(BaseModel):
    """One package to upgrade (ecosystem + package + installed version)."""

    ecosystem: str
    package: str
    installed_version: str
    worst_severity: str
    counts: SbomSeverityCounts
    issue_count: int
    # Issues the recommended version still doesn't fix (no fix published yet).
    unfixed_count: int = 0
    action: str  # upgrade | upgrade_unverified | no_fix
    fix: SbomFix
    issues: List[SbomFixIssue] = Field(default_factory=list)
    products: List["SbomProductRef"] = Field(default_factory=list)


class SbomVulnerabilityRow(BaseModel):
    id: str
    aliases: List[str] = Field(default_factory=list)
    severity: str
    summary: Optional[str] = None
    url: Optional[str] = None
    ecosystem: str
    package: str
    installed_versions: List[str] = Field(default_factory=list)
    products: List[SbomProductRef] = Field(default_factory=list)
    fix: SbomFix


class SbomSecretProductRef(SbomProductRef):
    source: str


class SbomSecretRow(BaseModel):
    """One leaked credential (unique fingerprint) across products. Never carries the
    raw secret value -- only ``masked`` (e.g. ``AKIA********``)."""

    fingerprint: str
    rule_id: str
    title: str
    category: str
    severity: str  # CRITICAL | HIGH | MEDIUM | LOW | UNKNOWN
    location: str
    file: Optional[str] = None
    line: Optional[int] = None
    masked: str
    source_kind: str  # image | cluster-config | report
    layer: Optional[str] = None
    commit: Optional[str] = None
    remediation: str
    products: List[SbomSecretProductRef] = Field(default_factory=list)
    ignored: bool = False
    ignored_reason: Optional[str] = None


class SbomSecretIgnoreRequest(BaseModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason_length(cls, value: str) -> str:
        stripped = (value or "").strip()
        if not stripped:
            raise ValueError("reason is required")
        if len(stripped) > 300:
            raise ValueError("reason must be at most 300 characters")
        return stripped


# --- Security Center: Kubernetes permissions & isolation (/api/security-audit) ---------


class K8sPostureResource(BaseModel):
    kind: str
    namespace: Optional[str] = None
    name: str


class K8sPostureFinding(BaseModel):
    fingerprint: str
    check: str
    area: Literal["permissions", "workloads", "exposure", "network"]
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    title: str
    resource: K8sPostureResource
    detail: str
    remediation: str
    accepted: bool = False
    accepted_reason: Optional[str] = None


class K8sPostureSummary(BaseModel):
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    accepted: int = 0


class K8sPostureAreas(BaseModel):
    permissions: int = 0
    workloads: int = 0
    exposure: int = 0
    network: int = 0


class K8sPostureResponse(BaseModel):
    generated_at: datetime
    cluster_connected: bool
    summary: K8sPostureSummary
    areas: K8sPostureAreas
    findings: List[K8sPostureFinding] = Field(default_factory=list)
    # Checks that could not run (e.g. the platform's credentials can't list a resource).
    errors: List[str] = Field(default_factory=list)


class K8sPostureAcceptRequest(BaseModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def _reason_length(cls, value: str) -> str:
        stripped = (value or "").strip()
        if not stripped:
            raise ValueError("reason is required")
        if len(stripped) > 300:
            raise ValueError("reason must be at most 300 characters")
        return stripped


class K8sNetprobeStartResponse(BaseModel):
    run_id: int


class K8sNetprobeEnforcement(BaseModel):
    verdict: Literal["enforced", "not_enforced", "inconclusive"]
    detail: str


class K8sNetprobeResult(BaseModel):
    target: str
    namespace: str
    service: str
    port: int
    reachable: bool
    expected: Literal["blocked", "allowed"]
    verdict: Literal["ok", "leak", "blocked_unexpectedly"]
    finding_severity: Optional[str] = None


class K8sNetprobeRunResponse(BaseModel):
    id: int
    status: Literal["running", "completed", "failed"]
    started_at: datetime
    finished_at: Optional[datetime] = None
    error: Optional[str] = None
    enforcement: Optional[K8sNetprobeEnforcement] = None
    results: List[K8sNetprobeResult] = Field(default_factory=list)
