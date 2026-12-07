from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
import logging

from app.config import settings

# SQLite database URL
DATABASE_URL = settings.database_url

def _pool_kwargs(url: str) -> dict:
    """Pool sizing for pooled backends; in-memory SQLite uses a different pool
    class that rejects these arguments."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database in (None, "", ":memory:"):
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout,
    }


engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    **_pool_kwargs(DATABASE_URL),
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

class Base(DeclarativeBase):
    pass


def get_db():
    """Dependency for getting database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Initialize database tables"""
    Base.metadata.create_all(bind=engine)

    # Seed roles/admin on first run.
    # This keeps auth usable without an external migration framework.
    try:
        from app.services.auth_service import seed_roles_and_admin

        db = SessionLocal()
        try:
            seed_roles_and_admin(db)
        finally:
            db.close()
    except Exception as e:
        logging.getLogger(__name__).warning("Auth seed roles/admin failed: %s", str(e))
        # Don't block startup if seeding fails in non-dev scenarios;
        # auth endpoints will simply be unavailable.
        pass
    
    # Add columns to infrastructure_components if they don't exist
    # This is a migration for existing databases
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    
    try:
        columns = [col['name'] for col in inspector.get_columns('infrastructure_components')]

        # Add namespace column if missing
        if 'namespace' not in columns:
            with engine.connect() as conn:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN namespace VARCHAR"))
                conn.commit()

        # Add wizard_completed column to clusters if missing
        try:
            cluster_columns = [col['name'] for col in inspector.get_columns('clusters')]
            if 'wizard_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN wizard_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'common_bs_bootstrap_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN common_bs_bootstrap_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'dev_mcp_bootstrap_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN dev_mcp_bootstrap_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'apps_bundle_version' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN apps_bundle_version VARCHAR"))
                    conn.commit()
            if 'apps_bundle_applied_at' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN apps_bundle_applied_at DATETIME"))
                    conn.commit()
            if 'default_image_registry' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN default_image_registry VARCHAR"))
                    conn.commit()
        except Exception:
            # Table might not exist yet, that's okay
            pass

        # Add installation tracking columns if missing
        with engine.connect() as conn:
            if 'installation_state' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_state VARCHAR"))
            if 'installation_progress' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_progress INTEGER DEFAULT 0"))
            if 'installation_logs' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_logs TEXT"))
            if 'installation_started_at' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_started_at DATETIME"))
            if 'installation_completed_at' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_completed_at DATETIME"))
            if 'installation_error' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN installation_error TEXT"))
            if 'uninstall_logs' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN uninstall_logs TEXT"))
            if 'uninstall_started_at' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN uninstall_started_at DATETIME"))
            if 'uninstall_completed_at' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN uninstall_completed_at DATETIME"))
            if 'uninstall_error' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN uninstall_error TEXT"))
            if 'httproute_hostname' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN httproute_hostname VARCHAR"))
            if 'ui_httproute_name' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN ui_httproute_name VARCHAR"))
            if 'install_variables_json' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN install_variables_json TEXT"))
            if 'credentials_url' not in columns:
                conn.execute(text("ALTER TABLE infrastructure_components ADD COLUMN credentials_url VARCHAR"))
            conn.commit()
    except Exception:
        # Table might not exist yet, or columns already exist - that's fine
        pass
    
    # Check and migrate clusters table
    try:
        if 'clusters' in inspector.get_table_names():
            cluster_columns = [col['name'] for col in inspector.get_columns('clusters')]
            if 'wizard_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN wizard_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'common_bs_bootstrap_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN common_bs_bootstrap_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'dev_mcp_bootstrap_completed' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN dev_mcp_bootstrap_completed BOOLEAN DEFAULT 0"))
                    conn.commit()
            if 'apps_bundle_version' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN apps_bundle_version VARCHAR"))
                    conn.commit()
            if 'apps_bundle_applied_at' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN apps_bundle_applied_at DATETIME"))
                    conn.commit()
            if 'default_image_registry' not in cluster_columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE clusters ADD COLUMN default_image_registry VARCHAR"))
                    conn.commit()
    except Exception as e:
        # Column might already exist - that's fine
        pass

    # Migrate inference_deployments table if it already exists
    try:
        if 'inference_deployments' in inspector.get_table_names():
            inf_columns = [col['name'] for col in inspector.get_columns('inference_deployments')]
            with engine.connect() as conn:
                # Add gpu_resource column (replaces old gpu_type)
                if 'gpu_resource' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN gpu_resource VARCHAR DEFAULT 'nvidia.com/gpu'"
                    ))
                if 'request_auth_token' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN request_auth_token VARCHAR"
                    ))
                if 'add_to_gateway' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN add_to_gateway BOOLEAN DEFAULT 0"
                    ))
                if 'context_window' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN context_window INTEGER DEFAULT 8192"
                    ))
                if 'model_source' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN model_source VARCHAR DEFAULT 'remote'"
                    ))
                if 'local_model_path' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN local_model_path VARCHAR"
                    ))
                if 'target_node' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN target_node VARCHAR"
                    ))
                if 'uploaded_archive_name' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN uploaded_archive_name VARCHAR"
                    ))
                if 'inference_runtime' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN inference_runtime VARCHAR DEFAULT 'vllm'"
                    ))
                if 'inject_llama_context' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN inject_llama_context BOOLEAN DEFAULT 0"
                    ))
                if 'inject_llama_n_gpu_layers' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN inject_llama_n_gpu_layers BOOLEAN DEFAULT 0"
                    ))
                if 'n_gpu_layers' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN n_gpu_layers INTEGER"
                    ))
                if 'container_port' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN container_port INTEGER DEFAULT 8000"
                    ))
                if 'service_port' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN service_port INTEGER DEFAULT 8000"
                    ))
                if 'inject_max_model_len' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN inject_max_model_len BOOLEAN DEFAULT 0"
                    ))
                if 'hf_repo_id' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN hf_repo_id VARCHAR"
                    ))
                if 'model_pvc_name' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN model_pvc_name VARCHAR"
                    ))
                if 'env_vars' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN env_vars VARCHAR"
                    ))
                if 'deployment_profile' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN deployment_profile VARCHAR"
                    ))
                if 'gpu_pinning_enabled' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN gpu_pinning_enabled BOOLEAN DEFAULT 0"
                    ))
                if 'gpu_device_index' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN gpu_device_index INTEGER"
                    ))
                if 'gpu_device_uuid' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN gpu_device_uuid VARCHAR"
                    ))
                if 'cdi_device' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN cdi_device VARCHAR"
                    ))
                if 'runtime_class_name' not in inf_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_deployments ADD COLUMN runtime_class_name VARCHAR"
                    ))
                conn.commit()
    except Exception as e:
        # Table might not exist yet or column already exists - that's fine
        pass

    try:
        if 'inference_performance_issues' in inspector.get_table_names():
            issue_columns = [col['name'] for col in inspector.get_columns('inference_performance_issues')]
            with engine.connect() as conn:
                if 'acknowledged_at' not in issue_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_performance_issues ADD COLUMN acknowledged_at DATETIME"
                    ))
                if 'acknowledged_by' not in issue_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_performance_issues ADD COLUMN acknowledged_by VARCHAR"
                    ))
                if 'acknowledge_note' not in issue_columns:
                    conn.execute(text(
                        "ALTER TABLE inference_performance_issues ADD COLUMN acknowledge_note VARCHAR"
                    ))
                conn.commit()
    except Exception:
        pass

    # Add `method` column to database dump/restore tables (db vs app-native).
    for _tbl in ('database_dumps', 'database_dump_restores'):
        try:
            if _tbl in inspector.get_table_names():
                _cols = [col['name'] for col in inspector.get_columns(_tbl)]
                if 'method' not in _cols:
                    with engine.connect() as conn:
                        conn.execute(text(
                            f"ALTER TABLE {_tbl} ADD COLUMN method VARCHAR DEFAULT 'db'"
                        ))
                        conn.commit()
        except Exception:
            # Table missing or column already exists - fine.
            pass

    # Add custom OpenAI-compatible endpoint columns to assistant_settings.
    try:
        if 'assistant_settings' in inspector.get_table_names():
            _assistant_cols = [col['name'] for col in inspector.get_columns('assistant_settings')]
            with engine.connect() as conn:
                if 'custom_api_base' not in _assistant_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN custom_api_base VARCHAR"))
                if 'custom_api_key_encrypted' not in _assistant_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN custom_api_key_encrypted VARCHAR"))
                conn.commit()
    except Exception:
        # Table might not exist yet, or columns already exist - that's fine.
        pass

    # Add capability-config columns to assistant_settings (tool domains, per-tool
    # overrides, mcp_store toggle, catalog cache-invalidation counter).
    try:
        if 'assistant_settings' in inspector.get_table_names():
            _assistant_cap_cols = [col['name'] for col in inspector.get_columns('assistant_settings')]
            with engine.connect() as conn:
                if 'tool_domain_overrides_json' not in _assistant_cap_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN tool_domain_overrides_json TEXT"))
                if 'tool_overrides_json' not in _assistant_cap_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN tool_overrides_json TEXT"))
                if 'mcp_store_enabled' not in _assistant_cap_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN mcp_store_enabled BOOLEAN DEFAULT 0"))
                if 'catalog_version' not in _assistant_cap_cols:
                    conn.execute(text("ALTER TABLE assistant_settings ADD COLUMN catalog_version INTEGER DEFAULT 0"))
                conn.commit()
    except Exception:
        # Table might not exist yet, or columns already exist - that's fine.
        pass

    try:
        if 'inference_metric_samples' in inspector.get_table_names():
            sample_cols = [col['name'] for col in inspector.get_columns('inference_metric_samples')]
            with engine.connect() as conn:
                if 'requests_finished_total' not in sample_cols:
                    conn.execute(text(
                        "ALTER TABLE inference_metric_samples ADD COLUMN requests_finished_total FLOAT"
                    ))
                if 'requests_aborted_total' not in sample_cols:
                    conn.execute(text(
                        "ALTER TABLE inference_metric_samples ADD COLUMN requests_aborted_total FLOAT"
                    ))
                conn.commit()
    except Exception:
        pass

    # Add the stop-request flag to assistant_conversations.
    try:
        if 'assistant_conversations' in inspector.get_table_names():
            _assistant_convo_cols = [col['name'] for col in inspector.get_columns('assistant_conversations')]
            with engine.connect() as conn:
                if 'stop_requested' not in _assistant_convo_cols:
                    conn.execute(text(
                        "ALTER TABLE assistant_conversations ADD COLUMN stop_requested BOOLEAN DEFAULT 0"
                    ))
                conn.commit()
    except Exception:
        # Table might not exist yet, or column already exists - that's fine.
        pass

    # Gallery import extract progress (0-100) + ephemeral S3 object refs.
    try:
        if 'model_import_operations' in inspector.get_table_names():
            _mio_cols = [col['name'] for col in inspector.get_columns('model_import_operations')]
            with engine.connect() as conn:
                if 'progress_percent' not in _mio_cols:
                    conn.execute(text(
                        "ALTER TABLE model_import_operations ADD COLUMN progress_percent INTEGER"
                    ))
                if 'bucket' not in _mio_cols:
                    conn.execute(text(
                        "ALTER TABLE model_import_operations ADD COLUMN bucket VARCHAR"
                    ))
                if 'object_key' not in _mio_cols:
                    conn.execute(text(
                        "ALTER TABLE model_import_operations ADD COLUMN object_key VARCHAR"
                    ))
                conn.commit()
    except Exception:
        pass

    # Model Gallery ephemeral S3 + import Job settings on platform_settings.
    try:
        if 'platform_settings' in inspector.get_table_names():
            _ps_cols = [col['name'] for col in inspector.get_columns('platform_settings')]
            with engine.connect() as conn:
                for col_name in (
                    'gallery_ephemeral_bucket',
                    'gallery_ephemeral_endpoint',
                    'gallery_ephemeral_public_endpoint',
                    'gallery_ephemeral_region',
                    'gallery_ephemeral_access_key',
                    'gallery_ephemeral_secret_key',
                    'gallery_import_image',
                    'gallery_import_image_pull_policy',
                    'gallery_import_cpu_request',
                    'gallery_import_cpu_limit',
                    'gallery_import_memory_request',
                    'gallery_import_memory_limit',
                ):
                    if col_name not in _ps_cols:
                        conn.execute(text(
                            f"ALTER TABLE platform_settings ADD COLUMN {col_name} VARCHAR"
                        ))
                if 'gallery_import_ttl_seconds' not in _ps_cols:
                    conn.execute(text(
                        "ALTER TABLE platform_settings ADD COLUMN gallery_import_ttl_seconds INTEGER"
                    ))
                if 'gallery_import_pod_template_yaml' not in _ps_cols:
                    conn.execute(text(
                        "ALTER TABLE platform_settings ADD COLUMN gallery_import_pod_template_yaml TEXT"
                    ))
                if 'gallery_import_script' not in _ps_cols:
                    conn.execute(text(
                        "ALTER TABLE platform_settings ADD COLUMN gallery_import_script TEXT"
                    ))
                if 'gallery_import_keep_overlay_command' not in _ps_cols:
                    conn.execute(text(
                        "ALTER TABLE platform_settings ADD COLUMN gallery_import_keep_overlay_command BOOLEAN DEFAULT 0"
                    ))
                for col_name in (
                    'gallery_ctr_image',
                    'gallery_ctr_image_pull_policy',
                    'gallery_vllm_source_image',
                    'gallery_vllm_cpu_source_image',
                ):
                    if col_name not in _ps_cols:
                        conn.execute(text(
                            f"ALTER TABLE platform_settings ADD COLUMN {col_name} VARCHAR"
                        ))
                if 'feedback_notify_to' not in _ps_cols:
                    conn.execute(text(
                        "ALTER TABLE platform_settings ADD COLUMN feedback_notify_to TEXT"
                    ))
                conn.commit()
    except Exception as e:
        logging.getLogger(__name__).warning(
            "platform_settings gallery column migrate failed: %s", str(e)
        )

    # service_tokens.owner_*: the person a token acts for (MCP proxy identity forwarding).
    try:
        _st_cols = [col['name'] for col in inspect(engine).get_columns('service_tokens')]
        with engine.connect() as conn:
            for col_name in ('owner_username', 'owner_email'):
                if col_name not in _st_cols:
                    conn.execute(text(f"ALTER TABLE service_tokens ADD COLUMN {col_name} VARCHAR"))
            conn.commit()
    except Exception as e:
        logging.getLogger(__name__).warning(
            "service_tokens owner column migrate failed: %s", str(e)
        )

    # sessions.email_verified: OIDC email_verified claim.
    try:
        _sess_cols = [col['name'] for col in inspect(engine).get_columns('sessions')]
        with engine.connect() as conn:
            if 'email_verified' not in _sess_cols:
                conn.execute(text("ALTER TABLE sessions ADD COLUMN email_verified BOOLEAN DEFAULT 0"))
            conn.commit()
    except Exception as e:
        logging.getLogger(__name__).warning(
            "sessions email_verified column migrate failed: %s", str(e)
        )

    # sbom_documents leaked-credential columns (SBOM Security Center secrets scan).
    try:
        _sbom_cols = [col['name'] for col in inspect(engine).get_columns('sbom_documents')]
        with engine.connect() as conn:
            if 'secrets_json' not in _sbom_cols:
                conn.execute(text("ALTER TABLE sbom_documents ADD COLUMN secrets_json TEXT NOT NULL DEFAULT '[]'"))
            if 'secret_count' not in _sbom_cols:
                conn.execute(text("ALTER TABLE sbom_documents ADD COLUMN secret_count INTEGER NOT NULL DEFAULT 0"))
            if 'secrets_status' not in _sbom_cols:
                conn.execute(text("ALTER TABLE sbom_documents ADD COLUMN secrets_status VARCHAR"))
            if 'secrets_error' not in _sbom_cols:
                conn.execute(text("ALTER TABLE sbom_documents ADD COLUMN secrets_error TEXT"))
            if 'secrets_scanned_at' not in _sbom_cols:
                conn.execute(text("ALTER TABLE sbom_documents ADD COLUMN secrets_scanned_at DATETIME"))
            conn.commit()
    except Exception as e:
        logging.getLogger(__name__).warning(
            "sbom_documents secrets column migrate failed: %s", str(e)
        )

    # sbom_scan_state.new_secrets: new leaked-credential fingerprints per full scan.
    try:
        _sss_cols = [col['name'] for col in inspect(engine).get_columns('sbom_scan_state')]
        if 'new_secrets' not in _sss_cols:
            with engine.connect() as conn:
                conn.execute(text("ALTER TABLE sbom_scan_state ADD COLUMN new_secrets INTEGER NOT NULL DEFAULT 0"))
                conn.commit()
        # new_k8s_findings: new Kubernetes posture findings per full scan.
        if 'new_k8s_findings' not in _sss_cols:
            with engine.connect() as conn:
                conn.execute(text("ALTER TABLE sbom_scan_state ADD COLUMN new_k8s_findings INTEGER NOT NULL DEFAULT 0"))
                conn.commit()
    except Exception as e:
        logging.getLogger(__name__).warning(
            "sbom_scan_state new_secrets column migrate failed: %s", str(e)
        )
