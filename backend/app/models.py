"""SQLAlchemy ORM models.

Uses SQLAlchemy 2.0 typed declarative mappings (`Mapped[...]` +
`mapped_column(...)`). The annotation drives Python-side typing AND column
nullability:

- `Mapped[X]`            -> NOT NULL   (also for primary keys / defaulted cols)
- `Mapped[Optional[X]]`  -> NULL

Keeping these annotations accurate is what lets `mypy app` catch a model/schema
mismatch (e.g. handing a nullable column to a non-optional response field)
before it reaches runtime. See backend/README.md.

There is no migration framework; `database.init_db()` runs `create_all` plus a
few hand-rolled `ALTER TABLE`s for older DBs.
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


class Cluster(Base):
    __tablename__ = "clusters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    api_url: Mapped[str] = mapped_column(String, nullable=False)
    token: Mapped[str] = mapped_column(String, nullable=False)
    is_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    wizard_completed: Mapped[bool] = mapped_column(Boolean, default=False)  # Track if setup wizard was completed
    common_bs_bootstrap_completed: Mapped[bool] = mapped_column(Boolean, default=False)  # One-time startup auto-install flag
    dev_mcp_bootstrap_completed: Mapped[bool] = mapped_column(Boolean, default=False)  # One-time dev-mcp auto-install flag
    apps_bundle_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    apps_bundle_applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    default_image_registry: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RegistryCredential(Base):
    __tablename__ = "registry_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    registry_host: Mapped[str] = mapped_column(String, nullable=False)
    username: Mapped[str] = mapped_column(String, nullable=False)
    password_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    tls_verify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InfrastructureComponent(Base):
    __tablename__ = "infrastructure_components"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    version: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="uninstalled")  # installed/uninstalled
    namespace: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # Namespace where component is installed
    installed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Admin-set Vaultwarden item link shown on the app page (overrides the catalog default)
    credentials_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    # Installation state tracking
    installation_state: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # pending, installing, completed, failed, cancelled
    installation_progress: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=0)  # 0-100
    installation_logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Streaming logs
    installation_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    installation_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    installation_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Error message if failed

    # Uninstall tracking
    uninstall_logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Uninstall logs
    uninstall_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    uninstall_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    uninstall_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Error message if uninstall failed

    # HTTPRoute tracking
    httproute_hostname: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # Hostname from HTTPRoute (for UI access)
    ui_httproute_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # K8s HTTPRoute metadata.name chosen at install for sidebar iframe

    # Effective variables from the last successful install/upgrade, so later installs/upgrades
    # (e.g. Reinstall, Edit Config) default to what's already deployed instead of catalog defaults.
    install_variables_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class InferenceDeployment(Base):
    __tablename__ = "inference_deployments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    model_name: Mapped[str] = mapped_column(String, nullable=False)          # remote model id or local model path
    model_source: Mapped[str] = mapped_column(String, nullable=False, default="remote")
    target_node: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    local_model_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    hf_repo_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # HuggingFace repo id for per-PVC cluster models
    model_pvc_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # Optional explicit PVC name
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="inference")
    replicas: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    gpu_resource: Mapped[str] = mapped_column(String, nullable=False, default="nvidia.com/gpu")  # K8s resource name (e.g. nvidia.com/gpu, nvidia.com/mig-1g.5gb)
    gpu_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # How many of the gpu_resource to request
    cpu_request: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="2")
    cpu_limit: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="10")
    memory_request: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="6Gi")
    memory_limit: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="20Gi")
    storage_size: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="50Gi")
    request_auth_token: Mapped[Optional[str]] = mapped_column(String, nullable=True)     # Request auth for direct and gateway calls
    add_to_gateway: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    context_window: Mapped[int] = mapped_column(Integer, nullable=False, default=8192)
    extra_args: Mapped[Optional[str]] = mapped_column(String, nullable=True)             # Extra vLLM serve arguments
    env_vars: Mapped[Optional[str]] = mapped_column(String, nullable=True)                # Extra container env vars, one KEY=VALUE per line
    vllm_image: Mapped[str] = mapped_column(String, nullable=False, default="vllm/vllm-openai:latest")
    inference_runtime: Mapped[str] = mapped_column(String, nullable=False, default="vllm")  # vllm | llama_cpp
    inject_llama_context: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    inject_llama_n_gpu_layers: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    n_gpu_layers: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    inject_max_model_len: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # vLLM --max-model-len
    container_port: Mapped[int] = mapped_column(Integer, nullable=False, default=8000)
    service_port: Mapped[int] = mapped_column(Integer, nullable=False, default=8000)
    deployment_profile: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gpu_pinning_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    gpu_device_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    gpu_device_uuid: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    cdi_device: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    runtime_class_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    # State tracking
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending, deploying, running, failed, deleting
    deployment_logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_endpoint: Mapped[Optional[str]] = mapped_column(String, nullable=True)           # ClusterIP service endpoint
    external_endpoint: Mapped[Optional[str]] = mapped_column(String, nullable=True)      # HTTPRoute hostname
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class InferencePerformanceIssue(Base):
    """A detected serving-performance incident for a model (not full metric history)."""

    __tablename__ = "inference_performance_issues"
    __table_args__ = (
        Index("ix_inf_perf_ns_name_ended", "namespace", "name", "ended_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    namespace: Mapped[str] = mapped_column(String, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    summary: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    acknowledge_note: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class InferenceMetricSample(Base):
    """One fleet-merged serving scrape, kept so the monitoring card can chart history."""

    __tablename__ = "inference_metric_samples"
    __table_args__ = (
        Index("ix_inf_metric_ns_name_sampled", "namespace", "name", "sampled_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sampled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    namespace: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    generation_tps: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    prompt_tps: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    gpu_cache_usage_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ttft_p95_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    success_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    requests_waiting: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    gpu_memory_used_mib: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    requests_finished_total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    requests_aborted_total: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class ModelImportOperation(Base):
    """Durable gallery import / extract job, independent of the Kubernetes Job TTL."""

    __tablename__ = "model_import_operations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    job_name: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="inference")
    target_node: Mapped[str] = mapped_column(String, nullable=False)
    gallery_model_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    filename: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Ephemeral S3 object for gallery-via-S3 imports (API deletes after Job success).
    bucket: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    object_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    phase: Mapped[str] = mapped_column(String, nullable=False, default="queued")
    # 0-100 while extracting (from WEAVERAI_PROGRESS job logs); null otherwise.
    progress_percent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="queued", index=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class InferenceMonitoringSettings(Base):
    """Singleton-ish row for serving alert rules. `rules_json` holds
    `{rules: {key: {enabled, threshold}}, email, subscriptions}` -- the
    catalog (labels, defaults, bounds) lives in
    inference_monitoring_service.py. Legacy blobs that are a flat
    `{key: {enabled, threshold}}` map still load."""

    __tablename__ = "inference_monitoring_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    rules_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class GPUOperatorConfig(Base):
    __tablename__ = "gpu_operator_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    mig_manager_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    mig_strategy: Mapped[str] = mapped_column(String, nullable=False, default="single")  # single | mixed
    per_node_overrides_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class BackupStorageTarget(Base):
    """A Velero BackupStorageLocation target (Garage in-cluster or external S3)."""
    __tablename__ = "backup_storage_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    type: Mapped[str] = mapped_column(String, nullable=False, default="garage")  # garage | external_s3
    endpoint: Mapped[str] = mapped_column(String, nullable=False)                # s3Url
    bucket: Mapped[str] = mapped_column(String, nullable=False)
    region: Mapped[str] = mapped_column(String, nullable=False, default="us-east-1")
    access_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)               # plaintext (existing convention)
    secret_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppBackup(Base):
    """A single backup of a stateful app, database, or inference deployment."""
    __tablename__ = "app_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    label_selector: Mapped[Optional[str]] = mapped_column(String, nullable=True)           # app.kubernetes.io/instance=<release>
    velero_backup_name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    mode: Mapped[str] = mapped_column(String, nullable=False, default="fs")      # fs | csi
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)               # -> backup_storage_targets.id
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/partial/failed
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    schedule_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)             # -> backup_schedules.id (nullable)
    is_imported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BackupSchedule(Base):
    """A recurring Velero Schedule for an app."""
    __tablename__ = "backup_schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    label_selector: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    cron: Mapped[str] = mapped_column(String, nullable=False)                    # e.g. "0 2 * * *"
    mode: Mapped[str] = mapped_column(String, nullable=False, default="fs")      # fs | csi
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ttl: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="720h0m0s")  # Velero retention duration
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_run: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    velero_schedule_name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RestoreJob(Base):
    """A restore operation from an AppBackup."""
    __tablename__ = "restore_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_backup_name: Mapped[str] = mapped_column(String, nullable=False, index=True)  # velero backup name
    velero_restore_name: Mapped[Optional[str]] = mapped_column(String, nullable=True, unique=True, index=True)
    target_namespace: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    target_cluster_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)       # null = same cluster
    mode: Mapped[str] = mapped_column(String, nullable=False, default="in_place")  # in_place | imported | cross_cluster
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/partial/failed
    logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class DatabaseDump(Base):
    """A logical (engine-native) dump of a single database/app, stored in S3.

    Distinct from AppBackup (Velero volume snapshot): this is a portable
    pg_dump/RDB/snapshot/sqlite file the user can download, upload, and restore.
    """
    __tablename__ = "database_dumps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    db_name: Mapped[str] = mapped_column(String, nullable=False, index=True)     # installed component/app name
    method: Mapped[str] = mapped_column(String, nullable=False, default="db")    # db (engine) | native (app tool)
    engine: Mapped[str] = mapped_column(String, nullable=False)                  # postgres | redis | qdrant | sqlite
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)               # -> backup_storage_targets.id
    object_key: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)   # S3 key: dumps/<db>/<method>/<ts>.<ext>
    ext: Mapped[Optional[str]] = mapped_column(String, nullable=True)                      # sql.gz | rdb.gz | snapshot.gz | sqlite.gz
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/failed
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_imported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DatabaseDumpRestore(Base):
    """A restore operation that loads a DatabaseDump back into a database."""
    __tablename__ = "database_dump_restores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    dump_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)     # -> database_dumps.id (null for upload)
    object_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)               # source S3 key (resolved at run)
    db_name: Mapped[str] = mapped_column(String, nullable=False, index=True)     # target database/app
    method: Mapped[str] = mapped_column(String, nullable=False, default="db")    # db (engine) | native (app tool)
    engine: Mapped[str] = mapped_column(String, nullable=False)
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/failed
    logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DumpConfigOverride(Base):
    """Admin-set overrides for how a dump target is *located* in the cluster.

    Every ``DumpDriver`` in ``db_dump_service.DRIVERS`` hardcodes how to find its
    workload (a label selector templated with the Helm release, a container, a
    SQLite path). Those defaults only hold for a stock install: a component
    installed with a customized ``RELEASE_NAME``, or adopted via
    ``component_claim_service`` (which never persists install variables), ends up
    with a selector that matches nothing — the "No pod found" failure. A row here
    pins whichever fields the defaults get wrong.

    NULL means "use the resolved default", so a row only ever states the
    differences. Kept in its own table rather than in
    ``InfrastructureComponent.install_variables_json`` because that blob is the
    install pipeline's namespace — it is merge-clobbered on every reinstall
    (``component_service.finalize_component_install_database``) and has no
    per-method granularity, while gitea/open-webui need different values for
    their "db" and "native" methods. Independent of the component row's
    lifecycle, so an override survives an uninstall/reinstall cycle.

    Applies to restores as well as dumps: both resolve through
    ``db_dump_service.resolve_dump_config``.
    """
    __tablename__ = "dump_config_overrides"
    __table_args__ = (
        UniqueConstraint("db_name", "method", name="uq_dump_override_target"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    db_name: Mapped[str] = mapped_column(String, nullable=False, index=True)      # catalog component name
    method: Mapped[str] = mapped_column(String, nullable=False, default="db")     # db (engine) | native (app tool)

    # --- where the workload lives ---
    release_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)    # templates selector + secret name
    namespace: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    label_selector: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # literal, NOT templated
    container: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    # --- engine specifics ---
    engine: Mapped[Optional[str]] = mapped_column(String, nullable=True)          # open-webui only: skips the live probe
    sqlite_db_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pg_host: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pg_port: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pg_dbname: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pg_user: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    pg_password_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Fernet, as RegistryCredential

    # --- credential source indirection (the keyless alternative to pg_password) ---
    secret_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    secret_keys_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)  # {"user": "username", ...}

    # --- audit ---
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AppConfigBackup(Base):
    """A backup of an app's Kubernetes configuration (ConfigMaps + Secrets),
    stored as a portable gzipped multi-doc YAML file in S3.

    Sibling of DatabaseDump (which backs up an app's *data*): this captures how
    an app is *configured* — its label-scoped ConfigMaps and Secrets — so a
    restore can bring the app back fully wired, not just full of data.
    """
    __tablename__ = "app_config_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_name: Mapped[str] = mapped_column(String, nullable=False, index=True)    # installed component/app name
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    label_selector: Mapped[Optional[str]] = mapped_column(String, nullable=True)           # app.kubernetes.io/instance=<release>
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)               # -> backup_storage_targets.id
    object_key: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)   # S3 key: configs/<app>/<ts>.yaml.gz
    ext: Mapped[Optional[str]] = mapped_column(String, nullable=True, default="yaml.gz")
    resource_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)          # ConfigMaps + Secrets captured
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/failed
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_imported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppConfigRestore(Base):
    """A restore operation that re-applies an AppConfigBackup's ConfigMaps and
    Secrets to the cluster (and rolls the app so it picks up the config)."""
    __tablename__ = "app_config_restores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    backup_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)   # -> app_config_backups.id (null for upload)
    object_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)               # source S3 key (resolved at run)
    app_name: Mapped[str] = mapped_column(String, nullable=False, index=True)    # target app
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    target_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending/running/completed/failed
    logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # admin | viewer | apppilot (apppilot is service-token-only; not assignable via UserCreate)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    role_id: Mapped[int] = mapped_column(Integer, ForeignKey("roles.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccessToken(Base):
    __tablename__ = "access_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Session(Base):
    """Server-side OIDC session — cookie holds only the opaque session ID."""
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_sub: Mapped[str] = mapped_column(String, nullable=False, index=True)
    username: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # OIDC email_verified claim at login.
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    role: Mapped[str] = mapped_column(String, nullable=False)
    access_token: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    access_token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ServiceToken(Base):
    __tablename__ = "service_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    token_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    role_id: Mapped[int] = mapped_column(Integer, ForeignKey("roles.id"), nullable=False)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    # The person the token acts for, recorded at creation from the real caller (Keycloak
    # username for SSO sessions). created_by_user_id can't serve: with Keycloak on it is
    # the first admin's row for every token. Tokens created before this have no owner,
    # and the MCP proxy forwards no identity for them.
    owner_username: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    owner_email: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SigningKey(Base):
    """Key pair the platform signs caller-identity assertions with (see identity_assertion.py).

    The public half is published at /api/auth/jwks.json so MCP servers can verify who is
    calling them through the MCP proxy.
    """
    __tablename__ = "signing_keys"

    kid: Mapped[str] = mapped_column(String, primary_key=True)
    private_key_pem: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class McpEntry(Base):
    __tablename__ = "mcp_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    version: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)          # http | stdio | custom-built | external
    transport: Mapped[str] = mapped_column(String, nullable=False)     # http | sse
    image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    command: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)          # list[str] for stdio
    upstream_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    upstream_secret_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    source_s3_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    manifest_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    published_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String, nullable=False, default="ready")  # ready|failed|building

    __table_args__ = (Index("ux_mcp_entry_name_version", "name", "version", unique=True),)


class McpInstall(Base):
    __tablename__ = "mcp_installs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    entry_name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)  # cluster-wide singleton
    version: Mapped[str] = mapped_column(String, nullable=False)
    namespace: Mapped[str] = mapped_column(String, nullable=False, default="mcps")
    service_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)        # null for external
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")  # pending|installing|ready|failed
    upgrade_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    introspect_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    installed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class McpTool(Base):
    __tablename__ = "mcp_tools"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    install_id: Mapped[int] = mapped_column(Integer, ForeignKey("mcp_installs.id", ondelete="CASCADE"), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    schema_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class McpAuditLog(Base):
    __tablename__ = "mcp_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    entry_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    caller: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tool: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    status_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillEntry(Base):
    """One published version of an Agent Skill.

    The unpacked bundle on the catalog filesystem
    (<catalog>/skills/<name>/<version>/) is the source of truth for content;
    this row is the queryable index plus provenance. Mirrors McpEntry.
    """

    __tablename__ = "skill_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)   # SKILL.md frontmatter `name`
    version: Mapped[str] = mapped_column(String, nullable=False)            # semver
    description: Mapped[str] = mapped_column(Text, nullable=False)          # frontmatter `description` (model-facing)
    frontmatter_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    overlay_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # validated weaverai.yaml
    tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)  # denormalised from overlay for filtering
    source_type: Mapped[str] = mapped_column(String, nullable=False, default="upload")  # upload|marketplace|seed
    source_repo_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    source_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    source_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # subdir inside the source repo
    bundle_sha256: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    published_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # username, or "system" for seeds
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String, nullable=False, default="ready")  # ready|disabled

    __table_args__ = (Index("ux_skill_entry_name_version", "name", "version", unique=True),)


class OwuiInstance(Base):
    """An Open WebUI deployment bridged to the skills catalog.

    Holds the outbound OWUI admin API key, the inbound `wpat_` token the pushed
    tool authenticates back with, and the sync state of that tool. Kept separate
    from InfrastructureComponent because the install pipeline owns that table.
    """

    __tablename__ = "owui_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)  # == InfrastructureComponent.name
    base_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # null = derive from the component row
    namespace: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Fernet, like RegistryCredential
    service_token_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("service_tokens.id"), nullable=True
    )
    tool_id: Mapped[str] = mapped_column(String, nullable=False, default="weaverai_skills")
    tool_source_sha256: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tool_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class N8nInstance(Base):
    """An n8n deployment the Platform Assistant can drive via n8n's REST API.

    One row, instance-wide (not per-user) -- same precedent as OwuiInstance /
    RegistryCredential. Unlike OwuiInstance, there is no bridge tool pushed
    into n8n: the assistant calls n8n's own `/api/v1/*` directly using an
    admin-pasted API key, which has no scoping/expiry and grants the full
    permissions of whichever n8n user created it.
    """

    __tablename__ = "n8n_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)  # == InfrastructureComponent.name
    base_url: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # null = derive from the component row
    namespace: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Fernet, like RegistryCredential
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillAttachment(Base):
    """Per-instance allowlist: a row here is what makes the pushed OWUI tool's
    list_skills() surface this skill. Attaching/detaching never redeploys OWUI.
    """

    __tablename__ = "skill_attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    instance_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("owui_instances.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    pinned_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # null = follow latest
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    attached_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    attached_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ux_skill_attach_instance_name", "instance_id", "skill_name", unique=True),)


class SkillSourceRepo(Base):
    """A git repo admins can browse for importable skills (the "marketplace")."""

    __tablename__ = "skill_source_repos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    repo_url: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    provider: Mapped[str] = mapped_column(String, nullable=False, default="github")  # github|gitea|generic
    ref: Mapped[str] = mapped_column(String, nullable=False, default="main")
    subdir: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    curated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # seeded; re-created on startup
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    added_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantConversation(Base):
    """One Platform Assistant chat thread, owned by a single admin user."""

    __tablename__ = "assistant_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())
    # Cooperative-cancellation flag: set by POST .../stop, checked at the agentic
    # loop's natural checkpoints (see assistant_service._check_and_clear_stop),
    # then cleared once observed. Not exposed in any response schema.
    stop_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class AssistantMessage(Base):
    """One message in an AssistantConversation — user, assistant, or tool role."""

    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("assistant_conversations.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String, nullable=False)  # user|assistant|tool
    content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # tool-call-only assistant messages may have none
    tool_calls_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON-encoded list of requested tool calls
    tool_call_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # set on role="tool" replies
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantAction(Base):
    """A tool call the model proposed, gated behind explicit human approval."""

    __tablename__ = "assistant_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    message_id: Mapped[int] = mapped_column(Integer, ForeignKey("assistant_messages.id"), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String, nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String, nullable=False, default="pending", index=True
    )  # pending|approved|rejected|executed|failed
    result_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    proposed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AssistantSettings(Base):
    """Singleton-ish admin config for the Platform Assistant (model, extra system prompt)."""

    __tablename__ = "assistant_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    model_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    system_prompt_extra: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    custom_api_base: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    custom_api_key_encrypted: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # Sparse {domain_key: bool} -- a domain key absent from this map means "use
    # the domain registry's default_enabled" (see assistant_tool_domains.py).
    # This is what gives free backward compatibility on upgrade: a brand-new
    # domain shows up with its registry default, no settings migration needed.
    tool_domain_overrides_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Flat {tool_name: bool} across all tool names (already globally unique) --
    # forces one tool on/off regardless of its domain's resolved state.
    tool_overrides_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Really just one more domain toggle (mcp_store), kept as its own column
    # only because it predates the domain-map design. Default False: unlike
    # every other domain (which defaults to enabled, matching today's
    # behavior), mcp_store_* tools are excluded today too -- so this asymmetry
    # is deliberate, not a bug (see assistant_tool_domains.py).
    mcp_store_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # Bumped by 1 on every mutation that can change catalog membership
    # (settings PUT touching domains/tools, skills-allowlist PUT, the
    # assistant_update_own_settings meta-tool). Pure cache-invalidation
    # counter for assistant_tools.get_catalog() -- correct across this app's
    # multiple uvicorn workers since each worker independently re-reads the row.
    catalog_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class PlatformSettings(Base):
    """Singleton-ish admin config for platform-wide defaults.

    `default_namespace` -- the Kubernetes namespace new installs/backups/dumps
    default to going forward. Changing it is forward-only: it never moves
    already-installed components, only what's used for new ones (see
    services/platform_settings_service.py).

    Gallery ephemeral S3 fields -- admin-supplied bucket/endpoint/keys for
    Model Gallery browser→S3→import Jobs. Bucket is created out-of-band;
    the platform never provisions it. Secret key is write-only in the API.

    Gallery import Job knobs -- optional overrides for the gallery S3 import
    Job (image, resources, TTL) plus an Advanced pod-template YAML overlay.

    Gallery ctr / vLLM check Job knobs -- optional overrides for the node Jobs
    that probe/tag the local vLLM runtime image (ctr image + GPU/CPU sources).
    """

    __tablename__ = "platform_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    default_namespace: Mapped[str] = mapped_column(String, nullable=False, default="platform")
    gallery_ephemeral_bucket: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ephemeral_endpoint: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ephemeral_public_endpoint: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ephemeral_region: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ephemeral_access_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ephemeral_secret_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_image_pull_policy: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_cpu_request: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_cpu_limit: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_memory_request: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_memory_limit: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_import_ttl_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    gallery_import_pod_template_yaml: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Optional full bash script for the gallery import container (empty → built-in).
    gallery_import_script: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # When true, Advanced YAML may set containers[].command/args; platform will not overwrite them.
    gallery_import_keep_overlay_command: Mapped[bool] = mapped_column(Boolean, default=False)
    gallery_ctr_image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_ctr_image_pull_policy: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_vllm_source_image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    gallery_vllm_cpu_source_image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # Feedback notification recipients, comma-separated (empty -> FEEDBACK_NOTIFY_TO env).
    feedback_notify_to: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class AssistantTask(Base):
    """A standing background task: re-fires `prompt` as a new user message
    into its own dedicated AssistantConversation every `interval_seconds`,
    independent of any open chat session, surviving worker restarts and safe
    across this backend's multi-uvicorn-worker deployment (no shared
    queue/pub-sub -- see `app/services/assistant_task_poller.py`'s atomic
    claim query, which is what makes concurrent workers safe here).

    `enabled` (user pause/resume) is deliberately separate from `claim_status`
    (the poller's own idle/running bookkeeping) so a paused task can never
    race the claim query. `service_token_encrypted` is a Fernet-encrypted
    `ServiceToken` plaintext (same mechanism as
    `AssistantSettings.custom_api_key_encrypted`) -- the poller decrypts it
    right before each run to get a bearer token for the unattended turn, since
    there's no live admin HTTP request to source one from.
    """

    __tablename__ = "assistant_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("assistant_conversations.id"), nullable=False, index=True
    )
    created_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    # Plain integer interval, deliberately not a cron string -- see
    # docs/backend or the plan this was built from: no cron-parsing dependency
    # exists anywhere in this repo, and "every N seconds" is all this needs.
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    # idle|running -- the poller's own atomic-claim bookkeeping, deliberately
    # separate from `enabled` above.
    claim_status: Mapped[str] = mapped_column(String, nullable=False, default="idle", index=True)
    claimed_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_status: Mapped[Optional[str]] = mapped_column(
        String, nullable=True
    )  # succeeded|failed|skipped_pending_approval
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    service_token_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("service_tokens.id"), nullable=True)
    service_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class AssistantSkillEnablement(Base):
    """A skill allowlisted for the Platform Assistant's own skills_* read tools.

    Mirrors SkillAttachment's shape ("allowlist a named catalog entry against
    some scope: one row per grant, plain string key, no FK, *_by/*_at audit
    columns") -- no FK to skill_entries.name for the same reason SkillAttachment
    doesn't FK either (SkillEntry is versioned per name, multiple rows share one).

    Starts empty on every deployment -- matches "skills_* fully excluded
    today," the opposite default from the tool-domain map above. This
    asymmetry (domains default to all-enabled; skills default to none) is
    deliberate: unifying the defaults would either break existing deployments
    or silently over-grant new installs.
    """

    __tablename__ = "assistant_skill_enablements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    skill_name: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    enabled_by: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppDeployEvent(Base):
    """Append-only provenance/history of install, upgrade, restart and uninstall actions per app.

    Created by ``create_all`` (new table, no ALTER guard needed). Written only through
    ``services/app_history_service.record_event``, which never raises into callers.
    """
    __tablename__ = "app_deploy_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # component|common-bs|gateway|database|custom
    action: Mapped[str] = mapped_column(String, nullable=False)  # install|upgrade|restart|uninstall
    actor: Mapped[str] = mapped_column(String, nullable=False, default="unknown")
    actor_role: Mapped[str] = mapped_column(String, nullable=False, default="unknown")
    via: Mapped[str] = mapped_column(String, nullable=False, default="unknown")  # ui|apppilot|assistant|mcp|unknown
    image_repo: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    image_tag: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    chart_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class Feedback(Base):
    """In-app feedback from signed-in users. Created by ``create_all``.

    ``username``/``role`` come from the token, never from the request body.
    """
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str] = mapped_column(String, nullable=False, index=True)
    role: Mapped[str] = mapped_column(String, nullable=False)
    reply_email: Mapped[str] = mapped_column(String, nullable=False)
    context: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON text
    status: Mapped[str] = mapped_column(String, nullable=False, default="new", index=True)
    email_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class SbomDocument(Base):
    """One SBOM per product (registry image, cluster workload image, or uploaded file) for the
    admin-only SBOM Security Center (`/api/sbom`). Raw SBOM JSON lives on disk under
    ``<data dir>/sbom/<id>.json``; the normalized component list and OSV findings are cached
    here as JSON text. Re-scanning the same (source, image_ref) replaces this row's content.
    Created by ``create_all``; the later ``secrets_*``/``secret_count`` columns are
    ALTER-guarded in ``database.init_db``."""

    __tablename__ = "sbom_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source: Mapped[str] = mapped_column(String, nullable=False, index=True)  # registry | cluster | upload
    product: Mapped[str] = mapped_column(String, nullable=False)
    version: Mapped[str] = mapped_column(String, nullable=False, default="")
    image_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    namespaces_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    format: Mapped[str] = mapped_column(String, nullable=False, default="cyclonedx")  # cyclonedx | spdx
    raw_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    components_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    findings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    component_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    critical_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    high_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    medium_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    low_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unknown_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fixable_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # pending | generating | analyzing | ready | error
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    analyzed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # Leaked-credential findings (see ``sbom_secrets``). Only masked previews + fingerprints
    # are stored, never the raw secret value. ALTER-guarded in ``database.init_db``.
    secrets_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    secret_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # excl. ignored
    secrets_status: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # null | ready | error
    secrets_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    secrets_scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class SbomSecretIgnore(Base):
    """An admin's decision to ignore one leaked-credential fingerprint (e.g. a test
    fixture) across every SBOM document. Created by ``create_all``."""

    __tablename__ = "sbom_secret_ignores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    ignored_by: Mapped[str] = mapped_column(String, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class SbomScanState(Base):
    """Single row (id=1) tracking the SBOM center's full vulnerability scan — the
    scheduled every-N-hours run and the admin's "Run now". Doubles as the cross-worker
    lock: a worker only runs a scan after an atomic UPDATE flips ``status`` to
    ``running`` (see ``sbom_scheduler.claim_run``). Created by ``create_all``."""

    __tablename__ = "sbom_scan_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="idle")  # idle | running
    trigger: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # scheduled | manual
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_result: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # completed | failed
    documents_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_vulnerabilities: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_secrets: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # ALTER-guarded
    new_k8s_findings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # ALTER-guarded
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


# --- Security Center: Kubernetes permissions & isolation ----------------------------
# (k8s_posture_service / k8s_netprobe_service; all created by ``create_all``)


class K8sPostureAcceptance(Base):
    """An admin's decision to accept one posture finding (by fingerprint) as an expected
    risk, e.g. the platform backend's own broad RBAC. Accepted findings are still
    listed but excluded from the summary counts."""

    __tablename__ = "k8s_posture_acceptances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    reason: Mapped[str] = mapped_column(String(300), nullable=False)
    accepted_by: Mapped[str] = mapped_column(String, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class K8sPostureSnapshot(Base):
    """A persisted posture result (``k8s_posture_service.snapshot``); the last 10 are kept
    so the full scan can report findings that are new since the previous one."""

    __tablename__ = "k8s_posture_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    findings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class K8sNetprobeRun(Base):
    """One manual connectivity test run (creates temporary namespaces; see
    ``k8s_netprobe_service``). The last 10 are kept."""

    __tablename__ = "k8s_netprobe_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="running")  # running | completed | failed
    include_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enforcement_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    started_by: Mapped[str] = mapped_column(String, nullable=False, default="")


class K8sNetprobeState(Base):
    """Single row (id=1): the cross-worker lock for the connectivity test. A worker only
    runs a test after an atomic conditional UPDATE flips ``status`` to ``running``
    (same idea as ``SbomScanState``); a stale heartbeat lets a crashed claim be retaken."""

    __tablename__ = "k8s_netprobe_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="idle")  # idle | running
    run_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
