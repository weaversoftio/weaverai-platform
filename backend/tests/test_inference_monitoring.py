"""Unit and API tests for inference model monitoring."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest
from fastapi.testclient import TestClient
from kubernetes.client.rest import ApiException

from app import models, schemas
from app.database import get_db
from app.main import app as fastapi_app
from app.services import auth_service
from app.services import inference_monitoring_service as ims


# ---------------------------------------------------------------------------
# Fake Kubernetes objects
# ---------------------------------------------------------------------------

def _meta(name, namespace="inference", labels=None):
    return SimpleNamespace(name=name, namespace=namespace, labels=labels or {})


def _container(image, command=None, args=None, ports=None, gpu=None, name="main"):
    resources = SimpleNamespace(limits={}, requests={})
    if gpu:
        resources.limits = {gpu[0]: gpu[1]}
        resources.requests = {gpu[0]: gpu[1]}
    return SimpleNamespace(
        name=name,
        image=image,
        command=command,
        args=args,
        ports=ports or [SimpleNamespace(name="http", container_port=8000)],
        resources=resources,
    )


def _deployment(
    name,
    *,
    namespace="inference",
    labels=None,
    selector=None,
    pod_labels=None,
    containers=None,
    replicas=1,
    ready_replicas=1,
    conditions=None,
):
    selector = selector or {"app": name}
    pod_labels = pod_labels or dict(selector)
    labels = labels or {}
    return SimpleNamespace(
        metadata=_meta(name, namespace, labels),
        spec=SimpleNamespace(
            replicas=replicas,
            selector=SimpleNamespace(match_labels=selector),
            template=SimpleNamespace(
                metadata=_meta(name, namespace, pod_labels),
                spec=SimpleNamespace(containers=containers or []),
            ),
        ),
        status=SimpleNamespace(
            ready_replicas=ready_replicas,
            replicas=replicas,
            conditions=conditions or [],
        ),
    )


def _service(name, selector, namespace="inference", port=8000, target_port=8000, port_name="http"):
    return SimpleNamespace(
        metadata=_meta(name, namespace),
        spec=SimpleNamespace(
            selector=selector,
            ports=[SimpleNamespace(name=port_name, port=port, target_port=target_port)],
        ),
    )


def _pod(
    name,
    *,
    namespace="inference",
    labels=None,
    phase="Running",
    ready=True,
    restarts=0,
    waiting=None,
    node_name=None,
    last_state=None,
):
    state = SimpleNamespace(waiting=SimpleNamespace(reason=waiting) if waiting else None)
    return SimpleNamespace(
        metadata=_meta(name, namespace, labels or {}),
        spec=SimpleNamespace(node_name=node_name, containers=[]),
        status=SimpleNamespace(
            phase=phase,
            container_statuses=[
                SimpleNamespace(
                    ready=ready,
                    restart_count=restarts,
                    state=state,
                    last_state=last_state or SimpleNamespace(terminated=None),
                )
            ],
            conditions=[],
        ),
    )


def _httproute(name, hostname, backend, namespace="inference"):
    return {
        "metadata": {"name": name, "namespace": namespace},
        "spec": {
            "hostnames": [hostname],
            "rules": [{"backendRefs": [{"name": backend, "port": 8000}]}],
        },
    }


class _List:
    def __init__(self, items):
        self.items = items


class _FakeK8s:
    def __init__(self, deployments, services, pods, routes=None, forbidden=None):
        self.deployments = deployments
        self.services = services
        self.pods = pods
        self.routes = routes or []
        self.forbidden = forbidden or set()

    def list_namespaced_deployment(self, namespace):
        if "deployments" in self.forbidden:
            raise ApiException(status=403, reason="forbidden")
        return _List([d for d in self.deployments if d.metadata.namespace == namespace])

    def list_namespaced_service(self, namespace):
        if "services" in self.forbidden:
            raise ApiException(status=403, reason="forbidden")
        return _List([s for s in self.services if s.metadata.namespace == namespace])

    def list_namespaced_pod(self, namespace, label_selector=None):
        if "pods" in self.forbidden:
            raise ApiException(status=403, reason="forbidden")
        items = list(self.pods)
        if namespace:
            items = [p for p in items if p.metadata.namespace == namespace]
        if label_selector:
            wanted = dict(part.split("=", 1) for part in label_selector.split(",") if "=" in part)
            items = [
                p for p in items
                if all((p.metadata.labels or {}).get(k) == v for k, v in wanted.items())
            ]
        return _List(items)

    def list_pod_for_all_namespaces(self, label_selector=None):
        return self.list_namespaced_pod(None, label_selector)

    def read_node(self, name):
        raise ApiException(status=404, reason="Not Found")

    def list_namespaced_custom_object(self, group, version, namespace, plural):
        if "httproutes" in self.forbidden:
            raise ApiException(status=403, reason="forbidden")
        return {"items": [r for r in self.routes if r["metadata"]["namespace"] == namespace]}


def _connect_cluster(db):
    db.add(models.Cluster(name="c1", api_url="https://k8s.local:6443", token="tok", is_connected=True))
    db.commit()


def _patch_k8s(monkeypatch, fake: _FakeK8s):
    monkeypatch.setattr(ims.client, "AppsV1Api", lambda api_client: fake)
    monkeypatch.setattr(ims.client, "CoreV1Api", lambda api_client: fake)
    monkeypatch.setattr(ims.client, "CustomObjectsApi", lambda api_client: fake)
    monkeypatch.setattr(ims, "_create_api_client", lambda info: object())


VLLM_METRICS = """
# HELP vllm:prompt_tokens_total Prompt tokens.
# TYPE vllm:prompt_tokens_total counter
vllm:prompt_tokens_total{model_name="gpt"} 1000
# HELP vllm:generation_tokens_total Generation tokens.
# TYPE vllm:generation_tokens_total counter
vllm:generation_tokens_total{model_name="gpt"} 200
# HELP vllm:num_requests_running Running requests.
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running 2
# HELP vllm:num_requests_waiting Waiting requests.
# TYPE vllm:num_requests_waiting gauge
vllm:num_requests_waiting 1
# HELP vllm:gpu_cache_usage_perc KV cache.
# TYPE vllm:gpu_cache_usage_perc gauge
vllm:gpu_cache_usage_perc 0.185
"""

POOLING_METRICS = """
# TYPE vllm_prompt_tokens_total counter
vllm_prompt_tokens_total 50
# TYPE vllm_num_requests_running gauge
vllm_num_requests_running 0
"""


def _hist_text(family: str, count: int, le: str = "0.1") -> str:
    return "\n".join(
        [
            f"# TYPE {family} histogram",
            f'{family}_bucket{{le="{le}"}} {count}',
            f'{family}_bucket{{le="+Inf"}} {count}',
            f"{family}_count {count}",
            f"{family}_sum {count * 0.05}",
        ]
    )


def _hist_text_two_buckets(family: str, first: int, second: int, le1="0.01", le2="1.0") -> str:
    total = first + second
    return "\n".join(
        [
            f"# TYPE {family} histogram",
            f'{family}_bucket{{le="{le1}"}} {first}',
            f'{family}_bucket{{le="{le2}"}} {total}',
            f'{family}_bucket{{le="+Inf"}} {total}',
            f"{family}_count {total}",
            f"{family}_sum {total * 0.05}",
        ]
    )


def _success_text(stop: int, length: int = 0, abort: int = 0) -> str:
    return "\n".join(
        [
            "# TYPE vllm:request_success_total counter",
            f'vllm:request_success_total{{finished_reason="stop"}} {stop}',
            f'vllm:request_success_total{{finished_reason="length"}} {length}',
            f'vllm:request_success_total{{finished_reason="abort"}} {abort}',
        ]
    )


def _cache_config_text(blocks: int = 1250, block_size: int = 16) -> str:
    return "\n".join(
        [
            "# TYPE vllm:cache_config_info gauge",
            f'vllm:cache_config_info{{block_size="{block_size}",num_gpu_blocks="{blocks}"}} 1',
        ]
    )


@pytest.fixture(autouse=True)
def _reset_cache():
    ims.reset_monitoring_state()
    yield
    ims.reset_monitoring_state()


@pytest.fixture
def api_client(db, monkeypatch):
    """HTTP client whose get_db is the same session as the `db` fixture."""

    def _override():
        yield db

    fastapi_app.dependency_overrides[get_db] = _override
    monkeypatch.setenv("WEAVERAI_DISABLE_AUTHZ", "1")
    with TestClient(fastapi_app) as client:
        yield client
    fastapi_app.dependency_overrides.pop(get_db, None)


# ---------------------------------------------------------------------------
# Pure parsers
# ---------------------------------------------------------------------------

def test_parse_max_context_from_split_args():
    assert ims.parse_max_context_tokens(None, ["--max-model-len", "8192"]) == 8192


def test_parse_max_context_from_equals_flag():
    assert ims.parse_max_context_tokens(None, ["--max-model-len=32768"]) == 32768


def test_parse_max_context_from_shell_string():
    script = 'echo hi\nexec vllm serve /models/x --max-model-len 4096 --api-key "$VLLM_API_KEY"'
    assert ims.parse_max_context_tokens(["/bin/sh", "-c"], [script]) == 4096


def test_parse_max_context_llama_dash_c():
    assert ims.parse_max_context_tokens(None, ["--host", "0.0.0.0", "-c", "2048"]) == 2048


def test_classify_runtime_vllm_embed():
    c = _container("vllm-openai:bge-m3", args=["/models/bge-m3", "--runner", "pooling", "--convert", "embed"])
    assert ims.classify_runtime([c]) == ims.RUNTIME_VLLM_EMBED


def test_classify_runtime_whisper_unlabeled_speaches():
    c = _container("speaches:latest-cuda")
    assert ims.classify_runtime([c]) == ims.RUNTIME_WHISPER


def test_classify_runtime_excludes_litellm():
    c = _container("ghcr.io/berriai/litellm:main")
    assert ims.classify_runtime([c]) == ims.RUNTIME_LITELLM
    assert ims.is_inference_workload(ims.RUNTIME_LITELLM, {"weaverai.io/type": "inference"}) is False


def test_is_inference_workload_is_label_only():
    vllm_labels = {"weaverai.io/type": "inference"}
    yaml_labels = {"app.kubernetes.io/component": "inference"}
    assert ims.is_inference_workload(ims.RUNTIME_VLLM_GENERATE, vllm_labels) is True
    assert ims.is_inference_workload(ims.RUNTIME_WHISPER, yaml_labels) is True
    assert ims.is_inference_workload(ims.RUNTIME_VLLM_GENERATE, {}) is False
    assert ims.is_inference_workload(ims.RUNTIME_LLAMA, {"app": "llama-one"}) is False


def test_service_selects_deployment_custom_and_ui_selectors():
    ui_dep = _deployment("m1", selector={"app": "m1"}, containers=[_container("vllm/vllm-openai:latest")])
    ui_svc = _service("m1", {"app": "m1"})
    assert ims.service_selects_deployment(ui_svc, ui_dep)

    custom_dep = _deployment(
        "bge-reranker-v2-m3",
        labels={"app.kubernetes.io/component": "inference"},
        selector={"app.kubernetes.io/name": "bge-reranker-v2-m3"},
        containers=[_container("vllm-openai:bge")],
    )
    custom_svc = _service("bge-reranker-v2-m3", {"app.kubernetes.io/name": "bge-reranker-v2-m3"})
    assert ims.service_selects_deployment(custom_svc, custom_dep)
    assert not ims.service_selects_deployment(ui_svc, custom_dep)


def test_named_target_port_resolves_to_container_port():
    c = _container("vllm/vllm-openai:latest", ports=[SimpleNamespace(name="http", container_port=9001)])
    svc = _service("m", {"app": "m"}, target_port="http")
    assert ims.resolve_container_port(svc, [c]) == 9001


def test_custom_numeric_port():
    c = _container("vllm/vllm-openai:latest", ports=[SimpleNamespace(name="http", container_port=8123)])
    svc = _service("m", {"app": "m"}, port=8123, target_port=8123)
    assert ims.resolve_container_port(svc, [c]) == 8123


def test_derive_health_states():
    running = [_pod("p1", ready=True)]
    assert ims.derive_health(0, 0, [], None)[0] == "stopped"
    assert ims.derive_health(1, 1, running, None)[0] == "healthy"
    assert ims.derive_health(2, 1, running, None)[0] == "degraded"
    starting_pods = [_pod("p1", ready=False, phase="Pending")]
    assert ims.derive_health(1, 0, starting_pods, None)[0] == "starting"
    crash = [_pod("p1", ready=False, waiting="CrashLoopBackOff")]
    assert ims.derive_health(1, 0, crash, None) == ("unhealthy", "CrashLoopBackOff")
    dep = SimpleNamespace(
        status=SimpleNamespace(
            conditions=[SimpleNamespace(type="Progressing", reason="ProgressDeadlineExceeded", status="False")]
        )
    )
    assert ims.derive_health(1, 0, [], dep)[0] == "unhealthy"


def test_ready_replicas_prefers_pod_container_ready():
    """Deployment readyReplicas=1 must not win over pods that are Running 0/1."""
    dep = _deployment(
        "bge-m3",
        containers=[_container("vllm-openai:bge", gpu=("nvidia.com/gpu", "1"))],
        ready_replicas=1,
    )
    not_ready = [_pod("p1", ready=False, phase="Running")]
    assert ims._ready_replicas(dep, not_ready) == 0
    ready = [_pod("p1", ready=True, phase="Running")]
    assert ims._ready_replicas(dep, ready) == 1
    # No pods → fall back to Deployment status.
    assert ims._ready_replicas(dep, []) == 1


def test_containers_indicate_gpu_from_resources_cdi_env_and_args():
    assert ims.containers_indicate_gpu(
        [_container("vllm", gpu=("nvidia.com/gpu", "1"))]
    ) == ("nvidia.com/gpu", 1.0)

    pinned = _container("vllm")
    assert ims.containers_indicate_gpu(
        [pinned],
        annotations={"cdi.k8s.io/bge-m3": "k8s.device-plugin.nvidia.com/gpu=GPU-x"},
    ) == ("nvidia.com/gpu", 1.0)

    env_c = SimpleNamespace(
        name="main",
        image="vllm",
        command=None,
        args=None,
        ports=[],
        resources=SimpleNamespace(limits={}, requests={}),
        env=[SimpleNamespace(name="CUDA_VISIBLE_DEVICES", value="0")],
    )
    assert ims.containers_indicate_gpu([env_c]) == ("nvidia.com/gpu", 1.0)

    args_c = _container(
        "vllm",
        args=["--gpu-memory-utilization", "0.40", "--max-model-len", "8192"],
    )
    assert ims.containers_indicate_gpu([args_c]) == ("nvidia.com/gpu", 1.0)

    assert ims.containers_indicate_gpu(
        [_container("vllm")],
        labels={"weaverai.io/gpu-count": "1"},
    ) == ("nvidia.com/gpu", 1.0)


def test_parse_prometheus_generation_and_prompt_and_nan():
    parsed = ims.parse_prometheus_metrics(VLLM_METRICS + "\nvllm:gpu_cache_usage_perc{x=\"a\"} NaN\n")
    assert parsed["vllm:generation_tokens_total"] == 200
    assert parsed["vllm:prompt_tokens_total"] == 1000
    assert parsed["vllm:num_requests_running"] == 2


def test_compute_counter_tps_and_reset():
    t0 = 100.0
    assert ims.compute_counter_tps(None, None, 10, t0 + 5) is None
    assert ims.compute_counter_tps(100, t0, 200, t0 + 10) == 10.0
    assert ims.compute_counter_tps(200, t0, 50, t0 + 10) is None


def test_parse_prometheus_samples_keeps_histogram_le():
    text = _hist_text("vllm:time_to_first_token_seconds", 100)
    samples = ims.parse_prometheus_samples(text)
    buckets = ims.extract_histogram_buckets(samples, ims.TTFT_HIST_ALIASES)
    assert buckets is not None
    assert buckets["0.1"] == 100
    assert buckets["+Inf"] == 100
    flat = ims.flatten_samples(samples)
    # Flat map still sums every _bucket line; labels are what makes quantiles possible.
    assert flat["vllm:time_to_first_token_seconds_bucket"] == 200


def test_histogram_underscore_and_e2e_fallback_aliases():
    ttft = ims.extract_histogram_buckets(
        ims.parse_prometheus_samples(_hist_text("vllm_time_to_first_token_seconds", 40)),
        ims.TTFT_HIST_ALIASES,
    )
    assert ttft is not None and ttft["+Inf"] == 40
    e2e = ims.extract_histogram_buckets(
        ims.parse_prometheus_samples(_hist_text("vllm:request_latency_seconds", 40)),
        ims.E2E_HIST_ALIASES,
    )
    assert e2e is not None and e2e["+Inf"] == 40


def test_histogram_quantile_p95_known_bucket():
    buckets = {"0.1": 100.0, "+Inf": 100.0}
    # rank = 95, interpolates in [0, 0.1]
    assert ims.histogram_quantile(0.95, buckets) == pytest.approx(0.095)
    assert ims.p95_ms_from_delta(buckets, 100) == pytest.approx(95.0)
    assert ims.p95_ms_from_delta(buckets, 10) is None  # below MIN_LATENCY_SAMPLES
    assert ims.p95_ms_from_delta(buckets, 0) is None


def test_fleet_p95_sums_bucket_deltas_not_max_of_pod_p95():
    a = {"0.01": 50.0, "1.0": 50.0, "+Inf": 50.0}
    b = {"0.01": 0.0, "1.0": 50.0, "+Inf": 50.0}
    merged = ims.merge_bucket_deltas([a, b])
    assert merged["0.01"] == 50.0
    assert merged["+Inf"] == 100.0
    fleet = ims.histogram_quantile(0.95, merged)
    pod_b = ims.histogram_quantile(0.95, b)
    assert fleet is not None and pod_b is not None
    assert fleet < pod_b  # additive merge is not max-of-p95


def test_windowed_p95_reset_empty_and_eviction():
    hist = {"0.1": 100.0, "+Inf": 100.0}
    empty = ims.histogram_window_delta([], ims.HIST_TTFT)
    assert empty[0] is None

    first_only = [
        ims.PodSample(ts=10.0, histograms={ims.HIST_TTFT: hist}),
    ]
    assert ims.histogram_window_delta(first_only, ims.HIST_TTFT)[0] is None

    window = [
        ims.PodSample(ts=10.0, histograms={ims.HIST_TTFT: {"0.1": 0.0, "+Inf": 0.0}}),
        ims.PodSample(ts=70.0, histograms={ims.HIST_TTFT: hist}),
    ]
    delta, count, span = ims.histogram_window_delta(window, ims.HIST_TTFT)
    assert count == 100
    assert span == pytest.approx(60.0)
    assert ims.p95_ms_from_delta(delta, count) == pytest.approx(95.0)

    reset = [
        ims.PodSample(ts=10.0, histograms={ims.HIST_TTFT: hist}),
        ims.PodSample(ts=20.0, histograms={ims.HIST_TTFT: {"0.1": 5.0, "+Inf": 5.0}}),
    ]
    assert ims.histogram_window_delta(reset, ims.HIST_TTFT)[0] is None

    ims.reset_monitoring_state()
    ims.seed_pod_sample(
        "ns",
        "p",
        ims.PodSample(ts=1.0, histograms={ims.HIST_TTFT: {"0.1": 0.0, "+Inf": 0.0}}),
    )
    ims._record_pod_sample(
        "ns",
        "p",
        ims.PodSample(ts=1.0 + ims.LATENCY_WINDOW_SECONDS + 5, histograms={ims.HIST_TTFT: hist}),
    )
    kept = ims._copy_window("ns", "p")
    assert len(kept) == 1
    assert ims.histogram_window_delta(kept, ims.HIST_TTFT)[0] is None


def test_normalize_cache_fraction_vs_percent():
    assert ims.normalize_cache_usage_pct(0.185) == pytest.approx(18.5)
    assert ims.normalize_cache_usage_pct(1.0) == pytest.approx(100.0)
    assert ims.normalize_cache_usage_pct(18.5) == pytest.approx(18.5)
    assert ims.normalize_cache_usage_pct(0.0) == pytest.approx(0.0)
    assert ims.normalize_cache_usage_pct(None) is None


def test_kv_tokens_from_cache_config_info():
    samples = ims.parse_prometheus_samples(
        _cache_config_text(1250, 16) + "\nvllm:gpu_cache_usage_perc 0.185\n"
    )
    config = ims.extract_cache_config(samples)
    assert config == (1250, 16)
    used, total = ims.kv_tokens_from_config(0.185, config)
    assert total == 20_000
    assert used == 3700
    assert ims.kv_tokens_from_config(0.185, None) == (None, None)


def test_success_rate_finish_reasons_and_empty_window():
    assert ims.success_rate_from_counts(
        {"stop": 0, "length": 0, "abort": 0},
        {"stop": 90, "length": 5, "abort": 5},
    ) == (pytest.approx(0.95), 100)
    rate, total = ims.success_rate_from_counts(
        {"stop": 10, "abort": 0},
        {"stop": 10, "abort": 0},
    )
    assert rate is None and total == 0
    rate, total = ims.success_rate_from_counts({"stop": 50}, {"stop": 10})
    assert rate is None and total == 0

    window = [
        ims.PodSample(ts=1.0, success_by_reason={"stop": 0, "abort": 0}),
        ims.PodSample(ts=2.0, success_by_reason={"stop": 19, "abort": 1}),
    ]
    assert ims.success_rate_from_window(window) == pytest.approx(0.95)


def test_httproute_join_by_backend_ref_not_route_name():
    routes = [_httproute("whisper-route", "whisper.weaverai.example.com", "whisper-standalone")]
    assert (
        ims.httproute_hostname_for_service(routes, "whisper-standalone")
        == "whisper.weaverai.example.com"
    )
    assert ims.httproute_hostname_for_service(routes, "whisper-route") is None


def test_db_max_context_only_when_injected(db):
    row = models.InferenceDeployment(
        name="m1",
        model_name="x",
        namespace="inference",
        vllm_image="vllm/vllm-openai:latest",
        context_window=8192,
        inject_max_model_len=False,
    )
    assert ims._db_max_context(row, ims.RUNTIME_VLLM_GENERATE) is None
    row.inject_max_model_len = True
    assert ims._db_max_context(row, ims.RUNTIME_VLLM_GENERATE) == 8192


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _standard_cluster():
    vllm_c = _container(
        "vllm/vllm-openai:latest",
        command=["/bin/sh", "-c"],
        args=['exec vllm serve /models/gpt --max-model-len 32768'],
        gpu=("nvidia.com/gpu", "1"),
    )
    embed_c = _container(
        "vllm-openai:bge-m3",
        args=["/models/bge", "--runner", "pooling", "--convert", "embed", "--max-model-len", "8192"],
        gpu=("nvidia.com/gpu", "0.4"),
    )
    whisper_c = _container("speaches:latest-cuda")
    llama_c = _container("ghcr.io/ggerganov/llama.cpp:server", args=["--ctx-size", "2048"])
    litellm_c = _container("ghcr.io/berriai/litellm:main")

    deps = [
        _deployment(
            "gpt-oss-120b",
            labels={"app.kubernetes.io/component": "inference"},
            selector={"app.kubernetes.io/name": "gpt-oss-120b"},
            containers=[vllm_c],
        ),
        _deployment(
            "bge-reranker-v2-m3",
            labels={"app.kubernetes.io/component": "inference"},
            selector={"app.kubernetes.io/name": "bge-reranker-v2-m3"},
            containers=[embed_c],
        ),
        _deployment(
            "whisper-standalone",
            labels={"app.kubernetes.io/component": "inference"},
            selector={"app": "whisper-standalone"},
            pod_labels={"app": "whisper-standalone"},
            containers=[whisper_c],
        ),
        _deployment(
            "llama-one",
            labels={"weaverai.io/type": "inference"},
            selector={"app": "llama-one"},
            containers=[llama_c],
        ),
        _deployment("litellm", selector={"app": "litellm"}, containers=[litellm_c]),
        _deployment(
            "unlabeled-vllm",
            selector={"app": "unlabeled-vllm"},
            containers=[_container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])],
        ),
    ]
    svcs = [
        _service("gpt-oss-120b", {"app.kubernetes.io/name": "gpt-oss-120b"}),
        _service("bge-reranker-v2-m3", {"app.kubernetes.io/name": "bge-reranker-v2-m3"}),
        _service("whisper-standalone", {"app": "whisper-standalone"}),
        _service("llama-one", {"app": "llama-one"}),
        _service("litellm", {"app": "litellm"}, port=4000, target_port=4000),
        _service("unlabeled-vllm", {"app": "unlabeled-vllm"}),
    ]
    pods = [
        _pod("gpt-oss-120b-a", labels={"app.kubernetes.io/name": "gpt-oss-120b"}),
        _pod("bge-reranker-v2-m3-a", labels={"app.kubernetes.io/name": "bge-reranker-v2-m3"}),
        _pod("whisper-standalone-a", labels={"app": "whisper-standalone"}),
        _pod("llama-one-a", labels={"app": "llama-one"}),
        _pod("litellm-a", labels={"app": "litellm"}),
        _pod("unlabeled-vllm-a", labels={"app": "unlabeled-vllm"}),
    ]
    routes = [
        _httproute("whisper-route", "whisper.example", "whisper-standalone"),
        _httproute("gpt-oss-120b", "gpt-oss-120b.example", "gpt-oss-120b"),
    ]
    return deps, svcs, pods, routes


def test_discover_requires_inference_label_excludes_litellm():
    deps, svcs, pods, routes = _standard_cluster()
    fake = _FakeK8s(deps, svcs, pods, routes)
    found = ims.discover_workloads(fake, fake, fake, ["inference"], {})
    names = {w["name"] for w in found}
    assert "whisper-standalone" in names
    assert "gpt-oss-120b" in names
    assert "bge-reranker-v2-m3" in names
    assert "llama-one" in names
    assert "litellm" not in names
    assert "unlabeled-vllm" not in names
    whisper = next(w for w in found if w["name"] == "whisper-standalone")
    assert whisper["external_hostname"] == "whisper.example"
    assert whisper["max_context_tokens"] is None
    gpt = next(w for w in found if w["name"] == "gpt-oss-120b")
    assert gpt["max_context_tokens"] == 32768
    assert gpt["runtime"] == ims.RUNTIME_VLLM_GENERATE
    bge = next(w for w in found if w["name"] == "bge-reranker-v2-m3")
    assert bge["runtime"] == ims.RUNTIME_VLLM_EMBED
    assert bge["max_context_tokens"] == 8192


def test_discover_new_service_appears_without_allowlist():
    deps, svcs, pods, routes = _standard_cluster()
    extra_c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    deps.append(
        _deployment(
            "new-model",
            labels={"weaverai.io/type": "inference"},
            selector={"app": "new-model"},
            containers=[extra_c],
        )
    )
    svcs.append(_service("new-model", {"app": "new-model"}))
    pods.append(_pod("new-model-a", labels={"app": "new-model"}))
    fake = _FakeK8s(deps, svcs, pods, routes)
    names = {w["name"] for w in ims.discover_workloads(fake, fake, fake, ["inference"], {})}
    assert "new-model" in names


def test_db_row_without_label_is_not_discovered():
    deps, svcs, pods, routes = _standard_cluster()
    fake = _FakeK8s(deps, svcs, pods, routes)
    db_rows = {("inference", "unlabeled-vllm"): object()}
    names = {w["name"] for w in ims.discover_workloads(fake, fake, fake, ["inference"], db_rows)}
    assert "unlabeled-vllm" not in names


# ---------------------------------------------------------------------------
# Snapshot + scrape
# ---------------------------------------------------------------------------

class _FakeHTTP:
    def __init__(self, mapping, status=200):
        self.mapping = mapping
        self.status = status

    def get(self, url, headers=None, timeout=None, verify=None):
        class _R:
            def __init__(self, code, text):
                self.status_code = code
                self.text = text

        for needle, body in self.mapping.items():
            if needle in url:
                if isinstance(body, tuple):
                    return _R(body[0], body[1])
                return _R(self.status, body)
        return _R(404, "")


def test_snapshot_aggregates_tps_and_skips_first_sample(db, monkeypatch):
    _connect_cluster(db)
    deps, svcs, pods, routes = _standard_cluster()
    # two replicas for gpt
    deps[0].spec.replicas = 2
    deps[0].status.ready_replicas = 2
    pods.append(_pod("gpt-oss-120b-b", labels={"app.kubernetes.io/name": "gpt-oss-120b"}))
    fake = _FakeK8s(deps, svcs, pods, routes)
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "gpt-oss-120b-a": VLLM_METRICS,
        "gpt-oss-120b-b": VLLM_METRICS.replace("200", "300").replace("1000", "1500"),
        "bge-reranker": POOLING_METRICS,
        "whisper": "# TYPE up gauge\nup 1\n",
        "llama-one": "# TYPE up gauge\nup 1\n",
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)

    first = ims.get_monitoring_snapshot(db)
    gpt = next(m for m in first.models if m.name == "gpt-oss-120b")
    assert gpt.health == "healthy"
    assert gpt.generation_tps is None  # first sample
    assert gpt.replicas_ready == 2
    assert gpt.max_context_tokens == 32768

    ims.reset_monitoring_state()
    # seed previous samples so TPS can be computed
    now = 1_000.0
    ims.seed_pod_sample(
        "inference",
        "gpt-oss-120b-a",
        ims.PodSample(ts=now - 10, prompt_total=0.0, generation_total=0.0),
    )
    ims.seed_pod_sample(
        "inference",
        "gpt-oss-120b-b",
        ims.PodSample(ts=now - 10, prompt_total=0.0, generation_total=0.0),
    )
    monkeypatch.setattr(ims.time, "monotonic", lambda: now)
    # force cache miss
    second = ims._build_snapshot(db)
    gpt = next(m for m in second.models if m.name == "gpt-oss-120b")
    assert gpt.generation_tps == pytest.approx(50.0)  # (200+300)/10
    assert gpt.prompt_tps == pytest.approx(250.0)  # (1000+1500)/10
    assert gpt.requests_running == 4
    assert gpt.gpu_cache_usage_pct_avg == pytest.approx(18.5)
    bge = next(m for m in second.models if m.name == "bge-reranker-v2-m3")
    assert bge.runtime == ims.RUNTIME_VLLM_EMBED
    whisper = next(m for m in second.models if m.name == "whisper-standalone")
    assert whisper.max_context_tokens is None
    assert whisper.generation_tps is None


def test_scrape_auth_required_and_timeout(db, monkeypatch):
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [_pod("m1-a", labels={"app": "m1"})],
    )
    _patch_k8s(monkeypatch, fake)

    def _get(url, headers=None, timeout=None, verify=None):
        class _R:
            status_code = 401
            text = "nope"
        return _R()

    monkeypatch.setattr(ims.httpx, "get", _get)
    snap = ims._build_snapshot(db)
    assert snap.models[0].health == "healthy"
    assert snap.models[0].pods[0].metrics_unavailable == "auth_required"
    assert snap.models[0].generation_tps is None


def test_partial_timeout_does_not_fail_snapshot(db, monkeypatch):
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment(
        "m1",
        labels={"weaverai.io/type": "inference"},
        replicas=2,
        ready_replicas=2,
        containers=[c],
    )
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [
            _pod("m1-ok", labels={"app": "m1"}),
            _pod("m1-slow", labels={"app": "m1"}),
        ],
    )
    _patch_k8s(monkeypatch, fake)

    def _get(url, headers=None, timeout=None, verify=None):
        if "m1-slow" in url:
            raise ims.httpx.TimeoutException("slow")
        class _R:
            status_code = 200
            text = VLLM_METRICS
        return _R()

    monkeypatch.setattr(ims.httpx, "get", _get)
    snap = ims._build_snapshot(db)
    by_name = {p.name: p for p in snap.models[0].pods}
    assert by_name["m1-ok"].scrape_ok is True
    assert by_name["m1-slow"].scrape_ok is False
    assert by_name["m1-slow"].scrape_error == "timeout"


def test_snapshot_windowed_p95_kv_tokens_and_success(db, monkeypatch):
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment(
        "m1",
        labels={"weaverai.io/type": "inference"},
        replicas=2,
        ready_replicas=2,
        containers=[c],
    )
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [_pod("m1-a", labels={"app": "m1"}), _pod("m1-b", labels={"app": "m1"})],
    )
    _patch_k8s(monkeypatch, fake)
    now = 5_000.0
    empty_hist = {"0.01": 0.0, "1.0": 0.0, "+Inf": 0.0}
    for pod_name in ("m1-a", "m1-b"):
        ims.seed_pod_sample(
            "inference",
            pod_name,
            ims.PodSample(
                ts=now - 30,
                prompt_total=0.0,
                generation_total=0.0,
                histograms={
                    ims.HIST_TTFT: dict(empty_hist),
                    ims.HIST_E2E: dict(empty_hist),
                    ims.HIST_QUEUE: dict(empty_hist),
                },
                success_by_reason={"stop": 0.0, "length": 0.0, "abort": 0.0},
            ),
        )
    body_a = "\n".join(
        [
            VLLM_METRICS,
            _hist_text_two_buckets("vllm:time_to_first_token_seconds", 50, 0),
            _hist_text_two_buckets("vllm:e2e_request_latency_seconds", 50, 0),
            _hist_text("vllm:request_queue_time_seconds", 50, le="0.01"),
            _success_text(45, 5, 0),
            _cache_config_text(1250, 16),
        ]
    )
    body_b = "\n".join(
        [
            VLLM_METRICS,
            _hist_text_two_buckets("vllm:time_to_first_token_seconds", 0, 50),
            _hist_text_two_buckets("vllm:e2e_request_latency_seconds", 0, 50),
            _hist_text("vllm:request_queue_time_seconds", 50, le="0.01"),
            _success_text(40, 0, 10),
            _cache_config_text(1250, 16),
        ]
    )
    http = _FakeHTTP({"m1-a": body_a, "m1-b": body_b})
    monkeypatch.setattr(ims.httpx, "get", http.get)
    monkeypatch.setattr(ims.time, "monotonic", lambda: now)
    snap = ims._build_snapshot(db)
    model = snap.models[0]
    assert model.latency_sample_count == 100
    assert model.latency_window_seconds == pytest.approx(30.0)
    assert model.ttft_p95_ms is not None
    pod_b = next(p for p in model.pods if p.name == "m1-b")
    assert pod_b.ttft_p95_ms is not None
    assert model.ttft_p95_ms < pod_b.ttft_p95_ms
    assert model.success_rate == pytest.approx(0.9)
    assert model.kv_cache_tokens_total == 40_000
    assert model.kv_cache_tokens_used == 7400
    assert model.kv_cache_gpu_blocks == 2500
    assert model.kv_cache_block_size == 16
    assert model.gpu_cache_usage_pct_avg == pytest.approx(18.5)


def test_snapshot_below_min_samples_is_null_p95(db, monkeypatch):
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [_pod("m1-a", labels={"app": "m1"})],
    )
    _patch_k8s(monkeypatch, fake)
    now = 2_000.0
    ims.seed_pod_sample(
        "inference",
        "m1-a",
        ims.PodSample(
            ts=now - 5,
            histograms={ims.HIST_TTFT: {"0.1": 0.0, "+Inf": 0.0}},
        ),
    )
    body = VLLM_METRICS + "\n" + _hist_text("vllm:time_to_first_token_seconds", 10)
    monkeypatch.setattr(ims.httpx, "get", _FakeHTTP({"m1-a": body}).get)
    monkeypatch.setattr(ims.time, "monotonic", lambda: now)
    snap = ims._build_snapshot(db)
    model = snap.models[0]
    assert model.latency_sample_count == 10
    assert model.ttft_p95_ms is None


def test_whisper_and_embed_have_no_latency_histogram(db, monkeypatch):
    _connect_cluster(db)
    deps, svcs, pods, routes = _standard_cluster()
    fake = _FakeK8s(deps, svcs, pods, routes)
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "gpt-oss-120b-a": VLLM_METRICS,
        "bge-reranker": POOLING_METRICS,
        "whisper": "# TYPE up gauge\nup 1\n",
        "llama-one": "# TYPE up gauge\nup 1\n",
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)
    snap = ims._build_snapshot(db)
    whisper = next(m for m in snap.models if m.name == "whisper-standalone")
    llama = next(m for m in snap.models if m.name == "llama-one")
    bge = next(m for m in snap.models if m.name == "bge-reranker-v2-m3")
    assert whisper.ttft_p95_ms is None
    assert whisper.success_rate is None
    assert whisper.kv_cache_tokens_total is None
    assert llama.ttft_p95_ms is None
    assert bge.ttft_p95_ms is None
    assert bge.generation_tps is None


def test_cache_single_flight(db, monkeypatch):
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    fake = _FakeK8s(
        [_deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])],
        [_service("m1", {"app": "m1"})],
        [_pod("m1-a", labels={"app": "m1"})],
    )
    _patch_k8s(monkeypatch, fake)
    calls = {"n": 0}

    def _get(url, headers=None, timeout=None, verify=None):
        calls["n"] += 1
        class _R:
            status_code = 200
            text = VLLM_METRICS
        return _R()

    monkeypatch.setattr(ims.httpx, "get", _get)
    a = ims.get_monitoring_snapshot(db)
    b = ims.get_monitoring_snapshot(db)
    assert a.cache_hit is False
    assert b.cache_hit is True
    assert calls["n"] == 1


def test_proxy_forbidden_raises(db, monkeypatch):
    _connect_cluster(db)
    fake = _FakeK8s([], [], [], forbidden={"deployments"})
    _patch_k8s(monkeypatch, fake)
    with pytest.raises(ims.MonitoringCapabilityError):
        ims._build_snapshot(db)


def test_no_cluster_raises(db):
    with pytest.raises(ims.NoClusterConnected):
        ims.get_monitoring_snapshot(db)


# ---------------------------------------------------------------------------
# API / RBAC
# ---------------------------------------------------------------------------

def test_monitoring_route_returns_snapshot(api_client, db, monkeypatch):
    _connect_cluster(db)
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    fake_snap = schemas.InferenceMonitoringSnapshot(models=[], sampled_at=sampled, cache_hit=False)
    monkeypatch.setattr(ims, "get_monitoring_snapshot", lambda db: fake_snap)
    resp = api_client.get("/api/inference/monitoring")
    assert resp.status_code == 200
    assert resp.json()["models"] == []


def test_monitoring_no_cluster_is_400(api_client, db):
    db.query(models.Cluster).delete()
    db.commit()
    resp = api_client.get("/api/inference/monitoring")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "No cluster connected"


def test_monitoring_capability_error_is_403(api_client, db, monkeypatch):
    _connect_cluster(db)

    def _boom(db):
        raise ims.MonitoringCapabilityError("cannot list pods")

    monkeypatch.setattr(ims, "get_monitoring_snapshot", _boom)
    resp = api_client.get("/api/inference/monitoring")
    assert resp.status_code == 403
    assert "cannot list pods" in resp.json()["detail"]
    assert "Bearer" not in resp.text


def test_unauthenticated_monitoring_is_401(monkeypatch):
    monkeypatch.delenv("WEAVERAI_DISABLE_AUTHZ", raising=False)
    fastapi_app.dependency_overrides.pop(get_db, None)
    with TestClient(fastapi_app) as client:
        resp = client.get("/api/inference/monitoring")
    assert resp.status_code == 401


def test_viewer_can_get_monitoring(db, monkeypatch):
    monkeypatch.delenv("WEAVERAI_DISABLE_AUTHZ", raising=False)
    fastapi_app.dependency_overrides.pop(get_db, None)
    role = db.query(models.Role).filter(models.Role.name == "viewer").first()
    if role is None:
        role = models.Role(name="viewer")
        db.add(role)
        db.commit()
        db.refresh(role)
    user = db.query(models.User).filter(models.User.username == "mon-viewer").first()
    if user is None:
        user = models.User(
            username="mon-viewer",
            password_hash=auth_service.hash_password("x"),
            role_id=role.id,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(
        ims,
        "get_monitoring_snapshot",
        lambda db: schemas.InferenceMonitoringSnapshot(models=[], sampled_at=sampled),
    )
    with TestClient(fastapi_app) as client:
        resp = client.get(
            "/api/inference/monitoring",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 200


VRAM_METRICS = """
# TYPE DCGM_FI_DEV_FB_USED gauge
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-1",modelName="NVIDIA H200"} 28
# TYPE DCGM_FI_DEV_FB_FREE gauge
DCGM_FI_DEV_FB_FREE{gpu="0",UUID="GPU-1",modelName="NVIDIA H200"} 139972
# TYPE DCGM_FI_DEV_GPU_UTIL gauge
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="GPU-1",modelName="NVIDIA H200"} 82
"""

TWO_GPU_METRICS = """
# TYPE DCGM_FI_DEV_FB_USED gauge
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-AAAA",modelName="NVIDIA H200"} 130000
DCGM_FI_DEV_FB_USED{gpu="1",UUID="GPU-BBBB",modelName="NVIDIA H200"} 24000
# TYPE DCGM_FI_DEV_FB_FREE gauge
DCGM_FI_DEV_FB_FREE{gpu="0",UUID="GPU-AAAA",modelName="NVIDIA H200"} 13771
DCGM_FI_DEV_FB_FREE{gpu="1",UUID="GPU-BBBB",modelName="NVIDIA H200"} 119771
# TYPE DCGM_FI_DEV_GPU_UTIL gauge
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="GPU-AAAA",modelName="NVIDIA H200"} 82
DCGM_FI_DEV_GPU_UTIL{gpu="1",UUID="GPU-BBBB",modelName="NVIDIA H200"} 31
"""


def test_extract_vram_mib_from_dcgm_used_and_free():
    samples = ims.parse_prometheus_samples(VRAM_METRICS)
    used, total = ims.extract_vram_mib(samples)
    assert used == pytest.approx(28)
    assert total == pytest.approx(140000)


def test_extract_vram_does_not_pick_busiest_gpu_when_ambiguous():
    """Multi-GPU scrape without a matcher must not guess the busiest card."""
    used, total = ims.extract_vram_mib(
        ims.parse_prometheus_samples(TWO_GPU_METRICS), gpu_count=1
    )
    assert used is None
    assert total is None


def test_parse_dcgm_per_uuid_no_sum():
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(TWO_GPU_METRICS))
    assert set(tele) == {"GPU-AAAA", "GPU-BBBB"}
    assert tele["GPU-AAAA"].memory_used_mib == pytest.approx(130000)
    assert tele["GPU-AAAA"].memory_total_mib == pytest.approx(143771)
    assert tele["GPU-AAAA"].utilization_pct == pytest.approx(82)
    assert tele["GPU-BBBB"].memory_used_mib == pytest.approx(24000)
    assert tele["GPU-BBBB"].utilization_pct == pytest.approx(31)
    assert tele["GPU-AAAA"].gpu_index == 0
    assert tele["GPU-BBBB"].gpu_index == 1


def test_parse_dcgm_ignores_vgpu_copies_for_totals():
    text = """
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-1"} 100
DCGM_FI_DEV_FB_FREE{gpu="0",UUID="GPU-1"} 900
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="GPU-1"} 50
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-1",pod="m1-a",namespace="inference",vgpu="0"} 40
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-1",pod="m2-a",namespace="inference",vgpu="1"} 60
DCGM_FI_DEV_GPU_UTIL{gpu="0",UUID="GPU-1",pod="m1-a",namespace="inference",vgpu="0"} 40
"""
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(text))
    assert tele["GPU-1"].memory_used_mib == pytest.approx(100)
    assert tele["GPU-1"].memory_total_mib == pytest.approx(1000)
    assert tele["GPU-1"].utilization_pct == pytest.approx(50)
    assert tele["GPU-1"].pod_namespaces["m1-a"] == "inference"


def test_match_gpu_by_uuid():
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(TWO_GPU_METRICS))
    dcgm = {"gpu-node-1": tele}
    hit = ims.match_gpu_telemetry(
        node_name="gpu-node-1",
        gpu_device_uuid="GPU-BBBB",
        gpu_device_index=0,
        pod_names=["m-b"],
        namespace="inference",
        dcgm_by_node=dcgm,
    )
    assert hit is not None
    assert hit.uuid == "GPU-BBBB"
    assert hit.utilization_pct == pytest.approx(31)


def test_match_gpu_by_index_scoped_to_node():
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(TWO_GPU_METRICS))
    dcgm = {"gpu-node-1": tele}
    hit = ims.match_gpu_telemetry(
        node_name="gpu-node-1",
        gpu_device_uuid=None,
        gpu_device_index=1,
        pod_names=[],
        namespace="inference",
        dcgm_by_node=dcgm,
    )
    assert hit is not None
    assert hit.uuid == "GPU-BBBB"


def test_match_gpu_unknown_on_multi_gpu_returns_none():
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(TWO_GPU_METRICS))
    dcgm = {"gpu-node-1": tele}
    hit = ims.match_gpu_telemetry(
        node_name="gpu-node-1",
        gpu_device_uuid=None,
        gpu_device_index=None,
        pod_names=["orphan"],
        namespace="inference",
        dcgm_by_node=dcgm,
    )
    assert hit is None


def test_match_gpu_single_gpu_fallback():
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(VRAM_METRICS))
    dcgm = {"gpu-0": tele}
    hit = ims.match_gpu_telemetry(
        node_name="gpu-0",
        gpu_device_uuid=None,
        gpu_device_index=None,
        pod_names=["m1-a"],
        namespace="inference",
        dcgm_by_node=dcgm,
    )
    assert hit is not None
    assert hit.uuid == "GPU-1"
    assert hit.utilization_pct == pytest.approx(82)


def test_match_gpu_by_pod_attribution():
    text = TWO_GPU_METRICS + """
DCGM_FI_DEV_FB_USED{gpu="1",UUID="GPU-BBBB",pod="model-b-0",namespace="inference",vgpu="0"} 24000
"""
    tele = ims.parse_dcgm_gpu_telemetry(ims.parse_prometheus_samples(text))
    hit = ims.match_gpu_telemetry(
        node_name="n1",
        gpu_device_uuid=None,
        gpu_device_index=None,
        pod_names=["model-b-0"],
        namespace="inference",
        dcgm_by_node={"n1": tele},
    )
    assert hit is not None
    assert hit.uuid == "GPU-BBBB"


def test_extract_vram_from_byte_gauges():
    text = """
vllm:gpu_memory_usage_bytes 29360128
vllm:gpu_memory_total_bytes 146800640000
"""
    used, total = ims.extract_vram_mib(ims.parse_prometheus_samples(text))
    assert used == pytest.approx(28)
    assert total == pytest.approx(140000)


def test_detect_queue_and_kv_and_success_issues():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    model = schemas.InferenceModelMetrics(
        name="m1",
        namespace="inference",
        runtime="vllm_generate",
        health="healthy",
        health_detail="1/1 ready",
        replicas_desired=1,
        replicas_ready=1,
        requests_waiting=12,
        success_rate=0.82,
        latency_sample_count=40,
        queue_wait_p95_ms=800,
        gpu_cache_usage_pct_max=97,
        sampled_at=sampled,
    )
    kinds = {i.kind for i in ims.detect_performance_issues(model, [], sampled)}
    assert kinds == {"queue_backlog", "low_success", "high_latency", "kv_pressure"}


def test_detect_oomkilled_as_past_issue():
    finished = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    last = SimpleNamespace(
        terminated=SimpleNamespace(reason="OOMKilled", finished_at=finished, message="")
    )
    pod = _pod("m1-a", last_state=last)
    sampled = finished + timedelta(hours=2)
    model = schemas.InferenceModelMetrics(
        name="m1",
        namespace="inference",
        runtime="vllm_generate",
        health="healthy",
        health_detail="1/1 ready",
        replicas_desired=1,
        replicas_ready=1,
        sampled_at=sampled,
    )
    issues = ims.detect_performance_issues(model, [pod], sampled)
    assert len(issues) == 1
    assert issues[0].kind == "oom"
    assert issues[0].ongoing is False
    assert issues[0].at == finished


def test_pick_display_issues_lists_every_open_kind_and_recent_closed():
    now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)

    def row(kind, summary, started, ended=None):
        return SimpleNamespace(
            kind=kind,
            summary=summary,
            started_at=started,
            ended_at=ended,
        )

    picked = ims._pick_display_issues(
        [
            row("kv_pressure", "KV cache was 97% full", now),
            row("queue_backlog", "12 requests waiting in the queue", now),
            row(
                "oom",
                "Pod ran out of memory (OOMKilled)",
                now - timedelta(hours=2),
                now - timedelta(hours=2),
            ),
            row(
                "queue_backlog",
                "old queue",
                now - timedelta(hours=1),
                now - timedelta(hours=1),
            ),
        ],
        now,
    )
    assert [item.kind for item in picked] == [
        "queue_backlog",
        "kv_pressure",
        "queue_backlog",
        "oom",
    ]
    assert picked[0].ongoing is True
    assert picked[0].summary == "12 requests waiting in the queue"
    assert picked[2].ongoing is False
    assert picked[2].summary == "old queue"
    assert picked[3].kind == "oom"


def _seed_samples(db, now, *, seconds=(8, 4), namespace="inference", name="m1", **values):
    """Persist a breaching sample window so the sustain gate lets a rule open."""
    for offset in seconds:
        db.add(
            models.InferenceMetricSample(
                sampled_at=now - timedelta(seconds=offset),
                namespace=namespace,
                name=name,
                **values,
            )
        )
    db.commit()


def test_sync_attaches_all_open_performance_issues(db):
    sampled = datetime.now(timezone.utc)
    model = schemas.InferenceModelMetrics(
        name="m1",
        namespace="inference",
        runtime="vllm_generate",
        health="healthy",
        health_detail="1/1 ready",
        replicas_desired=1,
        replicas_ready=1,
        requests_waiting=12,
        success_rate=0.82,
        latency_sample_count=40,
        queue_wait_p95_ms=800,
        gpu_cache_usage_pct_max=97,
        sampled_at=sampled,
    )
    _seed_samples(
        db,
        sampled,
        requests_waiting=12,
        success_rate=0.82,
        gpu_cache_usage_pct=97,
    )
    out = ims.sync_performance_issues(db, [model], [], sampled)
    kinds = [item.kind for item in out[0].performance_issues]
    assert kinds == ["low_success", "queue_backlog", "high_latency", "kv_pressure"]
    assert out[0].performance_issue is not None
    assert out[0].performance_issue.kind == "low_success"


# ---------------------------------------------------------------------------
# Alert rules
# ---------------------------------------------------------------------------

def _metric_model(sampled, **fields):
    base = dict(
        name="m1",
        namespace="inference",
        runtime="vllm_generate",
        health="healthy",
        health_detail="1/1 ready",
        replicas_desired=1,
        replicas_ready=1,
        sampled_at=sampled,
    )
    base.update(fields)
    return schemas.InferenceModelMetrics(**base)


def _rules(**picks):
    """Resolved rules where each `key=threshold` pick is switched on."""
    return ims.resolve_monitoring_rules(
        {key: {"enabled": True, "threshold": value} for key, value in picks.items()}
    )


def test_monitoring_rule_defaults_keep_new_bottleneck_rules_off(db):
    by_key = {rule.key: rule for rule in ims.list_monitoring_rules(db).rules}
    assert by_key["high_ttft"].enabled is False
    assert by_key["high_ttft"].threshold == pytest.approx(1000.0)
    assert by_key["low_tps"].enabled is False
    # The rules that existed before the picker keep firing as they always did.
    assert by_key["queue_backlog"].enabled is True
    assert by_key["queue_backlog"].threshold == pytest.approx(8.0)
    assert by_key["low_success"].threshold == pytest.approx(95.0)
    assert by_key["kv_pressure"].enabled is True


def test_high_ttft_rule_fires_only_when_enabled():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    slow = _metric_model(sampled, ttft_p95_ms=1500, latency_sample_count=40)
    assert not any(
        item.kind == "high_ttft"
        for item in ims.detect_performance_issues(slow, [], sampled)
    )

    context = ims.IssueEvalContext(rules=_rules(high_ttft=1000.0))
    issues = ims.detect_performance_issues(slow, [], sampled, context)
    assert [item.kind for item in issues] == ["high_ttft"]
    assert "1.50s" in issues[0].summary

    quick = _metric_model(sampled, ttft_p95_ms=400, latency_sample_count=40)
    assert not ims.detect_performance_issues(quick, [], sampled, context)


def test_high_ttft_rule_waits_for_the_p95_sample_gate():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    context = ims.IssueEvalContext(rules=_rules(high_ttft=1000.0))
    quiet = _metric_model(sampled, ttft_p95_ms=4000, latency_sample_count=3)
    assert not ims.detect_performance_issues(quiet, [], sampled, context)


def test_low_tps_rule_needs_requests_in_flight():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    context = ims.IssueEvalContext(rules=_rules(low_tps=10.0))

    idle = _metric_model(sampled, generation_tps=0.0, requests_running=0, requests_waiting=0)
    assert not ims.detect_performance_issues(idle, [], sampled, context)

    busy = _metric_model(sampled, generation_tps=3.0, requests_running=2, requests_waiting=1)
    issues = ims.detect_performance_issues(busy, [], sampled, context)
    assert [item.kind for item in issues] == ["low_tps"]
    assert "3.0 tokens/sec" in issues[0].summary


def test_low_tps_rule_waits_for_a_sustained_dip():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    busy = _metric_model(sampled, generation_tps=3.0, requests_running=2)
    rules = _rules(low_tps=10.0)

    single_dip = ims.IssueEvalContext(rules=rules, sustained={"low_tps": False})
    assert not ims.detect_performance_issues(busy, [], sampled, single_dip)

    held = ims.IssueEvalContext(rules=rules, sustained={"low_tps": True})
    assert [i.kind for i in ims.detect_performance_issues(busy, [], sampled, held)] == [
        "low_tps"
    ]


def test_open_incident_holds_until_the_metric_clears_the_margin():
    sampled = datetime(2026, 1, 1, tzinfo=timezone.utc)
    easing = _metric_model(sampled, gpu_cache_usage_pct_max=91)
    fresh = ims.IssueEvalContext()
    assert not ims.detect_performance_issues(easing, [], sampled, fresh)

    open_already = ims.IssueEvalContext(open_kinds=frozenset({"kv_pressure"}))
    assert [
        i.kind for i in ims.detect_performance_issues(easing, [], sampled, open_already)
    ] == ["kv_pressure"]

    recovered = _metric_model(sampled, gpu_cache_usage_pct_max=80)
    assert not ims.detect_performance_issues(recovered, [], sampled, open_already)


def test_sustained_breaches_needs_every_sample_in_the_window(db):
    now = datetime.now(timezone.utc)
    model = _metric_model(now, gpu_cache_usage_pct_max=97)
    rules = ims.default_monitoring_rules()

    assert ims._sustained_breaches(db, model, rules, now).get("kv_pressure") is False

    _seed_samples(db, now, gpu_cache_usage_pct=97)
    assert ims._sustained_breaches(db, model, rules, now)["kv_pressure"] is True

    _seed_samples(db, now, seconds=(2,), gpu_cache_usage_pct=40)
    assert ims._sustained_breaches(db, model, rules, now)["kv_pressure"] is False


def test_sustained_breaches_lets_queue_wait_fire_off_the_live_scrape(db):
    now = datetime.now(timezone.utc)
    model = _metric_model(now, queue_wait_p95_ms=800, latency_sample_count=40)
    allowed = ims._sustained_breaches(db, model, ims.default_monitoring_rules(), now)
    # Queue wait p95 isn't persisted, so it can't be sustain-checked.
    assert allowed["high_latency"] is True


def test_disabling_a_rule_closes_its_open_incident(db):
    now = datetime.now(timezone.utc)
    model = _metric_model(now, requests_waiting=12)
    _seed_samples(db, now, requests_waiting=12)

    out = ims.sync_performance_issues(db, [model], [], now)
    assert [i.kind for i in out[0].performance_issues] == ["queue_backlog"]
    assert out[0].performance_issues[0].ongoing is True

    off = ims.resolve_monitoring_rules({"queue_backlog": {"enabled": False}})
    later = now + timedelta(seconds=5)
    out = ims.sync_performance_issues(db, [model], [], later, off)
    assert [i.ongoing for i in out[0].performance_issues] == [False]


def test_save_monitoring_rules_clamps_and_rejects_unknown_keys(db):
    saved = ims.save_monitoring_rules(
        db,
        [
            schemas.InferenceMonitoringRuleUpdate(
                key="high_ttft", enabled=True, threshold=999_999.0
            )
        ],
    )
    high_ttft = next(rule for rule in saved.rules if rule.key == "high_ttft")
    assert high_ttft.enabled is True
    assert high_ttft.threshold == pytest.approx(120_000.0)
    assert ims.get_monitoring_rules(db).enabled("high_ttft") is True

    with pytest.raises(ValueError):
        ims.save_monitoring_rules(
            db,
            [schemas.InferenceMonitoringRuleUpdate(key="nope", enabled=True)],
        )


def test_monitoring_rules_round_trip_over_http(api_client):
    resp = api_client.get("/api/inference/monitoring/rules")
    assert resp.status_code == 200
    keys = [rule["key"] for rule in resp.json()["rules"]]
    assert "high_ttft" in keys and "low_tps" in keys

    resp = api_client.put(
        "/api/inference/monitoring/rules",
        json={"rules": [{"key": "low_tps", "enabled": True, "threshold": 25}]},
    )
    assert resp.status_code == 200
    low_tps = next(r for r in resp.json()["rules"] if r["key"] == "low_tps")
    assert low_tps["enabled"] is True
    assert low_tps["threshold"] == pytest.approx(25.0)

    resp = api_client.get("/api/inference/monitoring/rules")
    low_tps = next(r for r in resp.json()["rules"] if r["key"] == "low_tps")
    assert low_tps["enabled"] is True
    assert low_tps["threshold"] == pytest.approx(25.0)


def test_legacy_flat_rules_json_still_loads(db):
    row = ims._get_or_create_monitoring_settings(db)
    row.rules_json = json.dumps({"queue_backlog": {"enabled": False, "threshold": 3}})
    db.commit()
    listed = ims.list_monitoring_rules(db)
    backlog = next(rule for rule in listed.rules if rule.key == "queue_backlog")
    assert backlog.enabled is False
    assert backlog.threshold == pytest.approx(3.0)
    assert listed.email == ""
    assert listed.subscriptions == []


def test_per_model_subscription_skips_other_models(db):
    now = datetime.now(timezone.utc)
    watched = _metric_model(now, name="watched", requests_waiting=12)
    ignored = _metric_model(now, name="ignored", requests_waiting=12)
    _seed_samples(db, now, name="watched", requests_waiting=12)
    _seed_samples(db, now, name="ignored", requests_waiting=12)

    subs = {"inference/watched": ["queue_backlog"]}
    out = ims.sync_performance_issues(
        db,
        [watched, ignored],
        [],
        now,
        ims.default_monitoring_rules(),
        subs,
        "",
    )
    by_name = {m.name: [i.kind for i in m.performance_issues if i.ongoing] for m in out}
    assert by_name["watched"] == ["queue_backlog"]
    assert by_name["ignored"] == []


def test_opening_an_incident_sends_mail(db, monkeypatch):
    sent = []

    def _fake_send(recipients, model, issue):
        sent.append((list(recipients), model.name, issue.kind))

    monkeypatch.setattr(ims, "send_monitoring_alert_email", _fake_send)
    now = datetime.now(timezone.utc)
    model = _metric_model(now, requests_waiting=12)
    _seed_samples(db, now, requests_waiting=12)
    ims.sync_performance_issues(
        db,
        [model],
        [],
        now,
        ims.default_monitoring_rules(),
        {},
        "ops@example.com",
    )
    assert sent == [(["ops@example.com"], "m1", "queue_backlog")]


def test_save_monitoring_rules_round_trips_email_and_subscriptions(db):
    saved = ims.save_monitoring_rules(
        db,
        [],
        email="ops@example.com, second@example.com",
        subscriptions=[
            schemas.InferenceMonitoringSubscription(
                namespace="inference",
                name="gpt-oss",
                rule_keys=["high_ttft", "queue_backlog", "nope"],
            )
        ],
    )
    assert saved.email == "ops@example.com, second@example.com"
    assert saved.subscriptions[0].name == "gpt-oss"
    assert saved.subscriptions[0].rule_keys == ["high_ttft", "queue_backlog"]
    listed = ims.list_monitoring_rules(db)
    assert listed.email == saved.email
    assert listed.subscriptions[0].rule_keys == ["high_ttft", "queue_backlog"]


def test_save_monitoring_rules_rejects_bad_email(db):
    with pytest.raises(ValueError):
        ims.save_monitoring_rules(db, [], email="not-an-address")


def test_monitoring_rules_rejects_unknown_key_over_http(api_client):
    resp = api_client.put(
        "/api/inference/monitoring/rules",
        json={"rules": [{"key": "made_up", "enabled": True}]},
    )
    assert resp.status_code == 400


def test_snapshot_vram_from_serving_metrics(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [_pod("m1-a", labels={"app": "m1"})],
    )
    _patch_k8s(monkeypatch, fake)
    monkeypatch.setattr(ims.httpx, "get", _FakeHTTP({"m1-a": VLLM_METRICS + VRAM_METRICS}).get)
    snap = ims._build_snapshot(db)
    assert snap.models[0].gpu_memory_used_mib == pytest.approx(28)
    assert snap.models[0].gpu_memory_total_mib == pytest.approx(140000)
    # KV stays separate from physical util (util only from matched exporter GPU).
    assert snap.models[0].gpu_cache_usage_pct_avg == pytest.approx(18.5)


def test_snapshot_vram_from_dcgm_exporter(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    inf_pod = _pod("m1-a", labels={"app": "m1"}, node_name="gpu-0")
    dcgm = _pod(
        "nvidia-dcgm-exporter-x",
        namespace="gpu-operator",
        labels={"app": "nvidia-dcgm-exporter"},
        node_name="gpu-0",
    )
    dcgm.spec.containers = [
        SimpleNamespace(ports=[SimpleNamespace(name="metrics", container_port=9400)])
    ]
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [inf_pod, dcgm],
    )
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "m1-a": VLLM_METRICS,
        "nvidia-dcgm-exporter-x": VRAM_METRICS,
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)
    snap = ims._build_snapshot(db)
    model = snap.models[0]
    assert model.gpu_memory_used_mib == pytest.approx(28)
    assert model.gpu_memory_total_mib == pytest.approx(140000)
    assert model.gpu is not None
    assert model.gpu.uuid == "GPU-1"
    assert model.gpu.index == 0
    assert model.gpu.utilization_pct == pytest.approx(82)
    assert model.gpu.name == "NVIDIA H200"
    assert model.gpu_cache_usage_pct_avg == pytest.approx(18.5)


def test_snapshot_two_pinned_models_separate_gpus(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    db.add(
        models.InferenceDeployment(
            name="model-a",
            namespace="inference",
            model_name="model-a",
            status="running",
            gpu_pinning_enabled=True,
            gpu_device_uuid="GPU-AAAA",
            gpu_device_index=0,
            target_node="gpu-node-1",
        )
    )
    db.add(
        models.InferenceDeployment(
            name="model-b",
            namespace="inference",
            model_name="model-b",
            status="running",
            gpu_pinning_enabled=True,
            gpu_device_uuid="GPU-BBBB",
            gpu_device_index=1,
            target_node="gpu-node-1",
        )
    )
    db.commit()
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep_a = _deployment("model-a", labels={"weaverai.io/type": "inference"}, containers=[c])
    dep_b = _deployment("model-b", labels={"weaverai.io/type": "inference"}, containers=[c])
    pod_a = _pod("model-a-0", labels={"app": "model-a"}, node_name="gpu-node-1")
    pod_b = _pod("model-b-0", labels={"app": "model-b"}, node_name="gpu-node-1")
    dcgm = _pod(
        "nvidia-dcgm-exporter-x",
        namespace="gpu-operator",
        labels={"app": "nvidia-dcgm-exporter"},
        node_name="gpu-node-1",
    )
    dcgm.spec.containers = [
        SimpleNamespace(ports=[SimpleNamespace(name="metrics", container_port=9400)])
    ]
    fake = _FakeK8s(
        [dep_a, dep_b],
        [_service("model-a", {"app": "model-a"}), _service("model-b", {"app": "model-b"})],
        [pod_a, pod_b, dcgm],
    )
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "model-a-0": VLLM_METRICS,
        "model-b-0": VLLM_METRICS,
        "nvidia-dcgm-exporter-x": TWO_GPU_METRICS,
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)
    snap = ims._build_snapshot(db)
    by_name = {m.name: m for m in snap.models}
    assert by_name["model-a"].gpu is not None
    assert by_name["model-a"].gpu.uuid == "GPU-AAAA"
    assert by_name["model-a"].gpu.utilization_pct == pytest.approx(82)
    assert by_name["model-a"].gpu_memory_used_mib == pytest.approx(130000)
    assert by_name["model-b"].gpu is not None
    assert by_name["model-b"].gpu.uuid == "GPU-BBBB"
    assert by_name["model-b"].gpu.utilization_pct == pytest.approx(31)
    assert by_name["model-b"].gpu_memory_used_mib == pytest.approx(24000)
    # Must not report node-summed 154000 / 287542 on either card.
    assert by_name["model-a"].gpu_memory_used_mib != pytest.approx(154000)
    assert by_name["model-b"].gpu_memory_total_mib == pytest.approx(143771)


def test_snapshot_unknown_assignment_multi_gpu_no_guess(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    c = _container(
        "vllm/vllm-openai:latest",
        command=["vllm"],
        args=["serve", "m"],
        gpu=("nvidia.com/gpu", "1"),
    )
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    inf_pod = _pod("m1-a", labels={"app": "m1"}, node_name="gpu-node-1")
    dcgm = _pod(
        "nvidia-dcgm-exporter-x",
        namespace="gpu-operator",
        labels={"app": "nvidia-dcgm-exporter"},
        node_name="gpu-node-1",
    )
    dcgm.spec.containers = [
        SimpleNamespace(ports=[SimpleNamespace(name="metrics", container_port=9400)])
    ]
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [inf_pod, dcgm],
    )
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "m1-a": VLLM_METRICS,
        "nvidia-dcgm-exporter-x": TWO_GPU_METRICS,
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)
    snap = ims._build_snapshot(db)
    model = snap.models[0]
    assert model.gpu is None
    assert model.gpu_memory_used_mib is None
    assert model.gpu_memory_total_mib is None
    assert model.gpu_cache_usage_pct_avg == pytest.approx(18.5)


def test_snapshot_index_match_without_uuid(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    db.add(
        models.InferenceDeployment(
            name="m1",
            namespace="inference",
            model_name="m1",
            status="running",
            gpu_pinning_enabled=True,
            gpu_device_index=1,
            target_node="gpu-node-1",
        )
    )
    db.commit()
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("m1", labels={"weaverai.io/type": "inference"}, containers=[c])
    inf_pod = _pod("m1-a", labels={"app": "m1"}, node_name="gpu-node-1")
    dcgm = _pod(
        "nvidia-dcgm-exporter-x",
        namespace="gpu-operator",
        labels={"app": "nvidia-dcgm-exporter"},
        node_name="gpu-node-1",
    )
    dcgm.spec.containers = [
        SimpleNamespace(ports=[SimpleNamespace(name="metrics", container_port=9400)])
    ]
    fake = _FakeK8s(
        [dep],
        [_service("m1", {"app": "m1"})],
        [inf_pod, dcgm],
    )
    _patch_k8s(monkeypatch, fake)
    http = _FakeHTTP({
        "m1-a": VLLM_METRICS,
        "nvidia-dcgm-exporter-x": TWO_GPU_METRICS,
    })
    monkeypatch.setattr(ims.httpx, "get", http.get)
    snap = ims._build_snapshot(db)
    assert snap.models[0].gpu is not None
    assert snap.models[0].gpu.uuid == "GPU-BBBB"
    assert snap.models[0].gpu.index == 1


def test_snapshot_persists_last_performance_issue(db, monkeypatch):
    ims.reset_monitoring_state()
    _connect_cluster(db)
    c = _container("vllm/vllm-openai:latest", command=["vllm"], args=["serve", "m"])
    dep = _deployment("oom-hist", labels={"weaverai.io/type": "inference"}, containers=[c])
    finished = datetime.now(timezone.utc) - timedelta(hours=2)
    last = SimpleNamespace(
        terminated=SimpleNamespace(
            reason="OOMKilled", finished_at=finished, message="cuda OOM"
        )
    )
    fake = _FakeK8s(
        [dep],
        [_service("oom-hist", {"app": "oom-hist"})],
        [_pod("oom-hist-a", labels={"app": "oom-hist"}, last_state=last)],
    )
    _patch_k8s(monkeypatch, fake)
    monkeypatch.setattr(ims.httpx, "get", _FakeHTTP({"oom-hist-a": VLLM_METRICS}).get)
    first = ims._build_snapshot(db)
    issues = first.models[0].performance_issues
    assert [item.kind for item in issues] == ["oom"]
    issue = first.models[0].performance_issue
    assert issue is not None
    assert issue.kind == "oom"
    assert issue.ongoing is False
    assert "OOMKilled" in issue.summary

    ims.reset_monitoring_state()
    second = ims._build_snapshot(db)
    again = second.models[0].performance_issue
    assert again is not None
    assert again.kind == "oom"
    rows = db.query(models.InferencePerformanceIssue).all()
    assert len(rows) == 1


def _history_model(**kwargs):
    sampled = kwargs.pop("sampled_at", datetime.now(timezone.utc))
    payload = dict(
        name="m1",
        namespace="inference",
        runtime="vllm_generate",
        health="healthy",
        health_detail="1/1 ready",
        replicas_desired=1,
        replicas_ready=1,
        sampled_at=sampled,
        pods=[],
    )
    payload.update(kwargs)
    return schemas.InferenceModelMetrics(**payload)


def test_persist_metric_history_rate_limits_and_returns_series(db):
    sampled = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    first = ims.persist_metric_history(
        db,
        [_history_model(sampled_at=sampled, generation_tps=10.0, gpu_cache_usage_pct_avg=18.5)],
        sampled,
    )
    assert len(first[0].history) >= 1
    assert first[0].history[-1].gpu_cache_usage_pct == pytest.approx(18.5)
    count = db.query(models.InferenceMetricSample).count()
    ims.persist_metric_history(
        db,
        [_history_model(sampled_at=sampled + timedelta(seconds=2), generation_tps=11.0, gpu_cache_usage_pct_avg=19.0)],
        sampled + timedelta(seconds=2),
    )
    assert db.query(models.InferenceMetricSample).count() == count
    later = sampled + timedelta(seconds=6)
    second = ims.persist_metric_history(
        db,
        [_history_model(sampled_at=later, generation_tps=12.0, gpu_cache_usage_pct_avg=22.0)],
        later,
    )
    assert db.query(models.InferenceMetricSample).count() == count + 1
    kv = [point.gpu_cache_usage_pct for point in second[0].history]
    assert any(value is not None and abs(value - 18.5) < 0.01 for value in kv)
    assert any(value is not None and abs(value - 22.0) < 0.01 for value in kv)


def test_downsample_points_keeps_ends():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    points = [
        schemas.InferenceMetricPoint(sampled_at=start + timedelta(seconds=i), gpu_cache_usage_pct=float(i))
        for i in range(200)
    ]
    out = ims._downsample_points(points, max_points=10)
    assert len(out) <= 10
    assert out[0].gpu_cache_usage_pct == 0
    assert out[-1].gpu_cache_usage_pct == 199


def test_unacknowledged_ended_issue_survives_retention(db):
    old = datetime.now(timezone.utc) - timedelta(days=10)
    db.add(
        models.InferencePerformanceIssue(
            namespace="inference",
            name="m1",
            kind="queue_backlog",
            summary="Sunday backlog",
            started_at=old,
            last_seen_at=old,
            ended_at=old,
        )
    )
    db.add(
        models.InferencePerformanceIssue(
            namespace="inference",
            name="m1",
            kind="low_success",
            summary="acked and old",
            started_at=old,
            last_seen_at=old,
            ended_at=old,
            acknowledged_at=old,
            acknowledged_by="admin",
        )
    )
    db.commit()
    sampled = datetime.now(timezone.utc)
    ims.sync_performance_issues(db, [_history_model(sampled_at=sampled)], [], sampled)
    remaining = {row.kind for row in db.query(models.InferencePerformanceIssue).all()}
    assert "queue_backlog" in remaining
    assert "low_success" not in remaining


def test_acknowledge_performance_issue(db):
    now = datetime.now(timezone.utc)
    row = models.InferencePerformanceIssue(
        namespace="inference",
        name="m1",
        kind="queue_backlog",
        summary="waiting",
        started_at=now,
        last_seen_at=now,
        ended_at=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    out = ims.acknowledge_performance_issue(db, row.id, actor="admin", note="seen")
    assert out.acknowledged_by == "admin"
    assert out.acknowledge_note == "seen"
    listed = ims.list_performance_issues(db, include_acknowledged=False)
    assert listed == []


def test_acknowledge_issue_route(api_client, db):
    now = datetime.now(timezone.utc)
    row = models.InferencePerformanceIssue(
        namespace="inference",
        name="m1",
        kind="queue_backlog",
        summary="waiting",
        started_at=now,
        last_seen_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    resp = api_client.post(
        f"/api/inference/monitoring/issues/{row.id}/acknowledge",
        json={"note": "ok"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["acknowledged_by"]
    listed = api_client.get("/api/inference/monitoring/issues")
    assert listed.status_code == 200
    assert listed.json()["issues"] == []


def test_persist_metric_history_attaches_baseline_and_status(db):
    sampled = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    for index, tps in enumerate((10.0, 12.0, 14.0)):
        ims.persist_metric_history(
            db,
            [_history_model(
                sampled_at=sampled + timedelta(seconds=index * 6),
                generation_tps=tps,
                requests_waiting=0,
            )],
            sampled + timedelta(seconds=index * 6),
        )
    last = ims.persist_metric_history(
        db,
        [_history_model(
            sampled_at=sampled + timedelta(seconds=24),
            generation_tps=40.0,
            requests_waiting=20,
            ttft_p95_ms=2000,
            success_rate=0.5,
        )],
        sampled + timedelta(seconds=24),
    )[0]
    assert last.baseline is not None
    assert last.metric_status is not None
    assert last.metric_status.requests_waiting in ("warn", "danger")


def test_monitoring_summary_empty(db):
    summary = ims.monitoring_summary(db, hours=24)
    assert summary.empty is True
    assert summary.total == 0


def test_monitoring_summary_deltas(db):
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    db.add(models.InferenceMetricSample(
        sampled_at=start,
        namespace="inference",
        name="m1",
        requests_finished_total=10,
        requests_aborted_total=1,
        ttft_p95_ms=100,
    ))
    db.add(models.InferenceMetricSample(
        sampled_at=start + timedelta(hours=1),
        namespace="inference",
        name="m1",
        requests_finished_total=40,
        requests_aborted_total=2,
        ttft_p95_ms=250,
    ))
    db.commit()
    summary = ims.monitoring_summary(db, hours=24)
    assert summary.empty is False
    assert summary.total == 30
    assert summary.aborted == 1
    assert summary.worst_ttft_p95_ms == 250


def test_list_needs_attention_merges_failed_import(db):
    from app.services.model_import_operations import create_operation, finalize_operation

    row = create_operation(db, target_node="n", gallery_model_name="qwen")
    finalize_operation(db, row.id, status="failed", error="disk full")
    items = ims.list_needs_attention(db)
    assert any(i.source == "import" and i.name == "qwen" for i in items)

