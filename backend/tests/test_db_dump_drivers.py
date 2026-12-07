"""Unit tests for the logical-dump engine driver registry (pure, no cluster)."""
from types import SimpleNamespace

from app.services import db_dump_service as dd


# --- fakes for live-cluster resolution (no k8s API needed) ------------------

def _env(*pairs):
    return [SimpleNamespace(name=k, value=v, value_from=None) for k, v in pairs]


def _pod(name, env=None, ip="10.0.0.5", containers=("open-webui",), labels=None):
    if labels is None:
        labels = {"app.kubernetes.io/instance": name.rsplit("-0", 1)[0] or name}
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels),
        status=SimpleNamespace(phase="Running", pod_ip=ip),
        spec=SimpleNamespace(containers=[
            SimpleNamespace(name=containers[0], env=_env(*(env or [])))
        ]),
    )


def _ep(pod_name, pod_namespace="platform", kind="Pod"):
    """Fake V1Endpoints: one subset, one Ready address with a Pod targetRef."""
    return SimpleNamespace(subsets=[
        SimpleNamespace(addresses=[
            SimpleNamespace(ip="10.0.0.9",
                            target_ref=SimpleNamespace(kind=kind, name=pod_name,
                                                        namespace=pod_namespace)),
        ]),
    ])


class _FakeV1:
    def __init__(self, pods, services=None, endpoints=None):
        self._pods = pods
        self._services = services or []
        self._endpoints = endpoints or {}  # {(namespace, name): V1Endpoints}

    def list_namespaced_pod(self, namespace=None, label_selector=None):
        items = self._pods
        if label_selector:
            reqs = dict(p.split("=", 1) for p in label_selector.split(","))
            items = [p for p in items
                     if all((p.metadata.labels or {}).get(k) == v for k, v in reqs.items())]
        return SimpleNamespace(items=items)

    def list_namespaced_service(self, namespace=None):
        return SimpleNamespace(items=self._services)

    def read_namespaced_pod(self, name=None, namespace=None):
        for p in self._pods:
            if p.metadata.name == name:
                return p
        raise Exception(f"no pod {name}")

    def read_namespaced_endpoints(self, name=None, namespace=None):
        ep = self._endpoints.get((namespace, name))
        if ep is None:
            raise Exception(f"no endpoints {name} in {namespace}")
        return ep


def test_known_engines_detected():
    assert dd.detect_engine("percona-postgres") == "postgres"
    assert dd.detect_engine("n8n") == "postgres"
    assert dd.detect_engine("redis") == "redis"
    assert dd.detect_engine("qdrant") == "qdrant"
    assert dd.detect_engine("gitea") == "sqlite"
    assert dd.detect_engine("open-webui") == "sqlite"
    assert dd.detect_engine("unknown-app") is None


def test_postgres_driver_commands_use_creds():
    drv = dd.get_driver("percona-postgres")
    creds = {"user": "u1", "dbname": "d1", "password": "p1"}
    dump = drv.dump_cmd(creds)
    assert "pg_dump" in dump and "-Fc" in dump
    assert "u1" in dump and "d1" in dump and "p1" in dump
    restore = drv.restore_cmd(creds)
    assert "pg_restore" in restore and "--clean" in restore and "d1" in restore


def test_pod_selector_templating():
    drv = dd.get_driver("percona-postgres")
    sel = drv.pod_selector("my-db")
    assert "cluster=my-db" in sel and "role=master" in sel
    n8n = dd.get_driver("n8n")
    assert n8n.pod_selector("n8n") == (
        "app.kubernetes.io/instance=n8n,app.kubernetes.io/name=postgresql"
    )


def test_secret_name_templating():
    assert dd.get_driver("percona-postgres").secret_name("my-db") == "my-db-pguser-my-db"
    assert dd.get_driver("n8n").secret_name("n8n") == "n8n-postgresql"
    assert dd.get_driver("redis").secret_name("redis") is None


def test_engine_extensions_and_restart_flags():
    assert dd.get_driver("redis").restart_after_restore is True
    assert dd.get_driver("gitea").restart_after_restore is True
    assert dd.get_driver("percona-postgres").restart_after_restore is False
    assert dd.get_driver("gitea").ext == "sqlite.gz"
    assert dd.get_driver("redis").ext == "rdb"


def test_open_webui_sqlite_driver():
    drv = dd.get_driver("open-webui")
    assert drv.ext == "sqlite.gz"
    assert drv.restart_after_restore is True
    assert "/app/backend/data/webui.db" in drv.dump_cmd({})
    assert "/app/backend/data/webui.db" in drv.restore_cmd({})
    assert drv.pod_selector("open-webui") == "app.kubernetes.io/instance=open-webui"


def test_object_key_shape():
    key = dd.dump_object_key("redis", "rdb")
    assert key.startswith("dumps/redis/db/") and key.endswith(".rdb")
    native = dd.dump_object_key("gitea", "tar.gz", "native")
    assert native.startswith("dumps/gitea/native/") and native.endswith(".tar.gz")


def test_list_dumpable_only_returns_installed(db):
    from app import models
    db.add(models.InfrastructureComponent(
        name="redis", version="7", status="installed", namespace="platform",
        installation_state="completed",
    ))
    db.add(models.InfrastructureComponent(
        name="qdrant", version="1", status="uninstalled", namespace="platform",
    ))
    db.commit()
    names = {d["db_name"] for d in dd.list_dumpable(db)}
    assert "redis" in names
    assert "qdrant" not in names


# --- method (db vs app-native) dimension --------------------------------------

def test_get_driver_method_lookup():
    # db method is the default; native exists only for some apps.
    assert dd.get_driver("n8n").method == "db"
    assert dd.get_driver("n8n", "db").engine == "postgres"
    assert dd.get_driver("n8n", "native") is None         # n8n has no native driver
    assert dd.get_driver("gitea", "native").method == "native"
    assert dd.get_driver("redis", "native") is None      # no native driver
    assert dd.get_driver("n8n", "bogus") is None


def test_native_drivers_present_and_shaped():
    gitea = dd.get_driver("gitea", "native")
    assert "gitea dump" in gitea.dump_cmd({})
    assert gitea.restart_after_restore is True
    assert gitea.ext == "tar.gz"

    owui = dd.get_driver("open-webui", "native")
    assert "/app/backend/data" in owui.dump_cmd({})
    assert owui.restart_after_restore is True


def test_list_dumpable_emits_both_methods(db):
    from app import models
    db.add(models.InfrastructureComponent(
        name="gitea", version="1", status="installed", namespace="platform",
        installation_state="completed",
    ))
    db.commit()
    rows = [d for d in dd.list_dumpable(db) if d["db_name"] == "gitea"]
    methods = {r["method"] for r in rows}
    assert methods == {"db", "native"}
    assert all(r["label"] == f"gitea ({r['method']})" for r in rows)


def test_list_dumpable_n8n_db_only(db):
    from app import models
    db.add(models.InfrastructureComponent(
        name="n8n", version="1", status="installed", namespace="platform",
        installation_state="completed",
    ))
    db.commit()
    rows = [d for d in dd.list_dumpable(db) if d["db_name"] == "n8n"]
    methods = {r["method"] for r in rows}
    assert methods == {"db"}


# --- open-webui dynamic engine detection --------------------------------------

def test_parse_db_url():
    cfg = dd._parse_db_url("postgres://user:p%40ss@db.example:5433/appdb")
    assert cfg["engine"] == "postgres"
    assert cfg["host"] == "db.example"
    assert cfg["port"] == "5433"
    assert cfg["dbname"] == "appdb"
    assert cfg["user"] == "user"
    assert cfg["password"] == "p@ss"
    assert dd._parse_db_url("sqlite:///./data/webui.db") is None
    assert dd._parse_db_url("not a url") is None


def test_detect_openwebui_config_postgres_url():
    pod = _pod("open-webui-0", env=[("DATABASE_URL", "postgres://u:pw@db:5432/owui")])
    v1 = _FakeV1([pod])
    cfg = dd.detect_openwebui_config(v1, "platform", "open-webui")
    assert cfg["engine"] == "postgres"
    assert cfg["host"] == "db" and cfg["port"] == "5432"
    assert cfg["dbname"] == "owui" and cfg["user"] == "u" and cfg["password"] == "pw"


def test_detect_openwebui_config_individual_vars():
    pod = _pod("open-webui-0", env=[
        ("DATABASE_HOST", "db"), ("DATABASE_NAME", "owui"), ("DATABASE_USER", "u"),
    ])
    v1 = _FakeV1([pod])
    cfg = dd.detect_openwebui_config(v1, "platform", "open-webui")
    assert cfg["engine"] == "postgres"
    assert cfg["host"] == "db" and cfg["dbname"] == "owui"


def test_detect_openwebui_config_defaults_to_sqlite():
    pod = _pod("open-webui-0", env=[])
    v1 = _FakeV1([pod])
    assert dd.detect_openwebui_config(v1, "platform", "open-webui")["engine"] == "sqlite"
    assert dd.detect_openwebui_config(_FakeV1([]), "platform", "open-webui")["engine"] == "sqlite"


# --- open-webui postgres dump path ---------------------------------------------

def test_openwebui_postgres_driver_commands():
    cfg = {"user": "u1", "password": "p1", "host": "db", "port": "5433", "dbname": "d1"}
    drv = dd.OpenWebuiPostgresDriver(cfg=cfg, host="127.0.0.1")
    assert drv.engine == "postgres" and drv.ext == "dump"
    assert drv.restart_after_restore is False
    dump = drv.dump_cmd({})
    assert "pg_dump -Fc" in dump
    assert "-U 'u1'" in dump and "-h '127.0.0.1'" in dump and "-p '5433'" in dump
    assert "d1" in dump and "p1" in dump
    restore = drv.restore_cmd({})
    assert "pg_restore" in restore and "--clean" in restore and "d1" in restore


def test_resolve_postgres_pod_via_service_clusterip():
    pg = _pod("pg-0", containers=("database",), ip="10.0.0.99", labels={"app": "postgres"})
    svc = SimpleNamespace(spec=SimpleNamespace(
        cluster_ip="10.0.0.99", selector={"app": "postgres"},
    ))
    v1 = _FakeV1([pg], services=[svc])
    cfg = {"host": "10.0.0.99"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "database")


def test_resolve_postgres_pod_via_pod_ip():
    pg = _pod("pg-0", containers=("postgres",), ip="10.1.2.3")
    v1 = _FakeV1([pg])
    cfg = {"host": "10.1.2.3"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "postgres")


def test_resolve_postgres_pod_none_when_unresolvable():
    v1 = _FakeV1([])
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", {"host": "10.9.9.9"}) is None


def test_resolve_postgres_pod_via_endpoints_service_name(monkeypatch):
    pg = _pod("pg-0", containers=("database",))
    v1 = _FakeV1([pg], endpoints={("platform", "pg-primary"): _ep("pg-0", "platform")})

    def _no_exec(*a, **kw):
        raise AssertionError("getent must not run when Endpoints resolve the pod")
    monkeypatch.setattr(dd, "_exec_stdout", _no_exec)

    cfg = {"host": "pg-primary"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "database")


def test_resolve_postgres_pod_via_endpoints_headless_selectorless_service(monkeypatch):
    """Repro of the production bug: a headless Service with no label selector
    (e.g. the Percona/Crunchy PG Operator's Patroni-managed <cluster>-primary
    Service) — the old selector-based branch is a no-op for it, but its
    Endpoints still carry a Pod targetRef."""
    pg = _pod("pg-0", containers=("database",))
    v1 = _FakeV1([pg], services=[], endpoints={("platform", "pg-primary"): _ep("pg-0", "platform")})

    def _no_exec(*a, **kw):
        raise AssertionError("getent must not run when Endpoints resolve the pod")
    monkeypatch.setattr(dd, "_exec_stdout", _no_exec)

    cfg = {"host": "pg-primary"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "database")


def test_resolve_postgres_pod_via_endpoints_fqdn_prioritizes_embedded_namespace():
    pg_dbns = _pod("pg-in-dbns", containers=("database",))
    pg_platform = _pod("pg-in-platform", containers=("database",))
    v1 = _FakeV1(
        [pg_dbns, pg_platform],
        endpoints={
            ("db-ns", "pg-primary"): _ep("pg-in-dbns", "db-ns"),
            ("platform", "pg-primary"): _ep("pg-in-platform", "platform"),
        },
    )
    cfg = {"host": "pg-primary.db-ns.svc.cluster.local"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-in-dbns", "db-ns", "database")


def test_resolve_postgres_pod_endpoints_miss_falls_back_to_getent(monkeypatch):
    pg = _pod("pg-0", containers=("database",), ip="10.0.0.99", labels={"app": "postgres"})
    svc = SimpleNamespace(spec=SimpleNamespace(
        cluster_ip="10.0.0.99", selector={"app": "postgres"},
    ))
    v1 = _FakeV1([pg], services=[svc])  # no endpoints entries at all
    monkeypatch.setattr(dd, "_exec_stdout", lambda *a, **kw: "10.0.0.99\n")

    cfg = {"host": "db.example.com"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "database")


def test_resolve_postgres_pod_endpoints_non_pod_targetref_ignored(monkeypatch):
    ep = SimpleNamespace(subsets=[
        SimpleNamespace(addresses=[
            SimpleNamespace(ip="10.0.0.9", target_ref=None),
        ]),
    ])
    pg = _pod("pg-0", containers=("database",), ip="10.0.0.99", labels={"app": "postgres"})
    svc = SimpleNamespace(spec=SimpleNamespace(
        cluster_ip="10.0.0.99", selector={"app": "postgres"},
    ))
    v1 = _FakeV1([pg], services=[svc], endpoints={("platform", "pg-primary"): ep})
    monkeypatch.setattr(dd, "_exec_stdout", lambda *a, **kw: "10.0.0.99\n")

    cfg = {"host": "pg-primary"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == ("pg-0", "platform", "database")


def test_resolve_postgres_pod_via_endpoints_two_hop_service_indirection(monkeypatch):
    """Repro of the production bug: the Percona/Crunchy PG Operator's
    <cluster>-primary Endpoints carries no Pod targetRef at all — its one
    address is a bare IP that happens to equal a *second*, selector-less
    Service's (<cluster>-ha) ClusterIP. Only that second Service's own
    Endpoints (managed live by Patroni) carries the real Pod targetRef."""
    primary_ep = SimpleNamespace(subsets=[
        SimpleNamespace(addresses=[
            SimpleNamespace(ip="10.96.248.177", target_ref=None),
        ]),
    ])
    ha_svc = SimpleNamespace(
        metadata=SimpleNamespace(name="genbi-db-pg-db-ha"),
        spec=SimpleNamespace(cluster_ip="10.96.248.177", selector=None),
    )
    pg = _pod("genbi-db-pg-db-instance1-gxg2-0", containers=("database",))
    v1 = _FakeV1(
        [pg],
        services=[ha_svc],
        endpoints={
            ("platform", "genbi-db-pg-db-primary"): primary_ep,
            ("platform", "genbi-db-pg-db-ha"): _ep("genbi-db-pg-db-instance1-gxg2-0", "platform"),
        },
    )

    def _no_exec(*a, **kw):
        raise AssertionError("getent must not run when Endpoints resolve the pod")
    monkeypatch.setattr(dd, "_exec_stdout", _no_exec)

    cfg = {"host": "genbi-db-pg-db-primary.platform.svc"}
    assert dd.resolve_postgres_pod(v1, "open-webui-0", "platform", cfg) == (
        "genbi-db-pg-db-instance1-gxg2-0", "platform", "database",
    )


def test_resolve_driver_openwebui_sqlite():
    pod = _pod("open-webui-0", env=[])
    v1 = _FakeV1([pod])
    drv, target, container = dd.resolve_driver("open-webui", "db", v1, "platform")
    assert isinstance(drv, dd.SqliteDriver) and drv.engine == "sqlite"
    assert target == "open-webui-0"
    assert container == "open-webui"


def test_resolve_driver_openwebui_postgres_uses_postgres_pod():
    app = _pod("open-webui-0",
               env=[("DATABASE_URL", "postgres://u:p@10.0.0.99:5432/d1")],
               labels={"app.kubernetes.io/instance": "open-webui"})
    pg = _pod("pg-0", containers=("database",), ip="10.0.0.99", labels={"app": "postgres"})
    svc = SimpleNamespace(spec=SimpleNamespace(
        cluster_ip="10.0.0.99", selector={"app": "postgres"},
    ))
    v1 = _FakeV1([app, pg], services=[svc])
    drv, target, container = dd.resolve_driver("open-webui", "db", v1, "platform")
    assert isinstance(drv, dd.OpenWebuiPostgresDriver)
    assert drv.host == "127.0.0.1"
    assert target == "pg-0"
    assert container == "database"


def test_resolve_driver_static_path_unchanged():
    pod = _pod("redis-0", ip="10.0.0.7", labels={"app.kubernetes.io/instance": "redis"})
    v1 = _FakeV1([pod])
    drv, target, container = dd.resolve_driver("redis", "db", v1, "platform")
    assert isinstance(drv, dd.RedisDriver)
    assert target == "redis-0"


# --- dynamic release-name resolution (release may differ from db_name) --------

def test_resolve_release_name_uses_persisted_release(db):
    from app import models
    db.add(models.InfrastructureComponent(
        name="open-webui", version="1", status="installed", namespace="platform",
        installation_state="completed",
        install_variables_json={"RELEASE_NAME": "owui-prod", "NAMESPACE": "platform"},
    ))
    db.commit()
    assert dd.resolve_release_name(db, "open-webui") == "owui-prod"


def test_resolve_release_name_falls_back_to_db_name(db):
    from app import models
    # no persisted vars at all
    assert dd.resolve_release_name(db, "no-such-component") == "no-such-component"
    # row exists but install_variables_json has no RELEASE_NAME (e.g. redis, which
    # persists OPERATOR_RELEASE_NAME instead)
    db.add(models.InfrastructureComponent(
        name="redis", version="1", status="installed", namespace="platform",
        installation_state="completed",
        install_variables_json={"OPERATOR_RELEASE_NAME": "redis-operator"},
    ))
    # row with an explicitly empty RELEASE_NAME
    db.add(models.InfrastructureComponent(
        name="gitea", version="1", status="installed", namespace="platform",
        installation_state="completed",
        install_variables_json={"RELEASE_NAME": "  "},
    ))
    db.commit()
    assert dd.resolve_release_name(db, "redis") == "redis"
    assert dd.resolve_release_name(db, "gitea") == "gitea"


def test_read_credentials_splits_db_name_and_release():
    calls = []

    class _FakeSecretV1:
        def read_namespaced_secret(self, name=None, namespace=None):
            calls.append(name)
            raise Exception("not found - fall back to defaults")

    drv = dd.get_driver("percona-postgres")

    # Custom release: secret lookup follows the real release; defaults still
    # come from _PG_DEFAULTS keyed by db_name.
    creds = dd.read_credentials(_FakeSecretV1(), "platform", drv, "percona-postgres",
                                release="my-db-custom")
    assert calls == ["my-db-custom-pguser-my-db-custom"]
    assert creds["user"] == "my-db" and creds["dbname"] == "my-db-pg-db"

    # No release passed -> falls back to db_name (pre-existing behavior).
    creds2 = dd.read_credentials(_FakeSecretV1(), "platform", drv, "percona-postgres")
    assert calls[-1] == "percona-postgres-pguser-percona-postgres"
    assert creds2["user"] == "my-db"


def test_resolve_driver_honors_custom_release_for_openwebui():
    pod = _pod("owui-prod-0", env=[], labels={"app.kubernetes.io/instance": "owui-prod"})
    v1 = _FakeV1([pod])
    # Without the real release, the default-name selector finds nothing.
    drv, target, container = dd.resolve_driver("open-webui", "db", v1, "platform")
    assert target is None
    # With the persisted release name threaded through, it resolves correctly.
    drv, target, container = dd.resolve_driver("open-webui", "db", v1, "platform",
                                                release="owui-prod")
    assert isinstance(drv, dd.SqliteDriver)
    assert target == "owui-prod-0"
