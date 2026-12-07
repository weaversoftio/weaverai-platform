"""SBOM center leaked-credential detection: rules, masking, fingerprints, Trivy /
Gitleaks parsing, the native cluster-config scanner, ExposedSecretReport import,
ignores, the /secrets routes and the full scan's new_secrets counter.

No cluster / trivy / network: k8s APIs are SimpleNamespace fakes, trivy is stubbed."""
import json
from types import SimpleNamespace as NS
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import models
from app.database import SessionLocal
from app.main import app as fastapi_app
from app.services import sbom_scheduler, sbom_secrets, sbom_sources, sbom_vuln_service
from app.services.sbom_secrets import _value_hits, mask
from tests.test_sbom_service import _token_headers

# Fake credentials (well-formed for the rules, not real).
FAKE_GH = "ghp_FAKEfakeFAKEfake0123456789abcdefABCD"
FAKE_OPENAI = "sk-proj-FAKEabcdefghijklmnopqrstuvwx"
FAKE_AWS = "AKIAIOSFODNN7EXAMPLE"
URL_PASSWORD = "S3cretPassw0rd"


# --- rules -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,value,rule_id,severity",
    [
        ("OPENAI_API_KEY", FAKE_OPENAI, "openai-key", "HIGH"),
        ("ANTHROPIC", "sk-ant-api03-FAKEabcdefghijklmnopqrstuvwxyz", "anthropic-key", "HIGH"),
        ("SOMETHING", FAKE_AWS, "aws-access-key-id", "HIGH"),  # token patterns match on any name
        ("GH", FAKE_GH, "github-token", "HIGH"),
        ("X", "glpat-abcdefghij0123456789", "gitlab-pat", "HIGH"),
        ("X", "xoxb-1234567890-abcdefghij", "slack-token", "HIGH"),
        ("X", "AIza" + "B" * 35, "google-api-key", "HIGH"),
        ("X", "sk_live_" + "a1" * 12, "stripe-key", "HIGH"),
        ("X", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop", "jwt", "HIGH"),
        ("TLS_KEY", "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----", "private-key", "HIGH"),
        ("DATABASE_URL", f"postgres://app:{URL_PASSWORD}@db:5432/app", "basic-auth-url", "MEDIUM"),
        ("API_TOKEN", "q8Zr2LmNx4Tp", "generic-credential", "MEDIUM"),
        ("DB_PASSWORD", "hunter2hunter2", "generic-credential", "MEDIUM"),
    ],
)
def test_rules_true_positives(name, value, rule_id, severity):
    hits = _value_hits(name, value)
    assert [h.rule_id for h in hits] == [rule_id]
    assert hits[0].severity == severity


@pytest.mark.parametrize(
    "name,value",
    [
        ("DB_PASSWORD", "changeme"),
        ("DB_PASSWORD", "${DB_PASSWORD}"),
        ("DB_PASSWORD", "$(DB_PASSWORD)"),
        ("API_KEY", "<your-api-key>"),
        ("API_KEY", "xxxxxxxxxxxx"),
        ("AUTH_ENABLED", "true"),
        ("TOKEN_TTL", "86400000"),
        ("SECRET", "short"),
        ("AUTH_URL", "https://keycloak.example.com/realms/demo"),
        ("DATABASE_DSN", "postgres://app@db:5432/app"),  # user, no password
        ("DATABASE_DSN", "postgres://app:${DB_PASS}@db:5432/app"),
        ("PASSWORD_FILE", "/run/secrets/db-password"),
        ("LOG_FORMAT", "json-verbose-mode"),  # not a credential name
    ],
)
def test_rules_false_positives(name, value):
    assert _value_hits(name, value) == []


def test_url_with_password_is_masked():
    hit = _value_hits("DATABASE_URL", f"postgres://app:{URL_PASSWORD}@db/app")[0]
    assert URL_PASSWORD not in hit.masked
    assert "Passw0rd" not in hit.masked


# --- masking + fingerprints ------------------------------------------------------------


def test_mask_never_reveals_trailing_chars():
    assert mask(FAKE_AWS) == "AKIA********"
    assert mask("abcdefghijk") == "********"  # < 12 chars: nothing kept
    assert mask("short") == "*****"
    assert mask("") == ""
    for value in (FAKE_GH, FAKE_OPENAI, "abcdefghijklmnopqrstuvwxyz", "abcdefghijkl"):
        masked = mask(value)
        assert len(masked) <= 12
        assert masked[4:] == "*" * len(masked[4:])
        assert value[-4:] not in masked


def test_private_key_mask_shows_header_only():
    hit = _value_hits("K", "-----BEGIN EC PRIVATE KEY-----\nMHcCAQEEIFAKEFAKE\n-----END EC PRIVATE KEY-----")[0]
    assert hit.masked == "-----BEGIN EC PRIVATE KEY-----********"


def test_fingerprint_is_stable_and_value_sensitive():
    a = sbom_secrets.collect_cluster_config_findings(_fake_core_api())
    b = sbom_secrets.collect_cluster_config_findings(_fake_core_api())
    assert {f["fingerprint"] for f in a["apps"]} == {f["fingerprint"] for f in b["apps"]}
    assert all(sbom_secrets.FINGERPRINT_RE.match(f["fingerprint"]) for f in a["apps"])
    changed = sbom_secrets.collect_cluster_config_findings(_fake_core_api(openai=FAKE_OPENAI + "Z"))
    assert {f["fingerprint"] for f in changed["apps"]} != {f["fingerprint"] for f in a["apps"]}


# --- Trivy / Gitleaks parsing --------------------------------------------------------------

TRIVY_REPORT = {
    "SchemaVersion": 2,
    "ArtifactName": "weaverai-registry.local/apps/demo:1.0",
    "Results": [
        {
            "Target": "/app/.env",
            "Class": "secret",
            "Secrets": [
                {
                    "RuleID": "aws-access-key-id",
                    "Category": "AWS",
                    "Severity": "CRITICAL",
                    "Title": "AWS Access Key ID",
                    "StartLine": 3,
                    "EndLine": 3,
                    "Match": "AWS_ACCESS_KEY_ID=********************",
                    "Layer": {"Digest": "sha256:abc", "CreatedBy": "COPY . /app # buildkit"},
                },
                {
                    "RuleID": "private-key",
                    "Category": "AsymmetricPrivateKey",
                    "Severity": "HIGH",
                    "Title": "Asymmetric Private Key",
                    "StartLine": 1,
                    "Match": "-----BEGIN RSA PRIVATE KEY-----*****",
                },
            ],
        },
        {"Target": "requirements.txt", "Class": "lang-pkgs"},
    ],
}


def test_parse_trivy_secrets():
    findings = sbom_secrets.parse_trivy_secrets(
        TRIVY_REPORT, source="registry", product="apps/demo", source_kind="image"
    )
    assert len(findings) == 2
    aws = next(f for f in findings if f["rule_id"] == "aws-access-key-id")
    assert aws["severity"] == "CRITICAL"
    assert aws["title"] == "AWS Access Key ID"
    assert aws["file"] == "/app/.env" and aws["line"] == 3
    assert aws["masked"] == "AWS_ACCESS_KEY_ID=********************"
    assert aws["layer"] == "COPY . /app # buildkit"
    assert aws["source_kind"] == "image"
    assert "Revoke and rotate this key in AWS" in aws["remediation"]
    assert "Rebuild the image" in aws["remediation"]
    pk = next(f for f in findings if f["rule_id"] == "private-key")
    assert pk["remediation"].startswith("Treat this key as compromised")
    assert "Rebuild the image" not in pk["remediation"]  # no layer known


def test_trivy_match_is_resanitized():
    report = {"Results": [{"Target": "x", "Secrets": [{"RuleID": "generic", "Match": f"token={FAKE_GH}"}]}]}
    f = sbom_secrets.parse_trivy_secrets(report, source="upload", product="p", source_kind="report")[0]
    assert FAKE_GH not in f["masked"]


def _gitleaks_report() -> List[Dict[str, Any]]:
    return [
        {
            "RuleID": "github-pat",
            "Description": "GitHub Personal Access Token",
            "File": "deploy/config.py",
            "StartLine": 12,
            "Secret": FAKE_GH,
            "Match": f'GITHUB_TOKEN = "{FAKE_GH}"',
            "Fingerprint": "abc123:deploy/config.py:github-pat:12",
            "Commit": "abc123def4567890abc123def4567890abc123de",
            "Author": "Dev", "Email": "dev@example.com",
        }
    ]


def test_parse_gitleaks_masks_and_drops_raw():
    findings = sbom_secrets.parse_gitleaks(_gitleaks_report(), source="upload", product="repo")
    assert len(findings) == 1
    f = findings[0]
    assert f["rule_id"] == "github-pat"
    assert f["title"] == "GitHub Personal Access Token"
    assert f["masked"] == "ghp_********"
    assert f["location"] == "deploy/config.py:12" and f["line"] == 12
    assert f["commit"] == "abc123def4567890abc123def4567890abc123de"
    assert f["severity"] == "HIGH"
    assert f["source_kind"] == "report"
    assert "GitHub" in f["remediation"]
    blob = json.dumps(findings)
    assert FAKE_GH not in blob and "dev@example.com" not in blob


def test_parse_report_rejects_unknown_and_bad_json():
    with pytest.raises(sbom_secrets.SecretReportParseError):
        sbom_secrets.parse_report({"bomFormat": "CycloneDX"}, source="upload", product="p")
    with pytest.raises(sbom_secrets.SecretReportParseError) as exc:
        sbom_secrets.load_report_bytes(f'[{{"Secret": "{FAKE_GH}"'.encode())
    assert FAKE_GH not in str(exc.value)
    assert sbom_secrets.load_report_bytes(b"\xef\xbb\xbf[]") == []  # UTF-8 BOM tolerated


# --- native cluster-config scanner ----------------------------------------------------------


def _env(name: str, value: Any = None, value_from: Any = None) -> NS:
    return NS(name=name, value=value, value_from=value_from)


def _pod(ns: str, name: str, containers: List[NS], owner: Any = None, labels: Any = None, init: Any = None) -> NS:
    return NS(
        metadata=NS(namespace=ns, name=name, labels=labels or {}, owner_references=owner or []),
        spec=NS(containers=containers, init_containers=init or []),
    )


def _fake_core_api(openai: str = FAKE_OPENAI) -> Any:
    rs_owner = [NS(kind="ReplicaSet", name="openwebui-7d9f8c6b5", controller=True)]
    labels = {"pod-template-hash": "7d9f8c6b5"}
    app_container = NS(
        name="app",
        env=[
            _env("OPENAI_API_KEY", openai),
            _env("DB_PASSWORD", value_from=NS(secret_key_ref=NS(name="db", key="password"))),
            _env("LOG_LEVEL", "debug"),
        ],
    )
    pods = [
        _pod("apps", "openwebui-7d9f8c6b5-aaaaa", [app_container], rs_owner, labels),
        _pod("apps", "openwebui-7d9f8c6b5-bbbbb", [app_container], rs_owner, labels),  # replica: deduped
        _pod(
            "apps", "worker-0", [NS(name="w", env=[])],
            [NS(kind="StatefulSet", name="worker", controller=True)],
            init=[NS(name="migrate", env=[_env("API_TOKEN", "q8Zr2LmNx4Tp")])],
        ),
        _pod("kube-system", "aws-node", [NS(name="n", env=[_env("AWS_KEY", FAKE_AWS)])]),  # excluded
    ]
    cms = [
        NS(
            metadata=NS(namespace="apps", name="litellm-config"),
            data={
                "database_url": f"postgresql://app:{URL_PASSWORD}@db:5432/app",
                "config.yaml": f"general_settings:\n  master_key: {FAKE_OPENAI}\n  log_level: info\n",
                "app_secret_name": "${SECRET_NAME}",
            },
        ),
        NS(metadata=NS(namespace="kube-public", name="cluster-info"), data={"api_key": FAKE_GH}),
    ]

    class FakeCoreV1Api:
        def list_pod_for_all_namespaces(self) -> NS:
            return NS(items=pods)

        def list_config_map_for_all_namespaces(self) -> NS:
            return NS(items=cms)

    return FakeCoreV1Api()


def test_cluster_config_scan_findings():
    by_ns = sbom_secrets.collect_cluster_config_findings(_fake_core_api())
    assert set(by_ns) == {"apps"}  # kube-system / kube-public excluded
    locations = {f["location"]: f for f in by_ns["apps"]}
    assert set(locations) == {
        "Deployment/openwebui · container app · env OPENAI_API_KEY",
        "StatefulSet/worker · init container migrate · env API_TOKEN",
        "ConfigMap/litellm-config · key database_url",
        "ConfigMap/litellm-config · key config.yaml",
    }
    env = locations["Deployment/openwebui · container app · env OPENAI_API_KEY"]
    assert env["severity"] == "HIGH" and env["rule_id"] == "openai-key"
    assert env["category"] == "kubernetes" and env["source_kind"] == "cluster-config"
    assert env["remediation"].startswith("Move this value into a Kubernetes Secret")
    assert locations["StatefulSet/worker · init container migrate · env API_TOKEN"]["severity"] == "MEDIUM"
    blob = json.dumps(by_ns)
    for raw in (FAKE_OPENAI, URL_PASSWORD, FAKE_AWS, FAKE_GH, "q8Zr2LmNx4Tp"):
        assert raw not in blob


def test_workload_owner_resolution():
    assert sbom_secrets.workload_owner(_pod("a", "p", [], [NS(kind="ReplicaSet", name="web-5f6d", controller=True)],
                                            {"pod-template-hash": "5f6d"})) == ("Deployment", "web")
    assert sbom_secrets.workload_owner(_pod("a", "p", [], [NS(kind="DaemonSet", name="agent", controller=True)])) \
        == ("DaemonSet", "agent")
    assert sbom_secrets.workload_owner(_pod("a", "p", [], [NS(kind="Job", name="backup-28912345", controller=True)])) \
        == ("CronJob", "backup")
    assert sbom_secrets.workload_owner(_pod("a", "lonely", [])) == ("Pod", "lonely")


def test_scan_cluster_config_creates_namespace_documents(db):
    docs = sbom_secrets.scan_cluster_config(db, core_api=_fake_core_api())
    assert [(d.source, d.product) for d in docs] == [("cluster-config", "apps")]
    doc = docs[0]
    assert doc.secret_count == 4 and doc.secrets_status == "ready" and doc.component_count == 0
    # Re-running updates the same document instead of creating another.
    sbom_secrets.scan_cluster_config(db, core_api=_fake_core_api())
    assert db.query(models.SbomDocument).filter(models.SbomDocument.source == "cluster-config").count() == 1


def test_cluster_config_route_conflict_without_cluster(db):
    client = TestClient(fastapi_app)
    resp = client.post("/api/sbom/cluster/config-scan", headers=_token_headers(db, "admin", ""))
    assert resp.status_code == 409


# --- trivy-operator ExposedSecretReport import -------------------------------------------------


def _exposed(image_repo: str, tag: str, secrets: List[Dict[str, Any]], ns: str = "apps") -> Dict[str, Any]:
    return {
        "metadata": {"namespace": ns},
        "report": {
            "registry": {"server": "ghcr.io"},
            "artifact": {"repository": image_repo, "tag": tag},
            "secrets": secrets,
        },
    }


def test_exposed_secret_report_import_attaches_to_cluster_documents(db, monkeypatch):
    sbom_report = {
        "metadata": {"namespace": "apps"},
        "report": {
            "registry": {"server": "ghcr.io"},
            "artifact": {"repository": "acme/web", "tag": "1.0"},
            "components": {"bomFormat": "CycloneDX", "components": [
                {"type": "library", "name": "requests", "version": "2.25.0", "purl": "pkg:pypi/requests@2.25.0"}
            ]},
        },
    }
    secret = {"target": "/app/.env", "ruleID": "github-pat", "title": "GitHub PAT", "category": "GitHub",
              "severity": "CRITICAL", "match": "GITHUB_TOKEN=****************"}

    class FakeCustomObjects:
        def list_cluster_custom_object(self, group, version, plural):
            if plural == "sbomreports":
                return {"items": [sbom_report]}
            assert plural == "exposedsecretreports"
            return {"items": [_exposed("acme/web", "1.0", [secret]), _exposed("acme/worker", "2.0", [secret], "jobs")]}

    monkeypatch.setattr(sbom_sources, "is_trivy_operator_installed", lambda db: True)
    monkeypatch.setattr(sbom_sources, "_custom_objects_api", lambda db: FakeCustomObjects())
    docs = sbom_sources.import_cluster_documents(db, submit=False)

    by_ref = {d.image_ref: d for d in docs}
    web = by_ref["ghcr.io/acme/web:1.0"]
    assert web.component_count == 1 and web.secret_count == 1 and web.secrets_status == "ready"
    finding = sbom_secrets.document_secrets(web)[0]
    assert finding["rule_id"] == "github-pat" and finding["source_kind"] == "image"
    assert finding["file"] == "/app/.env"
    worker = by_ref["ghcr.io/acme/worker:2.0"]  # no SbomReport -> created, zero components
    assert worker.source == "cluster" and worker.component_count == 0 and worker.status == "ready"
    assert worker.secret_count == 1 and json.loads(worker.namespaces_json) == ["jobs"]


# --- registry image secret scan ---------------------------------------------------------------


def _registry_doc(db) -> models.SbomDocument:
    doc = models.SbomDocument(source="registry", product="apps/demo", version="1.0",
                              image_ref="weaverai-registry.local/apps/demo:1.0", status="pending")
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def test_registry_scan_runs_secret_scan(db, monkeypatch):
    doc = _registry_doc(db)
    monkeypatch.setattr(sbom_sources, "generate_image_sbom",
                        lambda db, ref: json.dumps({"bomFormat": "CycloneDX", "components": []}).encode())
    monkeypatch.setattr(sbom_sources, "generate_image_secrets", lambda db, ref: json.dumps(TRIVY_REPORT).encode())
    monkeypatch.setattr(sbom_vuln_service, "analyze_components", lambda comps: [])
    sbom_sources._run_registry_scan(doc.id)
    db.expire_all()
    doc = db.get(models.SbomDocument, doc.id)
    assert doc.status == "ready"
    assert doc.secrets_status == "ready" and doc.secret_count == 2


def test_registry_secret_scan_failure_does_not_fail_sbom(db, monkeypatch):
    doc = _registry_doc(db)

    def boom(db, ref):
        raise sbom_sources.SbomSourceError(f"trivy exited with code 1: leaked {FAKE_GH}")

    monkeypatch.setattr(sbom_sources, "generate_image_sbom",
                        lambda db, ref: json.dumps({"bomFormat": "CycloneDX", "components": []}).encode())
    monkeypatch.setattr(sbom_sources, "generate_image_secrets", boom)
    monkeypatch.setattr(sbom_vuln_service, "analyze_components", lambda comps: [])
    sbom_sources._run_registry_scan(doc.id)
    db.expire_all()
    doc = db.get(models.SbomDocument, doc.id)
    assert doc.status == "ready"
    assert doc.secrets_status == "error"
    assert "trivy exited" in (doc.secrets_error or "") and FAKE_GH not in (doc.secrets_error or "")


# --- routes: upload, raw-secret-never-stored, filters, ignores -----------------------------------


def _upload(client: TestClient, headers: Dict[str, str], payload: Any, product: str = "repo", version: str = "main"):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return client.post(
        "/api/sbom/secrets/upload",
        headers=headers,
        files={"file": ("report.json", body, "application/json")},
        data={"product": product, "version": version},
    )


def test_gitleaks_upload_never_stores_raw_secret(db):
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")
    resp = _upload(client, admin, b"\xef\xbb\xbf" + json.dumps(_gitleaks_report()).encode())
    assert resp.status_code == 201, resp.text
    assert FAKE_GH not in resp.text
    summary = resp.json()
    assert summary["source"] == "upload" and summary["secret_count"] == 1
    assert summary["secrets_status"] == "ready" and summary["secrets_scanned_at"]

    db.expire_all()
    doc = db.get(models.SbomDocument, summary["id"])
    row = {c.name: getattr(doc, c.name) for c in models.SbomDocument.__table__.columns}
    assert FAKE_GH not in json.dumps(row, default=str)
    assert FAKE_GH not in doc.secrets_json and FAKE_GH not in doc.findings_json
    assert doc.raw_path is None

    listing = client.get("/api/sbom/secrets", headers=admin)
    assert listing.status_code == 200
    assert FAKE_GH not in listing.text
    assert listing.json()[0]["masked"] == "ghp_********"
    detail = client.get(f"/api/sbom/documents/{doc.id}", headers=admin)
    assert FAKE_GH not in detail.text

    # Same product+version attaches to the same document.
    again = _upload(client, admin, _gitleaks_report())
    assert again.json()["id"] == doc.id


def test_upload_validation(db):
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")
    assert _upload(client, admin, b"not json").status_code == 400
    assert _upload(client, admin, {"bomFormat": "CycloneDX"}).status_code == 400
    assert _upload(client, admin, [], product="  ").status_code == 400
    big = b"[" + b" " * (20 * 1024 * 1024) + b"]"
    assert _upload(client, admin, big).status_code == 413


def _seed_two_products(db):
    ignored: set = set()
    a = models.SbomDocument(source="upload", product="alpha", version="1", status="ready")
    b = models.SbomDocument(source="registry", product="beta", version="2", status="ready",
                            image_ref="weaverai-registry.local/beta:2")
    db.add_all([a, b])
    db.flush()
    trivy = sbom_secrets.parse_trivy_secrets(TRIVY_REPORT, source="upload", product="alpha", source_kind="report")
    sbom_secrets.apply_secrets(a, trivy, ignored=ignored)
    gl = sbom_secrets.parse_gitleaks(_gitleaks_report(), source="registry", product="beta")
    sbom_secrets.apply_secrets(b, gl + [trivy[0]], ignored=ignored)  # shared fingerprint across products
    db.commit()
    return a, b, trivy, gl


def test_secrets_listing_filters(db):
    a, b, trivy, gl = _seed_two_products(db)
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")

    rows = client.get("/api/sbom/secrets", headers=admin).json()
    assert len(rows) == 3
    assert [r["severity"] for r in rows] == ["CRITICAL", "HIGH", "HIGH"]  # severity desc, then title
    assert [r["title"] for r in rows[1:]] == sorted(r["title"] for r in rows[1:])
    shared = next(r for r in rows if r["fingerprint"] == trivy[0]["fingerprint"])
    assert {(p["product"], p["source"]) for p in shared["products"]} == {("alpha", "upload"), ("beta", "registry")}

    only_b = client.get(f"/api/sbom/secrets?product_id={b.id}", headers=admin).json()
    assert len(only_b) == 2 and all(r["products"] == [
        {"id": b.id, "product": "beta", "version": "2", "source": "registry"}] for r in only_b)
    assert [r["rule_id"] for r in client.get("/api/sbom/secrets?q=github", headers=admin).json()] == ["github-pat"]
    assert client.get("/api/sbom/secrets?q=nomatch", headers=admin).json() == []


def test_ignore_and_unignore_affect_counts_and_summary(db):
    a, b, trivy, gl = _seed_two_products(db)
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")
    fp = trivy[0]["fingerprint"]

    assert client.get("/api/sbom/summary", headers=admin).json()["secrets"] == {
        "total": 3, "critical": 1, "high": 2, "medium": 0, "low": 0, "unknown": 0}

    resp = client.post(f"/api/sbom/secrets/{fp}/ignore", headers=admin, json={"reason": "  test fixture  "})
    assert resp.status_code == 204
    secrets = client.get("/api/sbom/summary", headers=admin).json()["secrets"]
    assert secrets["total"] == 2 and secrets["critical"] == 0
    db.expire_all()
    assert db.get(models.SbomDocument, a.id).secret_count == 1
    assert db.get(models.SbomDocument, b.id).secret_count == 1
    assert fp not in {r["fingerprint"] for r in client.get("/api/sbom/secrets", headers=admin).json()}
    shown = {r["fingerprint"]: r for r in client.get("/api/sbom/secrets?include_ignored=true", headers=admin).json()}
    assert shown[fp]["ignored"] is True and shown[fp]["ignored_reason"] == "test fixture"
    row = db.query(models.SbomSecretIgnore).filter_by(fingerprint=fp).one()
    assert row.ignored_by and row.reason == "test fixture"

    assert client.delete(f"/api/sbom/secrets/{fp}/ignore", headers=admin).status_code == 204
    assert client.get("/api/sbom/summary", headers=admin).json()["secrets"]["total"] == 3
    db.expire_all()
    assert db.get(models.SbomDocument, a.id).secret_count == 2


def test_ignore_validation(db):
    _seed_two_products(db)
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")
    assert client.post("/api/sbom/secrets/NOT-A-FP/ignore", headers=admin, json={"reason": "x"}).status_code == 422
    assert client.post("/api/sbom/secrets/" + "a" * 17 + "/ignore", headers=admin,
                       json={"reason": "x"}).status_code == 422
    assert client.delete("/api/sbom/secrets/ABCDEF0123456789/ignore", headers=admin).status_code == 422
    fp = "0" * 16
    assert client.post(f"/api/sbom/secrets/{fp}/ignore", headers=admin, json={"reason": "x"}).status_code == 404
    real = client.get("/api/sbom/secrets", headers=admin).json()[0]["fingerprint"]
    assert client.post(f"/api/sbom/secrets/{real}/ignore", headers=admin, json={"reason": "   "}).status_code == 422
    assert client.post(f"/api/sbom/secrets/{real}/ignore", headers=admin,
                       json={"reason": "r" * 301}).status_code == 422
    assert client.post(f"/api/sbom/secrets/{real}/ignore", headers=admin,
                       json={"reason": "r" * 300}).status_code == 204


def test_viewer_is_forbidden_on_secrets(db):
    client = TestClient(fastapi_app)
    viewer = _token_headers(db, "viewer", "sbom-secrets-viewer")
    assert client.get("/api/sbom/secrets", headers=viewer).status_code == 403
    assert client.post("/api/sbom/secrets/" + "a" * 16 + "/ignore", headers=viewer,
                       json={"reason": "x"}).status_code == 403
    assert client.post("/api/sbom/cluster/config-scan", headers=viewer).status_code == 403


# --- full scan ------------------------------------------------------------------------------------


def test_full_scan_sets_new_secrets(db, monkeypatch):
    doc = models.SbomDocument(source="upload", product="p", version="1", status="ready")
    db.add(doc)
    db.flush()
    sbom_secrets.apply_secrets(doc, sbom_secrets.parse_gitleaks(_gitleaks_report(), source="upload", product="p"),
                               ignored=set())
    db.commit()

    def fake_run(doc_id, regenerate=False):
        s = SessionLocal()
        try:
            d = s.get(models.SbomDocument, doc_id)
            findings = sbom_secrets.document_secrets(d) + sbom_secrets.parse_trivy_secrets(
                TRIVY_REPORT, source="upload", product="p", source_kind="report")
            sbom_secrets.apply_secrets(d, findings, ignored=set())
            s.commit()
        finally:
            s.close()
        return True

    monkeypatch.setattr(sbom_sources, "run_document_now", fake_run)
    monkeypatch.setattr(sbom_scheduler, "is_trivy_operator_installed", lambda db: False)
    assert sbom_scheduler.claim_run(db, "manual") is True
    sbom_scheduler.run_full_scan()
    state = sbom_scheduler.state_dict(db)
    assert state["last_result"] == "completed"
    assert state["new_secrets"] == 2
    assert state["error"] is None  # no cluster connected: config scan silently skipped


def test_full_scan_cluster_config_failure_is_a_note(db, monkeypatch):
    def boom(db, core_api=None):
        raise sbom_secrets.SecretScanError("Error reading cluster configuration: 403 Forbidden")

    monkeypatch.setattr(sbom_secrets, "scan_cluster_config", boom)
    monkeypatch.setattr(sbom_sources, "run_document_now", lambda doc_id, regenerate=False: True)
    monkeypatch.setattr(sbom_scheduler, "is_trivy_operator_installed", lambda db: False)
    assert sbom_scheduler.claim_run(db, "manual") is True
    sbom_scheduler.run_full_scan()
    state = sbom_scheduler.state_dict(db)
    assert state["last_result"] == "completed"
    assert "Cluster configuration scan failed" in (state["error"] or "")
