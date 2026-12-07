"""Logical database dump / restore service.

Complements the Velero volume-backup layer (``backup_service``) with
*application-consistent* dumps produced by each engine's native tooling
(``pg_dump``, Redis ``SAVE``, Qdrant snapshot, SQLite ``.dump``), executed
*inside* the database pod and stored as a portable file in the same S3 /
Garage target the Velero backups use.

Layers (mirrors ``backup_service``):
  * Engine driver registry — pure, declarative; easy to unit test.
  * Pod exec helpers — capture stdout / stream stdin via the kubernetes client
    (same ``stream(connect_get_namespaced_pod_exec, ...)`` pattern as
    ``gpu_operator_service``).
  * Storage — reuses ``backup_service.get_target`` / ``s3_client``; objects
    live under ``dumps/<db>/<timestamp>.<ext>``.
  * Orchestration — DB-backed background dump/restore runners.

Transport: dump bytes move over the (text) exec websocket base64-encoded
(``<dump cmd> | base64`` out, ``base64 -d | <restore cmd>`` in), so the same
code path works for SQL text, RDB, and snapshot blobs.
"""
from __future__ import annotations

import base64
import copy
import ipaddress
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import models
from app.services import backup_service, component_service
from app.services.platform_settings_service import get_default_namespace

logger = logging.getLogger(__name__)

# Background workers for dump/restore runs (single exec, run-to-completion).
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="dbdump")

# Standard helm release -> workload selector used by the catalog apps.
_OWUI_SELECTOR = "app.kubernetes.io/instance={release}"

# Open WebUI env vars that select its database engine (see detect_openwebui_config).
_OWUI_DB_ENV = (
    "DATABASE_URL", "DATABASE_ENGINE", "DATABASE_DRIVER", "DATABASE_TYPE",
    "DATABASE_HOST", "DATABASE_PORT", "DATABASE_NAME", "DATABASE_USER",
    "DATABASE_PASSWORD",
)

# Wall-clock ceiling for a single dump/restore exec. Without it a stalled exec
# leaves its worker thread (and the DB row) "running" forever — the startup
# reconcile only recovers those on restart, not while the process stays alive.
DUMP_EXEC_TIMEOUT = 600

# Where a resolved config field's effective value came from. Surfaced per-field
# so the UI (and an error message) can say *why* a dump is looking where it is.
SRC_DRIVER = "driver-default"      # the DRIVERS registry entry
SRC_COMPONENT = "component-row"    # InfrastructureComponent.namespace
SRC_INSTALL_VARS = "install-variables"  # install_variables_json["RELEASE_NAME"]
SRC_OVERRIDE = "override"          # a DumpConfigOverride row
SRC_PROBE = "live-probe"           # read from the cluster just now
SRC_FALLBACK = "fallback"          # nothing said otherwise; a constant default

# Overall health of a resolved config. Computed here rather than in the UI so
# there is exactly one implementation of "is this dump target usable".
V_RESOLVED = "resolved"
V_NO_POD = "no_pod"
V_AMBIGUOUS = "ambiguous"
V_NO_CLUSTER = "no_cluster"
V_NOT_DUMPABLE = "not_dumpable"
V_ERROR = "error"

REDACTED = "***REDACTED***"

# Command fragments that carry a credential regardless of whether we know its
# value. Scrubbed unconditionally; extend this list when a driver grows a new
# way of passing a secret on the command line.
_SECRET_PATTERNS = (
    re.compile(r"(PGPASSWORD=')[^']*(')"),
)

# Credential dict keys whose values must never be shown.
_SECRETISH = re.compile(r"pass|token|secret|key", re.IGNORECASE)


def _safe_format(template: str, release: str) -> str:
    """``template.format(release=...)`` that tolerates non-template literals.

    Driver selector templates contain ``{release}``, but an admin-supplied
    override is a *literal* selector that may legitimately contain braces. A
    stray ``{`` would otherwise raise mid-dump.
    """
    try:
        return template.format(release=release)
    except (KeyError, IndexError, ValueError):
        return template


# ---------------------------------------------------------------------------
# Engine drivers
# ---------------------------------------------------------------------------

@dataclass
class DumpDriver:
    """Declarative description of how to dump/restore one engine family.

    ``dump_cmd`` writes the dump to **stdout**; the runner pipes it through
    ``base64`` for transport. ``restore_cmd`` reads the (already base64-decoded)
    dump from **stdin**. Both run via ``sh -c`` inside ``container``.
    """
    engine: str
    container: str
    ext: str
    # k8s label selector to find the primary pod, given the helm/release name.
    selector_template: str = "app.kubernetes.io/instance={release}"
    # secret name template + keys to look up credentials (best-effort).
    secret_template: Optional[str] = None
    secret_keys: Dict[str, str] = field(default_factory=dict)
    # whether restore requires a pod restart afterwards (no live reload).
    restart_after_restore: bool = False
    # "db" = engine-level dump (pg_dump/RDB/snapshot/sqlite); "native" = the
    # app's own backup tool (n8n CLI, gitea dump, data-dir tar).
    method: str = "db"

    def pod_selector(self, release: str) -> str:
        return _safe_format(self.selector_template, release)

    def secret_name(self, release: str) -> Optional[str]:
        if not self.secret_template:
            return None
        return self.secret_template.format(release=release)

    def dump_cmd(self, creds: Dict[str, str]) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    def restore_cmd(self, creds: Dict[str, str]) -> str:  # pragma: no cover
        raise NotImplementedError


class PostgresDriver(DumpDriver):
    def __init__(self, **kw):
        super().__init__(
            engine="postgres", container=kw.pop("container", "database"),
            ext="dump", **kw,
        )

    def _conn(self, creds: Dict[str, str]) -> str:
        """Connection flags. ``host``/``port`` normally stay at the in-pod
        defaults (the dump execs inside the database pod), but a
        ``DumpConfigOverride`` can point them at an external server."""
        user = creds.get("user", "postgres")
        db = creds.get("dbname", "postgres")
        host = creds.get("host") or "127.0.0.1"
        port = (creds.get("port") or "").strip()
        # Emit -p only when set, so the common in-pod case keeps using the
        # server's own default port rather than hardcoding 5432.
        port_flag = f"-p '{port}' " if port else ""
        return f"-U '{user}' -h '{host}' {port_flag}-d '{db}'"

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        pw = creds.get("password", "")
        # -Fc = custom (already compressed) format; restorable with pg_restore.
        return f"PGPASSWORD='{pw}' pg_dump -Fc {self._conn(creds)}"

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        pw = creds.get("password", "")
        # reads the custom-format dump from stdin; --clean drops objects first.
        return (
            f"PGPASSWORD='{pw}' pg_restore --clean --if-exists --no-owner "
            f"{self._conn(creds)}"
        )


class SqliteDriver(DumpDriver):
    def __init__(self, db_path: str, **kw):
        self.db_path = db_path
        super().__init__(
            engine="sqlite", container=kw.pop("container", ""),
            ext="sqlite.gz", restart_after_restore=True, **kw,
        )

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        # A SQLite DB is a single file; gzip-copy it (no sqlite3 CLI needed —
        # most app images don't ship one). Point-in-time; app restarts on restore.
        return f"gzip -c '{self.db_path}'"

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        # Replace the file and drop any stale WAL/SHM so SQLite doesn't replay
        # an old write-ahead log over the restored database.
        return (
            f"gunzip > '{self.db_path}' && "
            f"rm -f '{self.db_path}-wal' '{self.db_path}-shm'"
        )


class RedisDriver(DumpDriver):
    def __init__(self, **kw):
        super().__init__(
            engine="redis", container=kw.pop("container", ""),
            ext="rdb", restart_after_restore=True, **kw,
        )

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        # Force an RDB save, then emit it. Point-in-time, not transactional.
        return "redis-cli SAVE >/dev/null && cat /data/dump.rdb"

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        # Replace the RDB; redis must be restarted to load it (restart_after).
        return "cat > /data/dump.rdb"


class QdrantDriver(DumpDriver):
    def __init__(self, **kw):
        super().__init__(
            engine="qdrant", container=kw.pop("container", ""),
            ext="snapshot", **kw,
        )

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        # Create a full-storage snapshot then stream the produced file out.
        # Qdrant writes snapshots under /qdrant/snapshots/<name>.
        return (
            "set -e; "
            "name=$(curl -sX POST localhost:6333/snapshots | "
            "sed -n 's/.*\"name\":\"\\([^\"]*\\)\".*/\\1/p'); "
            "cat /qdrant/snapshots/\"$name\""
        )

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        # Persist the uploaded snapshot then recover full storage from it.
        return (
            "set -e; cat > /qdrant/snapshots/_restore.snapshot; "
            "curl -sX POST localhost:6333/snapshots/recover "
            "-H 'Content-Type: application/json' "
            "-d '{\"location\":\"file:///qdrant/snapshots/_restore.snapshot\"}'"
        )


class OpenWebuiPostgresDriver(DumpDriver):
    """pg_dump/restore against the PostgreSQL an Open WebUI install uses.

    Unlike the registry drivers, credentials are *not* read from a conventional
    k8s secret — they come from open-webui's own ``DATABASE_URL`` /
    ``DATABASE_*`` env (parsed into ``cfg`` by ``detect_openwebui_config``).
    ``host`` is the pg_dump target: ``127.0.0.1`` when dumping from inside the
    postgres pod (the normal path), or the real host when falling back to the
    app container.
    """
    def __init__(self, *, cfg: Dict[str, str], host: str = "127.0.0.1",
                 container: str = "", selector_template: str = _OWUI_SELECTOR):
        self.cfg = dict(cfg)
        self.host = host
        super().__init__(
            engine="postgres", container=container, ext="dump",
            selector_template=selector_template,
            restart_after_restore=False,
        )

    def _conn(self) -> str:
        c = self.cfg
        return (
            f"-U '{c.get('user', 'postgres')}' "
            f"-h '{self.host}' -p '{c.get('port', '5432')}' "
            f"-d '{c.get('dbname', 'postgres')}'"
        )

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        return f"PGPASSWORD='{self.cfg.get('password', '')}' pg_dump -Fc {self._conn()}"

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        return (
            f"PGPASSWORD='{self.cfg.get('password', '')}' "
            f"pg_restore --clean --if-exists --no-owner {self._conn()}"
        )


class ExecDriver(DumpDriver):
    """App-native driver: runs the app's own backup tool in the *app* pod.

    Unlike the engine drivers, the dump/restore are fixed shell scripts (no
    credential templating) — ``dump_sh`` writes the backup to stdout, ``restore_sh``
    reads it (already base64-decoded) from stdin, both via the same transport.
    """
    def __init__(self, *, engine: str, ext: str, dump_sh: str, restore_sh: str,
                 container: str = "",
                 selector_template: str = "app.kubernetes.io/instance={release}",
                 restart_after_restore: bool = False):
        self._dump_sh = dump_sh
        self._restore_sh = restore_sh
        super().__init__(
            engine=engine, container=container, ext=ext,
            selector_template=selector_template,
            restart_after_restore=restart_after_restore, method="native",
        )

    def dump_cmd(self, creds: Dict[str, str]) -> str:
        return self._dump_sh

    def restore_cmd(self, creds: Dict[str, str]) -> str:
        return self._restore_sh


# --- app-native backup scripts -------------------------------------------------

# gitea: the native `gitea dump` captures repos + DB + config + attachments/LFS
# (the sqlite copy misses the on-disk repositories). Restore is scripted — gitea
# has no one-shot restore — using the gitea/gitea chart's standard layout.
_GITEA_DUMP = (
    "set -e; cd /tmp; "
    "gitea dump -c /data/gitea/conf/app.ini --type tar.gz --file - 2>/dev/null"
)
_GITEA_RESTORE = (
    "set -e; t=$(mktemp -d); cd \"$t\"; tar xzf -; "
    # repositories (gitea-repo.zip) -> repository ROOT
    "if [ -f gitea-repo.zip ]; then rm -rf /data/git/repositories; "
    "unzip -q gitea-repo.zip -d /data/git >/dev/null; fi; "
    # data dir (attachments, avatars, lfs, indexers)
    "[ -d data ] && cp -a data/. /data/gitea/ || true; "
    # config + sqlite DB (sqlite3 ships in the gitea image)
    "[ -f app.ini ] && cp app.ini /data/gitea/conf/app.ini || true; "
    "if [ -f gitea-db.sql ]; then rm -f /data/gitea.db; "
    "sqlite3 /data/gitea.db < gitea-db.sql; fi; "
    "echo 'gitea restore complete'"
)

# open-webui has no backup CLI; tar the data dir (webui.db + vector DB +
# uploads) — a complete backup, unlike the sqlite-only db method. Exclude
# ./cache: it's a regenerable model/embedding cache (the bulk of the dir, ~1GB)
# and tarring it OOM-kills the backend, which buffers the whole dump in RAM.
_OWUI_DUMP = "tar czf - -C /app/backend/data --exclude=./cache ."
_OWUI_RESTORE = "set -e; tar xzf - -C /app/backend/data; echo 'open-webui restore complete'"


# Catalog/app component name -> method ("db" | "native") -> driver.
DRIVERS: Dict[str, Dict[str, DumpDriver]] = {
    "percona-postgres": {"db": PostgresDriver(
        selector_template=(
            "postgres-operator.crunchydata.com/cluster={release},"
            "postgres-operator.crunchydata.com/role=master"
        ),
        secret_template="{release}-pguser-{release}",
        secret_keys={"user": "user", "password": "password", "dbname": "dbname"},
    )},
    "n8n": {
        "db": PostgresDriver(
            container="postgresql",
            selector_template=(
                "app.kubernetes.io/instance={release},"
                "app.kubernetes.io/name=postgresql"
            ),
            secret_template="{release}-postgresql",
            secret_keys={"password": "postgres-password"},
        ),
    },
    "redis": {"db": RedisDriver()},
    "qdrant": {"db": QdrantDriver()},
    "gitea": {
        "db": SqliteDriver(db_path="/data/gitea.db"),
        "native": ExecDriver(
            engine="gitea", ext="tar.gz", container="gitea",
            dump_sh=_GITEA_DUMP, restore_sh=_GITEA_RESTORE,
            restart_after_restore=True,
        ),
    },
    "open-webui": {
        "db": SqliteDriver(db_path="/app/backend/data/webui.db"),
        "native": ExecDriver(
            engine="filesystem", ext="tar.gz",
            dump_sh=_OWUI_DUMP, restore_sh=_OWUI_RESTORE,
            restart_after_restore=True,
        ),
    },
}

# postgres defaults when no secret/value is found.
_PG_DEFAULTS = {
    "percona-postgres": {"user": "my-db", "dbname": "my-db-pg-db"},
    "n8n": {"user": "postgres", "dbname": "n8n"},
}


def get_driver(name: str, method: str = "db") -> Optional[DumpDriver]:
    return DRIVERS.get(name, {}).get(method)


def detect_engine(name: str, method: str = "db") -> Optional[str]:
    drv = get_driver(name, method)
    return drv.engine if drv else None


# ---------------------------------------------------------------------------
# Resolved dump configuration
# ---------------------------------------------------------------------------

@dataclass
class SecretProbe:
    """Outcome of looking up a driver's credential secret."""
    name: Optional[str] = None
    found: bool = False
    keys_resolved: List[str] = field(default_factory=list)
    keys_missing: List[str] = field(default_factory=list)
    error: Optional[str] = None
    # Which live-discovery strategy (if any) supplied credentials, on top of
    # the static secret_template/secret_keys lookup above:
    # "crunchy-operator-secret" | "bitnami-pod-env" | None.
    auto_source: Optional[str] = None


@dataclass
class DumpConfig:
    """Everything needed to run (or explain) one dump, fully resolved.

    Produced by :func:`resolve_dump_config`, which is the single place these
    values are decided — the runners, the API diagnose endpoint and the error
    messages all read the same record, so what the UI shows is exactly what the
    dump will do.
    """
    db_name: str
    method: str
    engine: str
    ext: Optional[str] = None
    installed: bool = False
    # driver is already override-applied; excluded from repr (holds credentials)
    driver: Optional[DumpDriver] = field(default=None, repr=False)

    release: str = ""
    # Always overwritten by resolve_dump_config's namespace resolution
    # (component-row -> get_default_namespace(db) fallback -> override); the
    # "platform" literal here is only a pre-resolution placeholder.
    namespace: str = "platform"
    selector: str = ""            # exec-target selector, fully templated
    workload_selector: str = ""   # the *app* selector, for restart-after-restore
    container: str = ""

    pod: Optional[str] = None
    pod_namespace: Optional[str] = None   # may differ from `namespace`
    matched_pods: List[Dict[str, Any]] = field(default_factory=list)

    # credentials: `creds` carries the password and must never be serialized.
    creds: Dict[str, str] = field(default_factory=dict, repr=False)
    secret_probe: SecretProbe = field(default_factory=SecretProbe)

    sqlite_db_path: Optional[str] = None
    pg: Dict[str, str] = field(default_factory=dict)   # host/port/dbname/user only
    engine_source: str = "registry"

    provenance: Dict[str, str] = field(default_factory=dict)
    override_id: Optional[int] = None
    overridden_fields: List[str] = field(default_factory=list)
    verdict: str = V_RESOLVED
    probed: bool = False
    probe_error: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def source_of(self, name: str) -> str:
        return self.provenance.get(name, SRC_DRIVER)


# Override column -> the DumpConfig/driver concept it pins. Also the wire
# vocabulary: the same names are used in the schemas, the API and the UI, so a
# field can be traced from the DB column to the input box without renaming.
OVERRIDE_FIELDS = (
    "release_name", "namespace", "label_selector", "container", "engine",
    "sqlite_db_path", "pg_host", "pg_port", "pg_dbname", "pg_user",
    "pg_password", "secret_name", "secret_keys",
)


def get_override(db: Session, db_name: str,
                 method: str = "db") -> Optional[models.DumpConfigOverride]:
    """The admin-set override row for a target, if any."""
    return (
        db.query(models.DumpConfigOverride)
        .filter(models.DumpConfigOverride.db_name == db_name,
                models.DumpConfigOverride.method == method)
        .first()
    )


def override_password(ov: Optional[models.DumpConfigOverride]) -> Optional[str]:
    """Decrypt an override's stored postgres password (None when unset)."""
    if ov is None or not ov.pg_password_encrypted:
        return None
    from app.services import registry_credentials_service
    try:
        return registry_credentials_service.decrypt_secret(ov.pg_password_encrypted)
    except Exception as exc:
        logger.warning("Could not decrypt dump override password for %s: %s",
                       ov.db_name, exc)
        return None


def apply_override_to_driver(driver: DumpDriver,
                            ov: Optional[models.DumpConfigOverride]) -> DumpDriver:
    """Return a driver with the override's non-NULL fields applied.

    IMPORTANT: this must never mutate ``driver`` in place. ``DRIVERS`` holds
    module-level singletons shared by every request in the process, so an
    in-place write would leak one target's override into every later dump. The
    shallow copy is load-bearing (all driver attributes are str/dict, so a
    shallow copy is sufficient as long as dicts are *replaced*, not mutated).

    ``dataclasses.replace`` cannot be used here: it re-invokes ``__init__``, and
    ``SqliteDriver``/``ExecDriver``/``OpenWebuiPostgresDriver`` take
    constructor arguments that are not the dataclass field set.
    """
    if ov is None:
        return driver
    drv = copy.copy(driver)
    if ov.container is not None:
        drv.container = ov.container
    if ov.label_selector:
        # A literal selector, not a template — release interpolation is a no-op
        # thanks to _safe_format.
        drv.selector_template = ov.label_selector
    if ov.secret_name:
        drv.secret_template = ov.secret_name
    if ov.secret_keys_json:
        drv.secret_keys = {**drv.secret_keys, **ov.secret_keys_json}
    if ov.sqlite_db_path and isinstance(drv, SqliteDriver):
        drv.db_path = ov.sqlite_db_path
    if isinstance(drv, OpenWebuiPostgresDriver):
        pg = _override_pg(ov)
        if pg:
            drv.cfg = {**drv.cfg, **pg}
        if ov.pg_host:
            drv.host = ov.pg_host
    return drv


def _override_pg(ov: Optional[models.DumpConfigOverride]) -> Dict[str, str]:
    """The override's postgres connection fields, as a creds-shaped dict."""
    if ov is None:
        return {}
    out: Dict[str, str] = {}
    for col, key in (("pg_host", "host"), ("pg_port", "port"),
                     ("pg_dbname", "dbname"), ("pg_user", "user")):
        val = getattr(ov, col, None)
        if val:
            out[key] = val
    pw = override_password(ov)
    if pw is not None:
        out["password"] = pw
    return out


# ---------------------------------------------------------------------------
# Secret scrubbing
# ---------------------------------------------------------------------------

def secret_values(driver: Optional[DumpDriver],
                  creds: Mapping[str, str]) -> List[str]:
    """Credential values that must not appear in a command shown to a client.

    Reads both ``creds`` and the driver's own ``cfg`` — ``OpenWebuiPostgresDriver``
    interpolates ``self.cfg['password']``, which never appears in ``creds``.
    """
    out: List[str] = []
    sources: List[Mapping[str, Any]] = [creds]
    cfg = getattr(driver, "cfg", None)
    if isinstance(cfg, Mapping):
        sources.append(cfg)
    for src in sources:
        for key, val in src.items():
            if val and _SECRETISH.search(str(key)):
                out.append(str(val))
    return out


def scrub_command(cmd: Optional[str], values: Iterable[str]) -> Optional[str]:
    """Redact credentials from a dump/restore command string.

    Two passes: the known credential-bearing flag shapes are rewritten even when
    the value is unknown, then any actually-resolved secret value is replaced
    literally. Values shorter than 3 chars are skipped — replacing them would
    smear the marker over coincidental substrings — but pass 1 still covers them.
    A password identical to the username also redacts the username; acceptable.
    """
    if not cmd:
        return cmd
    out = cmd
    for pattern in _SECRET_PATTERNS:
        # Leave an empty value alone: there is nothing to hide, and showing
        # PGPASSWORD='' is a useful "no password resolved" signal.
        out = pattern.sub(
            lambda m: m.group(0) if m.group(0).endswith("''")
            else f"{m.group(1)}{REDACTED}{m.group(2)}",
            out,
        )
    for val in sorted({v for v in values if v and len(v) >= 3}, key=len, reverse=True):
        out = out.replace(val, REDACTED)
    return out


def list_dumpable(db: Session, api_url: str = "", token: str = "") -> List[Dict[str, Any]]:
    """Installed components/apps that have a dump driver — one row per method.

    Mostly static (no cluster calls) for components the DB already marks
    installed, so this stays cheap for the dump-target dropdown. For a
    component the DB does *not* mark installed, falls back to a live pod
    probe (bounded by ``len(DRIVERS)``, only paid when the fast path misses)
    before hiding it: a pipeline's bookkeeping can go stale — e.g. a later
    step fails after the app itself deployed fine — while the app keeps
    running, and the DB is never the source of truth for a moving cluster.
    Carries the resolved locator fields so a caller can show where each
    target points without a second request.
    """
    out: List[Dict[str, Any]] = []
    components = {c.name: c for c in db.query(models.InfrastructureComponent).all()}
    v1 = None
    for name, methods in DRIVERS.items():
        comp = components.get(name)
        if not comp:
            continue
        installed = (comp.status == "installed") or (comp.installation_state == "completed")
        if not installed:
            if not api_url or not token:
                continue
            if v1 is None:
                v1 = core_v1(api_url, token)
            probe_method = next(iter(methods))
            try:
                live = resolve_dump_config(db, name, probe_method, v1, probe=True)
            except Exception:
                logger.warning("Live dumpable-probe failed for %s", name, exc_info=True)
                continue
            if not live.pod:
                continue
        for method in methods:
            cfg = resolve_dump_config(db, name, method, probe=False)
            out.append({
                "db_name": name,
                "method": method,
                "engine": cfg.engine,
                "namespace": cfg.namespace,
                "label": f"{name} ({method})",
                "release_name": cfg.release,
                "label_selector": cfg.selector,
                "container": cfg.container,
                "sqlite_db_path": cfg.sqlite_db_path,
                "secret_name": cfg.secret_probe.name,
                "has_override": cfg.override_id is not None,
            })
    return out


def resolve_dump_config(db: Session, db_name: str, method: str = "db",
                        v1=None, *, probe: bool = True,
                        api_url: str = "", token: str = "") -> DumpConfig:
    """Resolve everything a dump for ``(db_name, method)`` depends on.

    This is the single place release / namespace / selector / container / data
    path / credentials are decided. Values are layered in order, each recording
    where it came from so the result explains itself:

      1. ``driver-default``    — the DRIVERS registry entry
      2. ``component-row``     — the component's installed namespace
      3. ``install-variables`` — RELEASE_NAME persisted by the install pipeline
      4. ``override``          — an admin-set DumpConfigOverride row
      5. ``live-probe``        — what the cluster actually has (only when ``v1``)

    Note the deliberate asymmetry at step 5: an override outranks the live probe
    for *configuration* (container, engine, connection), but the pod itself is
    always looked up live through the (possibly overridden) selector. Pod names
    are ephemeral, so an override can never name one — you fix the selector and
    the pod follows.
    """
    driver = get_driver(db_name, method)
    cfg = DumpConfig(db_name=db_name, method=method,
                     engine=driver.engine if driver else "")
    if not driver:
        cfg.verdict = V_NOT_DUMPABLE
        cfg.errors.append(f"No '{method}' dump driver for '{db_name}'")
        return cfg

    # 1. driver defaults
    cfg.ext = driver.ext
    cfg.container = driver.container
    cfg.sqlite_db_path = getattr(driver, "db_path", None)
    for name in ("release_name", "namespace", "label_selector", "container",
                 "engine", "sqlite_db_path"):
        cfg.provenance[name] = SRC_DRIVER

    # 2. the component row (namespace + whether it is installed at all)
    comp = (db.query(models.InfrastructureComponent)
            .filter(models.InfrastructureComponent.name == db_name).first())
    if comp is not None:
        cfg.installed = (comp.status == "installed") or (comp.installation_state == "completed")
    if comp is not None and comp.namespace:
        cfg.namespace = comp.namespace
        cfg.provenance["namespace"] = SRC_COMPONENT
    else:
        cfg.namespace = get_default_namespace(db)
        cfg.provenance["namespace"] = SRC_FALLBACK

    # 3. the release persisted by the install pipeline
    cfg.release, release_source = resolve_release_name_with_source(db, db_name)
    cfg.provenance["release_name"] = release_source

    # 4. the admin override
    ov = get_override(db, db_name, method)
    if ov is not None:
        cfg.override_id = ov.id
        if ov.release_name:
            cfg.release = ov.release_name
            cfg.provenance["release_name"] = SRC_OVERRIDE
        if ov.namespace:
            cfg.namespace = ov.namespace
            cfg.provenance["namespace"] = SRC_OVERRIDE
        if ov.container is not None:
            cfg.container = ov.container
            cfg.provenance["container"] = SRC_OVERRIDE
        if ov.sqlite_db_path:
            cfg.sqlite_db_path = ov.sqlite_db_path
            cfg.provenance["sqlite_db_path"] = SRC_OVERRIDE
        if ov.engine:
            cfg.engine = ov.engine
            cfg.engine_source = SRC_OVERRIDE
            cfg.provenance["engine"] = SRC_OVERRIDE
        cfg.overridden_fields = [
            f for f in OVERRIDE_FIELDS if _override_has(ov, f)
        ]

    driver = apply_override_to_driver(driver, ov)
    cfg.driver = driver
    cfg.selector = driver.pod_selector(cfg.release)
    cfg.workload_selector = cfg.selector
    if ov is not None and ov.label_selector:
        cfg.provenance["label_selector"] = SRC_OVERRIDE
    cfg.secret_probe = SecretProbe(name=driver.secret_name(cfg.release))

    # postgres connection, from the override alone until the probe runs
    pg = _override_pg(ov)
    if pg:
        cfg.pg = {k: v for k, v in pg.items() if k != "password"}
        for key in cfg.pg:
            cfg.provenance[f"pg_{key}"] = SRC_OVERRIDE

    if v1 is None or not probe:
        cfg.verdict = V_NO_CLUSTER if v1 is None else cfg.verdict
        if not cfg.installed:
            cfg.warnings.append(
                f"'{db_name}' is not recorded as installed; dumping it will fail "
                f"until it is installed or claimed.")
        return cfg

    # 5. the live cluster
    cfg.probed = True
    try:
        resolved, pod, container, pod_ns = resolve_driver_ex(
            db_name, method, v1, cfg.namespace, cfg.release, override=ov, db=db)
        if resolved is not None:
            cfg.driver = resolved
            # open-webui may have swapped sqlite -> postgres; report what will
            # actually run, not the registry entry.
            if resolved.engine != cfg.engine and cfg.provenance.get("engine") != SRC_OVERRIDE:
                cfg.engine = resolved.engine
                cfg.provenance["engine"] = SRC_PROBE
            cfg.ext = resolved.ext
            cfg.sqlite_db_path = getattr(resolved, "db_path", None)
            probe_cfg = getattr(resolved, "cfg", None)
            if isinstance(probe_cfg, dict):
                cfg.engine_source = str(probe_cfg.get("_source") or cfg.engine_source)
                for key in ("host", "port", "dbname", "user"):
                    if probe_cfg.get(key):
                        cfg.pg[key] = str(probe_cfg[key])
                        cfg.provenance.setdefault(f"pg_{key}", SRC_PROBE)
                if isinstance(resolved, OpenWebuiPostgresDriver):
                    cfg.pg["host"] = resolved.host
        if container:
            cfg.container = container
            cfg.provenance.setdefault("container", SRC_PROBE)
        cfg.pod = pod
        cfg.pod_namespace = pod_ns or cfg.namespace
        cfg.selector = (cfg.driver.pod_selector(cfg.release) if cfg.driver
                        else cfg.selector)
        cfg.matched_pods = describe_pods(v1, cfg.namespace, cfg.workload_selector)
        if cfg.pod_namespace != cfg.namespace and cfg.pod:
            cfg.matched_pods.extend(describe_pods(v1, cfg.pod_namespace, cfg.selector))
        if cfg.driver is not None:
            secret_pinned_by_override = bool(ov is not None and (ov.secret_name or ov.secret_keys_json))
            cfg.creds, cfg.secret_probe = read_credentials_verbose(
                v1, cfg.pod_namespace or cfg.namespace, cfg.driver, db_name,
                release=cfg.release, pod=cfg.pod, container=cfg.container,
                expected_dbname=pg.get("dbname") or _PG_DEFAULTS.get(db_name, {}).get("dbname"),
                secret_pinned_by_override=secret_pinned_by_override)
            if cfg.secret_probe.auto_source:
                for key in ("user", "dbname"):
                    if cfg.creds.get(key):
                        cfg.pg.setdefault(key, cfg.creds[key])
                        cfg.provenance.setdefault(f"pg_{key}", SRC_PROBE)
            if pg.get("password"):
                cfg.creds["password"] = pg["password"]
            cfg.creds.update({k: v for k, v in pg.items() if k != "password"})
    except ValueError as exc:
        # open-webui-on-postgres with no locatable database: a real, explained
        # failure — keep the resolved half and report it.
        cfg.errors.append(str(exc))
        cfg.verdict = V_ERROR
        return cfg
    except Exception as exc:
        logger.warning("Dump config probe failed for %s/%s: %s", db_name, method, exc)
        cfg.probe_error = str(exc)
        cfg.verdict = V_ERROR
        return cfg

    if cfg.pod:
        # The live probe found a running pod — the cluster, not a component
        # row a later pipeline step may have marked failed/uninstalled after
        # the app itself deployed fine, is the source of truth here (see
        # list_dumpable's identical rationale).
        cfg.installed = True

    if not cfg.pod:
        cfg.verdict = V_NO_POD
    elif len(cfg.matched_pods) > 1 and not any(
            p.get("phase") == "Running" for p in cfg.matched_pods):
        cfg.verdict = V_AMBIGUOUS
    else:
        cfg.verdict = V_RESOLVED
    if cfg.secret_probe.keys_missing:
        cfg.warnings.append(
            f"Secret '{cfg.secret_probe.name}' did not supply: "
            f"{', '.join(cfg.secret_probe.keys_missing)}.")
    if cfg.engine == "postgres" and not cfg.creds.get("password"):
        cfg.warnings.append("No password resolved for the postgres connection.")
    if not cfg.installed:
        cfg.warnings.append(f"'{db_name}' is not recorded as installed.")
    return cfg


def _override_has(ov: models.DumpConfigOverride, field_name: str) -> bool:
    """Whether ``field_name`` (a wire/override field name) is actually set."""
    if field_name == "pg_password":
        return bool(ov.pg_password_encrypted)
    if field_name == "secret_keys":
        return bool(ov.secret_keys_json)
    value = getattr(ov, field_name, None)
    return value is not None and value != ""


def dump_commands(cfg: DumpConfig, *, redact: bool = True) -> Dict[str, Optional[str]]:
    """The dump/restore shell commands for a resolved config.

    With ``redact`` (the default) credential values are replaced — these strings
    are shown in the UI, and both postgres drivers interpolate the password
    directly into the command line.
    """
    if cfg.driver is None:
        return {"dump": None, "restore": None}
    try:
        dump_cmd = cfg.driver.dump_cmd(cfg.creds)
        restore_cmd = cfg.driver.restore_cmd(cfg.creds)
    except Exception as exc:  # a driver that needs creds it never got
        logger.warning("Could not render dump command for %s: %s", cfg.db_name, exc)
        return {"dump": None, "restore": None}
    if not redact:
        return {"dump": dump_cmd, "restore": restore_cmd}
    values = secret_values(cfg.driver, cfg.creds)
    return {"dump": scrub_command(dump_cmd, values),
            "restore": scrub_command(restore_cmd, values)}


# ---------------------------------------------------------------------------
# Kubernetes helpers
# ---------------------------------------------------------------------------

def core_v1(api_url: str, token: str):
    from kubernetes import client
    return client.CoreV1Api(backup_service.build_api_client(api_url, token))


def describe_pods(v1, namespace: str, selector: str) -> List[Dict[str, Any]]:
    """Pods matching ``selector``, as plain dicts for the diagnose response."""
    pods = v1.list_namespaced_pod(namespace=namespace, label_selector=selector)
    out: List[Dict[str, Any]] = []
    for p in list(pods.items or []):
        statuses = list(getattr(p.status, "container_statuses", None) or [])
        out.append({
            "name": p.metadata.name,
            "phase": getattr(p.status, "phase", None) or "Unknown",
            "containers": [c.name for c in (p.spec.containers or [])],
            "node": getattr(p.spec, "node_name", None),
            "ready": all(getattr(s, "ready", False) for s in statuses) if statuses else None,
        })
    return out


def select_pod(matches: List[Dict[str, Any]]) -> Optional[str]:
    """Pick the exec target from a match list: a Running pod, else any match."""
    if not matches:
        return None
    for m in matches:
        if m.get("phase") == "Running":
            return str(m["name"])
    return str(matches[0]["name"])


def find_pod(v1, namespace: str, selector: str) -> Optional[str]:
    """Return the name of a Running pod matching ``selector`` (or any match)."""
    return select_pod(describe_pods(v1, namespace, selector))


def collect_miss_hints(v1, namespace: str, api_url: str = "",
                       token: str = "") -> Dict[str, List[Dict[str, Any]]]:
    """What *does* exist in ``namespace`` — the near misses for a failed selector.

    When a selector matches nothing, the useful question is "then what is here?".
    Returns the distinct ``app.kubernetes.io/instance`` label values and the Helm
    releases present, each with a pod count so a caller can rank candidates.
    Best-effort: any failure yields an empty list rather than masking the
    original problem.
    """
    hints: Dict[str, List[Dict[str, Any]]] = {
        "instance_labels": [], "helm_releases": [], "pod_count": [],
    }
    counts: Dict[str, int] = {}
    total = 0
    try:
        for p in (v1.list_namespaced_pod(namespace=namespace).items or []):
            total += 1
            value = (p.metadata.labels or {}).get("app.kubernetes.io/instance")
            if value:
                counts[value] = counts.get(value, 0) + 1
    except Exception as exc:
        logger.warning("Could not list pods for hints in %s: %s", namespace, exc)
    hints["instance_labels"] = [
        {"name": k, "pod_count": v}
        for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ][:30]
    hints["pod_count"] = [{"name": "__total__", "pod_count": total}]
    if api_url and token:
        try:
            from app.services import component_claim_service
            releases = component_claim_service._list_helm_releases(
                backup_service.build_api_client(api_url, token), namespace)
            hints["helm_releases"] = [
                {"name": r, "pod_count": counts.get(r, 0)} for r in sorted(releases)
            ][:30]
        except Exception as exc:
            logger.warning("Could not list helm releases in %s: %s", namespace, exc)
    return hints


def format_no_pod_error(cfg: "DumpConfig",
                        hints: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> str:
    """The "No pod found" message, naming every input that produced it.

    The old message said only the component name and namespace, which is exactly
    the information the reader already had. This names the resolved release *and
    where it came from*, the literal selector, whether an override is in play,
    and what else is in the namespace.
    """
    parts = [
        f"No pod found for '{cfg.db_name}' (method={cfg.method}): selector "
        f"'{cfg.selector}' matched 0 pods in namespace '{cfg.namespace}'.",
        f"Resolved release '{cfg.release}' (source: {cfg.source_of('release_name')}), "
        f"namespace source: {cfg.source_of('namespace')}, "
        + (f"override in effect for {', '.join(cfg.overridden_fields)}."
           if cfg.overridden_fields else "no override configured."),
    ]
    for key, label in (("helm_releases", "Helm releases present"),
                       ("instance_labels", "Instance labels present")):
        rows = (hints or {}).get(key) or []
        if rows:
            listed = ", ".join(f"{r['name']} ({r['pod_count']} pods)" for r in rows)
            parts.append(f"{label} in '{cfg.namespace}': {listed}.")
    parts.append(
        f"Fix with PUT /api/database-dumps/config/{cfg.db_name}?method={cfg.method} "
        f"(release_name / label_selector / namespace)."
    )
    return " ".join(parts)


_CRUNCHY_CLUSTER_LABEL = "postgres-operator.crunchydata.com/cluster"


def _discover_crunchy_pguser_secret(
    v1, namespace: str, cluster: str, expected_dbname: Optional[str] = None,
) -> Dict[str, str]:
    """Auto-discover Postgres creds for a Percona/Crunchy PG Operator cluster.

    The operator's own ``<cluster>-pguser-<user>`` Secrets carry generic
    labels (cluster + role=pguser) — no release-name string-guessing needed.
    When a shared cluster has multiple pguser Secrets, disambiguate by
    ``dbname``; refuse to guess (return {}) rather than risk picking the
    wrong user's credentials.
    """
    selector = f"{_CRUNCHY_CLUSTER_LABEL}={cluster},postgres-operator.crunchydata.com/role=pguser"
    try:
        secrets = v1.list_namespaced_secret(namespace=namespace, label_selector=selector).items or []
    except Exception as exc:
        logger.warning("Crunchy pguser secret lookup failed for cluster %s: %s", cluster, exc)
        return {}

    candidates = []
    for secret in secrets:
        data = secret.data or {}
        creds = {}
        for field_name, secret_key in (("user", "user"), ("password", "password"), ("dbname", "dbname")):
            raw = data.get(secret_key)
            if raw is not None:
                creds[field_name] = base64.b64decode(raw).decode("utf-8")
        if creds:
            candidates.append((secret.metadata.name, creds))

    if not candidates:
        return {}
    if len(candidates) == 1:
        return candidates[0][1]
    for name, creds in candidates:
        if expected_dbname and creds.get("dbname") == expected_dbname:
            return creds
    logger.warning(
        "Crunchy cluster %s has %d pguser secrets (%s) and none matches expected dbname %r — "
        "refusing to guess.",
        cluster, len(candidates), ", ".join(n for n, _ in candidates), expected_dbname,
    )
    return {}


def _discover_bitnami_pod_env(
    v1, pod_obj, pod: str, namespace: str, container: str,
) -> Dict[str, str]:
    """Auto-discover Postgres creds from a Bitnami-style postgres pod's own env.

    Direct ``POSTGRES_USER``/``POSTGRES_PASSWORD``/``POSTGRES_DATABASE`` vars
    (or their ``valueFrom`` secret refs) are read first via the generic
    :func:`read_pod_env`. Bitnami charts often deliver only the password via
    a ``POSTGRES_PASSWORD_FILE``-mounted secret volume rather than an env
    value — resolved here by ``cat``-ing that file inside the pod.
    """
    env = read_pod_env(v1, pod_obj, namespace)
    creds: Dict[str, str] = {}
    if env.get("POSTGRES_USER"):
        creds["user"] = env["POSTGRES_USER"]
    dbname = env.get("POSTGRES_DATABASE") or env.get("POSTGRES_DB")
    if dbname:
        creds["dbname"] = dbname
    if env.get("POSTGRES_PASSWORD"):
        creds["password"] = env["POSTGRES_PASSWORD"]

    if creds.get("user") and creds.get("dbname") and creds.get("password"):
        return creds

    try:
        out = _exec_stdout(
            v1, pod, namespace, container,
            "printenv POSTGRES_USER POSTGRES_PASSWORD POSTGRES_PASSWORD_FILE "
            "POSTGRES_DATABASE POSTGRES_DB 2>/dev/null",
        )
    except Exception as exc:
        logger.warning("Bitnami pod-env printenv probe failed for pod %s: %s", pod, exc)
        return creds

    probed: Dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            key, _, val = line.partition("=")
            probed[key] = val

    creds.setdefault("user", probed.get("POSTGRES_USER") or creds.get("user"))
    creds.setdefault("dbname", probed.get("POSTGRES_DATABASE") or probed.get("POSTGRES_DB") or creds.get("dbname"))
    if not creds.get("password"):
        if probed.get("POSTGRES_PASSWORD"):
            creds["password"] = probed["POSTGRES_PASSWORD"]
        elif probed.get("POSTGRES_PASSWORD_FILE"):
            try:
                pw = _exec_stdout(v1, pod, namespace, container, f"cat '{probed['POSTGRES_PASSWORD_FILE']}'")
                pw = pw.strip()
                if pw:
                    creds["password"] = pw
            except Exception as exc:
                logger.warning("Could not read Bitnami password file for pod %s: %s", pod, exc)

    return {k: v for k, v in creds.items() if v}


def _auto_discover_pg_creds(
    v1, pod: Optional[str], namespace: str, container: str,
    expected_dbname: Optional[str] = None,
) -> Tuple[Dict[str, str], Optional[str]]:
    """Live-discover real Postgres creds from the resolved pod, best-effort.

    Tries the Percona/Crunchy Operator's label-based Secret discovery first
    (when the pod carries that operator's cluster label), else a Bitnami-style
    pod-env probe. Never raises — returns ({}, None) on any failure so callers
    fall back to the existing static secret_template/_PG_DEFAULTS chain.
    """
    if not pod:
        return {}, None
    try:
        pod_obj = v1.read_namespaced_pod(name=pod, namespace=namespace)
    except Exception as exc:
        logger.warning("Auto-discover: could not read pod %s/%s: %s", namespace, pod, exc)
        return {}, None

    cluster = (pod_obj.metadata.labels or {}).get(_CRUNCHY_CLUSTER_LABEL)
    if cluster:
        creds = _discover_crunchy_pguser_secret(v1, namespace, cluster, expected_dbname)
        if creds:
            return creds, "crunchy-operator-secret"

    creds = _discover_bitnami_pod_env(v1, pod_obj, pod, namespace, container)
    if creds:
        return creds, "bitnami-pod-env"
    return {}, None


def read_credentials_verbose(
    v1, namespace: str, driver: DumpDriver, db_name: str,
    release: Optional[str] = None, *,
    pod: Optional[str] = None, container: str = "",
    expected_dbname: Optional[str] = None,
    secret_pinned_by_override: bool = False,
) -> Tuple[Dict[str, str], SecretProbe]:
    """:func:`read_credentials`, plus a report of what the secret lookup found.

    The report is what makes a credential problem visible: a missing secret or a
    key that didn't resolve used to be a ``logger.warning`` nobody sees, and the
    dump would fail later with a confusing engine-level auth error.

    When ``pod`` is given and ``driver`` is a plain :class:`PostgresDriver`
    (not overridden to pin a specific secret), live auto-discovery is tried
    on top of the static secret_template/_PG_DEFAULTS lookup below — see
    :func:`_auto_discover_pg_creds`. Auto-discovered values win, since they
    reflect the pod's actual, current credentials rather than a naming guess.
    """
    creds: Dict[str, str] = dict(_PG_DEFAULTS.get(db_name, {}))
    secret_name = driver.secret_name(release or db_name)
    probe = SecretProbe(name=secret_name)
    if secret_name and driver.secret_keys:
        try:
            secret = v1.read_namespaced_secret(name=secret_name, namespace=namespace)
            data = secret.data or {}
            probe.found = True
            for field_name, secret_key in driver.secret_keys.items():
                raw = data.get(secret_key)
                if raw is not None:
                    creds[field_name] = base64.b64decode(raw).decode("utf-8")
                    probe.keys_resolved.append(secret_key)
                else:
                    probe.keys_missing.append(secret_key)
        except Exception as exc:
            logger.warning("Could not read secret %s/%s: %s", namespace, secret_name, exc)
            probe.error = str(exc)
            probe.keys_missing = list(driver.secret_keys.values())

    if pod and isinstance(driver, PostgresDriver) and not secret_pinned_by_override:
        try:
            auto_creds, probe.auto_source = _auto_discover_pg_creds(
                v1, pod, namespace, container, expected_dbname=expected_dbname or creds.get("dbname"))
        except Exception as exc:
            logger.warning("Auto-discovery of postgres creds failed for %s: %s", db_name, exc)
            auto_creds = {}
        creds.update(auto_creds)

    return creds, probe


def read_credentials(v1, namespace: str, driver: DumpDriver, db_name: str,
                     release: Optional[str] = None) -> Dict[str, str]:
    """Best-effort read of engine credentials from the conventional k8s secret.

    ``db_name`` (the catalog component name) keys the ``_PG_DEFAULTS`` fallback;
    ``release`` (the actual Helm release, which may differ — see
    ``resolve_release_name``) templates the secret name.
    """
    return read_credentials_verbose(v1, namespace, driver, db_name, release)[0]


def resolve_release_name_with_source(db: Session, db_name: str) -> Tuple[str, str]:
    """:func:`resolve_release_name`, plus where the value came from."""
    variables = component_service.load_persisted_install_variables(db, db_name)
    release = (variables.get("RELEASE_NAME") or "").strip()
    if release:
        return release, SRC_INSTALL_VARS
    return db_name, SRC_FALLBACK


def resolve_release_name(db: Session, db_name: str) -> str:
    """Actual Helm release backing ``db_name``'s dump target.

    Every ``pod_selector``/``secret_name`` template assumes the release name;
    historically callers assumed ``release == db_name``, which only holds by
    coincidence (breaks e.g. for ``percona-postgres``, whose ``RELEASE_NAME``
    pipeline default is ``"my-db"``, or any component installed with a
    customized ``RELEASE_NAME``). Reads the effective install variables
    persisted on the component's last successful install/upgrade; falls back
    to ``db_name`` when none exist (component predates this, or was claimed
    via ``component_claim_service`` rather than installed through the
    pipeline). A ``DumpConfigOverride`` overrides both — see
    :func:`resolve_dump_config`.
    """
    return resolve_release_name_with_source(db, db_name)[0]


# ---------------------------------------------------------------------------
# open-webui dynamic engine resolution
# ---------------------------------------------------------------------------

def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _selector_str(labels: Dict[str, str]) -> str:
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def _primary_container(v1, pod: str, namespace: str) -> str:
    try:
        p = v1.read_namespaced_pod(name=pod, namespace=namespace)
        containers = p.spec.containers or []
        return containers[0].name if containers else ""
    except Exception:
        return ""


def read_pod_env(v1, pod, namespace: str) -> Dict[str, str]:
    """Read a pod's env vars: direct ``value`` plus ``valueFrom`` secrets/configmaps."""
    env: Dict[str, str] = {}
    if not pod.spec or not pod.spec.containers:
        return env
    for entry in (pod.spec.containers[0].env or []):
        name = entry.name
        if not name:
            continue
        if entry.value is not None:
            env[name] = entry.value
        elif entry.value_from is not None:
            if entry.value_from.secret_key_ref:
                ref = entry.value_from.secret_key_ref
                try:
                    secret = v1.read_namespaced_secret(name=ref.name, namespace=namespace)
                    raw = (secret.data or {}).get(ref.key or "")
                    if raw is not None:
                        env[name] = base64.b64decode(raw).decode("utf-8", "replace")
                except Exception as exc:
                    logger.warning("Could not read secret env %s: %s", ref.name, exc)
            elif entry.value_from.config_map_key_ref:
                ref = entry.value_from.config_map_key_ref
                try:
                    cm = v1.read_namespaced_config_map(name=ref.name, namespace=namespace)
                    val = (cm.data or {}).get(ref.key or "")
                    if val is not None:
                        env[name] = val
                except Exception as exc:
                    logger.warning("Could not read configmap env %s: %s", ref.name, exc)
    return env


def _parse_db_url(url: str) -> Optional[Dict[str, str]]:
    """Parse a postgres*:// DSN; None when the URL is not a postgres dialect."""
    try:
        parsed = make_url(url)
    except Exception:
        return None
    if not (parsed.drivername or "").lower().startswith("postgres"):
        return None
    return {
        "engine": "postgres",
        "host": parsed.host or "127.0.0.1",
        "port": str(parsed.port or 5432),
        "dbname": parsed.database or "postgres",
        "user": parsed.username or "postgres",
        "password": parsed.password or "",
    }


def detect_openwebui_config(v1, namespace: str, release: str,
                            selector: Optional[str] = None) -> Dict[str, str]:
    """Inspect open-webui's own env to pick its database engine.

    Mirrors the app's precedence: a full ``DATABASE_URL`` wins; otherwise the
    individual ``DATABASE_*`` vars; otherwise SQLite (the default). Env is read
    from the pod spec (direct + valueFrom) with a ``printenv`` fallback so
    ``envFrom`` references are also covered.

    ``selector`` overrides how the app pod is located (an override may pin it).
    The returned dict carries a ``_source`` key naming which of those rules
    decided the engine; strip it before handing ``cfg`` to a driver.
    """
    selector = selector or _safe_format(_OWUI_SELECTOR, release)
    pod = find_pod(v1, namespace, selector)
    if not pod:
        return {"engine": "sqlite", "_source": "no-pod"}
    try:
        pod_spec = v1.read_namespaced_pod(name=pod, namespace=namespace)
    except Exception:
        return {"engine": "sqlite", "_source": "no-pod"}
    env = read_pod_env(v1, pod_spec, namespace)
    if not any(k in env for k in _OWUI_DB_ENV):
        try:
            out = _exec_stdout(v1, pod, namespace, "",
                               "printenv " + " ".join(_OWUI_DB_ENV))
            for line in out.splitlines():
                if "=" in line:
                    key, _, val = line.partition("=")
                    env[key] = val
        except Exception as exc:
            logger.warning("printenv fallback for open-webui config failed: %s", exc)
    url = (env.get("DATABASE_URL") or "").strip()
    if url:
        parsed = _parse_db_url(url)
        if parsed:
            return {**parsed, "_source": "DATABASE_URL"}
        # explicit but non-postgres DSN
        return {"engine": "sqlite", "_source": "DATABASE_URL"}
    db_type = (env.get("DATABASE_ENGINE") or env.get("DATABASE_DRIVER")
               or env.get("DATABASE_TYPE") or "").lower()
    parts = {k: (env.get(k) or "").strip()
             for k in ("DATABASE_HOST", "DATABASE_PORT", "DATABASE_NAME",
                       "DATABASE_USER", "DATABASE_PASSWORD")}
    if "postgres" in db_type or any(parts.values()):
        return {
            "engine": "postgres",
            "host": parts["DATABASE_HOST"] or "127.0.0.1",
            "port": parts["DATABASE_PORT"] or "5432",
            "dbname": parts["DATABASE_NAME"] or "postgres",
            "user": parts["DATABASE_USER"] or "postgres",
            "password": parts["DATABASE_PASSWORD"] or "",
            "_source": "DATABASE_ENV",
        }
    return {"engine": "sqlite", "_source": "default-sqlite"}


def _pg_container(v1, pod: str, namespace: str) -> str:
    try:
        p = v1.read_namespaced_pod(name=pod, namespace=namespace)
        names = [c.name for c in (p.spec.containers or [])]
        for cand in ("postgres", "postgresql", "database"):
            if cand in names:
                return cand
        return names[0] if names else ""
    except Exception:
        return "postgres"


def _svc_name_from_host(host: str) -> str:
    """First dot-label of a (non-IP) hostname — the candidate Service name.
    Covers bare names and FQDNs (<name>.<ns>.svc.cluster.local) alike."""
    return host.rstrip(".").split(".", 1)[0]


def _candidate_namespaces(host: str, namespace: str, db: Optional[Session] = None) -> List[str]:
    """Namespace search order for the Endpoints-by-name lookup: an embedded
    FQDN namespace (<name>.<ns>.svc...) first, then the app's own namespace,
    then the admin-configured platform default namespace (or the literal
    "platform" when no `db` is reachable, e.g. direct unit-test calls) —
    deduplicated."""
    out: List[str] = []
    labels = host.rstrip(".").split(".")
    if len(labels) >= 3 and labels[2] == "svc":
        out.append(labels[1])
    fallback_ns = get_default_namespace(db) if db is not None else "platform"
    for ns in (namespace, fallback_ns):
        if ns not in out:
            out.append(ns)
    return out


def _pod_from_endpoints(v1, name: str, namespace: str, _hop: bool = False) -> Optional[Tuple[str, str]]:
    """Read Endpoints name/namespace; return (pod, pod_namespace) from the
    first Pod-kind targetRef in subsets[].addresses.

    If no address carries a Pod targetRef but one is a bare IP, follow it one
    hop as another Service's ClusterIP: the Percona/Crunchy Postgres
    Operator's Patroni-managed ``<cluster>-primary`` Endpoints is manually
    pointed at the ``<cluster>-ha`` Service's ClusterIP rather than carrying a
    direct Pod targetRef — that second, selector-less Service's own Endpoints
    (kept live by Patroni on failover) is what actually carries it. Bounded to
    one extra hop to avoid cycles.
    """
    try:
        ep = v1.read_namespaced_endpoints(name=name, namespace=namespace)
    except Exception:
        return None
    fallback_ip = None
    for subset in (ep.subsets or []):
        for addr in (subset.addresses or []):
            ref = getattr(addr, "target_ref", None)
            if ref and getattr(ref, "kind", None) == "Pod" and ref.name:
                return ref.name, (ref.namespace or namespace)
            if fallback_ip is None:
                fallback_ip = getattr(addr, "ip", None)
    if fallback_ip and not _hop:
        try:
            for svc in (v1.list_namespaced_service(namespace=namespace).items or []):
                if (getattr(svc.spec, "cluster_ip", None) or "") != fallback_ip:
                    continue
                svc_name = getattr(getattr(svc, "metadata", None), "name", None)
                if not svc_name or svc_name == name:
                    continue
                found = _pod_from_endpoints(v1, svc_name, namespace, _hop=True)
                if found:
                    return found
        except Exception:
            pass
    return None


def _resolve_via_service_endpoints(
    v1, host: str, namespace: str, db: Optional[Session] = None
) -> Optional[Tuple[str, str, str]]:
    """Primary strategy: treat host's first label as a Service name, read its
    Endpoints directly. No in-pod DNS/exec involved; works for selector-based
    Services and headless/selector-less ones (e.g. Percona/Crunchy PG
    Operator's Patroni-managed <cluster>-primary Service) alike."""
    svc_name = _svc_name_from_host(host)
    if not svc_name:
        return None
    for ns in _candidate_namespaces(host, namespace, db=db):
        found = _pod_from_endpoints(v1, svc_name, ns)
        if found:
            pod, pod_ns = found
            return pod, pod_ns, _pg_container(v1, pod, pod_ns)
    return None


def resolve_postgres_pod(v1, app_pod: str, namespace: str,
                         cfg: Dict[str, str], db: Optional[Session] = None) -> Optional[Tuple[str, str, str]]:
    """Locate the pod backing the DATABASE_URL host — any in-cluster postgres.

    Two-strategy, topology-agnostic resolution:
      1. Endpoints-by-name (primary): treat the host's first DNS label as a
         Service name and read that Service's Endpoints directly — no in-pod
         DNS/exec involved. Works for ordinary selector-based Services and
         for headless/selector-less ones (e.g. the Percona/Crunchy Postgres
         Operator's Patroni-managed ``<cluster>-primary`` Service). Skipped
         when the host is already an IP literal.
      2. getent + IP-match (fallback): resolve the host to an IP (via
         ``getent`` in the app pod, unless already an IP), then match that IP
         against a Service ClusterIP (via its selector) or a raw pod IP.
         Covers hosts that aren't Service names (e.g. per-pod StatefulSet DNS)
         or any case strategy 1 can't resolve.

    Returns (pod, namespace, container) or None.
    """
    host = (cfg.get("host") or "127.0.0.1").strip()
    if not _is_ip(host):
        located = _resolve_via_service_endpoints(v1, host, namespace, db=db)
        if located:
            return located
    ip = host if _is_ip(host) else None
    if ip is None:
        try:
            out = _exec_stdout(v1, app_pod, namespace, "",
                               f"getent hosts '{host}' | head -1")
            first = (out.split() or [""])[0]
            if _is_ip(first):
                ip = first
        except Exception as exc:
            logger.warning("Could not resolve DB host %s: %s", host, exc)
    if ip is None:
        return None
    fallback_ns = get_default_namespace(db) if db is not None else "platform"
    for ns in (namespace, fallback_ns):
        try:
            for svc in (v1.list_namespaced_service(namespace=ns).items or []):
                if (svc.spec.cluster_ip or "") == ip:
                    selector = dict(svc.spec.selector or {})
                    if selector:
                        pod = find_pod(v1, ns, _selector_str(selector))
                        if pod:
                            return pod, ns, _pg_container(v1, pod, ns)
        except Exception as exc:
            logger.warning("Service lookup failed in %s: %s", ns, exc)
        try:
            for p in (v1.list_namespaced_pod(namespace=ns).items or []):
                if (p.status.pod_ip or "") == ip:
                    return p.metadata.name, ns, _pg_container(v1, p.metadata.name, ns)
        except Exception:
            pass
    return None


def _has_binary(v1, pod: str, namespace: str, binary: str, container: str = "") -> bool:
    try:
        out = _exec_stdout(v1, pod, namespace, container, f"command -v {binary}")
        return bool(out.strip())
    except Exception:
        return False


def resolve_driver_ex(
    db_name: str, method: str, v1, namespace: str,
    release: Optional[str] = None, *,
    override: Optional[models.DumpConfigOverride] = None,
    db: Optional[Session] = None,
) -> Tuple[Optional[DumpDriver], Optional[str], str, Optional[str]]:
    """:func:`resolve_driver`, additionally returning the pod's namespace.

    open-webui's postgres may live in a *different* namespace than the app (the
    DATABASE_URL host can point anywhere in the cluster). Callers must exec in
    the returned namespace, not the component's.
    """
    driver = get_driver(db_name, method)
    if not driver:
        return None, None, "", None
    driver = apply_override_to_driver(driver, override)
    release = release or db_name
    selector = driver.pod_selector(release)
    if db_name != "open-webui" or method != "db":
        pod = find_pod(v1, namespace, selector)
        return driver, pod, driver.container, namespace if pod else None

    # open-webui's "db" method picks its engine from the app's own env, unless an
    # override pins it (which also skips the probe entirely).
    forced = (getattr(override, "engine", None) or "").strip().lower()
    if forced:
        cfg: Dict[str, str] = {"engine": forced, "_source": SRC_OVERRIDE}
        cfg.update(_override_pg(override))
    else:
        cfg = detect_openwebui_config(v1, namespace, release, selector=selector)
        cfg.update(_override_pg(override))
    if cfg.get("engine") != "postgres":
        pod = find_pod(v1, namespace, selector)
        container = (override.container if override and override.container is not None
                     else (_primary_container(v1, pod, namespace) if pod else ""))
        return driver, pod, container, namespace if pod else None

    pg_cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    app_pod = find_pod(v1, namespace, selector)
    if app_pod:
        located = resolve_postgres_pod(v1, app_pod, namespace, pg_cfg, db=db)
        if located:
            pod, ns, container = located
            return (OpenWebuiPostgresDriver(cfg=pg_cfg, host="127.0.0.1", container=container),
                    pod, container, ns)
        if _has_binary(v1, app_pod, namespace, "pg_dump"):
            container = _primary_container(v1, app_pod, namespace)
            return (OpenWebuiPostgresDriver(cfg=pg_cfg, host=pg_cfg.get("host", "127.0.0.1")),
                    app_pod, container, namespace)
    raise ValueError(
        "open-webui is configured for PostgreSQL (host "
        f"'{pg_cfg.get('host', '?')}', database '{pg_cfg.get('dbname', '?')}') but no "
        f"postgres pod could be located to run pg_dump, and the app image ships no "
        f"pg_dump. Resolved release '{release}', selector '{selector}', namespace "
        f"'{namespace}'. Pin the database with PUT /api/database-dumps/config/"
        f"{db_name}?method={method} (pg_host / pg_port / pg_dbname / pg_user)."
    )


def resolve_driver(db_name: str, method: str, v1, namespace: str,
                   release: Optional[str] = None, *,
                   override: Optional[models.DumpConfigOverride] = None,
                   db: Optional[Session] = None,
                   ) -> Tuple[Optional[DumpDriver], Optional[str], str]:
    """Resolve the driver and exec target for a dump, probing the live cluster.

    Non-open-webui components keep their static registry driver. For
    open-webui the engine follows the pod's configured ``DATABASE_URL`` /
    ``DATABASE_*`` env: SQLite uses the registry driver unchanged; Postgres runs
    pg_dump inside the discovered postgres pod (or, as a fallback, in the app
    container when it ships pg_dump). Returns (driver, pod, container).

    Prefer :func:`resolve_dump_config`, which layers overrides and persisted
    install variables on top of this and reports how each value was decided.
    """
    driver, pod, container, _ns = resolve_driver_ex(
        db_name, method, v1, namespace, release, override=override, db=db)
    return driver, pod, container


def _exec_stdout(v1, pod: str, namespace: str, container: str, shell_cmd: str) -> str:
    """Run ``shell_cmd`` and return its raw stdout (no base64 transport)."""
    from kubernetes.stream import stream
    import time
    resp = stream(
        v1.connect_get_namespaced_pod_exec,
        pod, namespace,
        container=container or None,
        command=["sh", "-c", shell_cmd],
        stderr=True, stdin=False, stdout=True, tty=False,
        _preload_content=False,
    )
    out, err = [], []
    deadline = time.monotonic() + DUMP_EXEC_TIMEOUT
    while resp.is_open():
        if time.monotonic() > deadline:
            resp.close()
            raise RuntimeError(f"Exec timed out after {DUMP_EXEC_TIMEOUT}s")
        resp.update(timeout=5)
        if resp.peek_stdout():
            out.append(resp.read_stdout())
        if resp.peek_stderr():
            err.append(resp.read_stderr())
    resp.close()
    if not out and err:
        return "".join(err)[:2000]
    return "".join(out)


def _exec_capture(v1, pod: str, namespace: str, container: str, shell_cmd: str) -> bytes:
    """Run ``shell_cmd``; its stdout is base64'd for transport. Returns bytes."""
    from kubernetes.stream import stream

    command = ["sh", "-c", f"( {shell_cmd} ) | base64 -w0"]
    resp = stream(
        v1.connect_get_namespaced_pod_exec,
        pod, namespace,
        container=container or None,
        command=command,
        stderr=True, stdin=False, stdout=True, tty=False,
        _preload_content=False,
    )
    import time
    out, err = [], []
    deadline = time.monotonic() + DUMP_EXEC_TIMEOUT
    while resp.is_open():
        if time.monotonic() > deadline:
            resp.close()
            raise RuntimeError(f"Dump exec timed out after {DUMP_EXEC_TIMEOUT}s")
        resp.update(timeout=5)
        if resp.peek_stdout():
            out.append(resp.read_stdout())
        if resp.peek_stderr():
            err.append(resp.read_stderr())
    resp.close()
    b64 = "".join(out).strip()
    if not b64:
        raise RuntimeError(f"Dump produced no output. stderr: {''.join(err)[:2000]}")
    return base64.b64decode(b64)


def _exec_feed(v1, pod: str, namespace: str, container: str, shell_cmd: str, data: bytes) -> str:
    """Stream ``data`` (base64'd) into ``shell_cmd``'s stdin. Returns stderr+stdout.

    The kubernetes WSClient has no stdin half-close, so EOF is signalled by
    closing the websocket once all input has been written; the API server then
    delivers EOF to the remote process before tearing the connection down.
    """
    from kubernetes.stream import stream

    command = ["sh", "-c", f"base64 -d | ( {shell_cmd} )"]
    resp = stream(
        v1.connect_get_namespaced_pod_exec,
        pod, namespace,
        container=container or None,
        command=command,
        stderr=True, stdin=True, stdout=True, tty=False,
        _preload_content=False,
    )
    payload = base64.b64encode(data).decode("ascii")
    out, err = [], []
    chunk = 1 << 16

    def _drain():
        if resp.peek_stdout():
            out.append(resp.read_stdout())
        if resp.peek_stderr():
            err.append(resp.read_stderr())

    # Write the whole payload, draining any early output so buffers don't stall.
    import time
    deadline = time.monotonic() + DUMP_EXEC_TIMEOUT
    for idx in range(0, len(payload), chunk):
        if not resp.is_open():
            break
        if time.monotonic() > deadline:
            resp.close()
            raise RuntimeError(f"Restore exec timed out after {DUMP_EXEC_TIMEOUT}s")
        resp.update(timeout=1)
        _drain()
        resp.write_stdin(payload[idx:idx + chunk])
    # All input written -> close stdin (EOF) and collect remaining output.
    for _ in range(10):
        if not resp.is_open():
            break
        resp.update(timeout=1)
        _drain()
    resp.close()
    return ("".join(out) + "".join(err)).strip()


# ---------------------------------------------------------------------------
# Storage (reuse the Velero S3 target)
# ---------------------------------------------------------------------------

def dump_object_key(db_name: str, ext: str, method: str = "db") -> str:
    return f"dumps/{db_name}/{method}/{backup_service._timestamp_suffix()}.{ext}"


def upload_dump(target, key: str, data: bytes) -> int:
    import io
    s3 = backup_service.s3_client(target)
    s3.put_object(Bucket=target.bucket, Key=key, Body=io.BytesIO(data))
    return len(data)


def fetch_dump(target, key: str) -> bytes:
    s3 = backup_service.s3_client(target)
    return s3.get_object(Bucket=target.bucket, Key=key)["Body"].read()


def delete_dump_object(target, key: str) -> None:
    s3 = backup_service.s3_client(target)
    s3.delete_object(Bucket=target.bucket, Key=key)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _resolve_target(db: Session, target_id: Optional[int]):
    target = backup_service.get_target(db, target_id)
    if target is None:
        target = backup_service.ensure_default_garage_target(db)
    return backup_service.hydrate_target_credentials(db, target)


def create_dump_row(db: Session, db_name: str, method: str = "db",
                    target_id: Optional[int] = None,
                    api_url: str = "", token: str = "") -> models.DatabaseDump:
    if not get_driver(db_name, method):
        raise ValueError(f"No '{method}' dump driver for '{db_name}'")
    v1 = core_v1(api_url, token) if (api_url and token) else None
    cfg = resolve_dump_config(db, db_name, method, v1, probe=v1 is not None,
                              api_url=api_url, token=token)
    if not cfg.installed:
        raise ValueError(f"'{db_name}' is not installed")
    if cfg.driver is None:
        raise ValueError(f"No '{method}' dump driver for '{db_name}'")
    target = _resolve_target(db, target_id)
    row = models.DatabaseDump(
        db_name=db_name, method=method, engine=cfg.engine, namespace=cfg.namespace,
        target_id=target.id, ext=cfg.ext, status="running",
        started_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _run_dump(dump_id: int, api_url: str, token: str):
    from app.database import SessionLocal
    db = SessionLocal()
    try:
        row = db.query(models.DatabaseDump).filter(models.DatabaseDump.id == dump_id).first()
        if not row:
            return
        target = backup_service.get_target(db, row.target_id)
        target = backup_service.hydrate_target_credentials(db, target, api_url, token)
        try:
            v1 = core_v1(api_url, token)
            cfg = resolve_dump_config(db, row.db_name, row.method, v1,
                                      api_url=api_url, token=token)
            if cfg.driver is None:
                raise RuntimeError(f"No '{row.method}' dump driver for '{row.db_name}'")
            if cfg.errors:
                raise RuntimeError("; ".join(cfg.errors))
            if not cfg.pod:
                raise RuntimeError(format_no_pod_error(
                    cfg, collect_miss_hints(v1, cfg.namespace, api_url, token)))
            driver = cfg.driver
            row.engine = driver.engine
            row.ext = driver.ext
            # The exec namespace may differ from the component's (open-webui's
            # postgres can live elsewhere); keep the row honest about where it ran.
            exec_ns = cfg.pod_namespace or cfg.namespace
            row.namespace = cfg.namespace
            data = _exec_capture(v1, cfg.pod, exec_ns, cfg.container,
                                 driver.dump_cmd(cfg.creds))
            key = dump_object_key(row.db_name, driver.ext, row.method)
            size = upload_dump(target, key, data)
            row.object_key = key
            row.size_bytes = size
            row.status = "completed"
            row.completed_at = datetime.now(timezone.utc)
        except Exception as exc:
            logger.error("Dump %s failed: %s", dump_id, exc, exc_info=True)
            row.status = "failed"
            row.error = str(exc)[:4000]
            row.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def start_dump(db: Session, api_url: str, token: str, db_name: str,
               method: str = "db", target_id: Optional[int] = None) -> models.DatabaseDump:
    row = create_dump_row(db, db_name, method=method, target_id=target_id,
                          api_url=api_url, token=token)
    _executor.submit(_run_dump, row.id, api_url, token)
    return row


def create_restore_row(db: Session, dump: models.DatabaseDump,
                       target_db: Optional[str] = None) -> models.DatabaseDumpRestore:
    db_name = target_db or dump.db_name
    row = models.DatabaseDumpRestore(
        dump_id=dump.id, object_key=dump.object_key, db_name=db_name,
        method=dump.method, engine=dump.engine, namespace=dump.namespace,
        target_id=dump.target_id,
        status="running", started_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _restart_workload(api_url: str, token: str, cfg: DumpConfig, log: List[str]):
    """Roll the workload so a file-level restore (redis/sqlite) is picked up by
    deleting matching pods; their controller recreates them with the new file.

    Uses ``workload_selector`` — the *app* selector — not the exec selector: for
    open-webui-on-postgres the restore runs inside the database pod, which must
    not be rolled.
    """
    try:
        db_name = cfg.db_name
        namespace = cfg.namespace
        selector = cfg.workload_selector
        v1 = core_v1(api_url, token)
        pods = v1.list_namespaced_pod(namespace=namespace, label_selector=selector)
        for p in (pods.items or []):
            v1.delete_namespaced_pod(name=p.metadata.name, namespace=namespace)
        log.append(f"Restarted workload pods for {db_name}")
    except Exception as exc:
        log.append(f"Restart after restore failed (restart manually): {exc}")


def _run_restore(restore_id: int, api_url: str, token: str):
    from app.database import SessionLocal
    db = SessionLocal()
    log: List[str] = []
    try:
        row = db.query(models.DatabaseDumpRestore).filter(
            models.DatabaseDumpRestore.id == restore_id).first()
        if not row:
            return
        target = backup_service.get_target(db, row.target_id)
        target = backup_service.hydrate_target_credentials(db, target, api_url, token)
        try:
            data = fetch_dump(target, row.object_key or "")
            v1 = core_v1(api_url, token)
            cfg = resolve_dump_config(db, row.db_name, row.method, v1,
                                      api_url=api_url, token=token)
            if cfg.driver is None:
                raise RuntimeError(f"No '{row.method}' dump driver for '{row.db_name}'")
            if cfg.errors:
                raise RuntimeError("; ".join(cfg.errors))
            if not cfg.pod:
                raise RuntimeError(format_no_pod_error(
                    cfg, collect_miss_hints(v1, cfg.namespace, api_url, token)))
            driver = cfg.driver
            exec_ns = cfg.pod_namespace or cfg.namespace
            row.namespace = cfg.namespace
            out = _exec_feed(v1, cfg.pod, exec_ns, cfg.container,
                             driver.restore_cmd(cfg.creds), data)
            if out:
                log.append(out[:3000])
            if driver.restart_after_restore:
                _restart_workload(api_url, token, cfg, log)
            row.status = "completed"
            row.completed_at = datetime.now(timezone.utc)
        except Exception as exc:
            logger.error("Restore %s failed: %s", restore_id, exc, exc_info=True)
            row.status = "failed"
            log.append(f"ERROR: {exc}")
            row.completed_at = datetime.now(timezone.utc)
        row.logs = "\n".join(log) or None
        db.commit()
    finally:
        db.close()


def start_restore(db: Session, api_url: str, token: str, dump: models.DatabaseDump,
                  target_db: Optional[str] = None) -> models.DatabaseDumpRestore:
    if not dump.object_key:
        raise ValueError("Dump has no stored object to restore from")
    row = create_restore_row(db, dump, target_db=target_db)
    _executor.submit(_run_restore, row.id, api_url, token)
    return row
