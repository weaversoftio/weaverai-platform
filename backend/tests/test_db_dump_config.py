"""Unit tests for dump-target config resolution, overrides, and scrubbing.

Covers the layering in ``db_dump_service.resolve_dump_config`` (driver defaults ->
component row -> install variables -> override -> live probe) and the validation
in ``dump_config_service``. Pure: the cluster is a hand-rolled fake, matching the
convention in ``test_db_dump_drivers.py``.
"""
import base64
from types import SimpleNamespace

import pytest

from app import models, schemas
from app.services import db_dump_service as dd
from app.services import dump_config_service as dcs
from app.services.platform_settings_service import get_default_namespace


def _b64(s):
    return base64.b64encode(s.encode()).decode()


# --- fakes ------------------------------------------------------------------

def _env(*pairs):
    return [SimpleNamespace(name=k, value=v, value_from=None) for k, v in pairs]


def _pod(name, labels=None, phase="Running", containers=("app",), node="n1",
         ready=True, env=None):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels or {}),
        status=SimpleNamespace(
            phase=phase, pod_ip="10.0.0.5",
            container_statuses=[SimpleNamespace(ready=ready) for _ in containers],
        ),
        spec=SimpleNamespace(
            node_name=node,
            containers=[SimpleNamespace(name=c, env=(env or [])) for c in containers],
        ),
    )


def _secret_obj(name, labels=None, **b64_data):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels or {}),
        data=b64_data,
    )


class _FakeV1:
    """Minimal CoreV1Api: label-selector matching plus secret reads."""

    def __init__(self, pods=None, secrets=None, label_secrets=None):
        self._pods = pods or []
        self._secrets = secrets or {}   # {(ns, name): {key: b64str}}
        self._label_secrets = label_secrets or []   # for list_namespaced_secret
        self.exec_calls = []

    def list_namespaced_pod(self, namespace=None, label_selector=None):
        items = self._pods
        if label_selector:
            reqs = dict(p.split("=", 1) for p in label_selector.split(","))
            items = [p for p in items
                     if all((p.metadata.labels or {}).get(k) == v
                            for k, v in reqs.items())]
        return SimpleNamespace(items=items)

    def read_namespaced_pod(self, name=None, namespace=None):
        for p in self._pods:
            if p.metadata.name == name:
                return p
        raise Exception(f"no pod {name}")

    def read_namespaced_secret(self, name=None, namespace=None):
        data = self._secrets.get((namespace, name))
        if data is None:
            raise Exception(f"no secret {name} in {namespace}")
        return SimpleNamespace(data=data)

    def list_namespaced_secret(self, namespace=None, label_selector=None):
        items = self._label_secrets
        if label_selector:
            reqs = dict(p.split("=", 1) for p in label_selector.split(","))
            items = [s for s in items
                     if all((s.metadata.labels or {}).get(k) == v
                            for k, v in reqs.items())]
        return SimpleNamespace(items=items)

    def list_namespaced_service(self, namespace=None):
        return SimpleNamespace(items=[])

    def read_namespaced_endpoints(self, name=None, namespace=None):
        raise Exception("no endpoints")


def _install(db, name="open-webui", namespace="platform", release=None):
    comp = models.InfrastructureComponent(
        name=name, version="1", status="installed", namespace=namespace,
        installation_state="completed",
        install_variables_json={"RELEASE_NAME": release} if release else None,
    )
    db.add(comp)
    db.commit()
    return comp


def _override(db, db_name="open-webui", method="db", **kw):
    row = models.DumpConfigOverride(db_name=db_name, method=method, **kw)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --- layering ---------------------------------------------------------------

def test_resolve_defaults_without_override(db):
    _install(db, "redis")
    cfg = dd.resolve_dump_config(db, "redis", "db", probe=False)
    assert cfg.release == "redis"
    assert cfg.namespace == "platform"
    assert cfg.selector == "app.kubernetes.io/instance=redis"
    assert cfg.source_of("release_name") == dd.SRC_FALLBACK
    assert cfg.source_of("namespace") == dd.SRC_COMPONENT
    assert cfg.source_of("label_selector") == dd.SRC_DRIVER
    assert cfg.override_id is None
    assert cfg.installed is True


def test_resolve_uses_persisted_release(db):
    _install(db, "open-webui", release="owui-prod")
    cfg = dd.resolve_dump_config(db, "open-webui", "db", probe=False)
    assert cfg.release == "owui-prod"
    assert cfg.source_of("release_name") == dd.SRC_INSTALL_VARS
    assert cfg.selector == "app.kubernetes.io/instance=owui-prod"


def test_override_beats_install_variables(db):
    _install(db, "open-webui", release="owui-prod")
    _override(db, release_name="owui-claimed")
    cfg = dd.resolve_dump_config(db, "open-webui", "db", probe=False)
    assert cfg.release == "owui-claimed"
    assert cfg.source_of("release_name") == dd.SRC_OVERRIDE
    assert "release_name" in cfg.overridden_fields


def test_namespace_falls_back_when_component_has_none(db):
    db.add(models.InfrastructureComponent(
        name="redis", version="1", status="installed", namespace=None,
        installation_state="completed"))
    db.commit()
    cfg = dd.resolve_dump_config(db, "redis", "db", probe=False)
    assert cfg.namespace == get_default_namespace(db)
    assert cfg.source_of("namespace") == dd.SRC_FALLBACK


def test_unknown_target_is_not_dumpable(db):
    cfg = dd.resolve_dump_config(db, "no-such-app", "db", probe=False)
    assert cfg.verdict == dd.V_NOT_DUMPABLE
    assert cfg.driver is None
    assert cfg.errors


# --- the reported bug -------------------------------------------------------

def test_default_selector_matches_nothing_when_release_differs(db):
    """The air-gapped failure: a claimed component keeps the catalog name, but
    the real release (and therefore the pod label) is different."""
    _install(db, "open-webui")   # claimed: no RELEASE_NAME persisted
    v1 = _FakeV1([_pod("owui-prod-0",
                       {"app.kubernetes.io/instance": "owui-prod"})])
    cfg = dd.resolve_dump_config(db, "open-webui", "db", v1)
    assert cfg.pod is None
    assert cfg.verdict == dd.V_NO_POD


def test_override_selector_finds_the_pod(db):
    """...and the override fixes it without touching the cluster."""
    _install(db, "open-webui")
    _override(db, release_name="owui-prod")
    v1 = _FakeV1([_pod("owui-prod-0",
                       {"app.kubernetes.io/instance": "owui-prod"})])
    cfg = dd.resolve_dump_config(db, "open-webui", "db", v1)
    assert cfg.pod == "owui-prod-0"
    assert cfg.verdict == dd.V_RESOLVED


def test_literal_label_selector_override(db):
    _install(db, "open-webui")
    _override(db, label_selector="app=custom")
    v1 = _FakeV1([_pod("custom-0", {"app": "custom"})])
    cfg = dd.resolve_dump_config(db, "open-webui", "db", v1)
    assert cfg.selector == "app=custom"
    assert cfg.pod == "custom-0"
    assert cfg.source_of("label_selector") == dd.SRC_OVERRIDE


def test_miss_hints_report_what_is_present(db):
    v1 = _FakeV1([
        _pod("owui-prod-0", {"app.kubernetes.io/instance": "owui-prod"}),
        _pod("owui-prod-1", {"app.kubernetes.io/instance": "owui-prod"}),
        _pod("redis-0", {"app.kubernetes.io/instance": "redis"}),
    ])
    hints = dd.collect_miss_hints(v1, "platform")
    names = [e["name"] for e in hints["instance_labels"]]
    assert names == ["owui-prod", "redis"]   # ranked by pod count
    assert hints["instance_labels"][0]["pod_count"] == 2
    assert hints["pod_count"][0]["pod_count"] == 3


def test_no_pod_error_names_every_input(db):
    _install(db, "open-webui")
    v1 = _FakeV1([_pod("owui-prod-0",
                       {"app.kubernetes.io/instance": "owui-prod"})])
    cfg = dd.resolve_dump_config(db, "open-webui", "db", v1)
    msg = dd.format_no_pod_error(cfg, dd.collect_miss_hints(v1, "platform"))
    assert "app.kubernetes.io/instance=open-webui" in msg
    assert "platform" in msg
    assert "owui-prod" in msg          # the near-miss hint
    assert "no override configured" in msg
    assert "/api/database-dumps/config/open-webui" in msg


# --- driver-mutation safety -------------------------------------------------

def test_override_does_not_mutate_the_registry_singleton(db):
    """DRIVERS holds process-wide singletons; an override must not leak."""
    original = dd.DRIVERS["open-webui"]["db"].db_path
    _install(db, "open-webui")
    _override(db, sqlite_db_path="/data/custom.db")
    cfg = dd.resolve_dump_config(db, "open-webui", "db", probe=False)
    assert cfg.driver is not None
    assert "/data/custom.db" in cfg.driver.dump_cmd({})
    assert dd.DRIVERS["open-webui"]["db"].db_path == original
    assert dd.DRIVERS["open-webui"]["db"] is not cfg.driver


def test_secret_keys_override_merges_without_mutating_registry(db):
    original = dict(dd.DRIVERS["n8n"]["db"].secret_keys)
    _install(db, "n8n")
    _override(db, db_name="n8n", secret_keys_json={"user": "username"})
    cfg = dd.resolve_dump_config(db, "n8n", "db", probe=False)
    assert cfg.driver is not None
    assert cfg.driver.secret_keys["user"] == "username"
    assert cfg.driver.secret_keys["password"] == "postgres-password"  # inherited
    assert dd.DRIVERS["n8n"]["db"].secret_keys == original


def test_container_override_reaches_config(db):
    _install(db, "n8n")
    _override(db, db_name="n8n", container="pg")
    cfg = dd.resolve_dump_config(db, "n8n", "db", probe=False)
    assert cfg.container == "pg"
    assert cfg.source_of("container") == dd.SRC_OVERRIDE


# --- postgres command shape -------------------------------------------------

def test_postgres_command_unchanged_without_override():
    drv = dd.DRIVERS["percona-postgres"]["db"]
    cmd = drv.dump_cmd({"user": "u", "dbname": "d", "password": "p"})
    assert cmd == "PGPASSWORD='p' pg_dump -Fc -U 'u' -h '127.0.0.1' -d 'd'"
    assert "-p " not in cmd   # no port flag unless one is set


def test_postgres_override_reaches_command(db):
    drv = dd.DRIVERS["percona-postgres"]["db"]
    cmd = drv.dump_cmd({"user": "u", "dbname": "d", "password": "p",
                        "host": "pg-primary", "port": "5433"})
    assert "-h 'pg-primary'" in cmd
    assert "-p '5433'" in cmd


def test_safe_format_tolerates_literal_braces():
    assert dd._safe_format("app={release}", "r") == "app=r"
    assert dd._safe_format("app=weird{", "r") == "app=weird{"
    assert dd._safe_format("app={nope}", "r") == "app={nope}"


# --- scrubbing --------------------------------------------------------------

def test_scrub_redacts_password_literal_and_flag():
    cmd = "PGPASSWORD='sup3rsecret' pg_dump -U 'u' -d 'sup3rsecret'"
    out = dd.scrub_command(cmd, ["sup3rsecret"])
    assert "sup3rsecret" not in out
    assert dd.REDACTED in out


def test_scrub_leaves_empty_password_alone():
    out = dd.scrub_command("PGPASSWORD='' pg_dump", [])
    assert out == "PGPASSWORD='' pg_dump"


def test_scrub_covers_unknown_password_via_pattern():
    """Even with no resolved value, the flag shape is still redacted."""
    out = dd.scrub_command("PGPASSWORD='ab' pg_dump", [])
    assert "'ab'" not in out
    assert dd.REDACTED in out


def test_secret_values_includes_openwebui_driver_cfg():
    drv = dd.OpenWebuiPostgresDriver(cfg={"password": "frompodenv", "user": "u"})
    values = dd.secret_values(drv, {})
    assert "frompodenv" in values
    scrubbed = dd.scrub_command(drv.dump_cmd({}), values)
    assert "frompodenv" not in scrubbed


def test_dump_commands_redacts_by_default(db):
    _install(db, "n8n")
    cfg = dd.resolve_dump_config(db, "n8n", "db", probe=False)
    cfg.creds = {"user": "u", "dbname": "d", "password": "hunter22"}
    assert "hunter22" not in (dd.dump_commands(cfg)["dump"] or "")
    assert "hunter22" in (dd.dump_commands(cfg, redact=False)["dump"] or "")


# --- credentials probe ------------------------------------------------------

def test_credentials_probe_reports_missing_keys(db):
    import base64
    drv = dd.DRIVERS["n8n"]["db"]
    v1 = _FakeV1(secrets={("platform", "n8n-postgresql"): {
        "other-key": base64.b64encode(b"x").decode()}})
    creds, probe = dd.read_credentials_verbose(v1, "platform", drv, "n8n",
                                               release="n8n")
    assert probe.found is True
    assert probe.keys_missing == ["postgres-password"]
    assert probe.keys_resolved == []


def test_credentials_probe_reports_missing_secret(db):
    drv = dd.DRIVERS["n8n"]["db"]
    creds, probe = dd.read_credentials_verbose(_FakeV1(), "platform", drv, "n8n",
                                               release="n8n")
    assert probe.found is False
    assert probe.error
    # the _PG_DEFAULTS fallback still applies
    assert creds["dbname"] == "n8n"


# --- live credential auto-discovery -----------------------------------------

_CRUNCHY_LABELS = {
    "cluster": "postgres-operator.crunchydata.com/cluster",
    "role": "postgres-operator.crunchydata.com/role",
    "pguser": "postgres-operator.crunchydata.com/pguser",
}


def _crunchy_pod(name, cluster):
    return _pod(name, labels={_CRUNCHY_LABELS["cluster"]: cluster})


def _pguser_secret(name, cluster, pguser, user, password, dbname):
    return _secret_obj(
        name,
        labels={
            _CRUNCHY_LABELS["cluster"]: cluster,
            _CRUNCHY_LABELS["role"]: "pguser",
            _CRUNCHY_LABELS["pguser"]: pguser,
        },
        user=_b64(user), password=_b64(password), dbname=_b64(dbname),
    )


def test_auto_discover_crunchy_single_secret_used(db):
    """Reproduces the reported bug: percona-postgres's static secret_template
    guesses wrong for a differently-named release, but the operator's own
    labels resolve the real secret/user with no naming guesses at all."""
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    secret = _pguser_secret("genbi-db-pg-db-pguser-my-db-pg-db", "genbi-db-pg-db",
                             "my-db-pg-db", "my-db-pg-db", "s3cret", "my-db-pg-db")
    v1 = _FakeV1(pods=[pod], label_secrets=[secret])
    drv = dd.DRIVERS["percona-postgres"]["db"]
    creds, probe = dd.read_credentials_verbose(
        v1, "platform", drv, "percona-postgres", release="genbi-db",
        pod="genbi-db-pg-db-instance1-0", container="database")
    assert creds["user"] == "my-db-pg-db"
    assert creds["password"] == "s3cret"
    assert creds["dbname"] == "my-db-pg-db"
    assert probe.auto_source == "crunchy-operator-secret"


def test_auto_discover_crunchy_disambiguates_by_expected_dbname(db):
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    secrets = [
        _pguser_secret("genbi-db-pg-db-pguser-my-db-pg-db", "genbi-db-pg-db",
                        "my-db-pg-db", "my-db-pg-db", "s3cret", "my-db-pg-db"),
        _pguser_secret("genbi-db-pg-db-pguser-open-webui", "genbi-db-pg-db",
                        "open-webui", "open-webui", "owsecret", "open-webui"),
    ]
    v1 = _FakeV1(pods=[pod], label_secrets=secrets)
    creds, source = dd._auto_discover_pg_creds(
        v1, "genbi-db-pg-db-instance1-0", "platform", "database",
        expected_dbname="open-webui")
    assert creds == {"user": "open-webui", "password": "owsecret", "dbname": "open-webui"}
    assert source == "crunchy-operator-secret"


def test_auto_discover_crunchy_ambiguous_without_match_falls_back(db):
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    secrets = [
        _pguser_secret("genbi-db-pg-db-pguser-my-db-pg-db", "genbi-db-pg-db",
                        "my-db-pg-db", "my-db-pg-db", "s3cret", "my-db-pg-db"),
        _pguser_secret("genbi-db-pg-db-pguser-open-webui", "genbi-db-pg-db",
                        "open-webui", "open-webui", "owsecret", "open-webui"),
    ]
    v1 = _FakeV1(pods=[pod], label_secrets=secrets)
    creds, source = dd._auto_discover_pg_creds(
        v1, "genbi-db-pg-db-instance1-0", "platform", "database",
        expected_dbname="something-else")
    assert creds == {}
    assert source is None


def test_auto_discover_bitnami_direct_env_skips_exec(db, monkeypatch):
    pod = _pod("n8n-postgresql-0", env=_env(
        ("POSTGRES_USER", "postgres"),
        ("POSTGRES_DATABASE", "n8n"),
        ("POSTGRES_PASSWORD", "n8npw"),
    ))
    v1 = _FakeV1(pods=[pod])

    def _no_exec(*a, **kw):
        raise AssertionError("exec must not run when direct pod env resolves everything")
    monkeypatch.setattr(dd, "_exec_stdout", _no_exec)

    creds, source = dd._auto_discover_pg_creds(v1, "n8n-postgresql-0", "platform", "postgresql")
    assert creds == {"user": "postgres", "dbname": "n8n", "password": "n8npw"}
    assert source == "bitnami-pod-env"


def test_auto_discover_bitnami_password_file_exec_fallback(db, monkeypatch):
    pod = _pod("n8n-postgresql-0", env=_env(("POSTGRES_DATABASE", "n8n")))
    v1 = _FakeV1(pods=[pod])

    def _fake_exec(v1_, pod_, namespace, container, shell_cmd):
        if shell_cmd.startswith("printenv"):
            return "POSTGRES_DATABASE=n8n\nPOSTGRES_PASSWORD_FILE=/opt/bitnami/postgresql/secrets/postgres-password\n"
        assert "cat '/opt/bitnami/postgresql/secrets/postgres-password'" in shell_cmd
        return "filepw\n"
    monkeypatch.setattr(dd, "_exec_stdout", _fake_exec)

    creds, source = dd._auto_discover_pg_creds(v1, "n8n-postgresql-0", "platform", "postgresql")
    assert creds["password"] == "filepw"
    assert creds["dbname"] == "n8n"
    assert source == "bitnami-pod-env"


def test_auto_discover_skipped_for_non_postgres_driver(db):
    class _AssertNoPodRead(_FakeV1):
        def read_namespaced_pod(self, name=None, namespace=None):
            raise AssertionError("must not read a pod for a non-postgres driver")
    v1 = _AssertNoPodRead()
    drv = dd.DRIVERS["redis"]["db"]
    creds, probe = dd.read_credentials_verbose(
        v1, "platform", drv, "redis", release="redis", pod="redis-0", container="redis")
    assert probe.auto_source is None


def test_auto_discover_outranks_driver_default_secret_template(db):
    """The exact production bug, end to end: the static secret_template guess
    resolves to a wrong-but-present secret; live auto-discovery must win."""
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    wrong_static_secret = {("platform", "genbi-db-pguser-genbi-db"): {
        "user": _b64("wrong-user"), "password": _b64("wrong-pw"), "dbname": _b64("wrong-db"),
    }}
    real_secret = _pguser_secret("genbi-db-pg-db-pguser-my-db-pg-db", "genbi-db-pg-db",
                                  "my-db-pg-db", "my-db-pg-db", "s3cret", "my-db-pg-db")
    v1 = _FakeV1(pods=[pod], secrets=wrong_static_secret, label_secrets=[real_secret])
    drv = dd.DRIVERS["percona-postgres"]["db"]
    creds, probe = dd.read_credentials_verbose(
        v1, "platform", drv, "percona-postgres", release="genbi-db",
        pod="genbi-db-pg-db-instance1-0", container="database")
    assert creds["user"] == "my-db-pg-db"
    assert creds["password"] == "s3cret"
    assert probe.auto_source == "crunchy-operator-secret"


def test_auto_discover_skipped_when_override_pins_secret(db):
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    other_secret = _pguser_secret("genbi-db-pg-db-pguser-open-webui", "genbi-db-pg-db",
                                   "open-webui", "open-webui", "owsecret", "open-webui")
    pinned_secret = {("platform", "pinned-secret"): {
        "user": _b64("pinned-user"), "password": _b64("pinned-pw"), "dbname": _b64("pinned-db"),
    }}
    v1 = _FakeV1(pods=[pod], secrets=pinned_secret, label_secrets=[other_secret])
    drv = dd.DRIVERS["percona-postgres"]["db"]
    drv = dd.apply_override_to_driver(drv, models.DumpConfigOverride(secret_name="pinned-secret"))
    creds, probe = dd.read_credentials_verbose(
        v1, "platform", drv, "percona-postgres", release="genbi-db",
        pod="genbi-db-pg-db-instance1-0", container="database",
        secret_pinned_by_override=True)
    assert creds["user"] == "pinned-user"
    assert probe.auto_source is None


def test_auto_discover_crunchy_secret_list_error_falls_back_gracefully(db, monkeypatch):
    pod = _crunchy_pod("genbi-db-pg-db-instance1-0", "genbi-db-pg-db")
    v1 = _FakeV1(pods=[pod])

    def _raise(*a, **kw):
        raise Exception("api error")
    monkeypatch.setattr(v1, "list_namespaced_secret", _raise)
    monkeypatch.setattr(dd, "_exec_stdout", lambda *a, **kw: (_ for _ in ()).throw(Exception("no exec")))

    drv = dd.DRIVERS["percona-postgres"]["db"]
    creds, probe = dd.read_credentials_verbose(
        v1, "platform", drv, "percona-postgres", release="genbi-db",
        pod="genbi-db-pg-db-instance1-0", container="database")
    assert probe.auto_source is None
    # _PG_DEFAULTS fallback still applies
    assert creds["dbname"] == "my-db-pg-db"


# --- list_dumpable ----------------------------------------------------------

def test_list_dumpable_exposes_resolved_locator(db):
    _install(db, "open-webui", release="owui-prod")
    rows = {(r["db_name"], r["method"]): r for r in dd.list_dumpable(db)}
    row = rows[("open-webui", "db")]
    assert row["release_name"] == "owui-prod"
    assert row["label_selector"] == "app.kubernetes.io/instance=owui-prod"
    assert row["sqlite_db_path"] == "/app/backend/data/webui.db"
    assert row["has_override"] is False


def test_list_dumpable_flags_override(db):
    _install(db, "redis")
    _override(db, db_name="redis", label_selector="app=redis-custom")
    row = next(r for r in dd.list_dumpable(db) if r["db_name"] == "redis")
    assert row["has_override"] is True
    assert row["label_selector"] == "app=redis-custom"


# --- validation -------------------------------------------------------------

@pytest.mark.parametrize("payload,bad_field", [
    ({"label_selector": "not a selector!"}, "label_selector"),
    ({"sqlite_db_path": "relative/path.db"}, "sqlite_db_path"),
    ({"sqlite_db_path": "/data/x.db; rm -rf /"}, "sqlite_db_path"),
    ({"namespace": "Not_A_Namespace"}, "namespace"),
    ({"pg_port": "99999"}, "pg_port"),
    ({"pg_port": "abc"}, "pg_port"),
    ({"pg_user": "u'; DROP"}, "pg_user"),
    ({"engine": "mysql"}, "engine"),
])
def test_validate_rejects(payload, bad_field):
    req = schemas.DumpConfigOverrideRequest(**payload)
    errors = dcs.validate_override("open-webui", "db", req)
    assert bad_field in errors


def test_validate_engine_only_for_openwebui():
    req = schemas.DumpConfigOverrideRequest(engine="postgres")
    assert "engine" in dcs.validate_override("redis", "db", req)
    assert dcs.validate_override("open-webui", "db", req) == {}


def test_validate_accepts_a_realistic_fix():
    req = schemas.DumpConfigOverrideRequest(
        release_name="owui-prod", namespace="platform",
        label_selector="app.kubernetes.io/instance=owui-prod,component=app",
        sqlite_db_path="/app/backend/data/webui.db", pg_port="5432")
    assert dcs.validate_override("open-webui", "db", req) == {}


def test_validate_collects_every_problem():
    req = schemas.DumpConfigOverrideRequest(
        namespace="BAD", pg_port="0", sqlite_db_path="nope")
    errors = dcs.validate_override("open-webui", "db", req)
    assert set(errors) == {"namespace", "pg_port", "sqlite_db_path"}


def test_zero_match_selector_is_allowed():
    """Saving a selector that matches nothing must be possible — that is the
    state the admin is iterating out of."""
    req = schemas.DumpConfigOverrideRequest(label_selector="app=nothing-here")
    assert dcs.validate_override("open-webui", "db", req) == {}


# --- override CRUD ----------------------------------------------------------

def test_upsert_is_a_full_replace(db):
    _install(db, "open-webui")
    dcs.upsert_override(db, "open-webui", "db", schemas.DumpConfigOverrideRequest(
        release_name="a", namespace="ns-a"), updated_by="admin")
    dcs.upsert_override(db, "open-webui", "db", schemas.DumpConfigOverrideRequest(
        release_name="b"))
    row = dcs.get_override(db, "open-webui", "db")
    assert row.release_name == "b"
    assert row.namespace is None      # omitted -> cleared
    assert row.updated_by is None


def test_upsert_normalizes_blank_to_none(db):
    dcs.upsert_override(db, "redis", "db", schemas.DumpConfigOverrideRequest(
        release_name="   ", namespace="platform"))
    row = dcs.get_override(db, "redis", "db")
    assert row.release_name is None
    assert row.namespace == "platform"


def test_delete_override(db):
    dcs.upsert_override(db, "redis", "db",
                        schemas.DumpConfigOverrideRequest(release_name="r"))
    assert dcs.delete_override(db, "redis", "db") is True
    assert dcs.get_override(db, "redis", "db") is None
    assert dcs.delete_override(db, "redis", "db") is False


def test_override_response_never_leaks_the_password(db):
    row = _override(db, db_name="redis", pg_password_encrypted="ciphertext")
    resp = dcs.override_to_response(row)
    assert resp.pg_password_set is True
    assert "pg_password" not in resp.model_dump()
    assert "ciphertext" not in resp.model_dump_json()


# --- diagnose ---------------------------------------------------------------

def test_diagnose_without_cluster_returns_static_half(db):
    _install(db, "open-webui", release="owui-prod")
    out = dcs.diagnose(db, "open-webui", "db")
    assert out.verdict == dd.V_NO_CLUSTER
    assert out.probed is False
    assert out.probe_error
    assert out.release_name.value == "owui-prod"
    assert out.release_name.source == dd.SRC_INSTALL_VARS
    assert out.label_selector.value == "app.kubernetes.io/instance=owui-prod"
    assert out.sqlite_db_path is not None


def test_diagnose_reports_default_value_for_overridden_field(db):
    _install(db, "open-webui", release="owui-prod")
    _override(db, release_name="owui-claimed")
    out = dcs.diagnose(db, "open-webui", "db")
    assert out.release_name.value == "owui-claimed"
    assert out.release_name.source == dd.SRC_OVERRIDE
    assert out.release_name.default_value == "owui-prod"
    assert out.has_override is True
    assert "release_name" in out.overridden_fields


def test_diagnose_omits_default_when_it_matches(db):
    _install(db, "redis")
    out = dcs.diagnose(db, "redis", "db")
    assert out.release_name.default_value is None
