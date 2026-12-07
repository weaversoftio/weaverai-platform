"""Live monitoring of inference workloads: discover labeled Deployments,
match a Service, sample each ready pod's /metrics through the Kubernetes API
proxy, and return health + throughput snapshots for the Serving dashboard.

A card is opt-in via label (`weaverai.io/type=inference` or
`app.kubernetes.io/component=inference`) plus a matching Service. Image/command
guessing and InferenceDeployment DB rows do not create cards. DB rows only
widen the namespace set and optionally supply a proven max-context fallback.

Physical GPU VRAM/utilization come from per-UUID DCGM metrics on a same-node
dcgm-exporter, matched via gallery pin UUID/index (or pod labels / single-GPU
fallback). vLLM KV-cache occupancy stays a separate metric. Performance
incidents (queue, success, KV, OOM) are persisted so the card can show a
last-issue line.
"""
from __future__ import annotations

import json
import logging
import math
import shlex
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import httpx
from kubernetes import client
from kubernetes.client.rest import ApiException
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy.orm import Session

from app import models, schemas
from app.config import settings
from app.k8s_tls import K8S_VERIFY_SSL
from app.services import mail_service
from app.services.cluster_service import get_current_cluster_info

logger = logging.getLogger(__name__)

DEFAULT_NAMESPACE = "inference"
SNAPSHOT_TTL_SECONDS = 2.0
POD_SCRAPE_TIMEOUT = 2.0
OVERALL_DEADLINE_SECONDS = 8.0
MAX_SCRAPE_WORKERS = 8
HISTORY_MIN_INTERVAL_SECONDS = 5.0
HISTORY_RETENTION = timedelta(days=7)
HISTORY_MAX_POINTS = 504
GATEWAY_HTTP_ROUTE_VERSIONS = ("v1", "v1beta1")

RUNTIME_VLLM_GENERATE = "vllm_generate"
RUNTIME_VLLM_EMBED = "vllm_embed"
RUNTIME_WHISPER = "whisper"
RUNTIME_LLAMA = "llama_cpp"
RUNTIME_LITELLM = "litellm"
RUNTIME_UNKNOWN = "unknown"

TERMINAL_WAITING_REASONS = frozenset(
    {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "CreateContainerConfigError",
        "CreateContainerError",
        "InvalidImageName",
        "RunContainerError",
    }
)

PROMPT_TOKEN_ALIASES = (
    "vllm:prompt_tokens_total",
    "vllm_prompt_tokens_total",
    "vllm:prompt_tokens",
    "vllm_prompt_tokens",
)
GENERATION_TOKEN_ALIASES = (
    "vllm:generation_tokens_total",
    "vllm_generation_tokens_total",
    "vllm:generation_tokens",
    "vllm_generation_tokens",
)
RUNNING_ALIASES = (
    "vllm:num_requests_running",
    "vllm_num_requests_running",
)
WAITING_ALIASES = (
    "vllm:num_requests_waiting",
    "vllm_num_requests_waiting",
)
CACHE_ALIASES = (
    "vllm:gpu_cache_usage_perc",
    "vllm_gpu_cache_usage_perc",
    "vllm:kv_cache_usage_perc",
    "vllm_kv_cache_usage_perc",
)
TTFT_HIST_ALIASES = (
    "vllm:time_to_first_token_seconds",
    "vllm_time_to_first_token_seconds",
)
E2E_HIST_ALIASES = (
    "vllm:e2e_request_latency_seconds",
    "vllm_e2e_request_latency_seconds",
    "vllm:request_latency_seconds",
    "vllm_request_latency_seconds",
)
QUEUE_HIST_ALIASES = (
    "vllm:request_queue_time_seconds",
    "vllm_request_queue_time_seconds",
)
SUCCESS_ALIASES = (
    "vllm:request_success_total",
    "vllm_request_success_total",
)
CACHE_CONFIG_ALIASES = (
    "vllm:cache_config_info",
    "vllm_cache_config_info",
)

HIST_TTFT = "ttft"
HIST_E2E = "e2e"
HIST_QUEUE = "queue"

SUCCESS_FINISH_REASONS = frozenset({"stop", "length"})
ABORT_FINISH_REASONS = frozenset({"abort"})

LATENCY_WINDOW_SECONDS = 60.0
MIN_LATENCY_SAMPLES = 20
MAX_SAMPLES_PER_POD = 30
LATENCY_QUANTILE = 0.95

DCGM_USED_ALIASES = ("DCGM_FI_DEV_FB_USED",)
DCGM_FREE_ALIASES = ("DCGM_FI_DEV_FB_FREE",)
DCGM_TOTAL_ALIASES = ("DCGM_FI_DEV_FB_TOTAL",)
DCGM_UTIL_ALIASES = ("DCGM_FI_DEV_GPU_UTIL",)
GPU_MEM_USED_BYTES_ALIASES = (
    "vllm:gpu_memory_usage_bytes",
    "vllm_gpu_memory_usage_bytes",
    "gpu_memory_used_bytes",
    "nvidia_smi_memory_used_bytes",
)
GPU_MEM_TOTAL_BYTES_ALIASES = (
    "vllm:gpu_memory_total_bytes",
    "vllm_gpu_memory_total_bytes",
    "gpu_memory_total_bytes",
    "nvidia_smi_memory_total_bytes",
)
BYTES_AS_MIB_THRESHOLD = 4_000_000.0
DCGM_EXPORTER_PORT = 9400
DCGM_SCRAPE_TIMEOUT = 1.0
DCGM_LABEL_SELECTORS = (
    "app=nvidia-dcgm-exporter",
    "app.kubernetes.io/name=dcgm-exporter",
)
GPU_SHARING_TIME_SLICING = "time-slicing"

QUEUE_WAITING_ISSUE = 8.0
QUEUE_WAIT_P95_ISSUE_MS = 500.0
SUCCESS_RATE_ISSUE = 0.95
KV_PRESSURE_PCT = 95.0
TTFT_ISSUE_MS = 1000.0
LOW_TPS_ISSUE = 10.0
ISSUE_RETENTION = timedelta(days=7)
ISSUE_DISPLAY_LOOKBACK = timedelta(days=7)
ISSUE_DEDUPE_WINDOW = timedelta(minutes=2)
ISSUE_HISTORY_CAP = 50
ISSUE_KIND_ORDER = (
    "oom",
    "crash",
    "unhealthy",
    "low_success",
    "queue_backlog",
    "high_latency",
    "high_ttft",
    "low_tps",
    "kv_pressure",
)

# A breach has to hold this long before an incident opens, and has to fall this
# far back past the threshold before it closes. Without both, a model sitting
# right at its threshold would open and close an incident on every 5s poll and
# bury the card's issue history.
SUSTAIN_SECONDS = 10.0
LOW_TPS_SUSTAIN_SECONDS = 30.0
CLEAR_MARGIN = 0.9


@dataclass(frozen=True)
class MonitoringRuleSpec:
    """A rule the customer can switch on and tune. `key` doubles as the issue
    kind, so an incident row is traceable back to the rule that opened it."""

    key: str
    label: str
    description: str
    unit: str  # ms | tok/s | requests | percent
    comparison: str  # above | below -- which side of the threshold is bad
    default_enabled: bool
    default_threshold: float
    min_threshold: float
    max_threshold: float
    # Column on InferenceMetricSample this rule reads for its sustain check.
    # None means the metric isn't persisted, so the rule fires off the live
    # scrape alone (see _sustained_breaches).
    sample_field: Optional[str] = None


MONITORING_RULE_SPECS: Tuple[MonitoringRuleSpec, ...] = (
    MonitoringRuleSpec(
        key="high_ttft",
        label="Slow time to first token",
        description=(
            "Users wait too long for the first token. A p95 above this is a "
            "serving bottleneck."
        ),
        unit="ms",
        comparison="above",
        default_enabled=False,
        default_threshold=TTFT_ISSUE_MS,
        min_threshold=50.0,
        max_threshold=120_000.0,
        sample_field="ttft_p95_ms",
    ),
    MonitoringRuleSpec(
        key="low_tps",
        label="Low tokens per second",
        description=(
            "The model is generating slowly while it has work in flight. The "
            "right number depends on the model and GPU, so start from what you "
            "normally see and lower it until it stops crying wolf."
        ),
        unit="tok/s",
        comparison="below",
        default_enabled=False,
        default_threshold=LOW_TPS_ISSUE,
        min_threshold=0.1,
        max_threshold=100_000.0,
        sample_field="generation_tps",
    ),
    MonitoringRuleSpec(
        key="queue_backlog",
        label="Requests queueing up",
        description="Requests are waiting for a slot instead of being served.",
        unit="requests",
        comparison="above",
        default_enabled=True,
        default_threshold=QUEUE_WAITING_ISSUE,
        min_threshold=1.0,
        max_threshold=10_000.0,
        sample_field="requests_waiting",
    ),
    MonitoringRuleSpec(
        key="high_latency",
        label="Long queue wait",
        description="Requests sit in the queue before the model starts on them.",
        unit="ms",
        comparison="above",
        default_enabled=True,
        default_threshold=QUEUE_WAIT_P95_ISSUE_MS,
        min_threshold=10.0,
        max_threshold=120_000.0,
    ),
    MonitoringRuleSpec(
        key="low_success",
        label="Requests failing",
        description="The share of requests the engine finishes successfully.",
        unit="percent",
        comparison="below",
        default_enabled=True,
        default_threshold=SUCCESS_RATE_ISSUE * 100.0,
        min_threshold=1.0,
        max_threshold=100.0,
        sample_field="success_rate_pct",
    ),
    MonitoringRuleSpec(
        key="kv_pressure",
        label="KV cache nearly full",
        description="Little room left for new conversations before requests queue.",
        unit="percent",
        comparison="above",
        default_enabled=True,
        default_threshold=KV_PRESSURE_PCT,
        min_threshold=10.0,
        max_threshold=100.0,
        sample_field="gpu_cache_usage_pct",
    ),
)

MONITORING_RULE_SPECS_BY_KEY: Dict[str, MonitoringRuleSpec] = {
    spec.key: spec for spec in MONITORING_RULE_SPECS
}


@dataclass(frozen=True)
class MonitoringRules:
    """Catalog defaults with the customer's saved picks applied."""

    resolved: Mapping[str, Tuple[bool, float]] = field(default_factory=dict)

    def enabled(self, key: str) -> bool:
        entry = self.resolved.get(key)
        if entry is not None:
            return entry[0]
        spec = MONITORING_RULE_SPECS_BY_KEY.get(key)
        return spec.default_enabled if spec else False

    def threshold(self, key: str) -> float:
        entry = self.resolved.get(key)
        if entry is not None:
            return entry[1]
        spec = MONITORING_RULE_SPECS_BY_KEY.get(key)
        return spec.default_threshold if spec else 0.0

    def sustain_seconds(self, key: str) -> float:
        return LOW_TPS_SUSTAIN_SECONDS if key == "low_tps" else SUSTAIN_SECONDS


def default_monitoring_rules() -> MonitoringRules:
    return MonitoringRules(
        {
            spec.key: (spec.default_enabled, spec.default_threshold)
            for spec in MONITORING_RULE_SPECS
        }
    )


def _model_sub_key(namespace: str, name: str) -> str:
    return f"{namespace}/{name}"


def parse_notify_emails(raw: str) -> List[str]:
    """Split a comma/semicolon list into addresses. Empty parts are dropped."""
    out: List[str] = []
    seen: set[str] = set()
    for part in (raw or "").replace(";", ",").split(","):
        addr = part.strip()
        if not addr:
            continue
        if "@" not in addr or " " in addr or addr in seen:
            continue
        seen.add(addr)
        out.append(addr)
    return out


def smtp_configured() -> bool:
    return mail_service.smtp_configured()


def _smtp_from_address() -> str:
    return mail_service.smtp_from_address()


def send_monitoring_alert_email(
    recipients: Sequence[str],
    model: schemas.InferenceModelMetrics,
    issue: DetectedIssue,
) -> None:
    """Best-effort SMTP send. Failures are logged; they must not break scraping."""
    addrs = [a for a in recipients if a]
    if not addrs or not smtp_configured():
        return
    spec = MONITORING_RULE_SPECS_BY_KEY.get(issue.kind)
    title = spec.label if spec else issue.kind
    subject = f"[WeaverAI] {model.name}: {title}"
    body = (
        f"Model: {model.namespace}/{model.name}\n"
        f"Alert: {title}\n"
        f"{issue.summary}\n"
    )
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = _smtp_from_address()
    message["To"] = ", ".join(addrs)
    message.set_content(body)
    try:
        mail_service.send_message(message)
    except Exception:
        logger.warning(
            "Failed to send serving alert mail for %s/%s (%s)",
            model.namespace,
            model.name,
            issue.kind,
            exc_info=True,
        )


def rules_for_model(
    base: MonitoringRules,
    subscriptions: Mapping[str, Sequence[str]],
    namespace: str,
    name: str,
) -> MonitoringRules:
    """If any per-model picks exist, only those keys fire for this model.
    An empty subscriptions map keeps the previous all-models behaviour."""
    if not subscriptions:
        return base
    allowed = {str(key) for key in (subscriptions.get(_model_sub_key(namespace, name)) or [])}
    resolved: Dict[str, Tuple[bool, float]] = {}
    for spec in MONITORING_RULE_SPECS:
        resolved[spec.key] = (spec.key in allowed, base.threshold(spec.key))
    return MonitoringRules(resolved)


def _clamp_threshold(spec: MonitoringRuleSpec, value: Optional[float]) -> float:
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return spec.default_threshold
    return max(spec.min_threshold, min(spec.max_threshold, float(value)))


def resolve_monitoring_rules(overrides: Mapping[str, Any]) -> MonitoringRules:
    resolved: Dict[str, Tuple[bool, float]] = {}
    for spec in MONITORING_RULE_SPECS:
        saved = overrides.get(spec.key) if isinstance(overrides, Mapping) else None
        enabled = spec.default_enabled
        threshold = spec.default_threshold
        if isinstance(saved, Mapping):
            if "enabled" in saved:
                enabled = bool(saved.get("enabled"))
            threshold = _clamp_threshold(spec, saved.get("threshold"))
        resolved[spec.key] = (enabled, threshold)
    return MonitoringRules(resolved)


def _get_or_create_monitoring_settings(db: Session) -> models.InferenceMonitoringSettings:
    row = db.query(models.InferenceMonitoringSettings).first()
    if row is None:
        row = models.InferenceMonitoringSettings(rules_json="{}")
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _load_settings_blob(db: Session) -> Dict[str, Any]:
    """Normalize legacy `{key: {enabled, threshold}}` blobs and the current
    `{rules, email, subscriptions}` shape into the current shape."""
    row = db.query(models.InferenceMonitoringSettings).first()
    if row is None or not row.rules_json:
        return {"rules": {}, "email": "", "subscriptions": {}}
    try:
        data = json.loads(row.rules_json)
    except (ValueError, TypeError):
        logger.warning("Ignoring unreadable inference monitoring rules_json")
        return {"rules": {}, "email": "", "subscriptions": {}}
    if not isinstance(data, dict):
        return {"rules": {}, "email": "", "subscriptions": {}}
    if "rules" in data or "email" in data or "subscriptions" in data:
        rules = data.get("rules") if isinstance(data.get("rules"), dict) else {}
        raw_subs = data.get("subscriptions")
        subs = raw_subs if isinstance(raw_subs, dict) else {}
        return {
            "rules": rules,
            "email": str(data.get("email") or ""),
            "subscriptions": {
                str(k): [str(x) for x in (v or []) if str(x) in MONITORING_RULE_SPECS_BY_KEY]
                for k, v in subs.items()
                if isinstance(v, list)
            },
        }
    return {"rules": data, "email": "", "subscriptions": {}}


def _load_rule_overrides(db: Session) -> Dict[str, Any]:
    return _load_settings_blob(db).get("rules") or {}


def get_monitoring_rules(db: Session) -> MonitoringRules:
    """Resolved rules for the detector. Never raises -- monitoring must keep
    working with catalog defaults if the settings row is unreadable."""
    try:
        return resolve_monitoring_rules(_load_rule_overrides(db))
    except Exception:
        logger.warning("Falling back to default monitoring rules", exc_info=True)
        return default_monitoring_rules()


def get_monitoring_subscriptions(db: Session) -> Dict[str, List[str]]:
    try:
        blob = _load_settings_blob(db)
        subs = blob.get("subscriptions") or {}
        return subs if isinstance(subs, dict) else {}
    except Exception:
        logger.warning("Ignoring unreadable monitoring subscriptions", exc_info=True)
        return {}


def get_notify_email(db: Session) -> str:
    try:
        return str(_load_settings_blob(db).get("email") or "")
    except Exception:
        return ""


def _rule_to_schema(
    spec: MonitoringRuleSpec, rules: MonitoringRules
) -> schemas.InferenceMonitoringRule:
    return schemas.InferenceMonitoringRule(
        key=spec.key,
        label=spec.label,
        description=spec.description,
        unit=spec.unit,
        comparison=spec.comparison,
        enabled=rules.enabled(spec.key),
        threshold=rules.threshold(spec.key),
        default_enabled=spec.default_enabled,
        default_threshold=spec.default_threshold,
        min_threshold=spec.min_threshold,
        max_threshold=spec.max_threshold,
    )


def _subscriptions_to_schema(
    subscriptions: Mapping[str, Sequence[str]],
) -> List[schemas.InferenceMonitoringSubscription]:
    out: List[schemas.InferenceMonitoringSubscription] = []
    for key, rule_keys in subscriptions.items():
        if "/" not in str(key):
            continue
        namespace, name = str(key).split("/", 1)
        if not namespace or not name:
            continue
        out.append(
            schemas.InferenceMonitoringSubscription(
                namespace=namespace,
                name=name,
                rule_keys=[k for k in rule_keys if k in MONITORING_RULE_SPECS_BY_KEY],
            )
        )
    out.sort(key=lambda item: (item.namespace, item.name))
    return out


def list_monitoring_rules(db: Session) -> schemas.InferenceMonitoringRulesResponse:
    blob = _load_settings_blob(db)
    rules = resolve_monitoring_rules(blob.get("rules") or {})
    return schemas.InferenceMonitoringRulesResponse(
        rules=[_rule_to_schema(spec, rules) for spec in MONITORING_RULE_SPECS],
        email=str(blob.get("email") or ""),
        smtp_configured=smtp_configured(),
        subscriptions=_subscriptions_to_schema(blob.get("subscriptions") or {}),
    )


def save_monitoring_rules(
    db: Session,
    updates: Sequence[schemas.InferenceMonitoringRuleUpdate],
    email: Optional[str] = None,
    subscriptions: Optional[Sequence[schemas.InferenceMonitoringSubscription]] = None,
) -> schemas.InferenceMonitoringRulesResponse:
    """Persist enable/threshold picks, mail address, and per-model subscriptions.
    Unknown rule keys are rejected; thresholds are clamped to the rule's bounds."""
    unknown = [u.key for u in updates if u.key not in MONITORING_RULE_SPECS_BY_KEY]
    if unknown:
        raise ValueError(f"Unknown monitoring rule(s): {', '.join(sorted(set(unknown)))}")

    blob = _load_settings_blob(db)
    overrides = dict(blob.get("rules") or {})
    for update in updates:
        spec = MONITORING_RULE_SPECS_BY_KEY[update.key]
        threshold = update.threshold
        if threshold is None:
            existing = overrides.get(spec.key)
            if isinstance(existing, Mapping):
                threshold = existing.get("threshold")
        overrides[spec.key] = {
            "enabled": bool(update.enabled),
            "threshold": _clamp_threshold(spec, threshold),
        }

    if email is not None:
        cleaned = email.strip()
        if cleaned and not parse_notify_emails(cleaned):
            raise ValueError("Enter a valid email address (comma-separated if several).")
        blob["email"] = cleaned
    if subscriptions is not None:
        mapped: Dict[str, List[str]] = {}
        for item in subscriptions:
            ns = (item.namespace or "").strip()
            name = (item.name or "").strip()
            if not ns or not name:
                continue
            keys = [k for k in item.rule_keys if k in MONITORING_RULE_SPECS_BY_KEY]
            mapped[_model_sub_key(ns, name)] = keys
        blob["subscriptions"] = mapped

    blob["rules"] = overrides
    row = _get_or_create_monitoring_settings(db)
    row.rules_json = json.dumps(blob)
    db.commit()
    # Snapshots are cached for SNAPSHOT_TTL_SECONDS, so drop the cache or the
    # next poll would still be scored against the old rules.
    invalidate_snapshot_cache()
    rules = resolve_monitoring_rules(overrides)
    return schemas.InferenceMonitoringRulesResponse(
        rules=[_rule_to_schema(spec, rules) for spec in MONITORING_RULE_SPECS],
        email=str(blob.get("email") or ""),
        smtp_configured=smtp_configured(),
        subscriptions=_subscriptions_to_schema(blob.get("subscriptions") or {}),
    )


class NoClusterConnected(Exception):
    """No connected cluster in the platform DB."""


class MonitoringCapabilityError(Exception):
    """The connected token cannot list inference resources or proxy pods."""


class IssueNotFound(Exception):
    """No InferencePerformanceIssue row for the given id."""


# ---------------------------------------------------------------------------
# Generic object access (works with kubernetes client models and SimpleNamespace)
# ---------------------------------------------------------------------------

def _g(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _labels(obj: Any) -> Dict[str, str]:
    raw = _g(obj, "labels") or {}
    if isinstance(raw, Mapping):
        return {str(k): str(v) for k, v in raw.items()}
    return {}


def _meta(obj: Any) -> Any:
    return _g(obj, "metadata")


def _spec(obj: Any) -> Any:
    return _g(obj, "spec")


def _status(obj: Any) -> Any:
    return _g(obj, "status")


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    try:
        return list(value)
    except TypeError:
        return []


def _as_mapping(value: Any) -> Dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            data = to_dict()
            if isinstance(data, Mapping):
                return dict(data)
        except Exception:
            return {}
    return {}


# ---------------------------------------------------------------------------
# Command / runtime / context parsing
# ---------------------------------------------------------------------------

def flatten_command_tokens(command: Any, args: Any) -> List[str]:
    """Flatten container command+args, including `/bin/sh -c` script strings."""
    tokens: List[str] = []
    for piece in list(_as_list(command)) + list(_as_list(args)):
        if piece is None:
            continue
        text = str(piece).strip()
        if not text:
            continue
        if "\n" in text or " " in text:
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    tokens.extend(shlex.split(line, posix=True))
                except ValueError:
                    tokens.extend(line.split())
        else:
            tokens.append(text)
    return tokens


def _blob_from_container(container: Any) -> str:
    image = str(_g(container, "image") or "")
    tokens = flatten_command_tokens(_g(container, "command"), _g(container, "args"))
    return " ".join([image] + tokens).lower()


def classify_runtime(containers: Sequence[Any], labels: Optional[Mapping[str, str]] = None) -> str:
    label_blob = " ".join(f"{k}={v}" for k, v in (labels or {}).items()).lower()
    blob = " ".join(_blob_from_container(c) for c in containers).lower()
    combined = f"{blob} {label_blob}"
    if "litellm" in combined:
        return RUNTIME_LITELLM
    if "speaches" in combined or "whisper" in combined:
        return RUNTIME_WHISPER
    if "llama.cpp" in combined or "llama-cpp" in combined or "llamacpp" in combined:
        return RUNTIME_LLAMA
    if "vllm" in combined:
        if "--runner pooling" in combined or "--convert embed" in combined or "--convert classify" in combined:
            return RUNTIME_VLLM_EMBED
        return RUNTIME_VLLM_GENERATE
    return RUNTIME_UNKNOWN


def parse_max_context_tokens(command: Any, args: Any) -> Optional[int]:
    tokens = flatten_command_tokens(command, args)
    for i, tok in enumerate(tokens):
        if tok in ("--max-model-len", "--ctx-size", "-c") and i + 1 < len(tokens):
            try:
                value = int(str(tokens[i + 1]).strip().strip("\"'"))
            except (TypeError, ValueError):
                continue
            if tok == "-c" and value <= 0:
                continue
            return value
        for prefix in ("--max-model-len=", "--ctx-size="):
            if tok.startswith(prefix):
                try:
                    return int(tok[len(prefix):].strip().strip("\"'"))
                except (TypeError, ValueError):
                    continue
    return None


def _db_max_context(row: Optional[models.InferenceDeployment], runtime: str) -> Optional[int]:
    if row is None or runtime == RUNTIME_WHISPER:
        return None
    window = getattr(row, "context_window", None)
    if not window or int(window) <= 0:
        return None
    if runtime == RUNTIME_LLAMA and bool(getattr(row, "inject_llama_context", False)):
        return int(window)
    if runtime in (RUNTIME_VLLM_GENERATE, RUNTIME_VLLM_EMBED, "vllm") and bool(
        getattr(row, "inject_max_model_len", False)
    ):
        return int(window)
    return None


# ---------------------------------------------------------------------------
# Selectors, ports, GPU, health
# ---------------------------------------------------------------------------

def service_selects_deployment(service: Any, deployment: Any) -> bool:
    """True when every Service selector key/value is present on the pod template labels."""
    selector = _g(_spec(service), "selector") or {}
    if isinstance(selector, Mapping):
        selector_items = {str(k): str(v) for k, v in selector.items()}
    else:
        selector_items = {str(k): str(v) for k, v in _as_mapping(selector).items()}
    if not selector_items:
        return False
    pod_labels = _labels(_meta(_g(_spec(deployment), "template")))
    return all(pod_labels.get(k) == v for k, v in selector_items.items())


def _deployment_selector_labels(deployment: Any) -> Dict[str, str]:
    selector = _g(_spec(deployment), "selector")
    match_labels = _g(selector, "match_labels") or _g(selector, "matchLabels") or {}
    if isinstance(match_labels, Mapping):
        return {str(k): str(v) for k, v in match_labels.items()}
    return {str(k): str(v) for k, v in _as_mapping(match_labels).items()}


def _label_selector_string(labels: Mapping[str, str]) -> str:
    return ",".join(f"{k}={v}" for k, v in labels.items())


def _int_or_name(value: Any) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
        return text
    inner = getattr(value, "real", None)
    if inner is not None and inner is not value:
        return _int_or_name(inner)
    return str(value)


def resolve_container_port(service: Any, containers: Sequence[Any]) -> int:
    """Container port used by the Kubernetes pod proxy. Named targetPorts are resolved."""
    ports = _as_list(_g(_spec(service), "ports"))
    chosen = None
    for port in ports:
        if str(_g(port, "name") or "").lower() == "http":
            chosen = port
            break
    if chosen is None and ports:
        chosen = ports[0]
    if chosen is None:
        return 8000
    target = _int_or_name(_g(chosen, "target_port") or _g(chosen, "targetPort"))
    if isinstance(target, int) and 1 <= target <= 65535:
        return target
    if isinstance(target, str):
        for container in containers:
            for cport in _as_list(_g(container, "ports")):
                if str(_g(cport, "name") or "") == target:
                    cp = _int_or_name(_g(cport, "container_port") or _g(cport, "containerPort"))
                    if isinstance(cp, int):
                        return cp
    service_port = _int_or_name(_g(chosen, "port"))
    if isinstance(service_port, int) and 1 <= service_port <= 65535:
        return service_port
    return 8000


def gpu_from_containers(containers: Sequence[Any]) -> Tuple[Optional[str], Optional[float]]:
    for container in containers:
        resources = _g(container, "resources")
        for bucket_name in ("limits", "requests"):
            bucket = _as_mapping(_g(resources, bucket_name))
            for key, raw in bucket.items():
                lowered = str(key).lower()
                if "gpu" in lowered or "/mig-" in lowered:
                    try:
                        return str(key), float(raw)
                    except (TypeError, ValueError):
                        return str(key), None
    return None, None


def _pod_ready(pod: Any) -> bool:
    if str(_g(_status(pod), "phase") or "").lower() != "running":
        return False
    statuses = _as_list(_g(_status(pod), "container_statuses") or _g(_status(pod), "containerStatuses"))
    if not statuses:
        return False
    return all(bool(_g(cs, "ready")) for cs in statuses)


def _pod_restarts(pod: Any) -> int:
    statuses = _as_list(_g(_status(pod), "container_statuses") or _g(_status(pod), "containerStatuses"))
    total = 0
    for cs in statuses:
        try:
            total += int(_g(cs, "restart_count") or _g(cs, "restartCount") or 0)
        except (TypeError, ValueError):
            continue
    return total


def _waiting_reason(pod: Any) -> Optional[str]:
    statuses = _as_list(_g(_status(pod), "container_statuses") or _g(_status(pod), "containerStatuses"))
    for cs in statuses:
        state = _g(cs, "state") or {}
        waiting = _g(state, "waiting")
        reason = _g(waiting, "reason")
        if reason:
            return str(reason)
    conds = _as_list(_g(_status(pod), "conditions"))
    for cond in conds:
        if str(_g(cond, "type")) == "PodScheduled" and str(_g(cond, "status")) == "False":
            return str(_g(cond, "reason") or "Unschedulable")
    return None


def derive_health(
    desired: int,
    ready: int,
    pods: Sequence[Any],
    deployment: Any,
) -> Tuple[str, str]:
    desired = max(int(desired or 0), 0)
    ready = max(int(ready or 0), 0)
    if desired == 0:
        return "stopped", "0/0 ready"
    if ready >= desired:
        return "healthy", f"{ready}/{desired} ready"
    if ready > 0:
        return "degraded", f"{ready}/{desired} ready"

    reasons = [r for r in (_waiting_reason(p) for p in pods) if r]
    terminal = next((r for r in reasons if r in TERMINAL_WAITING_REASONS), None)
    if terminal:
        return "unhealthy", terminal
    unsched = next((r for r in reasons if r in ("Unschedulable", "SchedulerError")), None)
    if unsched:
        return "unhealthy", unsched
    for cond in _as_list(_g(_status(deployment), "conditions")):
        if str(_g(cond, "type")) == "Progressing" and str(_g(cond, "reason")) == "ProgressDeadlineExceeded":
            return "unhealthy", "ProgressDeadlineExceeded"
        if str(_g(cond, "type")) == "ReplicaFailure" and str(_g(cond, "status")) == "True":
            return "unhealthy", str(_g(cond, "reason") or "ReplicaFailure")
    if any(str(_g(_status(p), "phase") or "").lower() == "failed" for p in pods):
        return "unhealthy", "Failed"
    return "starting", f"{ready}/{desired} ready"


def is_inference_workload(
    runtime: str,
    labels: Mapping[str, str],
) -> bool:
    """True when the Deployment opted into Serving Monitoring via label.

    Runtime is only used to keep LiteLLM off the dashboard even if someone
    stamps an inference label on the gateway.
    """
    if runtime == RUNTIME_LITELLM:
        return False
    if labels.get("weaverai.io/type") == "inference":
        return True
    if labels.get("app.kubernetes.io/component") == "inference":
        return True
    return False


# ---------------------------------------------------------------------------
# Prometheus parsing (label-aware) + TPS + latency + KV
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LabeledSample:
    name: str
    labels: Mapping[str, str]
    value: float


@dataclass
class PodSample:
    ts: float
    prompt_total: Optional[float] = None
    generation_total: Optional[float] = None
    histograms: Dict[str, Dict[str, float]] = field(default_factory=dict)
    success_by_reason: Dict[str, float] = field(default_factory=dict)
    cache_usage_pct: Optional[float] = None
    kv_cache_tokens_used: Optional[int] = None
    kv_cache_tokens_total: Optional[int] = None


def parse_prometheus_samples(text: str) -> List[LabeledSample]:
    """Parse Prometheus exposition text, keeping labels. NaN/Inf values are skipped."""
    out: List[LabeledSample] = []
    try:
        families = list(text_string_to_metric_families(text or ""))
    except Exception:
        return out
    for family in families:
        for sample in family.samples:
            name = str(getattr(sample, "name", "") or "")
            if not name:
                continue
            try:
                value = float(sample.value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            raw_labels = getattr(sample, "labels", None) or {}
            labels = {str(k): str(v) for k, v in dict(raw_labels).items()}
            out.append(LabeledSample(name=name, labels=labels, value=value))
    return out


def flatten_samples(samples: Sequence[LabeledSample]) -> Dict[str, float]:
    """Sum samples by metric name. Histogram `le` labels are discarded here."""
    out: Dict[str, float] = {}
    for sample in samples:
        out[sample.name] = out.get(sample.name, 0.0) + sample.value
    return out


def parse_prometheus_metrics(text: str) -> Dict[str, float]:
    """Sum samples by metric name. NaN/Inf values are skipped."""
    return flatten_samples(parse_prometheus_samples(text))


def _expand_aliases(aliases: Sequence[str], suffix: str = "") -> Tuple[str, ...]:
    names: List[str] = []
    seen = set()
    for alias in aliases:
        variants = [alias]
        if alias.startswith("vllm:"):
            variants.append("vllm_" + alias[5:])
        elif alias.startswith("vllm_"):
            variants.append("vllm:" + alias[5:])
        for variant in variants:
            full = variant + suffix
            if full not in seen:
                seen.add(full)
                names.append(full)
    return tuple(names)


def _first_metric(parsed: Mapping[str, float], aliases: Sequence[str]) -> Optional[float]:
    for alias in aliases:
        if alias in parsed:
            return parsed[alias]
    for alias in aliases:
        for key, value in parsed.items():
            if key == alias or key.startswith(alias + "_"):
                if key.endswith("_created") or key.endswith("_bucket") or key.endswith("_count"):
                    continue
                return value
    return None


def _samples_for_names(
    samples: Sequence[LabeledSample], names: Sequence[str]
) -> List[LabeledSample]:
    wanted = set(names)
    return [s for s in samples if s.name in wanted]


def extract_histogram_buckets(
    samples: Sequence[LabeledSample], aliases: Sequence[str]
) -> Optional[Dict[str, float]]:
    """Cumulative `le` → count for the first alias family that has buckets.

    Extra labels (e.g. model_name) are summed so a pod with one engine yields
    one histogram. Returns None when no `_bucket` samples match.
    """
    for alias in aliases:
        bucket_names = _expand_aliases((alias,), "_bucket")
        count_names = _expand_aliases((alias,), "_count")
        buckets: Dict[str, float] = {}
        count_total = 0.0
        for sample in _samples_for_names(samples, bucket_names):
            le = sample.labels.get("le")
            if le is None:
                continue
            buckets[str(le)] = buckets.get(str(le), 0.0) + sample.value
        for sample in _samples_for_names(samples, count_names):
            count_total += sample.value
        if not buckets:
            continue
        if "+Inf" not in buckets and "Inf" not in buckets and count_total > 0:
            buckets["+Inf"] = count_total
        return buckets
    return None


def extract_success_by_reason(samples: Sequence[LabeledSample]) -> Dict[str, float]:
    names = _expand_aliases(SUCCESS_ALIASES)
    out: Dict[str, float] = {}
    for sample in _samples_for_names(samples, names):
        reason = (
            sample.labels.get("finished_reason")
            or sample.labels.get("finish_reason")
            or ""
        ).strip().lower()
        out[reason] = out.get(reason, 0.0) + sample.value
    return out


def extract_cache_config(
    samples: Sequence[LabeledSample],
) -> Optional[Tuple[int, int]]:
    """Return (num_gpu_blocks, block_size) from vllm:cache_config_info labels."""
    names = set(_expand_aliases(CACHE_CONFIG_ALIASES))
    for sample in samples:
        if sample.name not in names:
            continue
        raw_blocks = sample.labels.get("num_gpu_blocks")
        raw_size = sample.labels.get("block_size")
        if raw_blocks is None or raw_size is None:
            continue
        try:
            blocks = int(float(raw_blocks))
            block_size = int(float(raw_size))
        except (TypeError, ValueError):
            continue
        if blocks > 0 and block_size > 0:
            return blocks, block_size
    return None


def usage_as_fraction(raw: Optional[float]) -> Optional[float]:
    if raw is None or not math.isfinite(raw) or raw < 0:
        return None
    if raw <= 1.0:
        return raw
    return raw / 100.0


def normalize_cache_usage_pct(raw: Optional[float]) -> Optional[float]:
    """vLLM documents gpu_cache_usage_perc as a fraction (1.0 = 100%)."""
    frac = usage_as_fraction(raw)
    if frac is None:
        return None
    return frac * 100.0


def kv_tokens_from_config(
    raw_usage: Optional[float],
    config: Optional[Tuple[int, int]],
) -> Tuple[Optional[int], Optional[int]]:
    if config is None:
        return None, None
    blocks, block_size = config
    total = blocks * block_size
    if total <= 0:
        return None, None
    frac = usage_as_fraction(raw_usage)
    used = None if frac is None else int(round(frac * total))
    return used, total


def _gpu_uuid_from_labels(labels: Mapping[str, str]) -> str:
    return (
        labels.get("UUID")
        or labels.get("uuid")
        or ""
    ).strip()


def _gpu_index_from_labels(labels: Mapping[str, str]) -> Optional[int]:
    for key in ("gpu", "GPU", "device", "gpu_id", "gpuId"):
        raw = labels.get(key)
        if raw is None or str(raw).strip() == "":
            continue
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            continue
    return None


def _to_mib(value: float) -> float:
    if value >= BYTES_AS_MIB_THRESHOLD:
        return value / (1024.0 * 1024.0)
    return value


def _is_device_level_series(labels: Mapping[str, str]) -> bool:
    """True for physical-card DCGM rows (ignore virtual/pod replica copies)."""
    pod = str(labels.get("pod") or labels.get("Pod") or "").strip()
    vgpu = str(labels.get("vgpu") or labels.get("VGPU") or "").strip()
    return not pod and not vgpu


@dataclass
class GpuTelemetry:
    uuid: str
    gpu_index: Optional[int] = None
    model_name: Optional[str] = None
    hostname: Optional[str] = None
    utilization_pct: Optional[float] = None
    memory_used_mib: Optional[float] = None
    memory_free_mib: Optional[float] = None
    memory_total_mib: Optional[float] = None
    # Pod attribution rows (virtual GPUs) — match only, not card totals.
    pod_namespaces: Dict[str, str] = field(default_factory=dict)


def parse_dcgm_gpu_telemetry(
    samples: Sequence[LabeledSample],
) -> Dict[str, GpuTelemetry]:
    """Parse DCGM samples into per-UUID physical GPU telemetry.

    Device-level series (no ``pod`` / ``vgpu`` label) supply util + framebuffer.
    Pod-labeled copies are retained only for attribution matching. If a UUID has
    only pod-labeled rows (no device row), one copy's values are used as the
    card total — never summed across replicas.
    """
    by_uuid: Dict[str, GpuTelemetry] = {}
    pod_level_values: Dict[str, Dict[str, float]] = {}

    def _ensure(uuid: str, labels: Mapping[str, str]) -> GpuTelemetry:
        entry = by_uuid.get(uuid)
        if entry is None:
            entry = GpuTelemetry(uuid=uuid)
            by_uuid[uuid] = entry
        idx = _gpu_index_from_labels(labels)
        if entry.gpu_index is None and idx is not None:
            entry.gpu_index = idx
        model = labels.get("modelName") or labels.get("model_name")
        if entry.model_name is None and model:
            entry.model_name = str(model).strip()
        host = labels.get("Hostname") or labels.get("hostname")
        if entry.hostname is None and host:
            entry.hostname = str(host).strip()
        return entry

    def _apply_metric(entry: GpuTelemetry, name: str, value: float) -> None:
        if name in DCGM_USED_ALIASES:
            entry.memory_used_mib = _to_mib(value)
        elif name in DCGM_FREE_ALIASES:
            entry.memory_free_mib = _to_mib(value)
        elif name in DCGM_TOTAL_ALIASES:
            entry.memory_total_mib = _to_mib(value)
        elif name in DCGM_UTIL_ALIASES:
            entry.utilization_pct = float(value)

    for sample in samples:
        uuid = _gpu_uuid_from_labels(sample.labels)
        if not uuid:
            continue
        entry = _ensure(uuid, sample.labels)
        device_level = _is_device_level_series(sample.labels)

        if not device_level:
            pod = str(sample.labels.get("pod") or sample.labels.get("Pod") or "").strip()
            ns = str(
                sample.labels.get("namespace") or sample.labels.get("Namespace") or ""
            ).strip()
            if pod:
                entry.pod_namespaces[pod] = ns
            # Keep first pod-level value per metric as device fallback only.
            bucket = pod_level_values.setdefault(uuid, {})
            if sample.name not in bucket:
                bucket[sample.name] = sample.value
            continue

        _apply_metric(entry, sample.name, sample.value)

    for uuid, entry in by_uuid.items():
        if (
            entry.memory_used_mib is None
            and entry.memory_free_mib is None
            and entry.utilization_pct is None
        ):
            for name, value in (pod_level_values.get(uuid) or {}).items():
                _apply_metric(entry, name, value)
        if entry.memory_total_mib is None:
            if entry.memory_used_mib is not None and entry.memory_free_mib is not None:
                entry.memory_total_mib = entry.memory_used_mib + entry.memory_free_mib
    return by_uuid


def extract_vllm_vram_mib(
    samples: Sequence[LabeledSample],
) -> Tuple[Optional[float], Optional[float]]:
    """Process-level VRAM from vLLM/byte gauges only (no physical GPU identity)."""
    flat = flatten_samples(samples)
    used_bytes = _first_metric(flat, GPU_MEM_USED_BYTES_ALIASES)
    total_bytes = _first_metric(flat, GPU_MEM_TOTAL_BYTES_ALIASES)
    if used_bytes is None and total_bytes is None:
        return None, None
    used_mib = None if used_bytes is None else used_bytes / (1024.0 * 1024.0)
    total_mib = None if total_bytes is None else total_bytes / (1024.0 * 1024.0)
    return used_mib, total_mib


def extract_vram_mib(
    samples: Sequence[LabeledSample],
    gpu_count: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """Used/total framebuffer MiB.

    Prefer a single unique DCGM UUID when present; otherwise vLLM byte gauges.
    ``gpu_count`` is ignored (kept for call-site compatibility) — never pick
    the busiest GPU or sum multiple cards.
    """
    del gpu_count  # unused; do not guess among multiple GPUs
    telemetry = parse_dcgm_gpu_telemetry(samples)
    if len(telemetry) == 1:
        only = next(iter(telemetry.values()))
        if only.memory_used_mib is not None or only.memory_total_mib is not None:
            return only.memory_used_mib, only.memory_total_mib
    elif len(telemetry) > 1:
        # Ambiguous multi-GPU scrape without a matcher — do not sum or guess.
        pass
    return extract_vllm_vram_mib(samples)


def _parse_cdi_gpu_uuid(cdi_device: Optional[str]) -> Optional[str]:
    text = (cdi_device or "").strip()
    if not text:
        return None
    # e.g. k8s.device-plugin.nvidia.com/gpu=GPU-xxxx
    if "=" in text:
        text = text.rsplit("=", 1)[-1].strip()
    if text.upper().startswith("GPU-"):
        return text
    return None


def _parse_cuda_visible_devices(
    value: str,
) -> Tuple[Optional[str], Optional[int]]:
    """Return (uuid, index) from a single-assignment CUDA_VISIBLE_DEVICES value."""
    text = (value or "").strip()
    if not text or text == "-1":
        return None, None
    if "," in text or " " in text:
        return None, None
    if text.upper().startswith("GPU-"):
        return text, None
    try:
        return None, int(text)
    except (TypeError, ValueError):
        return None, None


def _pin_fields_from_db(
    row: Optional[models.InferenceDeployment],
) -> Dict[str, Any]:
    if row is None:
        return {
            "gpu_device_uuid": None,
            "gpu_device_index": None,
            "cdi_device": None,
            "gpu_pinning_enabled": False,
            "target_node": None,
        }
    return {
        "gpu_device_uuid": getattr(row, "gpu_device_uuid", None),
        "gpu_device_index": getattr(row, "gpu_device_index", None),
        "cdi_device": getattr(row, "cdi_device", None),
        "gpu_pinning_enabled": bool(getattr(row, "gpu_pinning_enabled", False)),
        "target_node": getattr(row, "target_node", None),
    }


def _pin_fields_from_live(
    containers: Sequence[Any],
    annotations: Mapping[str, str],
) -> Dict[str, Any]:
    uuid: Optional[str] = None
    index: Optional[int] = None
    cdi: Optional[str] = None
    for key, value in annotations.items():
        if str(key).startswith("cdi.k8s.io/"):
            cdi = str(value)
            uuid = _parse_cdi_gpu_uuid(cdi)
            break
    for container in containers:
        for env in _as_list(_g(container, "env")):
            name = str(_g(env, "name") or "")
            value = str(_g(env, "value") or "")
            if name != "CUDA_VISIBLE_DEVICES":
                continue
            env_uuid, env_index = _parse_cuda_visible_devices(value)
            if uuid is None and env_uuid:
                uuid = env_uuid
            if index is None and env_index is not None:
                index = env_index
    return {
        "gpu_device_uuid": uuid,
        "gpu_device_index": index,
        "cdi_device": cdi,
    }


def match_gpu_telemetry(
    *,
    node_name: Optional[str],
    gpu_device_uuid: Optional[str],
    gpu_device_index: Optional[int],
    pod_names: Sequence[str],
    namespace: Optional[str],
    dcgm_by_node: Mapping[str, Mapping[str, GpuTelemetry]],
) -> Optional[GpuTelemetry]:
    """Resolve physical GPU telemetry for a workload.

    Priority: UUID → node-scoped index → DCGM pod attribution → single GPU on node.
    """
    node = (node_name or "").strip()
    if not node:
        return None
    node_gpus = dcgm_by_node.get(node) or {}
    if not node_gpus:
        return None

    uuid = (gpu_device_uuid or "").strip()
    if uuid:
        hit = node_gpus.get(uuid)
        if hit is not None:
            return hit
        # Case-insensitive UUID match (DCGM sometimes varies casing).
        for key, tele in node_gpus.items():
            if key.lower() == uuid.lower():
                return tele
        return None

    if gpu_device_index is not None:
        matches = [
            tele
            for tele in node_gpus.values()
            if tele.gpu_index is not None and tele.gpu_index == int(gpu_device_index)
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return None

    pod_set = {p for p in pod_names if p}
    ns = (namespace or "").strip()
    if pod_set:
        attributed: List[GpuTelemetry] = []
        for tele in node_gpus.values():
            for pod, pod_ns in tele.pod_namespaces.items():
                if pod not in pod_set:
                    continue
                if ns and pod_ns and pod_ns != ns:
                    continue
                attributed.append(tele)
                break
        # Unique UUID only.
        uniq = {t.uuid: t for t in attributed}
        if len(uniq) == 1:
            return next(iter(uniq.values()))

    if len(node_gpus) == 1:
        return next(iter(node_gpus.values()))
    return None


def _workload_is_gpu(workload: Mapping[str, Any]) -> bool:
    if workload.get("gpu_resource") or (
        workload.get("gpu_count") is not None and float(workload.get("gpu_count") or 0) > 0
    ):
        return True
    if workload.get("gpu_pinning_enabled"):
        return True
    if workload.get("gpu_device_uuid") or workload.get("cdi_device"):
        return True
    if workload.get("gpu_device_index") is not None:
        return True
    return False


def _as_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


@dataclass(frozen=True)
class DetectedIssue:
    kind: str
    summary: str
    at: Optional[datetime] = None
    ongoing: bool = True


def _format_ms_brief(ms: float) -> str:
    if ms >= 1000:
        seconds = ms / 1000.0
        return f"{seconds:.1f}s" if seconds >= 10 else f"{seconds:.2f}s"
    if ms >= 10:
        return f"{int(round(ms))}ms"
    return f"{ms:.1f}ms"


@dataclass(frozen=True)
class IssueEvalContext:
    """What the detector needs beyond the current scrape: which rules the
    customer switched on, which breaches have already held long enough to count
    (`sustained`; None disables that gate), and which kinds already have an open
    incident -- those are scored against the relaxed clear threshold so a model
    hovering at its limit doesn't flap."""

    rules: MonitoringRules = field(default_factory=default_monitoring_rules)
    sustained: Optional[Mapping[str, bool]] = None
    open_kinds: frozenset = frozenset()


def _rule_breach(
    context: IssueEvalContext,
    kind: str,
    value: Optional[float],
) -> bool:
    spec = MONITORING_RULE_SPECS_BY_KEY.get(kind)
    if spec is None or value is None or not context.rules.enabled(kind):
        return False
    if not math.isfinite(float(value)):
        return False
    threshold = context.rules.threshold(kind)
    already_open = kind in context.open_kinds
    if spec.comparison == "above":
        limit = threshold * CLEAR_MARGIN if already_open else threshold
        breached = float(value) >= limit
    else:
        limit = threshold / CLEAR_MARGIN if already_open else threshold
        breached = float(value) < limit
    if not breached:
        return False
    if already_open:
        return True
    if context.sustained is not None and not context.sustained.get(kind, False):
        return False
    return True


def detect_performance_issues(
    model: schemas.InferenceModelMetrics,
    pods: Sequence[Any],
    now: Optional[datetime] = None,
    context: Optional[IssueEvalContext] = None,
) -> List[DetectedIssue]:
    """Current metric issues plus Kubernetes last-state (OOM/crash)."""
    now = now or datetime.now(timezone.utc)
    context = context or IssueEvalContext()
    found: List[DetectedIssue] = []
    seen_kinds: set[str] = set()

    def _add(issue: DetectedIssue) -> None:
        if issue.kind in seen_kinds:
            return
        seen_kinds.add(issue.kind)
        found.append(issue)

    for pod in pods:
        statuses = _as_list(
            _g(_status(pod), "container_statuses")
            or _g(_status(pod), "containerStatuses")
        )
        waiting = _waiting_reason(pod)
        if waiting in TERMINAL_WAITING_REASONS:
            if waiting == "CrashLoopBackOff":
                _add(DetectedIssue("crash", "Pod is crash-looping", now, True))
            else:
                _add(DetectedIssue("unhealthy", waiting, now, True))
        for cs in statuses:
            last = _g(_g(cs, "last_state") or _g(cs, "lastState"), "terminated")
            if not last:
                continue
            reason = str(_g(last, "reason") or "")
            finished = _as_utc(_g(last, "finished_at") or _g(last, "finishedAt")) or now
            if reason == "OOMKilled":
                ongoing = waiting in TERMINAL_WAITING_REASONS
                _add(
                    DetectedIssue(
                        "oom",
                        "Pod ran out of memory (OOMKilled)",
                        finished,
                        ongoing,
                    )
                )
            elif reason in ("Error", "ContainerCannotRun") and "crash" not in seen_kinds:
                message = str(_g(last, "message") or reason).strip()
                summary = "Container exited with an error"
                if message and message != reason:
                    summary = f"Container exited: {message[:120]}"
                ongoing = waiting == "CrashLoopBackOff"
                _add(DetectedIssue("crash", summary, finished, ongoing))

    if model.health in ("unhealthy", "degraded") and "unhealthy" not in seen_kinds:
        if "crash" not in seen_kinds and "oom" not in seen_kinds:
            _add(
                DetectedIssue(
                    "unhealthy",
                    model.health_detail or model.health,
                    now,
                    True,
                )
            )

    waiting_n = model.requests_waiting
    if waiting_n is not None and _rule_breach(context, "queue_backlog", waiting_n):
        n = int(waiting_n) if float(waiting_n).is_integer() else waiting_n
        _add(
            DetectedIssue(
                "queue_backlog",
                f"{n} requests waiting in the queue",
                now,
                True,
            )
        )

    samples = model.latency_sample_count or 0
    latency_ready = samples >= MIN_LATENCY_SAMPLES
    success_pct = None if model.success_rate is None else model.success_rate * 100.0
    if (
        latency_ready
        and success_pct is not None
        and _rule_breach(context, "low_success", success_pct)
    ):
        _add(
            DetectedIssue(
                "low_success",
                f"Engine success rate dropped to {success_pct:.1f}%",
                now,
                True,
            )
        )

    queue_p95 = model.queue_wait_p95_ms
    if latency_ready and queue_p95 is not None and _rule_breach(context, "high_latency", queue_p95):
        _add(
            DetectedIssue(
                "high_latency",
                f"Queue wait p95 was {_format_ms_brief(queue_p95)}",
                now,
                True,
            )
        )

    ttft_p95 = model.ttft_p95_ms
    if latency_ready and ttft_p95 is not None and _rule_breach(context, "high_ttft", ttft_p95):
        _add(
            DetectedIssue(
                "high_ttft",
                f"Time to first token p95 was {_format_ms_brief(ttft_p95)}",
                now,
                True,
            )
        )

    in_flight = (model.requests_running or 0) + (model.requests_waiting or 0)
    tps = model.prompt_tps if model.runtime == RUNTIME_VLLM_EMBED else model.generation_tps
    if in_flight > 0 and tps is not None and _rule_breach(context, "low_tps", tps):
        _add(
            DetectedIssue(
                "low_tps",
                f"Only {tps:.1f} tokens/sec with requests in flight",
                now,
                True,
            )
        )

    kv_pct = model.gpu_cache_usage_pct_max
    if kv_pct is None:
        kv_pct = model.gpu_cache_usage_pct_avg
    if kv_pct is not None and _rule_breach(context, "kv_pressure", kv_pct):
        _add(
            DetectedIssue(
                "kv_pressure",
                f"KV cache was {kv_pct:.0f}% full",
                now,
                True,
            )
        )

    found.sort(key=lambda item: ISSUE_KIND_ORDER.index(item.kind) if item.kind in ISSUE_KIND_ORDER else 99)
    return found


def _issue_to_schema(row: models.InferencePerformanceIssue) -> schemas.InferenceModelIssue:
    started = _as_utc(row.started_at) or row.started_at
    ended = _as_utc(row.ended_at)
    return schemas.InferenceModelIssue(
        id=getattr(row, "id", None),
        kind=row.kind,
        summary=row.summary,
        started_at=started,
        ended_at=ended,
        ongoing=ended is None,
        acknowledged_at=_as_utc(getattr(row, "acknowledged_at", None)),
        acknowledged_by=getattr(row, "acknowledged_by", None),
        acknowledge_note=getattr(row, "acknowledge_note", None),
        namespace=getattr(row, "namespace", None),
        name=getattr(row, "name", None),
    )


def _median(values: Sequence[float]) -> Optional[float]:
    nums = sorted(v for v in values if v is not None)
    if not nums:
        return None
    mid = len(nums) // 2
    if len(nums) % 2:
        return float(nums[mid])
    return (float(nums[mid - 1]) + float(nums[mid])) / 2.0


def _baseline_from_rows(
    rows: Sequence[models.InferenceMetricSample],
) -> schemas.InferenceMetricBaseline:
    return schemas.InferenceMetricBaseline(
        generation_tps=_median([r.generation_tps for r in rows if r.generation_tps is not None]),
        prompt_tps=_median([r.prompt_tps for r in rows if r.prompt_tps is not None]),
        gpu_cache_usage_pct=_median(
            [r.gpu_cache_usage_pct for r in rows if r.gpu_cache_usage_pct is not None]
        ),
        ttft_p95_ms=_median([r.ttft_p95_ms for r in rows if r.ttft_p95_ms is not None]),
        success_rate=_median([r.success_rate for r in rows if r.success_rate is not None]),
        requests_waiting=_median(
            [r.requests_waiting for r in rows if r.requests_waiting is not None]
        ),
        gpu_memory_used_mib=_median(
            [r.gpu_memory_used_mib for r in rows if r.gpu_memory_used_mib is not None]
        ),
    )


def _band(value: Optional[float], threshold: float, comparison: str) -> str:
    if value is None:
        return "ok"
    if comparison == "above":
        if value >= threshold:
            return "danger"
        if threshold > 0 and value >= threshold * 0.8:
            return "warn"
        return "ok"
    if value < threshold:
        return "danger"
    if threshold > 0 and value < threshold * 1.1:
        return "warn"
    return "ok"


def _metric_status_for_model(
    model: schemas.InferenceModelMetrics,
    rules: MonitoringRules,
) -> schemas.InferenceMetricStatusBand:
    def thresh(key: str, fallback: float) -> Tuple[float, str]:
        spec = MONITORING_RULE_SPECS_BY_KEY.get(key)
        if spec is None:
            return fallback, "above"
        return rules.threshold(key), spec.comparison

    ttft_t, ttft_c = thresh("high_ttft", 1000.0)
    tps_t, tps_c = thresh("low_tps", 10.0)
    queue_t, queue_c = thresh("queue_backlog", 8.0)
    success_t, success_c = thresh("low_success", 95.0)
    kv_t, kv_c = thresh("kv_pressure", 95.0)
    success_pct = None if model.success_rate is None else model.success_rate * 100.0
    kv = model.gpu_cache_usage_pct_max
    if kv is None:
        kv = model.gpu_cache_usage_pct_avg
    return schemas.InferenceMetricStatusBand(
        ttft_p95_ms=_band(model.ttft_p95_ms, ttft_t, ttft_c),
        generation_tps=_band(model.generation_tps, tps_t, tps_c),
        prompt_tps=_band(model.prompt_tps, tps_t, tps_c),
        requests_waiting=_band(model.requests_waiting, queue_t, queue_c),
        success_rate=_band(success_pct, success_t, success_c),
        gpu_cache_usage_pct=_band(kv, kv_t, kv_c),
    )


def list_performance_issues(
    db: Session,
    *,
    include_acknowledged: bool = False,
) -> List[schemas.InferenceModelIssue]:
    query = db.query(models.InferencePerformanceIssue)
    if not include_acknowledged:
        query = query.filter(models.InferencePerformanceIssue.acknowledged_at.is_(None))
    rows = query.order_by(models.InferencePerformanceIssue.started_at.desc()).limit(200).all()
    return [_issue_to_schema(row) for row in rows]


def acknowledge_performance_issue(
    db: Session,
    issue_id: int,
    *,
    actor: str,
    note: Optional[str] = None,
) -> schemas.InferenceModelIssue:
    row = db.query(models.InferencePerformanceIssue).filter_by(id=issue_id).first()
    if row is None:
        raise IssueNotFound(str(issue_id))
    row.acknowledged_at = datetime.now(timezone.utc)
    row.acknowledged_by = (actor or "admin")[:120]
    if note is not None:
        row.acknowledge_note = note.strip()[:500] or None
    db.commit()
    db.refresh(row)
    invalidate_snapshot_cache()
    return _issue_to_schema(row)


def _kind_rank(kind: str) -> int:
    if kind in ISSUE_KIND_ORDER:
        return ISSUE_KIND_ORDER.index(kind)
    return 99


def _pick_display_issues(
    rows: Sequence[models.InferencePerformanceIssue],
    now: datetime,
) -> List[schemas.InferenceModelIssue]:
    """Open incidents first, then closed ones in the lookback (newest first)."""
    cutoff = now - ISSUE_DISPLAY_LOOKBACK
    open_rows = [r for r in rows if _as_utc(r.ended_at) is None]
    open_rows.sort(key=lambda r: _kind_rank(r.kind))
    closed: List[models.InferencePerformanceIssue] = []
    for row in rows:
        started = _as_utc(row.started_at)
        ended = _as_utc(row.ended_at)
        if ended is None or started is None or started < cutoff:
            continue
        closed.append(row)
    closed.sort(
        key=lambda r: _as_utc(r.started_at) or r.started_at,
        reverse=True,
    )
    selected = open_rows + closed[:ISSUE_HISTORY_CAP]
    return [_issue_to_schema(r) for r in selected]


def _pick_display_issue(
    rows: Sequence[models.InferencePerformanceIssue],
    now: datetime,
) -> Optional[schemas.InferenceModelIssue]:
    picked = _pick_display_issues(rows, now)
    return picked[0] if picked else None


def _sample_metric(
    row: models.InferenceMetricSample,
    spec: MonitoringRuleSpec,
    runtime: str,
) -> Optional[float]:
    if spec.sample_field == "success_rate_pct":
        return None if row.success_rate is None else row.success_rate * 100.0
    if spec.sample_field == "generation_tps":
        return row.prompt_tps if runtime == RUNTIME_VLLM_EMBED else row.generation_tps
    return getattr(row, spec.sample_field or "", None)


def _breaches(spec: MonitoringRuleSpec, value: float, threshold: float) -> bool:
    return value >= threshold if spec.comparison == "above" else value < threshold


def _sustained_breaches(
    db: Session,
    model: schemas.InferenceModelMetrics,
    rules: MonitoringRules,
    now: datetime,
) -> Dict[str, bool]:
    """Which enabled rules are allowed to open an incident on this scrape.

    Reads the persisted sample series rather than process memory: consecutive
    polls can land on different uvicorn workers, so in-process counters would
    never accumulate. Rules whose metric isn't persisted (queue wait) can't be
    checked this way and keep firing off the live scrape alone.
    """
    allowed: Dict[str, bool] = {}
    sample_keys: List[str] = []
    for spec in MONITORING_RULE_SPECS:
        if not rules.enabled(spec.key):
            continue
        if spec.sample_field:
            sample_keys.append(spec.key)
        else:
            allowed[spec.key] = True
    if not sample_keys:
        return allowed

    lookback = max(rules.sustain_seconds(key) for key in sample_keys)
    rows = (
        db.query(models.InferenceMetricSample)
        .filter_by(namespace=model.namespace, name=model.name)
        .filter(
            models.InferenceMetricSample.sampled_at >= now - timedelta(seconds=lookback)
        )
        .order_by(models.InferenceMetricSample.sampled_at.asc())
        .all()
    )
    for key in sample_keys:
        spec = MONITORING_RULE_SPECS_BY_KEY[key]
        threshold = rules.threshold(key)
        window_start = now - timedelta(seconds=rules.sustain_seconds(key))
        values: List[float] = []
        for row in rows:
            at = _as_utc(row.sampled_at)
            if at is None or at < window_start:
                continue
            value = _sample_metric(row, spec, model.runtime)
            if value is None or not math.isfinite(float(value)):
                continue
            values.append(float(value))
        allowed[key] = bool(values) and all(
            _breaches(spec, value, threshold) for value in values
        )
    return allowed


def sync_performance_issues(
    db: Session,
    models_out: Sequence[schemas.InferenceModelMetrics],
    workloads: Sequence[Mapping[str, Any]],
    now: Optional[datetime] = None,
    rules: Optional[MonitoringRules] = None,
    subscriptions: Optional[Mapping[str, Sequence[str]]] = None,
    notify_email: Optional[str] = None,
) -> List[schemas.InferenceModelMetrics]:
    """Upsert open incidents, close recovered ones, attach the card's last issue."""
    now = now or datetime.now(timezone.utc)
    if rules is None or subscriptions is None or notify_email is None:
        blob = _load_settings_blob(db)
        if rules is None:
            rules = resolve_monitoring_rules(blob.get("rules") or {})
        if subscriptions is None:
            subscriptions = blob.get("subscriptions") or {}
        if notify_email is None:
            notify_email = str(blob.get("email") or "")
    recipients = parse_notify_emails(notify_email or "")
    pending_mail: List[Tuple[schemas.InferenceModelMetrics, DetectedIssue]] = []
    pods_by_key = {
        (str(w.get("namespace") or ""), str(w.get("name") or "")): _as_list(w.get("pods"))
        for w in workloads
    }
    updated: List[schemas.InferenceModelMetrics] = []
    live_keys = {(m.namespace, m.name) for m in models_out}
    try:
        expire_before = now - ISSUE_RETENTION
        db.query(models.InferencePerformanceIssue).filter(
            models.InferencePerformanceIssue.ended_at.is_not(None),
            models.InferencePerformanceIssue.ended_at < expire_before,
            models.InferencePerformanceIssue.acknowledged_at.is_not(None),
        ).delete(synchronize_session=False)

        for model in models_out:
            key = (model.namespace, model.name)
            open_rows = (
                db.query(models.InferencePerformanceIssue)
                .filter_by(namespace=model.namespace, name=model.name, ended_at=None)
                .all()
            )
            open_by_kind = {row.kind: row for row in open_rows}
            model_rules = rules_for_model(
                rules, subscriptions, model.namespace, model.name
            )
            context = IssueEvalContext(
                rules=model_rules,
                sustained=_sustained_breaches(db, model, model_rules, now),
                open_kinds=frozenset(open_by_kind),
            )
            detected = detect_performance_issues(
                model, pods_by_key.get(key, []), now, context
            )
            current_ongoing = {item.kind: item for item in detected if item.ongoing}
            for kind, item in current_ongoing.items():
                row = open_by_kind.get(kind)
                if row is None:
                    row = models.InferencePerformanceIssue(
                        namespace=model.namespace,
                        name=model.name,
                        kind=kind,
                        summary=item.summary,
                        started_at=item.at or now,
                        last_seen_at=now,
                        ended_at=None,
                    )
                    db.add(row)
                    if kind in MONITORING_RULE_SPECS_BY_KEY:
                        pending_mail.append((model, item))
                else:
                    row.summary = item.summary
                    row.last_seen_at = now
            for kind, row in open_by_kind.items():
                if kind not in current_ongoing:
                    row.ended_at = now
                    row.last_seen_at = now

            rows = (
                db.query(models.InferencePerformanceIssue)
                .filter_by(namespace=model.namespace, name=model.name)
                .all()
            )
            for item in detected:
                if item.ongoing:
                    continue
                at = _as_utc(item.at) or now
                existing = None
                for row in rows:
                    if row.kind != item.kind:
                        continue
                    started = _as_utc(row.started_at)
                    if started is None:
                        continue
                    if abs((started - at).total_seconds()) <= ISSUE_DEDUPE_WINDOW.total_seconds():
                        existing = row
                        break
                if existing is None:
                    new_row = models.InferencePerformanceIssue(
                        namespace=model.namespace,
                        name=model.name,
                        kind=item.kind,
                        summary=item.summary,
                        started_at=at,
                        last_seen_at=at,
                        ended_at=at,
                    )
                    db.add(new_row)
                    rows.append(new_row)

            db.flush()
            rows = (
                db.query(models.InferencePerformanceIssue)
                .filter_by(namespace=model.namespace, name=model.name)
                .all()
            )
            picked = _pick_display_issues(rows, now)
            updated.append(
                model.model_copy(
                    update={
                        "performance_issues": picked,
                        "performance_issue": picked[0] if picked else None,
                    }
                )
            )

        if live_keys:
            still_open = (
                db.query(models.InferencePerformanceIssue)
                .filter(models.InferencePerformanceIssue.ended_at.is_(None))
                .all()
            )
            for row in still_open:
                if (row.namespace, row.name) not in live_keys:
                    row.ended_at = now
                    row.last_seen_at = now
        db.commit()
        for model, item in pending_mail:
            send_monitoring_alert_email(recipients, model, item)
    except Exception:
        logger.exception("Failed to persist serving performance issues")
        db.rollback()
        return list(models_out)
    return updated


def _point_from_model(model: schemas.InferenceModelMetrics) -> schemas.InferenceMetricPoint:
    tps = model.generation_tps if model.runtime != RUNTIME_VLLM_EMBED else model.prompt_tps
    return schemas.InferenceMetricPoint(
        sampled_at=model.sampled_at,
        generation_tps=tps if model.runtime != RUNTIME_VLLM_EMBED else None,
        prompt_tps=model.prompt_tps,
        gpu_cache_usage_pct=model.gpu_cache_usage_pct_avg,
        ttft_p95_ms=model.ttft_p95_ms,
        success_rate=model.success_rate,
        requests_waiting=model.requests_waiting,
        gpu_memory_used_mib=model.gpu_memory_used_mib,
        requests_finished_total=model.requests_finished_total,
        requests_aborted_total=model.requests_aborted_total,
    )


def _point_from_row(row: models.InferenceMetricSample) -> schemas.InferenceMetricPoint:
    return schemas.InferenceMetricPoint(
        sampled_at=_as_utc(row.sampled_at) or row.sampled_at,
        generation_tps=row.generation_tps,
        prompt_tps=row.prompt_tps,
        gpu_cache_usage_pct=row.gpu_cache_usage_pct,
        ttft_p95_ms=row.ttft_p95_ms,
        success_rate=row.success_rate,
        requests_waiting=row.requests_waiting,
        gpu_memory_used_mib=row.gpu_memory_used_mib,
        requests_finished_total=row.requests_finished_total,
        requests_aborted_total=row.requests_aborted_total,
    )


def _sample_from_point(
    namespace: str,
    name: str,
    point: schemas.InferenceMetricPoint,
) -> models.InferenceMetricSample:
    return models.InferenceMetricSample(
        sampled_at=point.sampled_at,
        namespace=namespace,
        name=name,
        generation_tps=point.generation_tps,
        prompt_tps=point.prompt_tps,
        gpu_cache_usage_pct=point.gpu_cache_usage_pct,
        ttft_p95_ms=point.ttft_p95_ms,
        success_rate=point.success_rate,
        requests_waiting=point.requests_waiting,
        gpu_memory_used_mib=point.gpu_memory_used_mib,
        requests_finished_total=point.requests_finished_total,
        requests_aborted_total=point.requests_aborted_total,
    )


def _downsample_points(
    points: Sequence[schemas.InferenceMetricPoint],
    max_points: int = HISTORY_MAX_POINTS,
) -> List[schemas.InferenceMetricPoint]:
    n = len(points)
    if n <= max_points:
        return list(points)
    indexes = {0, n - 1}
    for i in range(1, max_points - 1):
        indexes.add(round(i * (n - 1) / (max_points - 1)))
    return [points[i] for i in sorted(indexes)]


def _seed_samples_from_windows(
    db: Session,
    model: schemas.InferenceModelMetrics,
) -> None:
    """Copy the ~60s in-memory scrape window into SQLite the first time we see a model."""
    exists = (
        db.query(models.InferenceMetricSample.id)
        .filter_by(namespace=model.namespace, name=model.name)
        .first()
    )
    if exists:
        return
    window: List[PodSample] = []
    for pod in model.pods:
        if not pod.scrape_ok:
            continue
        window = _copy_window(model.namespace, pod.name)
        if window:
            break
    if not window:
        return
    for i, sample in enumerate(window):
        ts = datetime.fromtimestamp(sample.ts, tz=timezone.utc)
        prompt_tps = generation_tps = None
        if i:
            prev = window[i - 1]
            prompt_tps = compute_counter_tps(
                prev.prompt_total, prev.ts, sample.prompt_total, sample.ts
            )
            generation_tps = compute_counter_tps(
                prev.generation_total, prev.ts, sample.generation_total, sample.ts
            )
        db.add(
            models.InferenceMetricSample(
                sampled_at=ts,
                namespace=model.namespace,
                name=model.name,
                generation_tps=generation_tps if model.runtime != RUNTIME_VLLM_EMBED else None,
                prompt_tps=prompt_tps,
                gpu_cache_usage_pct=sample.cache_usage_pct,
                ttft_p95_ms=None,
                success_rate=None,
                requests_waiting=None,
                gpu_memory_used_mib=None,
            )
        )


def _maybe_write_sample(
    db: Session,
    model: schemas.InferenceModelMetrics,
    now: datetime,
) -> None:
    last = (
        db.query(models.InferenceMetricSample)
        .filter_by(namespace=model.namespace, name=model.name)
        .order_by(models.InferenceMetricSample.sampled_at.desc())
        .first()
    )
    if last is not None:
        last_at = _as_utc(last.sampled_at)
        if last_at is not None and (now - last_at).total_seconds() < HISTORY_MIN_INTERVAL_SECONDS:
            return
    db.add(_sample_from_point(model.namespace, model.name, _point_from_model(model)))


def persist_metric_history(
    db: Session,
    models_out: Sequence[schemas.InferenceModelMetrics],
    now: Optional[datetime] = None,
) -> List[schemas.InferenceModelMetrics]:
    """Write scrape samples (rate-limited) and attach a downsampled series to each card."""
    now = now or datetime.now(timezone.utc)
    try:
        expire_before = now - HISTORY_RETENTION
        db.query(models.InferenceMetricSample).filter(
            models.InferenceMetricSample.sampled_at < expire_before
        ).delete(synchronize_session=False)
        live_keys = {(m.namespace, m.name) for m in models_out}
        blob = _load_settings_blob(db)
        rules = resolve_monitoring_rules(blob.get("rules") or {})
        updated: List[schemas.InferenceModelMetrics] = []
        for model in models_out:
            _seed_samples_from_windows(db, model)
            _maybe_write_sample(db, model, now)
            db.flush()
            cutoff = now - HISTORY_RETENTION
            rows = (
                db.query(models.InferenceMetricSample)
                .filter_by(namespace=model.namespace, name=model.name)
                .filter(models.InferenceMetricSample.sampled_at >= cutoff)
                .order_by(models.InferenceMetricSample.sampled_at.asc())
                .all()
            )
            points = [_point_from_row(row) for row in rows]
            live = _point_from_model(model)
            if not points or abs(
                ((_as_utc(points[-1].sampled_at) or now) - now).total_seconds()
            ) > 1.5:
                points.append(live)
            updated.append(
                model.model_copy(update={
                    "history": _downsample_points(points),
                    "baseline": _baseline_from_rows(rows),
                    "metric_status": _metric_status_for_model(model, rules),
                })
            )
        if live_keys:
            stale = (
                db.query(models.InferenceMetricSample)
                .filter(models.InferenceMetricSample.sampled_at < now - timedelta(hours=1))
                .all()
            )
            for row in stale:
                if (row.namespace, row.name) not in live_keys:
                    db.delete(row)
        db.commit()
        return updated
    except Exception:
        logger.exception("Failed to persist serving metric history")
        db.rollback()
        return list(models_out)


def _pod_node_name(pod: Any) -> Optional[str]:
    spec = _spec(pod)
    name = _g(spec, "node_name") or _g(spec, "nodeName")
    if name:
        return str(name)
    return None


def _pod_containers(pod: Any) -> List[Any]:
    return _as_list(_g(_spec(pod), "containers"))


def _dcgm_port(pod: Any) -> int:
    fallback = DCGM_EXPORTER_PORT
    for container in _pod_containers(pod):
        for port in _as_list(_g(container, "ports")):
            name = str(_g(port, "name") or "")
            raw = _g(port, "container_port") or _g(port, "containerPort")
            try:
                number = int(raw)
            except (TypeError, ValueError):
                continue
            if not (1 <= number <= 65535):
                continue
            if name in ("metrics", "http-metrics") or number == DCGM_EXPORTER_PORT:
                return number
            fallback = number
    return fallback


def _list_dcgm_exporter_pods(core: client.CoreV1Api) -> List[Any]:
    for selector in DCGM_LABEL_SELECTORS:
        try:
            listing = core.list_pod_for_all_namespaces(label_selector=selector)
        except ApiException as exc:
            if exc.status in (401, 403, 404):
                continue
            logger.debug("DCGM exporter list failed: %s", exc)
            continue
        except Exception:
            logger.debug("DCGM exporter list failed", exc_info=True)
            continue
        items = _as_list(_g(listing, "items"))
        if items:
            return items
    return []


def scrape_dcgm_by_node(
    core: client.CoreV1Api,
    api_url: str,
    token: str,
    node_names: Sequence[str],
    deadline: float,
) -> Dict[str, Dict[str, GpuTelemetry]]:
    """Per-node physical GPU map from nvidia-dcgm-exporter via pod-proxy.

    Keyed by the exporter pod's Kubernetes nodeName, then GPU UUID.
    """
    needed = {n for n in node_names if n}
    if not needed or deadline - time.monotonic() < 0.4:
        return {}
    exporters = _list_dcgm_exporter_pods(core)
    by_node: Dict[str, Any] = {}
    for pod in exporters:
        node = _pod_node_name(pod)
        if node and node in needed and node not in by_node:
            by_node[node] = pod
    out: Dict[str, Dict[str, GpuTelemetry]] = {}
    for node, pod in by_node.items():
        remaining = deadline - time.monotonic()
        if remaining < 0.3:
            break
        ns = str(_g(_meta(pod), "namespace") or "")
        name = str(_g(_meta(pod), "name") or "")
        if not ns or not name:
            continue
        ok, _, _, samples = scrape_pod_metrics(
            api_url,
            token,
            ns,
            name,
            _dcgm_port(pod),
            timeout=min(DCGM_SCRAPE_TIMEOUT, remaining),
        )
        if not ok:
            continue
        telemetry = parse_dcgm_gpu_telemetry(samples)
        if telemetry:
            out[node] = telemetry
    return out


def scrape_dcgm_vram_by_node(
    core: client.CoreV1Api,
    api_url: str,
    token: str,
    node_names: Sequence[str],
    deadline: float,
) -> Dict[str, Dict[str, GpuTelemetry]]:
    """Backward-compatible alias for :func:`scrape_dcgm_by_node`."""
    return scrape_dcgm_by_node(core, api_url, token, node_names, deadline)


def _le_sort_key(le: str) -> float:
    if le in ("+Inf", "Inf", "+inf", "inf"):
        return math.inf
    return float(le)


def histogram_quantile(q: float, buckets: Mapping[str, float]) -> Optional[float]:
    """Prometheus-style histogram_quantile. `buckets` is cumulative le → count."""
    if not buckets or q < 0 or q > 1:
        return None
    items: List[Tuple[float, float]] = []
    for le, count in buckets.items():
        try:
            upper = _le_sort_key(str(le))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(count) or count < 0:
            continue
        items.append((upper, count))
    if not items:
        return None
    items.sort(key=lambda item: item[0])
    total = items[-1][1]
    if total <= 0:
        return None
    rank = q * total
    index = 0
    while index < len(items) - 1 and items[index][1] < rank:
        index += 1
    if index == len(items) - 1:
        if len(items) >= 2 and math.isfinite(items[-2][0]):
            return items[-2][0]
        return None
    bucket_end = items[index][0]
    if index == 0:
        bucket_start = 0.0
        count = items[index][1]
        rank_in = rank
    else:
        bucket_start = items[index - 1][0]
        count = items[index][1] - items[index - 1][1]
        rank_in = rank - items[index - 1][1]
    if count <= 0:
        return bucket_end if math.isfinite(bucket_end) else (
            bucket_start if math.isfinite(bucket_start) else None
        )
    if not math.isfinite(bucket_end):
        return bucket_start if math.isfinite(bucket_start) else None
    return bucket_start + (bucket_end - bucket_start) * (rank_in / count)


def delta_buckets(
    older: Mapping[str, float], newer: Mapping[str, float]
) -> Optional[Dict[str, float]]:
    out: Dict[str, float] = {}
    for le, new_count in newer.items():
        old_count = older.get(le, 0.0)
        if new_count < old_count:
            return None
        out[le] = new_count - old_count
    return out


def merge_bucket_deltas(
    deltas: Sequence[Mapping[str, float]],
) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for delta in deltas:
        for le, count in delta.items():
            out[le] = out.get(le, 0.0) + count
    return out


def histogram_observation_count(buckets: Mapping[str, float]) -> float:
    inf = buckets.get("+Inf", buckets.get("Inf"))
    if inf is not None:
        return inf
    if not buckets:
        return 0.0
    return max(buckets.values())


def compute_counter_tps(
    previous_value: Optional[float],
    previous_ts: Optional[float],
    current_value: Optional[float],
    current_ts: float,
) -> Optional[float]:
    if previous_value is None or current_value is None or previous_ts is None:
        return None
    elapsed = current_ts - previous_ts
    if elapsed <= 0:
        return None
    if current_value < previous_value:
        return None  # counter reset / pod restart
    return (current_value - previous_value) / elapsed


def success_rate_from_counts(
    older: Mapping[str, float], newer: Mapping[str, float]
) -> Tuple[Optional[float], float]:
    """Windowed success / (success + abort). Other finish reasons are ignored."""
    success = 0.0
    abort = 0.0
    reasons = set(older) | set(newer)
    for reason in reasons:
        old_v = older.get(reason, 0.0)
        new_v = newer.get(reason, 0.0)
        if new_v < old_v:
            return None, 0.0
        delta = new_v - old_v
        if reason in SUCCESS_FINISH_REASONS:
            success += delta
        elif reason in ABORT_FINISH_REASONS:
            abort += delta
    total = success + abort
    if total <= 0:
        return None, 0.0
    return success / total, total


# ---------------------------------------------------------------------------
# HTTPRoute hostname join
# ---------------------------------------------------------------------------

def httproute_hostname_for_service(routes: Sequence[Any], service_name: str) -> Optional[str]:
    for route in routes:
        spec = _spec(route) or {}
        for rule in _as_list(_g(spec, "rules")):
            for backend in _as_list(_g(rule, "backendRefs") or _g(rule, "backend_refs")):
                if str(_g(backend, "name") or "") == service_name:
                    hostnames = _as_list(_g(spec, "hostnames"))
                    if hostnames:
                        return str(hostnames[0])
                    return None
    return None


# ---------------------------------------------------------------------------
# Kubernetes client helpers
# ---------------------------------------------------------------------------

def _create_api_client(cluster_info: Mapping[str, str]) -> client.ApiClient:
    configuration = client.Configuration()
    configuration.host = cluster_info["api_url"].rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = cluster_info["token"]
    configuration.verify_ssl = K8S_VERIFY_SSL
    return client.ApiClient(configuration)


def pod_proxy_metrics_url(api_url: str, namespace: str, pod_name: str, port: int) -> str:
    base = api_url.rstrip("/")
    return f"{base}/api/v1/namespaces/{namespace}/pods/{pod_name}:{int(port)}/proxy/metrics"


def scrape_pod_metrics(
    api_url: str,
    token: str,
    namespace: str,
    pod_name: str,
    port: int,
    timeout: float = POD_SCRAPE_TIMEOUT,
) -> Tuple[bool, Optional[str], Optional[str], List[LabeledSample]]:
    """GET /metrics through the Kubernetes pod proxy. Never follows user URLs.

    Returns (ok, scrape_error, metrics_unavailable, labeled_samples).
    """
    url = pod_proxy_metrics_url(api_url, namespace, pod_name, port)
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/plain"}
    try:
        resp = httpx.get(url, headers=headers, timeout=timeout, verify=K8S_VERIFY_SSL)
    except httpx.TimeoutException:
        return False, "timeout", None, []
    except httpx.HTTPError:
        return False, "proxy_error", None, []
    if resp.status_code in (401, 403):
        return False, None, "auth_required", []
    if resp.status_code // 100 != 2:
        return False, f"http_{resp.status_code}", None, []
    return True, None, None, parse_prometheus_samples(resp.text or "")


# ---------------------------------------------------------------------------
# Snapshot cache + rolling per-pod window
# ---------------------------------------------------------------------------

_cache_lock = threading.Lock()
_cached_snapshot: Optional[Tuple[float, schemas.InferenceMonitoringSnapshot]] = None
_inflight: Optional[threading.Event] = None
_window_lock = threading.Lock()
_pod_windows: Dict[str, List[PodSample]] = {}


def invalidate_snapshot_cache() -> None:
    """Force the next request to rebuild instead of serving the cached snapshot.
    Each uvicorn worker caches separately, so rules become consistent across
    workers within SNAPSHOT_TTL_SECONDS either way."""
    global _cached_snapshot
    with _cache_lock:
        _cached_snapshot = None


def reset_monitoring_state() -> None:
    """Test helper: drop snapshot and per-pod sample windows."""
    global _cached_snapshot, _inflight
    with _cache_lock:
        _cached_snapshot = None
        _inflight = None
    with _window_lock:
        _pod_windows.clear()


def _sample_key(namespace: str, pod_name: str) -> str:
    return f"{namespace}/{pod_name}"


def seed_pod_sample(namespace: str, pod_name: str, sample: PodSample) -> None:
    """Test helper: append a scrape onto a pod's rolling window."""
    key = _sample_key(namespace, pod_name)
    with _window_lock:
        window = _pod_windows.setdefault(key, [])
        window.append(sample)
        _trim_window(window, sample.ts)


def _trim_window(window: List[PodSample], now: float) -> None:
    cutoff = now - LATENCY_WINDOW_SECONDS
    kept = [s for s in window if s.ts >= cutoff]
    if len(kept) > MAX_SAMPLES_PER_POD:
        kept = kept[-MAX_SAMPLES_PER_POD:]
    window[:] = kept


def _record_pod_sample(namespace: str, pod_name: str, sample: PodSample) -> Tuple[Optional[float], Optional[float]]:
    """Append scrape to the rolling window. TPS uses the newest adjacent pair."""
    key = _sample_key(namespace, pod_name)
    with _window_lock:
        window = _pod_windows.setdefault(key, [])
        window.append(sample)
        _trim_window(window, sample.ts)
        if len(window) < 2:
            return None, None
        prev, cur = window[-2], window[-1]
    prompt_tps = compute_counter_tps(
        prev.prompt_total, prev.ts, cur.prompt_total, cur.ts
    )
    generation_tps = compute_counter_tps(
        prev.generation_total, prev.ts, cur.generation_total, cur.ts
    )
    return prompt_tps, generation_tps


def _copy_window(namespace: str, pod_name: str) -> List[PodSample]:
    key = _sample_key(namespace, pod_name)
    with _window_lock:
        return list(_pod_windows.get(key) or [])


def _contiguous_histogram_suffix(
    window: Sequence[PodSample], hist_key: str
) -> List[PodSample]:
    tagged = [s for s in window if hist_key in s.histograms]
    if len(tagged) < 2:
        return tagged
    start = 0
    for i in range(1, len(tagged)):
        if delta_buckets(tagged[i - 1].histograms[hist_key], tagged[i].histograms[hist_key]) is None:
            start = i
    return tagged[start:]


def histogram_window_delta(
    window: Sequence[PodSample], hist_key: str
) -> Tuple[Optional[Dict[str, float]], float, Optional[float]]:
    """Return (delta_buckets, observation_count, window_seconds) over the reset-free suffix."""
    tagged = _contiguous_histogram_suffix(window, hist_key)
    if len(tagged) < 2:
        return None, 0.0, None
    older, newer = tagged[0], tagged[-1]
    delta = delta_buckets(older.histograms[hist_key], newer.histograms[hist_key])
    if delta is None:
        return None, 0.0, None
    count = histogram_observation_count(delta)
    return delta, count, newer.ts - older.ts


def p95_ms_from_delta(
    delta: Optional[Mapping[str, float]], count: float
) -> Optional[float]:
    if delta is None or count < MIN_LATENCY_SAMPLES:
        return None
    seconds = histogram_quantile(LATENCY_QUANTILE, delta)
    if seconds is None:
        return None
    return seconds * 1000.0


def _contiguous_success_suffix(window: Sequence[PodSample]) -> List[PodSample]:
    tagged = [s for s in window if s.success_by_reason]
    if len(tagged) < 2:
        return tagged
    start = 0
    for i in range(1, len(tagged)):
        older = tagged[i - 1].success_by_reason
        newer = tagged[i].success_by_reason
        if any(newer.get(r, 0.0) < older.get(r, 0.0) for r in set(older) | set(newer)):
            start = i
    return tagged[start:]


def success_rate_from_window(window: Sequence[PodSample]) -> Optional[float]:
    tagged = _contiguous_success_suffix(window)
    if len(tagged) < 2:
        return None
    rate, total = success_rate_from_counts(
        tagged[0].success_by_reason, tagged[-1].success_by_reason
    )
    if total <= 0:
        return None
    return rate


def _latency_fields_from_window(
    window: Sequence[PodSample],
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[int]]:
    """ttft_p95_ms, e2e_p95_ms, queue_wait_p95_ms, window_seconds, sample_count."""
    ttft_delta, ttft_count, ttft_window = histogram_window_delta(window, HIST_TTFT)
    e2e_delta, e2e_count, e2e_window = histogram_window_delta(window, HIST_E2E)
    queue_delta, queue_count, queue_window = histogram_window_delta(window, HIST_QUEUE)
    sample_count_f = max(ttft_count, e2e_count, queue_count)
    windows = [w for w in (ttft_window, e2e_window, queue_window) if w is not None]
    window_s = max(windows) if windows else None
    sample_count = int(sample_count_f) if sample_count_f > 0 else None
    return (
        p95_ms_from_delta(ttft_delta, ttft_count),
        p95_ms_from_delta(e2e_delta, e2e_count),
        p95_ms_from_delta(queue_delta, queue_count),
        window_s,
        sample_count,
    )


def _fleet_histogram_p95(
    windows: Sequence[Sequence[PodSample]], hist_key: str
) -> Tuple[Optional[float], float, Optional[float]]:
    """Sum per-pod bucket deltas, then one quantile. Returns (p95_ms, count, window_s)."""
    deltas: List[Dict[str, float]] = []
    total_count = 0.0
    window_s: Optional[float] = None
    for window in windows:
        delta, count, w = histogram_window_delta(window, hist_key)
        if delta is None:
            continue
        deltas.append(delta)
        total_count += count
        if w is not None:
            window_s = w if window_s is None else max(window_s, w)
    if not deltas:
        return None, 0.0, None
    merged = merge_bucket_deltas(deltas)
    return p95_ms_from_delta(merged, total_count), total_count, window_s


def _fleet_success_rate(windows: Sequence[Sequence[PodSample]]) -> Optional[float]:
    success = 0.0
    abort = 0.0
    saw_delta = False
    for window in windows:
        tagged = _contiguous_success_suffix(window)
        if len(tagged) < 2:
            continue
        older, newer = tagged[0].success_by_reason, tagged[-1].success_by_reason
        _rate, total = success_rate_from_counts(older, newer)
        if total <= 0:
            continue
        saw_delta = True
        for reason in set(older) | set(newer):
            delta = newer.get(reason, 0.0) - older.get(reason, 0.0)
            if reason in SUCCESS_FINISH_REASONS:
                success += delta
            elif reason in ABORT_FINISH_REASONS:
                abort += delta
    if not saw_delta:
        return None
    denom = success + abort
    if denom <= 0:
        return None
    return success / denom


def _fleet_request_totals(
    windows: Sequence[Sequence[PodSample]],
) -> Tuple[Optional[float], Optional[float]]:
    finished = 0.0
    aborted = 0.0
    saw = False
    for window in windows:
        if not window:
            continue
        by_reason = window[-1].success_by_reason or {}
        if not by_reason:
            continue
        saw = True
        for reason, val in by_reason.items():
            try:
                num = float(val)
            except (TypeError, ValueError):
                continue
            if reason in SUCCESS_FINISH_REASONS:
                finished += num
            elif reason in ABORT_FINISH_REASONS:
                aborted += num
    if not saw:
        return None, None
    return finished, aborted


def _extract_histograms(samples: Sequence[LabeledSample]) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    for key, aliases in (
        (HIST_TTFT, TTFT_HIST_ALIASES),
        (HIST_E2E, E2E_HIST_ALIASES),
        (HIST_QUEUE, QUEUE_HIST_ALIASES),
    ):
        buckets = extract_histogram_buckets(samples, aliases)
        if buckets:
            out[key] = buckets
    return out


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _deployment_containers(deployment: Any) -> List[Any]:
    template = _g(_spec(deployment), "template")
    return _as_list(_g(_spec(template), "containers"))


def _desired_replicas(deployment: Any) -> int:
    spec_replicas = _g(_spec(deployment), "replicas")
    if spec_replicas is None:
        return 1
    try:
        return int(spec_replicas)
    except (TypeError, ValueError):
        return 1


def _ready_replicas(deployment: Any, pods: Sequence[Any]) -> int:
    """Count ready replicas for health.

    Prefer live pod container Ready when pods were listed — Deployment
    ``readyReplicas`` can briefly disagree and caused Models status flap.
    """
    if pods:
        return sum(1 for p in pods if _pod_ready(p))
    status_ready = _g(_status(deployment), "ready_replicas") or _g(_status(deployment), "readyReplicas")
    if status_ready is not None:
        try:
            return int(status_ready)
        except (TypeError, ValueError):
            pass
    return 0


def containers_indicate_gpu(
    containers: Sequence[Any],
    *,
    annotations: Optional[Mapping[str, str]] = None,
    labels: Optional[Mapping[str, str]] = None,
) -> Tuple[Optional[str], Optional[float]]:
    """Resolve GPU resource/count from requests, CDI pin, CUDA env, or vLLM args.

    Pinned gallery deploys omit ``nvidia.com/gpu`` on purpose; without this
    fallback the Models page incorrectly shows CPU.
    """
    resource, count = gpu_from_containers(containers)
    if resource is not None and count is not None and count > 0:
        return resource, count

    label_map = {str(k): str(v) for k, v in (labels or {}).items()}
    labeled_gpu = label_map.get("weaverai.io/gpu-resource")
    labeled_count = label_map.get("weaverai.io/gpu-count")
    if labeled_gpu or labeled_count:
        try:
            parsed = float(labeled_count) if labeled_count else 1.0
        except (TypeError, ValueError):
            parsed = 1.0
        return labeled_gpu or "nvidia.com/gpu", parsed if parsed > 0 else 1.0

    ann = {str(k): str(v) for k, v in (annotations or {}).items()}
    if any(k.startswith("cdi.k8s.io/") for k in ann):
        return "nvidia.com/gpu", 1.0

    for container in containers:
        for env in _as_list(_g(container, "env")):
            name = str(_g(env, "name") or "")
            value = str(_g(env, "value") or "")
            if name == "CUDA_VISIBLE_DEVICES" and value.strip() not in ("", "-1"):
                return "nvidia.com/gpu", 1.0
            if name == "NVIDIA_VISIBLE_DEVICES" and value.strip().lower() not in (
                "",
                "void",
                "none",
            ):
                return "nvidia.com/gpu", 1.0
        for field in ("args", "command"):
            parts = _as_list(_g(container, field))
            joined = " ".join(str(p) for p in parts)
            if "--gpu-memory-utilization" in joined:
                return "nvidia.com/gpu", 1.0
            if "--tensor-parallel-size" in joined:
                return "nvidia.com/gpu", 1.0

    return resource, count


def _list_httproutes(custom: client.CustomObjectsApi, namespace: str) -> List[Any]:
    for version in GATEWAY_HTTP_ROUTE_VERSIONS:
        try:
            payload = custom.list_namespaced_custom_object(
                group="gateway.networking.k8s.io",
                version=version,
                namespace=namespace,
                plural="httproutes",
            )
            items = payload.get("items") if isinstance(payload, Mapping) else _g(payload, "items")
            return _as_list(items)
        except ApiException as exc:
            if exc.status in (404, 405):
                continue
            if exc.status in (401, 403):
                logger.info("HTTPRoute list forbidden in %s; hostnames omitted", namespace)
                return []
            raise
        except Exception:
            logger.debug("HTTPRoute list failed in %s", namespace, exc_info=True)
            return []
    return []


def _raise_if_capability_error(exc: ApiException, what: str) -> None:
    if exc.status in (401, 403):
        raise MonitoringCapabilityError(
            f"The connected cluster token cannot {what}. "
            "Grant get/list on deployments, services, and pods, plus get on pods/proxy."
        ) from exc
    raise


def _watched_namespaces(db: Session) -> List[str]:
    names = {DEFAULT_NAMESPACE}
    for row in db.query(models.InferenceDeployment.namespace).distinct():
        ns = (row[0] or "").strip()
        if ns:
            names.add(ns)
    return sorted(names)


def _db_rows_by_name(db: Session) -> Dict[Tuple[str, str], models.InferenceDeployment]:
    out: Dict[Tuple[str, str], models.InferenceDeployment] = {}
    for row in db.query(models.InferenceDeployment).all():
        out[(row.namespace or DEFAULT_NAMESPACE, row.name)] = row
    return out


def discover_labeled_workloads(db: Session) -> List[Dict[str, Any]]:
    """Discover label-opted Serving Deployments (same contract as Monitoring).

    Used by Serving → Models to surface cluster workloads that were not
    created through the platform Deploy flow. Requires a connected cluster;
    returns [] when none is connected or discovery fails soft.
    """
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        return []
    try:
        api_client = _create_api_client(cluster_info)
        apps = client.AppsV1Api(api_client)
        core = client.CoreV1Api(api_client)
        custom = client.CustomObjectsApi(api_client)
        return discover_workloads(
            apps,
            core,
            custom,
            _watched_namespaces(db),
            _db_rows_by_name(db),
        )
    except Exception:
        logger.exception("Labeled workload discovery for Models list failed")
        return []


def discover_workloads(
    apps: client.AppsV1Api,
    core: client.CoreV1Api,
    custom: client.CustomObjectsApi,
    namespaces: Sequence[str],
    db_rows: Mapping[Tuple[str, str], models.InferenceDeployment],
) -> List[Dict[str, Any]]:
    discovered: List[Dict[str, Any]] = []
    for namespace in namespaces:
        try:
            dep_list = apps.list_namespaced_deployment(namespace)
        except ApiException as exc:
            if exc.status == 404:
                continue
            _raise_if_capability_error(exc, f"list Deployments in {namespace}")
            continue
        try:
            svc_list = core.list_namespaced_service(namespace)
        except ApiException as exc:
            if exc.status == 404:
                continue
            _raise_if_capability_error(exc, f"list Services in {namespace}")
            continue
        deployments = _as_list(_g(dep_list, "items"))
        services = _as_list(_g(svc_list, "items"))
        routes = _list_httproutes(custom, namespace)

        for dep in deployments:
            dep_name = str(_g(_meta(dep), "name") or "")
            if not dep_name:
                continue
            containers = _deployment_containers(dep)
            labels = _labels(_meta(dep))
            # also consider pod-template labels for component=inference
            template_labels = _labels(_meta(_g(_spec(dep), "template")))
            merged_labels = {**template_labels, **labels}
            runtime = classify_runtime(containers, merged_labels)
            if not is_inference_workload(runtime, merged_labels):
                continue
            matched_svc = next((s for s in services if service_selects_deployment(s, dep)), None)
            if matched_svc is None:
                continue
            svc_name = str(_g(_meta(matched_svc), "name") or dep_name)
            selector = _deployment_selector_labels(dep)
            try:
                if selector:
                    pod_list = core.list_namespaced_pod(
                        namespace, label_selector=_label_selector_string(selector)
                    )
                else:
                    pod_list = core.list_namespaced_pod(namespace)
            except ApiException as exc:
                if exc.status == 404:
                    continue
                _raise_if_capability_error(exc, f"list Pods in {namespace}")
                continue
            pods = _as_list(_g(pod_list, "items"))
            if selector:
                pods = [
                    p for p in pods
                    if all(_labels(_meta(p)).get(k) == v for k, v in selector.items())
                ]
            port = resolve_container_port(matched_svc, containers)
            template_meta = _meta(_g(_spec(dep), "template"))
            template_annotations = {
                str(k): str(v)
                for k, v in (_as_mapping(_g(template_meta, "annotations")) or {}).items()
            }
            gpu_resource, gpu_count = containers_indicate_gpu(
                containers,
                annotations=template_annotations,
                labels=merged_labels,
            )
            max_ctx = parse_max_context_tokens(
                _g(containers[0], "command") if containers else None,
                _g(containers[0], "args") if containers else None,
            )
            if max_ctx is None:
                max_ctx = _db_max_context(db_rows.get((namespace, dep_name)), runtime)
            if runtime == RUNTIME_WHISPER:
                max_ctx = None
            hostname = httproute_hostname_for_service(routes, svc_name)
            desired = _desired_replicas(dep)
            ready = _ready_replicas(dep, pods)
            health, detail = derive_health(desired, ready, pods, dep)
            db_row = db_rows.get((namespace, dep_name))
            pin = _pin_fields_from_db(db_row)
            live_pin = _pin_fields_from_live(containers, template_annotations)
            if not pin.get("gpu_device_uuid"):
                pin["gpu_device_uuid"] = live_pin.get("gpu_device_uuid")
            if pin.get("gpu_device_index") is None:
                pin["gpu_device_index"] = live_pin.get("gpu_device_index")
            if not pin.get("cdi_device"):
                pin["cdi_device"] = live_pin.get("cdi_device")
            # Prefer UUID embedded in CDI when DB uuid missing.
            if not pin.get("gpu_device_uuid") and pin.get("cdi_device"):
                pin["gpu_device_uuid"] = _parse_cdi_gpu_uuid(pin.get("cdi_device"))
            discovered.append(
                {
                    "name": dep_name,
                    "namespace": namespace,
                    "service_name": svc_name,
                    "runtime": runtime,
                    "containers": containers,
                    "pods": pods,
                    "deployment": dep,
                    "port": port,
                    "gpu_resource": gpu_resource,
                    "gpu_count": gpu_count,
                    "gpu_device_uuid": pin.get("gpu_device_uuid"),
                    "gpu_device_index": pin.get("gpu_device_index"),
                    "cdi_device": pin.get("cdi_device"),
                    "gpu_pinning_enabled": bool(pin.get("gpu_pinning_enabled")),
                    "target_node": pin.get("target_node"),
                    "max_context_tokens": max_ctx,
                    "external_hostname": hostname,
                    "desired": desired,
                    "ready": ready,
                    "health": health,
                    "health_detail": detail,
                    "restarts": sum(_pod_restarts(p) for p in pods),
                    "node_name": next(
                        (n for n in (_pod_node_name(p) for p in pods) if n),
                        None,
                    ),
                }
            )
    discovered.sort(key=lambda item: (item["namespace"], item["name"]))
    return discovered


def _scrape_ready_pods(
    api_url: str,
    token: str,
    workload: Mapping[str, Any],
    now: float,
    deadline: float,
) -> List[schemas.InferencePodMetrics]:
    results: List[schemas.InferencePodMetrics] = []
    ready_pods = [p for p in workload["pods"] if _pod_ready(p)]
    if not ready_pods:
        return results

    def _one(pod: Any) -> schemas.InferencePodMetrics:
        pod_name = str(_g(_meta(pod), "name") or "")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return schemas.InferencePodMetrics(
                name=pod_name, scrape_ok=False, scrape_error="deadline_exceeded"
            )
        ok, err, unavailable, samples = scrape_pod_metrics(
            api_url,
            token,
            workload["namespace"],
            pod_name,
            int(workload["port"]),
            timeout=min(POD_SCRAPE_TIMEOUT, remaining),
        )
        parsed = flatten_samples(samples)
        prompt_total = _first_metric(parsed, PROMPT_TOKEN_ALIASES) if ok else None
        gen_total = _first_metric(parsed, GENERATION_TOKEN_ALIASES) if ok else None
        raw_cache = _first_metric(parsed, CACHE_ALIASES) if ok else None
        cache_pct = normalize_cache_usage_pct(raw_cache) if ok else None
        kv_used = kv_total = kv_blocks = kv_block_size = None
        gpu_used_mib = gpu_total_mib = None
        prompt_tps = generation_tps = None
        ttft_p95 = e2e_p95 = queue_p95 = None
        window_s = sample_count = None
        success_rate = None
        if ok:
            cache_cfg = extract_cache_config(samples)
            kv_used, kv_total = kv_tokens_from_config(raw_cache, cache_cfg)
            if cache_cfg is not None:
                kv_blocks, kv_block_size = cache_cfg
            gpu_used_mib, gpu_total_mib = extract_vllm_vram_mib(samples)
            if gpu_used_mib is None and gpu_total_mib is None:
                # Serving scrape may expose a single DCGM UUID (lab/dev embeds).
                gpu_used_mib, gpu_total_mib = extract_vram_mib(samples)
            recorded = PodSample(
                ts=now,
                prompt_total=prompt_total,
                generation_total=gen_total,
                histograms=_extract_histograms(samples),
                success_by_reason=extract_success_by_reason(samples),
                cache_usage_pct=cache_pct,
                kv_cache_tokens_used=kv_used,
                kv_cache_tokens_total=kv_total,
            )
            prompt_tps, generation_tps = _record_pod_sample(
                workload["namespace"], pod_name, recorded
            )
            window = _copy_window(workload["namespace"], pod_name)
            ttft_p95, e2e_p95, queue_p95, window_s, sample_count = (
                _latency_fields_from_window(window)
            )
            success_rate = success_rate_from_window(window)
        return schemas.InferencePodMetrics(
            name=pod_name,
            scrape_ok=ok,
            scrape_error=err,
            metrics_unavailable=unavailable,
            prompt_tokens_total=prompt_total,
            generation_tokens_total=gen_total,
            prompt_tps=prompt_tps,
            generation_tps=generation_tps,
            requests_running=_first_metric(parsed, RUNNING_ALIASES) if ok else None,
            requests_waiting=_first_metric(parsed, WAITING_ALIASES) if ok else None,
            gpu_cache_usage_pct=cache_pct,
            ttft_p95_ms=ttft_p95,
            e2e_p95_ms=e2e_p95,
            queue_wait_p95_ms=queue_p95,
            latency_window_seconds=window_s,
            latency_sample_count=sample_count,
            success_rate=success_rate,
            kv_cache_tokens_used=kv_used,
            kv_cache_tokens_total=kv_total,
            kv_cache_gpu_blocks=kv_blocks,
            kv_cache_block_size=kv_block_size,
            gpu_memory_used_mib=gpu_used_mib,
            gpu_memory_total_mib=gpu_total_mib,
        )

    workers = min(MAX_SCRAPE_WORKERS, max(len(ready_pods), 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_one, pod): pod for pod in ready_pods}
        remaining = max(deadline - time.monotonic(), 0.05)
        try:
            for fut in as_completed(futures, timeout=remaining):
                results.append(fut.result())
        except Exception:
            for pod in ready_pods:
                name = str(_g(_meta(pod), "name") or "")
                if not any(r.name == name for r in results):
                    results.append(
                        schemas.InferencePodMetrics(
                            name=name, scrape_ok=False, scrape_error="deadline_exceeded"
                        )
                    )
    results.sort(key=lambda r: r.name)
    return results


def _aggregate_models(
    workload: Mapping[str, Any],
    pod_metrics: Sequence[schemas.InferencePodMetrics],
    sampled_at: datetime,
) -> schemas.InferenceModelMetrics:
    prompt_vals = [p.prompt_tps for p in pod_metrics if p.prompt_tps is not None]
    gen_vals = [p.generation_tps for p in pod_metrics if p.generation_tps is not None]
    running_vals = [p.requests_running for p in pod_metrics if p.requests_running is not None]
    waiting_vals = [p.requests_waiting for p in pod_metrics if p.requests_waiting is not None]
    cache_vals = [p.gpu_cache_usage_pct for p in pod_metrics if p.gpu_cache_usage_pct is not None]
    kv_used_vals = [p.kv_cache_tokens_used for p in pod_metrics if p.kv_cache_tokens_used is not None]
    kv_total_vals = [p.kv_cache_tokens_total for p in pod_metrics if p.kv_cache_tokens_total is not None]
    kv_block_vals = [p.kv_cache_gpu_blocks for p in pod_metrics if p.kv_cache_gpu_blocks is not None]
    kv_block_size_vals = [p.kv_cache_block_size for p in pod_metrics if p.kv_cache_block_size is not None]
    # Process-level vLLM gauges only (fallback). Physical DCGM VRAM is attached
    # once at model level — never sum replica pods on a shared card.
    vram_used_vals = [p.gpu_memory_used_mib for p in pod_metrics if p.gpu_memory_used_mib is not None]
    vram_total_vals = [p.gpu_memory_total_mib for p in pod_metrics if p.gpu_memory_total_mib is not None]
    process_vram_used = vram_used_vals[0] if len(vram_used_vals) == 1 else (
        max(vram_used_vals) if vram_used_vals else None
    )
    process_vram_total = vram_total_vals[0] if len(vram_total_vals) == 1 else (
        max(vram_total_vals) if vram_total_vals else None
    )
    # Ambiguous multi-pod process gauges without a physical match: leave unset.
    if len(vram_used_vals) > 1 and len({round(v, 3) for v in vram_used_vals}) > 1:
        process_vram_used = None
        process_vram_total = None
    windows = [_copy_window(workload["namespace"], p.name) for p in pod_metrics if p.scrape_ok]
    ttft_p95, ttft_count, ttft_window = _fleet_histogram_p95(windows, HIST_TTFT)
    e2e_p95, e2e_count, e2e_window = _fleet_histogram_p95(windows, HIST_E2E)
    queue_p95, queue_count, queue_window = _fleet_histogram_p95(windows, HIST_QUEUE)
    sample_count_f = max(ttft_count, e2e_count, queue_count)
    window_candidates = [w for w in (ttft_window, e2e_window, queue_window) if w is not None]
    window_s = max(window_candidates) if window_candidates else None
    sample_count = int(sample_count_f) if sample_count_f > 0 else None
    finished_total, aborted_total = _fleet_request_totals(windows)
    return schemas.InferenceModelMetrics(
        name=workload["name"],
        namespace=workload["namespace"],
        runtime=workload["runtime"],
        health=workload["health"],
        health_detail=workload["health_detail"],
        replicas_desired=int(workload["desired"]),
        replicas_ready=int(workload["ready"]),
        restarts=int(workload["restarts"]),
        gpu_resource=workload["gpu_resource"],
        gpu_count=workload["gpu_count"],
        max_context_tokens=workload["max_context_tokens"],
        external_hostname=workload["external_hostname"],
        prompt_tps=sum(prompt_vals) if prompt_vals else None,
        generation_tps=sum(gen_vals) if gen_vals else None,
        requests_running=sum(running_vals) if running_vals else None,
        requests_waiting=sum(waiting_vals) if waiting_vals else None,
        gpu_cache_usage_pct_avg=(sum(cache_vals) / len(cache_vals)) if cache_vals else None,
        gpu_cache_usage_pct_max=max(cache_vals) if cache_vals else None,
        ttft_p95_ms=ttft_p95,
        e2e_p95_ms=e2e_p95,
        queue_wait_p95_ms=queue_p95,
        latency_window_seconds=window_s,
        latency_sample_count=sample_count,
        success_rate=_fleet_success_rate(windows),
        requests_finished_total=finished_total,
        requests_aborted_total=aborted_total,
        kv_cache_tokens_used=sum(kv_used_vals) if kv_used_vals else None,
        kv_cache_tokens_total=sum(kv_total_vals) if kv_total_vals else None,
        kv_cache_gpu_blocks=sum(kv_block_vals) if kv_block_vals else None,
        kv_cache_block_size=kv_block_size_vals[0] if kv_block_size_vals else None,
        gpu_memory_used_mib=process_vram_used,
        gpu_memory_total_mib=process_vram_total,
        pods=list(pod_metrics),
        sampled_at=sampled_at,
    )


def _attach_physical_gpu_metrics(
    model: schemas.InferenceModelMetrics,
    workload: Mapping[str, Any],
    dcgm_by_node: Mapping[str, Mapping[str, GpuTelemetry]],
    sharing_by_node: Mapping[str, bool],
) -> schemas.InferenceModelMetrics:
    """Match DCGM physical GPU telemetry onto a model card (once, not per-pod sum)."""
    pod_names = [p.name for p in model.pods]
    tele = match_gpu_telemetry(
        node_name=workload.get("node_name"),
        gpu_device_uuid=workload.get("gpu_device_uuid"),
        gpu_device_index=workload.get("gpu_device_index"),
        pod_names=pod_names,
        namespace=workload.get("namespace"),
        dcgm_by_node=dcgm_by_node,
    )
    if tele is None:
        return model
    node = str(workload.get("node_name") or "")
    sharing = bool(sharing_by_node.get(node))
    gpu = schemas.InferenceModelGpuMetrics(
        node=node or None,
        index=tele.gpu_index,
        uuid=tele.uuid,
        name=tele.model_name,
        sharing_mode=GPU_SHARING_TIME_SLICING if sharing else None,
        utilization_pct=tele.utilization_pct,
        memory_used_mib=tele.memory_used_mib,
        memory_total_mib=tele.memory_total_mib,
    )
    return model.model_copy(
        update={
            "gpu": gpu,
            "gpu_memory_used_mib": tele.memory_used_mib,
            "gpu_memory_total_mib": tele.memory_total_mib,
        }
    )


def _sharing_flags_for_nodes(
    core: client.CoreV1Api,
    node_names: Sequence[str],
) -> Dict[str, bool]:
    from app.services.gpu_device_service import node_dict_has_shared_gpu

    needed = {n for n in node_names if n}
    out: Dict[str, bool] = {n: False for n in needed}
    if not needed:
        return out
    for node in needed:
        try:
            obj = core.read_node(node)
        except ApiException:
            continue
        except Exception:
            logger.debug("node read failed for sharing detect: %s", node, exc_info=True)
            continue
        # Convert k8s object to a plain dict-like structure.
        try:
            raw = obj.to_dict() if hasattr(obj, "to_dict") else obj
        except Exception:
            raw = obj
        if isinstance(raw, Mapping):
            out[node] = node_dict_has_shared_gpu(raw)
            continue
        # Fallback: attribute access
        meta = _meta(obj)
        status = _g(obj, "status") or {}
        labels = _labels(meta)
        alloc = _as_mapping(_g(status, "allocatable") or {})
        out[node] = node_dict_has_shared_gpu(
            {"metadata": {"labels": labels}, "status": {"allocatable": alloc}}
        )
    return out


def _build_snapshot(db: Session) -> schemas.InferenceMonitoringSnapshot:
    cluster_info = get_current_cluster_info(db)
    if not cluster_info:
        raise NoClusterConnected("No cluster connected")
    api_client = _create_api_client(cluster_info)
    apps = client.AppsV1Api(api_client)
    core = client.CoreV1Api(api_client)
    custom = client.CustomObjectsApi(api_client)
    db_rows = _db_rows_by_name(db)
    workloads = discover_workloads(
        apps, core, custom, _watched_namespaces(db), db_rows
    )
    sampled_at = datetime.now(timezone.utc)
    now = time.monotonic()
    deadline = now + OVERALL_DEADLINE_SECONDS
    node_names = [str(w.get("node_name") or "") for w in workloads if w.get("node_name")]
    dcgm_by_node = scrape_dcgm_by_node(
        core,
        cluster_info["api_url"],
        cluster_info["token"],
        node_names,
        deadline,
    )
    sharing_by_node = _sharing_flags_for_nodes(core, node_names)
    models_out: List[schemas.InferenceModelMetrics] = []
    for workload in workloads:
        pod_metrics = _scrape_ready_pods(
            cluster_info["api_url"], cluster_info["token"], workload, now, deadline
        )
        model = _aggregate_models(workload, pod_metrics, sampled_at)
        model = _attach_physical_gpu_metrics(
            model, workload, dcgm_by_node, sharing_by_node
        )
        models_out.append(model)
    models_out = sync_performance_issues(
        db, models_out, workloads, sampled_at
    )
    models_out = persist_metric_history(db, models_out, sampled_at)
    return schemas.InferenceMonitoringSnapshot(
        models=models_out,
        sampled_at=sampled_at,
        cache_hit=False,
    )


def get_monitoring_snapshot(db: Session) -> schemas.InferenceMonitoringSnapshot:
    """Return a (possibly cached) monitoring snapshot. Thread-safe single-flight."""
    global _cached_snapshot, _inflight
    now = time.monotonic()
    with _cache_lock:
        if _cached_snapshot and now - _cached_snapshot[0] < SNAPSHOT_TTL_SECONDS:
            snapshot = _cached_snapshot[1].model_copy(update={"cache_hit": True})
            return snapshot
        wait_event = _inflight
        builder = wait_event is None
        if builder:
            wait_event = threading.Event()
            _inflight = wait_event

    assert wait_event is not None
    if not builder:
        wait_event.wait(timeout=OVERALL_DEADLINE_SECONDS + 1)
        with _cache_lock:
            if _cached_snapshot:
                return _cached_snapshot[1].model_copy(update={"cache_hit": True})
        # Builder failed; fall through and try ourselves.
        return get_monitoring_snapshot(db)

    try:
        snapshot = _build_snapshot(db)
        with _cache_lock:
            _cached_snapshot = (time.monotonic(), snapshot)
        return snapshot
    finally:
        with _cache_lock:
            if _inflight is wait_event:
                _inflight = None
            wait_event.set()


def monitoring_summary(
    db: Session,
    hours: int = 24,
) -> schemas.InferenceMonitoringSummary:
    window_hours = max(1, min(int(hours or 24), 168))
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=window_hours)
    bucket_hours = 2 if window_hours >= 12 else 1
    bucket_delta = timedelta(hours=bucket_hours)
    rows = (
        db.query(models.InferenceMetricSample)
        .filter(models.InferenceMetricSample.sampled_at >= start)
        .order_by(models.InferenceMetricSample.sampled_at.asc())
        .all()
    )
    if not rows:
        return schemas.InferenceMonitoringSummary(
            window_hours=window_hours, empty=True,
        )

    buckets: List[schemas.InferenceMonitoringSummaryBucket] = []
    cursor = start
    while cursor < now:
        buckets.append(schemas.InferenceMonitoringSummaryBucket(start=cursor))
        cursor += bucket_delta

    last_finished: Dict[Tuple[str, str], float] = {}
    last_aborted: Dict[Tuple[str, str], float] = {}
    for row in rows:
        sampled = _as_utc(row.sampled_at) or start
        idx = int((sampled - start).total_seconds() // (bucket_hours * 3600))
        if idx < 0 or idx >= len(buckets):
            continue
        key = (row.namespace, row.name)
        finished = row.requests_finished_total
        aborted = row.requests_aborted_total
        if finished is not None:
            prev = last_finished.get(key)
            if prev is not None and finished >= prev:
                buckets[idx].finished += finished - prev
            last_finished[key] = finished
        if aborted is not None:
            prev_a = last_aborted.get(key)
            if prev_a is not None and aborted >= prev_a:
                buckets[idx].aborted += aborted - prev_a
            last_aborted[key] = aborted
        if row.ttft_p95_ms is not None:
            current = buckets[idx].worst_ttft_p95_ms
            if current is None or row.ttft_p95_ms > current:
                buckets[idx].worst_ttft_p95_ms = row.ttft_p95_ms

    total = sum(b.finished for b in buckets)
    aborted_total = sum(b.aborted for b in buckets)
    worst = None
    for b in buckets:
        if b.worst_ttft_p95_ms is None:
            continue
        if worst is None or b.worst_ttft_p95_ms > worst:
            worst = b.worst_ttft_p95_ms
    empty = total <= 0 and aborted_total <= 0 and worst is None
    return schemas.InferenceMonitoringSummary(
        total=total,
        aborted=aborted_total,
        worst_ttft_p95_ms=worst,
        window_hours=window_hours,
        buckets=buckets,
        empty=empty,
    )


def list_needs_attention(db: Session) -> List[schemas.MonitoringAttentionItem]:
    items: List[schemas.MonitoringAttentionItem] = []
    for issue in list_performance_issues(db, include_acknowledged=False):
        items.append(schemas.MonitoringAttentionItem(
            source="issue",
            id=issue.id,
            issue_id=issue.id,
            name=issue.name or "unknown",
            summary=issue.summary,
            started_at=issue.started_at,
            status="open" if issue.ongoing else "ended",
            kind=issue.kind,
        ))
    from app.services.model_import_operations import list_live

    for op in list_live(db):
        if op.status != "failed":
            continue
        items.append(schemas.MonitoringAttentionItem(
            source="import",
            id=op.id,
            operation_id=op.id,
            name=op.gallery_model_name,
            summary=op.error or "Import failed",
            started_at=op.started_at,
            status="failed",
            kind="import",
        ))
    failed_deploys = (
        db.query(models.InferenceDeployment)
        .filter(models.InferenceDeployment.status == "failed")
        .all()
    )
    for row in failed_deploys:
        items.append(schemas.MonitoringAttentionItem(
            source="deploy",
            id=row.id,
            deployment_name=row.name,
            name=row.name,
            summary=row.error_message or "Deployment failed",
            started_at=row.created_at,
            status="failed",
            kind="deploy",
        ))
    items.sort(key=lambda i: i.started_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return items
