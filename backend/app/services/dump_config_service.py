"""Dump-target configuration: diagnose, override CRUD, credential reveal.

``db_dump_service`` decides *where* a dump runs; this module makes that decision
inspectable and correctable. It exists because the resolution has several
invisible inputs — the driver registry's selector template, the component's
namespace, the ``RELEASE_NAME`` persisted by the install pipeline — and when any
of them is wrong the only symptom is "No pod found".

Two responsibilities:

* :func:`diagnose` — resolve a target, probe the cluster, and report what was
  found *and how each value was decided*. Degrades to the static half with no
  cluster connected rather than failing, since a config problem is exactly what
  you want to look at when the cluster is unreachable.
* override CRUD — persist admin corrections to any resolved field, validating
  the values that end up in a shell command or a label selector.

Imports ``db_dump_service`` one-directionally; the resolver queries the override
model directly so there is no cycle.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app import models, schemas
from app.services import backup_service, db_dump_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

# RFC1123-ish: k8s object names (namespace, release, container, secret).
_DNS_NAME = re.compile(r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")
# One `key=value` (or bare key) term of a label selector.
_SELECTOR_TERM = re.compile(
    r"^[A-Za-z0-9]([-A-Za-z0-9_./]*)?"
    r"(\s*(=|==|!=)\s*[A-Za-z0-9]([-A-Za-z0-9_.]*)?)?$"
)
# Characters that would break out of the single-quoted shell context these
# values are interpolated into (e.g. `gzip -c '<path>'`).
_SHELL_UNSAFE = ("'", '"', ";", "`", "$", "|", "&", "\n", "\r", "\\")

_VALID_ENGINES = ("postgres", "sqlite")

# Only open-webui resolves its engine dynamically, so only it can have one forced.
_ENGINE_OVERRIDABLE = ("open-webui",)


# ---------------------------------------------------------------------------
# Override CRUD
# ---------------------------------------------------------------------------

def get_override(db: Session, db_name: str,
                 method: str = "db") -> Optional[models.DumpConfigOverride]:
    return db_dump_service.get_override(db, db_name, method)


def list_overrides(db: Session) -> List[models.DumpConfigOverride]:
    return db.query(models.DumpConfigOverride).order_by(
        models.DumpConfigOverride.db_name, models.DumpConfigOverride.method).all()


def delete_override(db: Session, db_name: str, method: str = "db") -> bool:
    row = get_override(db, db_name, method)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def _clean(value: Optional[str]) -> Optional[str]:
    """Normalize a submitted value: blank means "use the default"."""
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def validate_override(db_name: str, method: str,
                      req: schemas.DumpConfigOverrideRequest) -> Dict[str, str]:
    """Per-field validation errors, keyed by field name (empty dict = valid).

    Collects *every* problem rather than failing on the first, so a form can mark
    all bad inputs at once.

    Deliberately does NOT reject a selector that matches no pods, or a namespace
    that doesn't exist: that is precisely the state an admin is trying to escape,
    and the cluster may be transiently unreachable. Those are reported as
    warnings on the returned diagnosis instead.
    """
    errors: Dict[str, str] = {}

    for field_name in ("namespace", "release_name", "container", "secret_name"):
        value = _clean(getattr(req, field_name))
        if value is None:
            continue
        if len(value) > 253 or not _DNS_NAME.match(value):
            errors[field_name] = (
                "must be a lowercase RFC1123 name (letters, digits, '-', '.')")

    selector = _clean(req.label_selector)
    if selector is not None:
        for term in selector.split(","):
            if not _SELECTOR_TERM.match(term.strip()):
                errors["label_selector"] = (
                    f"invalid selector term '{term.strip()}'; expected "
                    "comma-separated key=value pairs")
                break

    path = _clean(req.sqlite_db_path)
    if path is not None:
        if not path.startswith("/"):
            errors["sqlite_db_path"] = "must be an absolute path"
        elif any(ch in path for ch in _SHELL_UNSAFE):
            errors["sqlite_db_path"] = "must not contain shell metacharacters"

    for field_name in ("pg_host", "pg_dbname", "pg_user", "pg_password"):
        value = getattr(req, field_name)
        if value and any(ch in value for ch in ("'", "\n", "\r", "\\")):
            errors[field_name] = "must not contain quotes or newlines"

    port = _clean(req.pg_port)
    if port is not None:
        try:
            if not 1 <= int(port) <= 65535:
                raise ValueError
        except ValueError:
            errors["pg_port"] = "must be an integer between 1 and 65535"

    engine = _clean(req.engine)
    if engine is not None:
        if engine.lower() not in _VALID_ENGINES:
            errors["engine"] = f"must be one of: {', '.join(_VALID_ENGINES)}"
        elif db_name not in _ENGINE_OVERRIDABLE:
            errors["engine"] = (
                f"only applies to {', '.join(_ENGINE_OVERRIDABLE)} — other targets "
                "have a fixed engine")

    if req.pg_password:
        from app.services import registry_credentials_service
        if registry_credentials_service._fernet() is None:
            errors["pg_password"] = (
                "cannot store a password: REGISTRY_CREDENTIALS_FERNET_KEY is not "
                "set. Use secret_name + secret_keys to read the password from a "
                "Kubernetes secret instead.")

    return errors


def upsert_override(db: Session, db_name: str, method: str,
                    req: schemas.DumpConfigOverrideRequest,
                    *, updated_by: Optional[str] = None) -> models.DumpConfigOverride:
    """Create or fully replace a target's override.

    A full replace, not a merge: any field the request omits is cleared. That
    keeps PUT semantics honest and matches a UI that submits the whole form, so
    clearing one field means submitting it blank. The stored password is the one
    exception — it is write-only, so ``keep_pg_password`` preserves it.
    """
    row = get_override(db, db_name, method)
    if row is None:
        row = models.DumpConfigOverride(db_name=db_name, method=method)
        db.add(row)

    row.release_name = _clean(req.release_name)
    row.namespace = _clean(req.namespace)
    row.label_selector = _clean(req.label_selector)
    # container is meaningfully settable to "" (the pod's default container), so
    # it is the one field where blank is distinct from absent.
    row.container = req.container.strip() if req.container is not None else None
    row.engine = (_clean(req.engine) or "").lower() or None
    row.sqlite_db_path = _clean(req.sqlite_db_path)
    row.pg_host = _clean(req.pg_host)
    row.pg_port = _clean(req.pg_port)
    row.pg_dbname = _clean(req.pg_dbname)
    row.pg_user = _clean(req.pg_user)
    row.secret_name = _clean(req.secret_name)
    row.secret_keys_json = req.secret_keys or None
    row.notes = _clean(req.notes)
    row.updated_by = updated_by
    row.updated_at = datetime.now(timezone.utc)

    if req.pg_password:
        from app.services import registry_credentials_service
        row.pg_password_encrypted = registry_credentials_service.encrypt_secret(
            req.pg_password)
    elif not req.keep_pg_password:
        row.pg_password_encrypted = None

    db.commit()
    db.refresh(row)
    return row


def override_to_response(ov: Optional[models.DumpConfigOverride],
                         ) -> Optional[schemas.DumpConfigOverrideResponse]:
    if ov is None:
        return None
    return schemas.DumpConfigOverrideResponse(
        id=ov.id, db_name=ov.db_name, method=ov.method,
        release_name=ov.release_name, namespace=ov.namespace,
        label_selector=ov.label_selector, container=ov.container,
        engine=ov.engine, sqlite_db_path=ov.sqlite_db_path,
        pg_host=ov.pg_host, pg_port=ov.pg_port, pg_dbname=ov.pg_dbname,
        pg_user=ov.pg_user, pg_password_set=bool(ov.pg_password_encrypted),
        secret_name=ov.secret_name, secret_keys=dict(ov.secret_keys_json or {}),
        notes=ov.notes, updated_by=ov.updated_by,
        created_at=ov.created_at, updated_at=ov.updated_at,
    )


# ---------------------------------------------------------------------------
# Diagnose
# ---------------------------------------------------------------------------

def _field(cfg: db_dump_service.DumpConfig, name: str, value: Optional[str],
           default_value: Optional[str] = None) -> schemas.DumpConfigField:
    source = cfg.source_of(name)
    detail = None
    if source == db_dump_service.SRC_INSTALL_VARS:
        detail = "From the install variable RELEASE_NAME"
    elif source == db_dump_service.SRC_COMPONENT:
        detail = "From the component's installed namespace"
    elif source == db_dump_service.SRC_OVERRIDE:
        detail = "Set by an admin override"
    elif source == db_dump_service.SRC_PROBE:
        detail = "Read from the cluster"
    elif source == db_dump_service.SRC_FALLBACK:
        detail = "Default — nothing else specified a value"
    # Only report a default when it actually differs, so a client can treat
    # "there is a default to reset to" as a simple non-null check.
    if default_value is not None and default_value == value:
        default_value = None
    return schemas.DumpConfigField(
        value=value, source=source, default_value=default_value, detail=detail)


def _static_defaults(db: Session, db_name: str, method: str) -> Dict[str, Optional[str]]:
    """What the locator would resolve to with the override removed.

    Feeds ``DumpConfigField.default_value`` so the edit form can show the
    inherited value as a placeholder next to the override.
    """
    driver = db_dump_service.get_driver(db_name, method)
    if driver is None:
        return {}
    release, _src = db_dump_service.resolve_release_name_with_source(db, db_name)
    comp = (db.query(models.InfrastructureComponent)
            .filter(models.InfrastructureComponent.name == db_name).first())
    namespace = (comp.namespace if comp is not None and comp.namespace
                 else get_default_namespace(db))
    return {
        "release_name": release,
        "namespace": namespace,
        "label_selector": driver.pod_selector(release),
        "container": driver.container,
        "sqlite_db_path": getattr(driver, "db_path", None),
    }


def diagnose(db: Session, db_name: str, method: str = "db",
             api_url: str = "", token: str = "",
             probe: bool = True) -> schemas.DumpConfigDiagnosis:
    """Resolve a dump target and report whether it will work, and why.

    Never raises for cluster problems: with no cluster connected (or a probe that
    fails) the static half is still returned, with ``verdict`` and ``probe_error``
    saying so. A missing driver is the only 'not found' case, and the caller turns
    that into a 404.
    """
    cluster_connected = bool(api_url and token)
    v1 = None
    probe_error: Optional[str] = None
    if cluster_connected and probe:
        try:
            v1 = db_dump_service.core_v1(api_url, token)
        except Exception as exc:
            logger.warning("Could not build a cluster client for diagnose: %s", exc)
            probe_error = str(exc)

    cfg = db_dump_service.resolve_dump_config(
        db, db_name, method, v1, probe=v1 is not None,
        api_url=api_url, token=token)

    if cfg.verdict == db_dump_service.V_NOT_DUMPABLE:
        return schemas.DumpConfigDiagnosis(
            db_name=db_name, method=method,
            verdict=db_dump_service.V_NOT_DUMPABLE,
            cluster_connected=cluster_connected,
            errors=cfg.errors,
        )

    if not cluster_connected:
        cfg.verdict = db_dump_service.V_NO_CLUSTER
        probe_error = probe_error or "No cluster connected"
    elif not probe:
        probe_error = probe_error or "Probe skipped"

    defaults = _static_defaults(db, db_name, method)
    ov = get_override(db, db_name, method)
    driver = cfg.driver

    out = schemas.DumpConfigDiagnosis(
        db_name=db_name,
        method=method,
        verdict=cfg.verdict,
        cluster_connected=cluster_connected,
        probed=cfg.probed,
        probe_error=cfg.probe_error or probe_error,
        probed_at=datetime.now(timezone.utc) if cfg.probed else None,
        engine=cfg.engine,
        engine_source=cfg.engine_source,
        ext=cfg.ext,
        installed=cfg.installed,
        restart_after_restore=bool(driver.restart_after_restore) if driver else False,
        release_name=_field(cfg, "release_name", cfg.release,
                            defaults.get("release_name")),
        namespace=_field(cfg, "namespace", cfg.namespace, defaults.get("namespace")),
        label_selector=_field(cfg, "label_selector", cfg.selector,
                              defaults.get("label_selector")),
        container=_field(cfg, "container", cfg.container, defaults.get("container")),
        workload_selector=cfg.workload_selector,
        pod=cfg.pod,
        pod_namespace=cfg.pod_namespace,
        match_count=len(cfg.matched_pods),
        matched_pods=[schemas.DumpPodMatch(**p) for p in cfg.matched_pods],
        has_override=ov is not None,
        override=override_to_response(ov),
        overridden_fields=cfg.overridden_fields,
        warnings=cfg.warnings,
        errors=cfg.errors,
    )

    if cfg.engine == "sqlite":
        out.sqlite_db_path = _field(cfg, "sqlite_db_path", cfg.sqlite_db_path,
                                    defaults.get("sqlite_db_path"))
    elif cfg.engine == "postgres":
        out.postgres = schemas.DumpPostgresConfig(
            host=_field(cfg, "pg_host", cfg.pg.get("host")),
            port=_field(cfg, "pg_port", cfg.pg.get("port")),
            dbname=_field(cfg, "pg_dbname", cfg.pg.get("dbname")),
            user=_field(cfg, "pg_user", cfg.pg.get("user")),
        )

    if cfg.probed and driver is not None:
        out.credentials = schemas.DumpCredentialsInfo(
            secret_name=cfg.secret_probe.name,
            secret_found=cfg.secret_probe.found,
            keys_resolved=cfg.secret_probe.keys_resolved,
            keys_missing=cfg.secret_probe.keys_missing,
            from_app_env=isinstance(driver, db_dump_service.OpenWebuiPostgresDriver),
            password_present=bool(cfg.creds.get("password")),
            error=cfg.secret_probe.error,
        )
        commands = db_dump_service.dump_commands(cfg, redact=True)
        out.dump_command = commands["dump"]
        out.restore_command = commands["restore"]

    # The message is the text a dump would actually fail with — showing the same
    # string in the panel and in the failed dump row is the point.
    if cfg.verdict == db_dump_service.V_NO_POD and v1 is not None:
        hints = db_dump_service.collect_miss_hints(v1, cfg.namespace, api_url, token)
        out.message = db_dump_service.format_no_pod_error(cfg, hints)
        out.near_miss = schemas.DumpNearMiss(
            helm_releases=[schemas.DumpNearMissEntry(**e)
                           for e in hints.get("helm_releases", [])],
            instance_labels=[schemas.DumpNearMissEntry(**e)
                             for e in hints.get("instance_labels", [])],
            pod_count_in_namespace=next(
                (e["pod_count"] for e in hints.get("pod_count", [])), 0),
        )
    elif cfg.errors:
        out.message = "; ".join(cfg.errors)
    return out


def reveal(db: Session, db_name: str, method: str = "db",
           api_url: str = "", token: str = "") -> schemas.DumpConfigReveal:
    """Admin-only: the resolved credentials and unscrubbed commands."""
    v1 = None
    probe_error: Optional[str] = None
    if api_url and token:
        try:
            v1 = db_dump_service.core_v1(api_url, token)
        except Exception as exc:
            probe_error = str(exc)
    else:
        probe_error = "No cluster connected"

    cfg = db_dump_service.resolve_dump_config(
        db, db_name, method, v1, probe=v1 is not None,
        api_url=api_url, token=token)
    commands = db_dump_service.dump_commands(cfg, redact=False)
    ov = get_override(db, db_name, method)

    password = cfg.creds.get("password") or None
    if password is None and cfg.driver is not None:
        cfg_map = getattr(cfg.driver, "cfg", None)
        if isinstance(cfg_map, dict):
            password = cfg_map.get("password") or None

    if ov is not None and ov.pg_password_encrypted:
        source = "override"
    elif cfg.secret_probe.found and "password" in cfg.secret_probe.keys_resolved:
        source = "secret"
    elif isinstance(cfg.driver, db_dump_service.OpenWebuiPostgresDriver):
        source = "pod-env"
    elif password:
        source = "defaults"
    else:
        source = "none"

    return schemas.DumpConfigReveal(
        db_name=db_name, method=method,
        password=password, password_source=source,
        creds=dict(cfg.creds),
        dump_command=commands["dump"], restore_command=commands["restore"],
        probed=cfg.probed, probe_error=cfg.probe_error or probe_error,
    )
