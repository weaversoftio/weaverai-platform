"""Security Center: Kubernetes permissions & isolation (k8s_posture_service +
k8s_netprobe_service + the /api/security-audit routes). All Kubernetes access goes
through fakes shaped like the kubernetes client models (SimpleNamespace)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest
from fastapi.testclient import TestClient
from kubernetes.client.rest import ApiException

from app import models
from app.main import app as fastapi_app
from app.services import auth_service
from app.services import k8s_netprobe_service as netprobe
from app.services import k8s_posture_service as posture


@pytest.fixture(autouse=True)
def _clear_cache():
    posture.clear_cache()
    yield
    posture.clear_cache()


# --- fake objects -----------------------------------------------------------------------


def md(name, namespace=None, labels=None, owners=None, created=None):
    return NS(name=name, namespace=namespace, labels=labels or {}, owner_references=owners or [],
              creation_timestamp=created)


def owner(kind, name):
    return NS(kind=kind, name=name, controller=True)


def sel(match_labels=None, match_expressions=None):
    return NS(match_labels=match_labels, match_expressions=match_expressions)


def rule(verbs, resources, groups=("",), resource_names=None):
    return NS(verbs=list(verbs), resources=list(resources), api_groups=list(groups), resource_names=resource_names)


def role(name, rules, namespace=None):
    return NS(metadata=md(name, namespace), rules=rules)


def subject(kind, name, namespace=None):
    return NS(kind=kind, name=name, namespace=namespace)


def crb(name, role_name, subjects):
    return NS(metadata=md(name), role_ref=NS(kind="ClusterRole", name=role_name), subjects=subjects)


def rb(name, namespace, role_kind, role_name, subjects):
    return NS(metadata=md(name, namespace), role_ref=NS(kind=role_kind, name=role_name), subjects=subjects)


def container(name="app", privileged=None, non_root=True, run_as_user=None, ape=False, ro=True,
              limits=None, caps_add=None, ports=None):
    return NS(
        name=name,
        ports=ports or [],
        security_context=NS(privileged=privileged, run_as_non_root=non_root, run_as_user=run_as_user,
                            allow_privilege_escalation=ape, read_only_root_filesystem=ro,
                            capabilities=NS(add=caps_add or [], drop=["ALL"])),
        resources=NS(limits={"cpu": "1", "memory": "1Gi"} if limits is None else limits),
    )


def pod(name, namespace="apps", owners=None, labels=None, sa="app", automount=False, containers=None,
        host_network=False, host_pid=False, volumes=None, phase="Running", pod_sc=None):
    return NS(
        metadata=md(name, namespace, labels=labels or {}, owners=owners),
        status=NS(phase=phase),
        spec=NS(
            containers=containers if containers is not None else [container()],
            init_containers=[],
            service_account_name=sa,
            automount_service_account_token=automount,
            host_network=host_network, host_pid=host_pid, host_ipc=False,
            volumes=volumes or [],
            security_context=pod_sc,
        ),
    )


def namespace(name, labels=None):
    return NS(metadata=md(name, labels=labels), status=NS(phase="Active"))


def netpol(name, namespace, pod_selector=None, types=("Ingress",), ingress=None):
    return NS(metadata=md(name, namespace),
              spec=NS(pod_selector=pod_selector or sel(), policy_types=list(types) if types else None,
                      ingress=ingress, egress=None))


def irule(peers=None, ports=None):
    return NS(_from=peers, ports=ports)


def peer(namespace_selector=None, pod_selector=None, ip_block=None):
    return NS(namespace_selector=namespace_selector, pod_selector=pod_selector, ip_block=ip_block)


def nport(port, protocol="TCP", end_port=None):
    return NS(port=port, protocol=protocol, end_port=end_port)


def service(name, namespace="apps", svc_type="ClusterIP", ports=None, selector=None, cluster_ip="10.0.0.5"):
    return NS(
        metadata=md(name, namespace),
        spec=NS(type=svc_type, cluster_ip=cluster_ip, selector={"app": name} if selector is None else selector,
                ports=ports or [NS(port=80, target_port=8080, protocol="TCP", name="http", node_port=None)]),
        status=NS(load_balancer=NS(ingress=[])),
    )


def ingress(name, namespace, host, path, svc, port, tls=None):
    return NS(
        metadata=md(name, namespace),
        spec=NS(
            default_backend=None,
            tls=tls,
            rules=[NS(host=host, http=NS(paths=[NS(path=path, backend=NS(service=NS(name=svc, port=NS(number=port, name=None))))]))],
        ),
    )


def items(values):
    return NS(items=list(values))


class FakeCluster:
    """One object answering every list call the posture service makes."""

    def __init__(self, **data: Any) -> None:
        self.data = data
        self.custom: Dict[str, List[Dict[str, Any]]] = data.pop("custom", {})

    def _l(self, key):
        return items(self.data.get(key, []))

    def list_namespace(self, **kw): return self._l("namespaces")
    def list_pod_for_all_namespaces(self, **kw): return self._l("pods")
    def list_service_account_for_all_namespaces(self, **kw): return self._l("service_accounts")
    def list_service_for_all_namespaces(self, **kw): return self._l("services")
    def list_job_for_all_namespaces(self, **kw): return self._l("jobs")
    def list_cluster_role(self, **kw): return self._l("cluster_roles")
    def list_role_for_all_namespaces(self, **kw): return self._l("roles")
    def list_cluster_role_binding(self, **kw): return self._l("crbs")
    def list_role_binding_for_all_namespaces(self, **kw): return self._l("rbs")
    def list_network_policy_for_all_namespaces(self, **kw): return self._l("policies")
    def list_ingress_for_all_namespaces(self, **kw): return self._l("ingresses")

    def list_cluster_custom_object(self, group, version, plural, **kw):
        if plural not in self.custom:
            raise ApiException(status=404, reason="Not Found")
        return {"items": self.custom[plural]}


def apis_for(fc: FakeCluster) -> posture.ClusterApis:
    return posture.ClusterApis(key="https://k8s", core=fc, rbac=fc, networking=fc, batch=fc, custom=fc)


def findings_for(include_system=False, **data) -> List[Dict[str, Any]]:
    found, errors = posture.collect_findings(apis_for(FakeCluster(**data)), include_system)
    assert errors == []
    return found


def by_check(found, check):
    return [f for f in found if f["check"] == check]


# --- permissions ------------------------------------------------------------------------


def test_cluster_admin_bindings_and_system_subjects_skipped():
    data = dict(
        crbs=[
            crb("backend-admin", "cluster-admin", [subject("ServiceAccount", "backend", "platform")]),
            crb("alice-admin", "cluster-admin", [subject("User", "alice")]),
            crb("cluster-admin", "cluster-admin", [subject("Group", "system:masters")]),
            crb("kube-sa", "cluster-admin", [subject("ServiceAccount", "ctrl", "kube-system")]),
        ],
        cluster_roles=[role("cluster-admin", [rule(["*"], ["*"], ["*"])])],
    )
    found = by_check(findings_for(**data), "rbac-cluster-admin")
    sev = {(f["resource"]["kind"], f["resource"]["name"]): f["severity"] for f in found}
    assert sev == {("ServiceAccount", "backend"): "CRITICAL", ("User", "alice"): "HIGH"}
    assert found[0]["resource"]["namespace"] in ("platform", None)
    # cluster-admin is not double-reported as wildcard/secrets/escalation
    assert not [f for f in findings_for(**data) if f["check"] in ("rbac-wildcard", "rbac-secrets-access", "rbac-escalation")]

    with_system = by_check(findings_for(include_system=True, **data), "rbac-cluster-admin")
    names = {f["resource"]["name"] for f in with_system}
    assert {"system:masters", "ctrl"} <= names
    assert all(f["severity"] == "HIGH" for f in with_system if f["resource"]["name"] in ("system:masters", "ctrl"))


def test_rbac_wildcard_bound_unbound_and_system():
    data = dict(
        cluster_roles=[
            role("ops-all", [rule(["*"], ["deployments"], ["apps"])]),
            role("leftover", [rule(["get"], ["*"])]),
            role("system:controller:foo", [rule(["*"], ["*"], ["*"])]),
            role("only-system-bound", [rule(["*"], ["pods"])]),
            role("viewer", [rule(["get", "list"], ["pods"])]),
        ],
        crbs=[
            crb("ops", "ops-all", [subject("ServiceAccount", "ops", "tools")]),
            crb("sysbind", "only-system-bound", [subject("User", "system:kube-scheduler")]),
            crb("view", "viewer", [subject("User", "bob")]),
        ],
    )
    found = {f["resource"]["name"]: f for f in by_check(findings_for(**data), "rbac-wildcard")}
    assert set(found) == {"ops-all", "leftover"}
    assert found["ops-all"]["severity"] == "HIGH"
    assert "ServiceAccount tools/ops" in found["ops-all"]["detail"]
    assert found["leftover"]["severity"] == "LOW"


def test_rbac_secrets_access_scopes_and_resource_names():
    data = dict(
        cluster_roles=[
            role("secret-reader", [rule(["get", "list"], ["secrets"])]),
            role("one-secret", [rule(["get"], ["secrets"], resource_names=["tls"])]),
        ],
        roles=[role("ns-secrets", [rule(["list", "watch"], ["secrets"])], namespace="apps")],
        crbs=[
            crb("read-all", "secret-reader", [subject("ServiceAccount", "reader", "tools")]),
            crb("read-one", "one-secret", [subject("ServiceAccount", "single", "tools")]),
        ],
        rbs=[rb("ns-read", "apps", "Role", "ns-secrets", [subject("ServiceAccount", "worker")])],
    )
    found = {f["resource"]["name"]: f for f in by_check(findings_for(**data), "rbac-secrets-access")}
    assert set(found) == {"reader", "worker"}
    assert found["reader"]["severity"] == "HIGH"
    assert found["reader"]["title"] == "ServiceAccount can read every Secret in the cluster"
    assert "ClusterRoleBinding/read-all → ClusterRole/secret-reader: get,list secrets (all namespaces)" == found["reader"]["detail"]
    assert found["worker"]["severity"] == "MEDIUM"
    assert found["worker"]["resource"]["namespace"] == "apps"  # SA namespace defaulted from the RoleBinding


def test_rbac_escalation():
    data = dict(
        cluster_roles=[
            role("exec", [rule(["create"], ["pods/exec"])]),
            role("binder", [rule(["bind"], ["clusterroles"], ["rbac.authorization.k8s.io"])]),
            role("harmless", [rule(["get"], ["pods", "pods/log"])]),
        ],
        crbs=[
            crb("e", "exec", [subject("User", "dev")]),
            crb("b", "binder", [subject("ServiceAccount", "deployer", "ci")]),
            crb("h", "harmless", [subject("User", "reader")]),
        ],
    )
    found = {f["resource"]["name"]: f for f in by_check(findings_for(**data), "rbac-escalation")}
    assert set(found) == {"dev", "deployer"}
    assert "create pods/exec" in found["dev"]["detail"]
    assert all(f["severity"] == "HIGH" for f in found.values())


def test_service_account_default_used_and_token_automount():
    data = dict(
        rbs=[rb("default-edit", "apps", "ClusterRole", "edit", [subject("ServiceAccount", "default")]),
             rb("app-bind", "apps", "ClusterRole", "view", [subject("ServiceAccount", "app")])],
        service_accounts=[NS(metadata=md("lonely", "apps"), automount_service_account_token=None)],
        pods=[
            pod("uses-default", sa="default", automount=None),
            pod("lonely-token", sa="lonely", automount=None),
            pod("lonely-off", sa="lonely", automount=False),
            pod("bound-app", sa="app", automount=None),
        ],
    )
    found = findings_for(**data)
    assert [f["resource"]["name"] for f in by_check(found, "sa-default-used")] == ["uses-default"]
    assert by_check(found, "sa-default-used")[0]["severity"] == "MEDIUM"
    assert {f["resource"]["name"] for f in by_check(found, "sa-token-automount")} == {"lonely-token"}


# --- workloads --------------------------------------------------------------------------


def test_workload_checks_and_owner_dedupe():
    rs_owner = [owner("ReplicaSet", "web-5d8f7c")]
    data = dict(
        pods=[
            pod("web-5d8f7c-aaaaa", owners=rs_owner, labels={"pod-template-hash": "5d8f7c"},
                containers=[container("web", privileged=True, non_root=None, ape=None, ro=None, limits={})]),
            pod("web-5d8f7c-bbbbb", owners=rs_owner, labels={"pod-template-hash": "5d8f7c"},
                containers=[container("web", privileged=True, non_root=None, ape=None, ro=None, limits={})]),
            pod("agent-x1", owners=[owner("DaemonSet", "agent")], host_network=True, host_pid=True,
                volumes=[NS(name="sock", host_path=NS(path="/var/run/docker.sock"))],
                containers=[container("agent", caps_add=["NET_ADMIN", "CHOWN"])]),
            pod("data-0", owners=[owner("StatefulSet", "data")],
                volumes=[NS(name="d", host_path=NS(path="/srv/data"))]),
            pod("job-1-abc", owners=[owner("Job", "backup-28000000")], containers=[container("b", limits={})]),
            pod("job-2-abc", owners=[owner("Job", "backup-28000000")], containers=[container("b", limits={})]),
            pod("hardened", containers=[container("ok")]),
            pod("uid-user", containers=[container("u", non_root=None, run_as_user=1000)]),
            pod("coredns", namespace="kube-system", containers=[container(privileged=True)]),
        ],
        jobs=[NS(metadata=md("backup-28000000", "apps", owners=[owner("CronJob", "backup")]))],
    )
    found = findings_for(**data)
    priv = by_check(found, "pod-privileged")
    assert [(f["resource"]["kind"], f["resource"]["name"]) for f in priv] == [("Deployment", "web")]
    assert priv[0]["severity"] == "CRITICAL" and "web" in priv[0]["detail"]
    web_checks = {f["check"] for f in found if f["resource"]["name"] == "web"}
    assert {"pod-root", "pod-privilege-escalation", "pod-no-limits", "pod-writable-rootfs"} <= web_checks

    host_ns = by_check(found, "pod-host-namespaces")
    assert host_ns[0]["resource"] == {"kind": "DaemonSet", "namespace": "apps", "name": "agent"}
    assert "hostNetwork" in host_ns[0]["detail"] and "hostPID" in host_ns[0]["detail"]
    hostpath = {f["resource"]["name"]: f["severity"] for f in by_check(found, "pod-hostpath")}
    assert hostpath == {"agent": "CRITICAL", "data": "HIGH"}
    caps = by_check(found, "pod-capabilities")
    assert len(caps) == 1 and "NET_ADMIN" in caps[0]["detail"] and "CHOWN" not in caps[0]["detail"]

    assert not [f for f in found if f["resource"]["name"] in ("hardened", "uid-user") and f["area"] == "workloads"]
    assert not [f for f in found if f["resource"]["namespace"] == "kube-system"]
    limits = [(f["resource"]["kind"], f["resource"]["name"]) for f in by_check(found, "pod-no-limits")]
    assert limits.count(("CronJob", "backup")) == 1  # Job -> CronJob dedupe
    assert ("Deployment", "web") in limits
    assert posture.workload_of(data["pods"][0], {}) == ("Deployment", "web")
    # A ReplicaSet without the pod-template-hash suffix is reported as itself.
    assert posture.workload_of(pod("x", owners=[owner("ReplicaSet", "rs-plain")]), {}) == ("ReplicaSet", "rs-plain")

    with_system = findings_for(include_system=True, **data)
    assert [f for f in by_check(with_system, "pod-privileged") if f["resource"]["namespace"] == "kube-system"]


# --- exposure ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,ports,path,expected",
    [
        ("vllm-llama3", [8000], None, "vLLM model API"),
        ("my-model", [11434], None, "Ollama model API"),
        ("web", [80], "/admin/users", "Admin endpoint"),
        ("web", [80], "/metrics", "Metrics endpoint"),
        ("web", [80], "/administrator", None),
        ("tgi-server", [80], None, "TGI model API"),
        ("settings-api", [80], None, None),
        ("minio", [9001], None, "MinIO console"),
        ("minio", [9000], None, None),
        ("garage", [3903], None, "Garage admin API"),
        ("litellm", [4000], "/ui", "LiteLLM gateway"),
        ("frontend", [80, 443], "/", None),
    ],
)
def test_sensitive_route_heuristics(name, ports, path, expected):
    assert posture.sensitive_match(name, ports, path) == expected


def test_exposure_services_ingress_and_gateway_api():
    data = dict(
        services=[
            service("vllm", svc_type="LoadBalancer"),
            service("web", svc_type="NodePort"),
            service("internal"),
            service("litellm", namespace="platform", ports=[NS(port=4000, target_port=4000, protocol="TCP", name="http", node_port=None)]),
        ],
        ingresses=[
            ingress("llm", "platform", "llm.example.com", "/", "litellm", 4000),
            ingress("site", "apps", "www.example.com", "/", "web", 80, tls=[NS(hosts=["www.example.com"])]),
        ],
        custom={
            "httproutes": [{
                "metadata": {"name": "graf", "namespace": "monitoring"},
                "spec": {"hostnames": ["grafana.example.com"],
                         "rules": [{"matches": [{"path": {"value": "/"}}], "backendRefs": [{"name": "grafana", "port": 3000}]}]},
            }],
            "gateways": [
                {"metadata": {"name": "gw", "namespace": "gw"},
                 "spec": {"listeners": [{"name": "http", "protocol": "HTTP", "hostname": "a.example.com", "port": 80}]}},
                {"metadata": {"name": "gw-ok", "namespace": "gw"},
                 "spec": {"listeners": [{"name": "http", "protocol": "HTTP", "hostname": "b.example.com", "port": 80},
                                        {"name": "https", "protocol": "HTTPS", "hostname": "b.example.com", "port": 443}]}},
            ],
        },
    )
    found = findings_for(**data)
    ext = {f["resource"]["name"]: f["severity"] for f in by_check(found, "svc-external")}
    assert ext == {"vllm": "HIGH", "web": "MEDIUM"}
    routes = {(f["resource"]["kind"], f["resource"]["name"]): f for f in by_check(found, "route-sensitive")}
    assert set(routes) == {("Ingress", "llm"), ("HTTPRoute", "graf")}
    assert routes[("Ingress", "llm")]["detail"] == "llm.example.com/ → litellm:4000"
    assert routes[("Ingress", "llm")]["remediation"].startswith("Put this behind SSO (Keycloak)")
    no_tls = {(f["resource"]["kind"], f["resource"]["name"]) for f in by_check(found, "route-no-tls")}
    assert no_tls == {("Ingress", "llm"), ("Gateway", "gw")}


def test_missing_gateway_crd_is_skipped_silently():
    found, errors = posture.collect_findings(apis_for(FakeCluster(services=[service("x")])), False)
    assert errors == []
    assert not by_check(found, "route-sensitive")


def test_list_errors_are_reported_not_raised():
    fc = FakeCluster()

    def boom(**kw):
        raise ApiException(status=403, reason="Forbidden")

    fc.list_cluster_role_binding = boom  # type: ignore[assignment]
    _, errors = posture.collect_findings(apis_for(fc), False)
    assert errors == ["Could not list ClusterRoleBindings: 403 Forbidden"]


# --- network ----------------------------------------------------------------------------


def test_network_findings():
    data = dict(
        namespaces=[namespace("bare"), namespace("partial"), namespace("tight"), namespace("kube-system")],
        policies=[
            netpol("allow-web", "partial", pod_selector=sel({"app": "web"}),
                   ingress=[irule([peer(namespace_selector=sel())])]),
            netpol("default-deny", "tight", ingress=None),
            netpol("open", "tight", pod_selector=sel({"app": "api"}),
                   ingress=[irule([peer(ip_block=NS(cidr="0.0.0.0/0", _except=None))])]),
        ],
        pods=[
            pod("web", namespace="partial", labels={"app": "web"}),
            pod("db", namespace="partial", labels={"app": "db"}),
            pod("api", namespace="tight", labels={"app": "api"}),
        ],
    )
    found = findings_for(**data)
    assert [f["resource"]["name"] for f in by_check(found, "np-none")] == ["bare"]
    assert "doesn't" in by_check(found, "np-none")[0]["detail"] or "says nothing" in by_check(found, "np-none")[0]["detail"]
    assert [f["resource"]["name"] for f in by_check(found, "np-no-default-deny")] == ["partial"]
    allow_all = {f["resource"]["name"]: f["detail"] for f in by_check(found, "np-allow-all-namespaces")}
    assert set(allow_all) == {"allow-web", "open"}
    assert "namespaceSelector: {}" in allow_all["allow-web"] and "0.0.0.0/0" in allow_all["open"]
    assert [f["resource"]["name"] for f in by_check(found, "np-unselected-pods")] == ["db"]


SRC_NS = {"kubernetes.io/metadata.name": "weaverai-netprobe-src-abc123"}
SRC_POD = {"app.kubernetes.io/name": "weaverai-netprobe"}


def _allowed(policies, labels=None, ports=None):
    return posture.ingress_allowed(policies, labels or {"app": "web"}, ports or {8080}, SRC_NS, SRC_POD)


def test_evaluator_no_policy_and_default_deny():
    assert _allowed([]) is True
    assert _allowed([netpol("deny", "apps")]) is False
    # policy that selects other pods doesn't apply
    assert _allowed([netpol("deny-db", "apps", pod_selector=sel({"app": "db"}))]) is True
    # egress-only policy doesn't restrict ingress
    assert _allowed([netpol("egress", "apps", types=("Egress",))]) is True


def test_evaluator_namespace_selectors():
    any_ns = netpol("any", "apps", ingress=[irule([peer(namespace_selector=sel())])])
    assert _allowed([any_ns]) is True
    match = netpol("m", "apps", ingress=[irule([peer(namespace_selector=sel(SRC_NS))])])
    assert _allowed([match]) is True
    other = netpol("o", "apps", ingress=[irule([peer(namespace_selector=sel({"team": "a"}))])])
    assert _allowed([other]) is False
    expr = netpol("e", "apps", ingress=[irule([peer(namespace_selector=sel(match_expressions=[
        NS(key="kubernetes.io/metadata.name", operator="NotIn", values=["prod"])]))])])
    assert _allowed([expr]) is True
    # namespaceSelector + podSelector must both match the probe
    both = netpol("b", "apps", ingress=[irule([peer(namespace_selector=sel(), pod_selector=sel({"role": "client"}))])])
    assert _allowed([both]) is False
    # podSelector alone = same namespace only
    same_ns = netpol("s", "apps", ingress=[irule([peer(pod_selector=sel())])])
    assert _allowed([same_ns]) is False
    # empty from = any source
    assert _allowed([netpol("all", "apps", ingress=[irule(None)])]) is True


def test_evaluator_ports_and_ip_block():
    port_rule = netpol("p", "apps", ingress=[irule([peer(namespace_selector=sel())], ports=[nport(9090)])])
    assert _allowed([port_rule], ports={8080}) is False
    assert _allowed([port_rule], ports={9090}) is True
    named = netpol("n", "apps", ingress=[irule(None, ports=[nport("http")])])
    assert _allowed([named], ports={8080, "http"}) is True
    ranged = netpol("r", "apps", ingress=[irule(None, ports=[nport(8000, end_port=8100)])])
    assert _allowed([ranged], ports={8080}) is True
    udp = netpol("u", "apps", ingress=[irule(None, ports=[nport(8080, protocol="UDP")])])
    assert _allowed([udp], ports={8080}) is False
    world = netpol("w", "apps", ingress=[irule([peer(ip_block=NS(cidr="0.0.0.0/0", _except=["10.0.0.0/8"]))])])
    assert _allowed([world]) is True
    private = netpol("x", "apps", ingress=[irule([peer(ip_block=NS(cidr="10.0.0.0/8", _except=None))])])
    assert _allowed([private]) is False


# --- fingerprints, acceptance, snapshot -------------------------------------------------


def test_fingerprint_stability():
    fp = posture.fingerprint("pod-root", "Deployment", "apps", "web", "")
    assert fp == posture.fingerprint("pod-root", "Deployment", "apps", "web", "")
    assert len(fp) == 16 and posture.FINGERPRINT_RE.match(fp)
    assert fp != posture.fingerprint("pod-root", "Deployment", "apps", "web2", "")
    data = dict(pods=[pod("a", containers=[container(privileged=True)])], namespaces=[namespace("apps")])
    first = sorted(f["fingerprint"] for f in findings_for(**data))
    second = sorted(f["fingerprint"] for f in findings_for(**data))
    assert first == second


def _connect_cluster(db):
    db.add(models.Cluster(name="c1", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.commit()


@pytest.fixture
def fake_cluster(db, monkeypatch):
    _connect_cluster(db)
    fc = FakeCluster(
        namespaces=[namespace("apps")],
        pods=[pod("web", containers=[container(privileged=True)])],
    )
    monkeypatch.setattr(posture, "build_apis", lambda _db: apis_for(fc))
    return fc


def test_no_cluster_connected(db):
    result = posture.get_posture(db)
    assert result["cluster_connected"] is False
    assert result["findings"] == [] and result["summary"]["critical"] == 0


def test_accept_and_unaccept_affect_summary(db, fake_cluster):
    result = posture.get_posture(db)
    assert result["summary"]["critical"] == 1 and result["summary"]["medium"] == 1  # privileged + np-none
    priv = by_check(result["findings"], "pod-privileged")[0]
    assert result["findings"][0]["check"] == "pod-privileged"  # sorted by severity first

    posture.accept(db, priv["fingerprint"], "  expected for the GPU driver  ", "admin")
    accepted = posture.get_posture(db)  # cached static findings, acceptances applied live
    row = by_check(accepted["findings"], "pod-privileged")[0]
    assert row["accepted"] is True and row["accepted_reason"] == "expected for the GPU driver"
    assert accepted["summary"]["critical"] == 0 and accepted["summary"]["accepted"] == 1
    assert accepted["areas"]["workloads"] == result["areas"]["workloads"] - 1

    posture.unaccept(db, priv["fingerprint"])
    assert posture.get_posture(db)["summary"]["critical"] == 1


def test_snapshot_counts_new_findings(db, fake_cluster):
    assert posture.snapshot(db) == {"new_findings": 0}  # first snapshot = baseline
    assert posture.snapshot(db) == {"new_findings": 0}
    fake_cluster.data["pods"].append(pod("api", containers=[container(privileged=True)]))
    assert posture.snapshot(db) == {"new_findings": 1}
    fake_cluster.data["pods"].append(pod("worker", containers=[container(privileged=True)]))
    new_fp = posture.fingerprint("pod-privileged", "Pod", "apps", "worker", "")
    posture.accept(db, new_fp, "known", "admin")
    assert posture.snapshot(db) == {"new_findings": 0}  # accepted findings never count as new
    for _ in range(12):
        posture.snapshot(db)
    assert db.query(models.K8sPostureSnapshot).count() == posture.SNAPSHOTS_KEPT


# --- connectivity test --------------------------------------------------------------------


class FakeK8s:
    """CoreV1Api + NetworkingV1Api stand-in for the netprobe runner."""

    def __init__(self, services=(), pods=(), policies=(),
                 log_fn: Optional[Callable[["FakeK8s", str, List[Tuple[str, int]]], Dict[Tuple[str, int], bool]]] = None,
                 extra_namespaces=()):
        self.services, self.pods, self.policies = list(services), list(pods), list(policies)
        self.namespaces: Dict[str, Any] = {n.metadata.name: n for n in extra_namespaces}
        self.created_ns: List[str] = []
        self.deleted: List[str] = []
        self.config_maps: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.pod_bodies: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.deny_applied = False
        self.log_fn = log_fn or (lambda fk, name, targets: {t: True for t in targets})
        self.fail_on: Optional[str] = None

    def _maybe_fail(self, op):
        if self.fail_on == op:
            raise ApiException(status=500, reason="Boom")

    def create_namespace(self, body, **kw):
        name = body["metadata"]["name"]
        self.created_ns.append(name)
        self.namespaces[name] = NS(metadata=md(name, labels=body["metadata"]["labels"],
                                               created=datetime.now(timezone.utc)), status=NS(phase="Active"))

    def read_namespace(self, name, **kw):
        if name not in self.namespaces:
            raise ApiException(status=404, reason="Not Found")
        return self.namespaces[name]

    def delete_namespace(self, name, **kw):
        self.deleted.append(name)
        self.namespaces.pop(name, None)

    def list_namespace(self, **kw):  # deliberately ignores label_selector
        return items(self.namespaces.values())

    def create_namespaced_config_map(self, ns, body, **kw):
        self.config_maps[(ns, body["metadata"]["name"])] = body

    def create_namespaced_pod(self, ns, body, **kw):
        self._maybe_fail("create_pod")
        self.pod_bodies[(ns, body["metadata"]["name"])] = body

    def create_namespaced_service(self, ns, body, **kw):
        self._maybe_fail("create_service")

    def create_namespaced_network_policy(self, ns, body, **kw):
        assert body["spec"] == {"podSelector": {}, "policyTypes": ["Ingress"]}
        self.deny_applied = True

    def read_namespaced_pod(self, name, ns, **kw):
        if name == netprobe.CANARY_NAME:
            return NS(status=NS(phase="Running", conditions=[NS(type="Ready", status="True")], container_statuses=[]))
        return NS(status=NS(phase="Succeeded", conditions=[], container_statuses=[]))

    def read_namespaced_pod_log(self, name, ns, **kw):
        cm = self.config_maps[(ns, f"{name}-targets")]["data"]["targets"]
        targets = [(h, int(p)) for h, p in (line.split() for line in cm.splitlines() if line)]
        reach = self.log_fn(self, name, targets)
        return "\n".join(f"{'OK' if reach.get(t) else 'FAIL'} {t[0]} {t[1]}" for t in targets) + "\nDONE\n"

    def list_service_for_all_namespaces(self, **kw): return items(self.services)
    def list_pod_for_all_namespaces(self, **kw): return items(self.pods)
    def list_network_policy_for_all_namespaces(self, **kw): return items(self.policies)


def _is_canary(host):
    return host.startswith(netprobe.CANARY_NAME + ".")


def enforcing_cni(fk, name, targets):
    """Canary reachable before deny, blocked after; real targets per policy."""
    out = {}
    for host, port in targets:
        if _is_canary(host):
            out[(host, port)] = not fk.deny_applied
        else:
            out[(host, port)] = not host.startswith("locked.")
    return out


def _runner(fk, **kw):
    return netprobe.Runner(fk, fk, image="img", timeout_sec=300, max_targets=60, sleep=lambda s: None,
                           suffix="abc123", **kw)


def _target_cluster(**kw):
    svc_pod = NS(metadata=md("web-1", "apps", labels={"app": "web"}), status=NS(phase="Running"),
                 spec=NS(containers=[NS(ports=[NS(container_port=8080, name="http")])]))
    locked_pod = NS(metadata=md("locked-1", "secure", labels={"app": "locked"}), status=NS(phase="Running"),
                    spec=NS(containers=[NS(ports=[NS(container_port=8080, name="http")])]))
    return FakeK8s(
        services=[service("web", "apps"), service("locked", "secure"), service("dns", "kube-system"),
                  service("headless", "apps", cluster_ip="None"), service("orphan", "apps"),
                  service("lb", "apps", svc_type="LoadBalancer")],
        pods=[svc_pod, locked_pod],
        policies=[netpol("deny", "secure")],
        **kw,
    )


def test_netprobe_enforced_and_results():
    fk = _target_cluster(log_fn=enforcing_cni)
    out = _runner(fk).run()
    assert out["enforcement"]["verdict"] == "enforced"
    results = {r["service"]: r for r in out["results"]}
    assert set(results) == {"web", "locked"}  # kube-system, headless, no backing pods, LB skipped
    assert results["web"] == {"target": "web/apps:80", "namespace": "apps", "service": "web", "port": 80,
                              "reachable": True, "expected": "allowed", "verdict": "ok", "finding_severity": "MEDIUM"}
    assert results["locked"]["expected"] == "blocked" and results["locked"]["verdict"] == "ok"
    assert results["locked"]["finding_severity"] is None
    assert sorted(fk.deleted) == ["weaverai-netprobe-dst-abc123", "weaverai-netprobe-src-abc123"]
    assert fk.namespaces == {}


def test_netprobe_not_enforced_and_leak():
    fk = _target_cluster(log_fn=lambda fk, name, targets: {t: True for t in targets})
    out = _runner(fk).run()
    assert out["enforcement"]["verdict"] == "not_enforced"
    leak = out["results"][0]
    assert leak["service"] == "locked" and leak["verdict"] == "leak" and leak["finding_severity"] == "CRITICAL"


def test_netprobe_inconclusive_when_baseline_fails():
    fk = _target_cluster(log_fn=lambda fk, name, targets: {t: not _is_canary(t[0]) for t in targets})
    out = _runner(fk).run()
    assert out["enforcement"]["verdict"] == "inconclusive"
    assert fk.deny_applied is False
    assert len(fk.deleted) == 2


def test_netprobe_blocked_unexpectedly():
    fk = _target_cluster(log_fn=lambda fk, name, targets: {t: _is_canary(t[0]) and not fk.deny_applied for t in targets})
    out = _runner(fk).run()
    assert {r["service"]: r["verdict"] for r in out["results"]} == {"web": "blocked_unexpectedly", "locked": "ok"}
    assert out["results"][0]["verdict"] == "blocked_unexpectedly"  # sorted before ok


def test_netprobe_cleanup_runs_when_a_step_raises():
    fk = _target_cluster()
    fk.fail_on = "create_service"
    with pytest.raises(ApiException):
        _runner(fk).run()
    assert sorted(fk.deleted) == ["weaverai-netprobe-dst-abc123", "weaverai-netprobe-src-abc123"]


def test_netprobe_image_pull_error_is_readable():
    fk = _target_cluster()
    fk.read_namespaced_pod = lambda name, ns, **kw: NS(status=NS(  # type: ignore[assignment]
        phase="Pending", conditions=[],
        container_statuses=[NS(state=NS(waiting=NS(reason="ImagePullBackOff")))]))
    with pytest.raises(netprobe.NetprobeError, match="K8S_NETPROBE_IMAGE"):
        _runner(fk).run()
    assert len(fk.deleted) == 2


def test_netprobe_pod_bodies_are_hardened_and_script_is_constant():
    fk = _target_cluster(log_fn=enforcing_cni)
    _runner(fk).run()
    assert fk.created_ns == ["weaverai-netprobe-src-abc123", "weaverai-netprobe-dst-abc123"]
    for (ns, name), body in fk.pod_bodies.items():
        spec = body["spec"]
        assert body["metadata"]["labels"][netprobe.MANAGED_BY_LABEL] == netprobe.MANAGED_BY_VALUE
        assert spec["automountServiceAccountToken"] is False
        assert spec["activeDeadlineSeconds"] == 300
        assert spec["securityContext"]["runAsUser"] == 65534
        c = spec["containers"][0]
        sc = c["securityContext"]
        assert sc["runAsNonRoot"] is True and sc["readOnlyRootFilesystem"] is True
        assert sc["capabilities"] == {"drop": ["ALL"]} and sc["allowPrivilegeEscalation"] is False
        assert c["resources"] == {"requests": {"cpu": "50m", "memory": "16Mi"},
                                  "limits": {"cpu": "100m", "memory": "32Mi"}}
        if name != netprobe.CANARY_NAME:
            assert c["command"] == ["sh", "-c", netprobe.PROBE_SCRIPT]
    cm = fk.config_maps[("weaverai-netprobe-src-abc123", "probe-baseline-targets")]["data"]["targets"]
    assert "web.apps.svc 80" in cm and "locked.secure.svc 80" in cm


@pytest.mark.parametrize("host,port", [("web.apps.svc;rm -rf /", 80), ("web.apps", 80), ("$(id).apps.svc", 80),
                                       ("web.apps.svc", 0), ("web.apps.svc", 70000), ("web.apps.svc", "80")])
def test_validate_target_rejects_bad_input(host, port):
    with pytest.raises(netprobe.NetprobeError):
        netprobe.validate_target(host, port)


def test_sweep_deletes_only_labelled_and_prefixed_old_namespaces():
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    young = datetime.now(timezone.utc) - timedelta(minutes=1)
    label = {netprobe.MANAGED_BY_LABEL: netprobe.MANAGED_BY_VALUE}
    fk = FakeK8s(extra_namespaces=[
        NS(metadata=md("weaverai-netprobe-src-old111", labels=label, created=old), status=NS(phase="Active")),
        NS(metadata=md("weaverai-netprobe-dst-new111", labels=label, created=young), status=NS(phase="Active")),
        NS(metadata=md("weaverai-netprobe-src-nolab1", labels={}, created=old), status=NS(phase="Active")),
        NS(metadata=md("platform", labels=label, created=old), status=NS(phase="Active")),
        NS(metadata=md("weaverai-netprobe-src-TOOLONG1", labels=label, created=old), status=NS(phase="Active")),
    ])
    assert netprobe.sweep(fk) == ["weaverai-netprobe-src-old111"]
    assert fk.deleted == ["weaverai-netprobe-src-old111"]


def test_delete_owned_namespace_refuses_unlabelled():
    fk = FakeK8s(extra_namespaces=[NS(metadata=md("weaverai-netprobe-src-abc123", labels={}), status=NS(phase="Active"))])
    assert netprobe.delete_owned_namespace(fk, "weaverai-netprobe-src-abc123") is False
    assert netprobe.delete_owned_namespace(fk, "platform") is False
    assert fk.deleted == []


def test_execute_records_completed_and_failed_runs(db):
    run = models.K8sNetprobeRun(status="running")
    db.add(run)
    db.commit()
    # A broken networking client makes the run fail with a readable error, not a crash.
    broken = _target_cluster(log_fn=enforcing_cni)
    netprobe.execute(db, run.id, broken, None, False, sleep=lambda s: None, suffix="abc123")
    assert len(broken.deleted) == 2
    db.expire_all()
    got = netprobe.latest_run(db)
    assert got["status"] == "failed" and got["error"].startswith("Unexpected error")

    run2 = models.K8sNetprobeRun(status="running")
    db.add(run2)
    db.commit()
    fk = _target_cluster(log_fn=enforcing_cni)
    netprobe.execute(db, run2.id, fk, fk, False, sleep=lambda s: None, suffix="abc123")
    db.expire_all()
    got = netprobe.latest_run(db)
    assert got["status"] == "completed" and got["enforcement"]["verdict"] == "enforced"
    assert {r["service"] for r in got["results"]} == {"web", "locked"}


def test_netprobe_findings_merge_into_posture(db, fake_cluster):
    db.add(models.K8sNetprobeRun(
        status="completed",
        enforcement_json=json.dumps({"verdict": "not_enforced", "detail": "x"}),
        results_json=json.dumps([
            {"target": "locked/secure:80", "namespace": "secure", "service": "locked", "port": 80,
             "reachable": True, "expected": "blocked", "verdict": "leak", "finding_severity": "CRITICAL"},
            {"target": "web/apps:80", "namespace": "apps", "service": "web", "port": 80,
             "reachable": True, "expected": "allowed", "verdict": "ok", "finding_severity": "MEDIUM"},
        ]),
    ))
    db.commit()
    checks = {f["check"]: f for f in posture.get_posture(db)["findings"]}
    assert checks["cni-not-enforcing"]["severity"] == "CRITICAL"
    assert checks["np-leak"]["severity"] == "CRITICAL"
    assert checks["np-cross-namespace"]["title"] == "Reachable from any namespace"


def test_stale_running_run_is_reported_failed(db):
    db.add(models.K8sNetprobeRun(status="running"))
    db.commit()
    assert netprobe.latest_run(db)["status"] == "failed"


class _NoThread:
    def __init__(self, *a, **kw):
        pass

    def start(self):
        pass


@pytest.fixture
def no_thread(monkeypatch):
    monkeypatch.setattr(netprobe.threading, "Thread", _NoThread)
    yield
    if netprobe._inproc_lock.locked():
        netprobe._inproc_lock.release()


def test_start_run_is_single_flight(db, no_thread):
    _connect_cluster(db)
    run_id = netprobe.start_run(db)
    assert netprobe.latest_run(db)["status"] == "running"
    assert netprobe.latest_run(db)["id"] == run_id
    with pytest.raises(netprobe.NetprobeAlreadyRunning):
        netprobe.start_run(db)
    # Another worker's claim (DB row) blocks too, even with the in-process lock free.
    netprobe._inproc_lock.release()
    with pytest.raises(netprobe.NetprobeAlreadyRunning):
        netprobe.start_run(db)
    assert not netprobe._inproc_lock.locked()


def test_start_run_requires_cluster(db, no_thread):
    with pytest.raises(netprobe.ClusterNotConnected):
        netprobe.start_run(db)


# --- routes -------------------------------------------------------------------------------


def _token_headers(db, role_name: str, username: str) -> Dict[str, str]:
    role_row = db.query(models.Role).filter(models.Role.name == role_name).first()
    if role_row is None:
        role_row = models.Role(name=role_name)
        db.add(role_row)
        db.commit()
        db.refresh(role_row)
    if role_name == "admin":
        user = db.query(models.User).filter(models.User.role_id == role_row.id).first()
    else:
        user = db.query(models.User).filter(models.User.username == username).first()
        if user is None:
            user = models.User(username=username, password_hash=auth_service.hash_password("x"), role_id=role_row.id)
            db.add(user)
            db.commit()
            db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_routes_viewer_forbidden(db):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "viewer", "posture-viewer-test")
    for method, path in [("get", "/api/security-audit/posture"), ("get", "/api/security-audit/status"),
                         ("get", "/api/security-audit/connectivity-test"),
                         ("post", "/api/security-audit/connectivity-test")]:
        assert getattr(client, method)(path, headers=headers).status_code == 403


def test_routes_admin(db, no_thread):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "admin", "")
    resp = client.get("/api/security-audit/posture", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["cluster_connected"] is False and body["findings"] == []
    assert body["summary"] == {"critical": 0, "high": 0, "medium": 0, "low": 0, "accepted": 0}
    assert set(body["areas"]) == {"permissions", "workloads", "exposure", "network"}

    resp = client.get("/api/security-audit/connectivity-test", headers=headers)
    assert resp.status_code == 404 and resp.json()["detail"] == "No connectivity test has run yet"
    assert client.post("/api/security-audit/connectivity-test", headers=headers).status_code == 409  # no cluster

    fp = "0123456789abcdef"
    assert client.post(f"/api/security-audit/posture/{fp}/accept", headers=headers, json={"reason": "ok"}).status_code == 204
    assert db.query(models.K8sPostureAcceptance).filter_by(fingerprint=fp).count() == 1
    assert client.post(f"/api/security-audit/posture/{fp}/accept", headers=headers, json={"reason": " "}).status_code == 422
    assert client.post("/api/security-audit/posture/NOTHEX/accept", headers=headers, json={"reason": "x"}).status_code == 422
    assert client.delete(f"/api/security-audit/posture/{fp}/accept", headers=headers).status_code == 204
    db.expire_all()
    assert db.query(models.K8sPostureAcceptance).filter_by(fingerprint=fp).count() == 0

    _connect_cluster(db)
    resp = client.post("/api/security-audit/connectivity-test", headers=headers)
    assert resp.status_code == 202 and isinstance(resp.json()["run_id"], int)
    assert client.post("/api/security-audit/connectivity-test", headers=headers).status_code == 409
    got = client.get("/api/security-audit/connectivity-test", headers=headers).json()
    assert got["id"] == resp.json()["run_id"] and got["status"] == "running"


def test_existing_endpoints_keep_their_shapes(db):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "admin", "")
    assert client.get("/api/security-audit/status", headers=headers).json() == {"trivy_operator_installed": False}
    for path, key in [("/api/security-audit/rbac", "findings"),
                      ("/api/security-audit/network-policies", "namespaces_without_policies"),
                      ("/api/security-audit/workload-hardening", "findings"),
                      ("/api/security-audit/image-vulnerabilities", "images")]:
        body = client.get(path, headers=headers).json()
        assert body["available"] is False and body[key] == [] and "error" in body


def test_kubeadm_builtin_subjects_count_as_system():
    from app.services.k8s_posture_service import _Subject

    assert _Subject("Group", "kubeadm:cluster-admins", None).is_system
    assert _Subject("User", "kube-apiserver-kubelet-client", None).is_system
    assert _Subject("User", "kubernetes-admin", None).is_system
    assert not _Subject("User", "alice", None).is_system
    assert not _Subject("ServiceAccount", "weaverai-dev", "default").is_system
