"""Unit tests for security_audit_service.

Kubernetes API calls are exercised by monkeypatching the `kubernetes.client`
API class constructors the service instantiates per call (mirrors
gpu_operator_service's per-call ApiClient pattern); a real
`models.Cluster(is_connected=True)` row is inserted so
`get_current_cluster_info` resolves normally.
"""
from types import SimpleNamespace

import pytest
from kubernetes.client.rest import ApiException

from app import models
from app.services import security_audit_service as sas


def _connect_cluster(db):
    db.add(models.Cluster(name="c1", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.commit()


def _install_trivy(db):
    db.add(models.InfrastructureComponent(
        name=sas.TRIVY_OPERATOR_COMPONENT_NAME, version="1.0", status="installed", namespace="trivy-system",
    ))
    db.commit()


def _rule(verbs=None, resources=None, api_groups=None):
    return SimpleNamespace(verbs=verbs or [], resources=resources or [], api_groups=api_groups or [])


def _cluster_role(name, rules):
    return SimpleNamespace(metadata=SimpleNamespace(name=name), rules=rules)


def _role_ref(kind, name):
    return SimpleNamespace(kind=kind, name=name)


def _subject(kind="ServiceAccount", name="default", namespace="platform"):
    return SimpleNamespace(kind=kind, name=name, namespace=namespace)


def _cluster_role_binding(name, role_ref, subjects):
    return SimpleNamespace(metadata=SimpleNamespace(name=name), role_ref=role_ref, subjects=subjects)


def _role_binding(name, namespace, role_ref, subjects):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, namespace=namespace), role_ref=role_ref, subjects=subjects,
    )


# --- is_trivy_operator_installed ---------------------------------------------

def test_is_trivy_operator_installed_false_by_default(db):
    assert sas.is_trivy_operator_installed(db) is False


def test_is_trivy_operator_installed_true(db):
    _install_trivy(db)
    assert sas.is_trivy_operator_installed(db) is True


# --- get_rbac_findings --------------------------------------------------------

def test_get_rbac_findings_no_cluster_is_unavailable_not_a_crash(db):
    result = sas.get_rbac_findings(db)
    assert result["available"] is False
    assert "No cluster connected" in result["error"]
    assert result["findings"] == []


def test_get_rbac_findings_flags_cluster_admin_and_wildcard_bindings(db, monkeypatch):
    _connect_cluster(db)

    class _FakeRbacApi:
        def __init__(self, api_client):
            pass

        def list_cluster_role(self):
            return SimpleNamespace(items=[
                _cluster_role("view", [_rule(verbs=["get", "list"], resources=["pods"])]),
                _cluster_role("god-mode", [_rule(verbs=["*"], resources=["*"], api_groups=["*"])]),
            ])

        def list_cluster_role_binding(self):
            return SimpleNamespace(items=[
                _cluster_role_binding("admin-binding", _role_ref("ClusterRole", "cluster-admin"), [_subject()]),
                _cluster_role_binding("god-binding", _role_ref("ClusterRole", "god-mode"), [_subject()]),
                _cluster_role_binding("view-binding", _role_ref("ClusterRole", "view"), [_subject()]),
            ])

        def list_role_binding_for_all_namespaces(self):
            return SimpleNamespace(items=[])

        def list_role_for_all_namespaces(self):
            return SimpleNamespace(items=[])

    monkeypatch.setattr(sas.client, "RbacAuthorizationV1Api", _FakeRbacApi)

    result = sas.get_rbac_findings(db)
    assert result["available"] is True
    kinds_names = {(f["kind"], f["name"]) for f in result["findings"]}
    assert ("ClusterRole", "god-mode") in kinds_names
    assert ("ClusterRoleBinding", "admin-binding") in kinds_names
    assert ("ClusterRoleBinding", "god-binding") in kinds_names
    assert ("ClusterRoleBinding", "view-binding") not in kinds_names


def test_get_rbac_findings_flags_namespaced_wildcard_role_binding(db, monkeypatch):
    _connect_cluster(db)

    class _FakeRbacApi:
        def __init__(self, api_client):
            pass

        def list_cluster_role(self):
            return SimpleNamespace(items=[])

        def list_cluster_role_binding(self):
            return SimpleNamespace(items=[])

        def list_role_binding_for_all_namespaces(self):
            return SimpleNamespace(items=[
                _role_binding("dangerous-rb", "platform", _role_ref("Role", "wildcard-role"), [_subject()]),
                _role_binding("safe-rb", "platform", _role_ref("Role", "safe-role"), [_subject()]),
            ])

        def list_role_for_all_namespaces(self):
            return SimpleNamespace(items=[
                SimpleNamespace(
                    metadata=SimpleNamespace(namespace="platform", name="wildcard-role"),
                    rules=[_rule(verbs=["*"])],
                ),
                SimpleNamespace(
                    metadata=SimpleNamespace(namespace="platform", name="safe-role"),
                    rules=[_rule(verbs=["get"])],
                ),
            ])

    monkeypatch.setattr(sas.client, "RbacAuthorizationV1Api", _FakeRbacApi)

    result = sas.get_rbac_findings(db)
    names = {f["name"] for f in result["findings"]}
    assert "dangerous-rb" in names
    assert "safe-rb" not in names


# --- get_network_policy_coverage ---------------------------------------------

def test_get_network_policy_coverage_no_cluster_is_unavailable(db):
    result = sas.get_network_policy_coverage(db)
    assert result["available"] is False
    assert result["namespaces_without_policies"] == []


def test_get_network_policy_coverage_reports_namespaces_without_policies(db, monkeypatch):
    _connect_cluster(db)

    class _FakeCoreApi:
        def __init__(self, api_client):
            pass

        def list_namespace(self):
            return SimpleNamespace(items=[
                SimpleNamespace(metadata=SimpleNamespace(name="platform")),
                SimpleNamespace(metadata=SimpleNamespace(name="unprotected")),
                SimpleNamespace(metadata=SimpleNamespace(name="kube-system")),
            ])

    class _FakeNetworkingApi:
        def __init__(self, api_client):
            pass

        def list_network_policy_for_all_namespaces(self):
            return SimpleNamespace(items=[
                SimpleNamespace(metadata=SimpleNamespace(namespace="platform")),
            ])

    monkeypatch.setattr(sas.client, "CoreV1Api", _FakeCoreApi)
    monkeypatch.setattr(sas.client, "NetworkingV1Api", _FakeNetworkingApi)

    result = sas.get_network_policy_coverage(db)
    assert result["available"] is True
    # kube-system excluded by default; platform has a policy; unprotected doesn't.
    assert result["namespaces_without_policies"] == ["unprotected"]
    assert "no NetworkPolicy" in result["note"] or "NetworkPolicy objects found" in result["note"]


# --- get_workload_hardening_findings ------------------------------------------

def _container(name, privileged=None, run_as_non_root=None, allow_priv_esc=None, limits=None):
    security_context = None
    if privileged is not None or run_as_non_root is not None or allow_priv_esc is not None:
        security_context = SimpleNamespace(
            privileged=privileged, run_as_non_root=run_as_non_root, allow_privilege_escalation=allow_priv_esc,
        )
    resources = SimpleNamespace(limits=limits) if limits is not None else SimpleNamespace(limits=None)
    return SimpleNamespace(name=name, security_context=security_context, resources=resources)


def test_get_workload_hardening_findings_no_cluster_is_unavailable(db):
    result = sas.get_workload_hardening_findings(db)
    assert result["available"] is False
    assert result["findings"] == []


def test_get_workload_hardening_findings_flags_privileged_and_missing_limits(db, monkeypatch):
    _connect_cluster(db)

    bad_pod = SimpleNamespace(
        metadata=SimpleNamespace(namespace="platform", name="bad-pod"),
        spec=SimpleNamespace(
            security_context=SimpleNamespace(run_as_non_root=None),
            containers=[_container("app", privileged=True, allow_priv_esc=True, limits=None)],
            init_containers=[],
        ),
    )
    good_pod = SimpleNamespace(
        metadata=SimpleNamespace(namespace="platform", name="good-pod"),
        spec=SimpleNamespace(
            security_context=SimpleNamespace(run_as_non_root=True),
            containers=[_container(
                "app", privileged=False, run_as_non_root=True, allow_priv_esc=False,
                limits={"cpu": "500m", "memory": "256Mi"},
            )],
            init_containers=[],
        ),
    )

    class _FakeCoreApi:
        def __init__(self, api_client):
            pass

        def list_pod_for_all_namespaces(self):
            return SimpleNamespace(items=[bad_pod, good_pod])

    monkeypatch.setattr(sas.client, "CoreV1Api", _FakeCoreApi)

    result = sas.get_workload_hardening_findings(db)
    assert result["available"] is True
    pods_flagged = {f["pod"] for f in result["findings"]}
    assert "bad-pod" in pods_flagged
    assert "good-pod" not in pods_flagged
    bad_finding = next(f for f in result["findings"] if f["pod"] == "bad-pod")
    assert "privileged: true" in bad_finding["issues"]
    assert "allowPrivilegeEscalation: true" in bad_finding["issues"]
    assert "missing resources.limits.cpu" in bad_finding["issues"]
    assert "missing resources.limits.memory" in bad_finding["issues"]


# --- get_image_vulnerabilities -------------------------------------------------

def test_get_image_vulnerabilities_not_installed_gives_clear_message(db):
    result = sas.get_image_vulnerabilities(db)
    assert result["available"] is False
    assert "trivy-operator is not installed" in result["error"]
    assert result["images"] == []


def test_get_image_vulnerabilities_no_reports_yet_is_pending_not_clean(db, monkeypatch):
    _install_trivy(db)
    _connect_cluster(db)

    class _FakeCustomObjectsApi:
        def __init__(self, api_client):
            pass

        def list_cluster_custom_object(self, group, version, plural):
            return {"items": []}

    monkeypatch.setattr(sas.client, "CustomObjectsApi", _FakeCustomObjectsApi)

    result = sas.get_image_vulnerabilities(db)
    assert result["available"] is True
    assert result["images"] == []
    assert "pending" in result["note"]


def test_get_image_vulnerabilities_distinguishes_clean_report_from_pending(db, monkeypatch):
    _install_trivy(db)
    _connect_cluster(db)

    clean_report = {
        "metadata": {"namespace": "platform", "labels": {}},
        "report": {
            "artifact": {"repository": "myapp/clean-image", "tag": "v1"},
            "vulnerabilities": [
                {"vulnerabilityID": "CVE-1", "severity": "LOW"},
            ],
        },
    }
    vulnerable_report = {
        "metadata": {"namespace": "platform", "labels": {}},
        "report": {
            "artifact": {"repository": "myapp/vulnerable-image", "tag": "v2"},
            "vulnerabilities": [
                {"vulnerabilityID": "CVE-2", "severity": "CRITICAL", "title": "bad", "installedVersion": "1.0", "fixedVersion": "1.1"},
                {"vulnerabilityID": "CVE-3", "severity": "LOW"},
            ],
        },
    }

    class _FakeCustomObjectsApi:
        def __init__(self, api_client):
            pass

        def list_cluster_custom_object(self, group, version, plural):
            return {"items": [clean_report, vulnerable_report]}

    monkeypatch.setattr(sas.client, "CustomObjectsApi", _FakeCustomObjectsApi)

    result = sas.get_image_vulnerabilities(db, severity_threshold="HIGH")
    assert result["available"] is True
    images_by_name = {i["image"]: i for i in result["images"]}

    # Report exists, but nothing at/above HIGH -> explicitly "clean", not absent.
    assert "myapp/clean-image:v1" in images_by_name
    assert images_by_name["myapp/clean-image:v1"]["matching_vulnerability_count"] == 0

    # Report exists with one matching (CRITICAL) vulnerability.
    vulnerable = images_by_name["myapp/vulnerable-image:v2"]
    assert vulnerable["matching_vulnerability_count"] == 1
    assert vulnerable["vulnerabilities"][0]["vulnerability_id"] == "CVE-2"


def test_get_image_vulnerabilities_404_crd_missing_is_pending_not_clean(db, monkeypatch):
    _install_trivy(db)
    _connect_cluster(db)

    class _FakeCustomObjectsApi:
        def __init__(self, api_client):
            pass

        def list_cluster_custom_object(self, group, version, plural):
            raise ApiException(status=404, reason="not found")

    monkeypatch.setattr(sas.client, "CustomObjectsApi", _FakeCustomObjectsApi)

    result = sas.get_image_vulnerabilities(db)
    assert result["available"] is True
    assert result["images"] == []
    assert "pending" in result["note"]
