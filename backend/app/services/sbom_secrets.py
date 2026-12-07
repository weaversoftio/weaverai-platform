"""SBOM Security Center -- leaked-credential detection.

Findings attach to ``models.SbomDocument`` rows (``secrets_json``) from four
sources: registry images (``trivy image --scanners secret``), cluster workloads
(trivy-operator ``ExposedSecretReport``), cluster configuration (the native
scanner below: pod env literals + ConfigMap data), and uploaded Trivy/Gitleaks
JSON reports.

**The raw secret value never leaves the function that reads it.** Every code
path that touches a raw value calls ``_finding_from_raw`` (or ``_masked_and_hash``)
immediately, which returns only a masked preview and a SHA-256 of the value; the
raw string is then dropped. Raw values are never stored, logged, returned, put
into exception messages, or written to disk. Trivy's own ``Match`` is already
masked by trivy; we re-sanitize it anyway and hash it in place of the raw value.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app import models
from app.services import sbom_service

logger = logging.getLogger(__name__)

FINGERPRINT_RE = re.compile(r"^[a-f0-9]{16}$")
CLUSTER_CONFIG_SOURCE = "cluster-config"
EXCLUDED_NAMESPACES = frozenset({"kube-system", "kube-public"})
MAX_FINDINGS_PER_DOCUMENT = 2000
MAX_CONFIGMAP_VALUE_BYTES = 1024 * 1024
MAX_MASKED_LEN = 160
MAX_TEXT_LEN = 300

SOURCE_KINDS = ("image", "cluster-config", "report")


class SecretScanError(RuntimeError):
    """Readable, user-facing failure (never contains a secret value)."""


class ClusterNotConnected(SecretScanError):
    pass


class SecretReportParseError(ValueError):
    """Uploaded report is not Trivy or Gitleaks JSON (message never echoes content)."""


# --- rules ----------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    pattern: re.Pattern
    provider: Optional[str]  # for remediation text; None = generic / private key
    severity: str = "HIGH"


# Order matters: more specific patterns first (anthropic before openai), and an
# earlier rule's match span suppresses overlapping later matches.
RULES: Tuple[Rule, ...] = (
    Rule("private-key", "Private Key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), None),
    Rule("aws-access-key-id", "AWS Access Key", re.compile(r"(?:A3T[A-Z0-9]|AKIA|ASIA)[A-Z0-9]{16}"), "AWS"),
    Rule("github-token", "GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"), "GitHub"),
    Rule("gitlab-pat", "GitLab Personal Access Token", re.compile(r"glpat-[A-Za-z0-9_-]{20}"), "GitLab"),
    Rule("slack-token", "Slack Token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), "Slack"),
    Rule("anthropic-key", "Anthropic API Key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), "Anthropic"),
    Rule("openai-key", "OpenAI API Key", re.compile(r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}"), "OpenAI"),
    Rule("google-api-key", "Google API Key", re.compile(r"AIza[0-9A-Za-z_-]{35}"), "Google Cloud"),
    Rule("stripe-key", "Stripe Live Key", re.compile(r"(?:sk|rk)_live_[A-Za-z0-9]{20,}"), "Stripe"),
    Rule(
        "jwt",
        "JSON Web Token",
        re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
        None,
    ),
)
RULES_BY_ID: Dict[str, Rule] = {r.id: r for r in RULES}

BASIC_AUTH_URL_RE = re.compile(r"[a-z][a-z0-9+.-]*://([^/\s:@]+):([^/\s@]+)@", re.IGNORECASE)
BASIC_AUTH_RULE_ID = "basic-auth-url"
BASIC_AUTH_TITLE = "Password in URL"
GENERIC_RULE_ID = "generic-credential"
GENERIC_TITLE = "Plaintext Credential"

CREDENTIAL_NAME_RE = re.compile(
    r"pass(word)?|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth"
    r"|client[_-]?secret|conn(ection)?[_-]?str|dsn",
    re.IGNORECASE,
)

_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN ([A-Z ]*)PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
_PLACEHOLDER_WORDS = frozenset({
    "changeme", "change-me", "change_me", "password", "secret", "redacted", "placeholder",
    "example", "dummy", "none", "null", "nil", "undefined", "todo", "replaceme", "replace-me",
    "true", "false", "yes", "no", "on", "off", "enabled", "disabled",
})
_NUMBER_RE = re.compile(r"^[+-]?\d+(\.\d+)?$")
_URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_TEMPLATE_RE = re.compile(r"^(\$\{.*\}|\$\(.*\)|\{\{.*\}\}|<.*>|%\(.*\)s?|%[A-Z_]+%)$", re.DOTALL)
# `key: value` / `KEY=value` lines inside multi-line ConfigMap values.
_INNER_ASSIGN_RE = re.compile(r"""^\s*["']?([A-Za-z0-9_.\-]{2,80})["']?\s*[:=]\s*["']?([^"'\s#,]+)["']?\s*,?\s*$""")

PROVIDER_KEYWORDS: Tuple[Tuple[str, str], ...] = (
    ("anthropic", "Anthropic"),
    ("openai", "OpenAI"),
    ("aws", "AWS"),
    ("amazon", "AWS"),
    ("github", "GitHub"),
    ("gitlab", "GitLab"),
    ("slack", "Slack"),
    ("stripe", "Stripe"),
    ("gcp", "Google Cloud"),
    ("google", "Google Cloud"),
    ("azure", "Azure"),
    ("huggingface", "Hugging Face"),
    ("hugging-face", "Hugging Face"),
    ("twilio", "Twilio"),
    ("sendgrid", "SendGrid"),
    ("npm", "npm"),
    ("pypi", "PyPI"),
    ("dockerhub", "Docker Hub"),
    ("docker", "Docker Hub"),
    ("digitalocean", "DigitalOcean"),
    ("shopify", "Shopify"),
    ("mailgun", "Mailgun"),
    ("databricks", "Databricks"),
)

PRIVATE_KEY_FIX = (
    "Treat this key as compromised: generate a new key pair, replace it everywhere, "
    "and remove the file from the image or repo history."
)
GENERIC_FIX = "Rotate the credential and load it from a secret store instead of baking it into the product."
CLUSTER_CONFIG_FIX = (
    "Move this value into a Kubernetes Secret and reference it with secretKeyRef; rotate it, "
    "since it has been readable by anyone with get access to this object."
)
LAYER_FIX = "Rebuild the image; deleting the file in a later layer does not remove it from earlier layers."


def _provider_fix(provider: str) -> str:
    return (
        f"Revoke and rotate this key in {provider} now. Then remove it from the image/repo and "
        "inject it at runtime (Kubernetes Secret / CI secret)."
    )


# --- masking + fingerprints -----------------------------------------------------


def mask(value: str) -> str:
    """First 4 chars if len >= 12, else none; the rest as ``*`` (at most 8).
    Never reveals trailing characters."""
    value = value or ""
    keep = 4 if len(value) >= 12 else 0
    stars = min(len(value) - keep, 8)
    return value[:keep] + "*" * stars


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()


def fingerprint(source: str, product: str, location: str, rule_id: str, value_hash: str) -> str:
    """``sha256(source|product|location|rule_id|sha256(raw))[:16]``."""
    return _sha256("|".join([source, product, location, rule_id, value_hash]))[:16]


def _masked_and_hash(raw: str, rule_id: str = "") -> Tuple[str, str]:
    """The only place a raw value is turned into something storable."""
    if rule_id == "private-key":
        m = re.match(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", raw)
        masked = (m.group(0) if m else "") + "********"
    else:
        masked = mask(raw)
    return masked, _sha256(raw)


def redact(text: str) -> str:
    """Mask any built-in token pattern / URL password in free text (error messages)."""
    for rule in RULES:
        text = rule.pattern.sub(lambda m: mask(m.group(0)), text)
    return BASIC_AUTH_URL_RE.sub(lambda m: m.group(0).replace(":" + m.group(2) + "@", ":********@"), text)


def sanitize_masked(match: str) -> str:
    """Defense in depth for an already-masked preview (trivy ``Match``): redact any
    built-in token pattern / URL password still present, and truncate."""
    text = redact(str(match or "").replace("\r", " ").replace("\n", " ").strip())
    if len(text) > MAX_MASKED_LEN:
        text = text[: MAX_MASKED_LEN - 1] + "…"
    return text


def _clip(value: Any, limit: int = MAX_TEXT_LEN) -> str:
    text = str(value or "").strip()
    return text[:limit]


# --- classification + remediation ------------------------------------------------


def provider_for(rule_id: str, category: str = "", title: str = "") -> Optional[str]:
    rule = RULES_BY_ID.get(rule_id)
    if rule is not None:
        return rule.provider
    hay = " ".join([rule_id, category, title]).lower()
    for keyword, provider in PROVIDER_KEYWORDS:
        if keyword in hay:
            return provider
    return None


def is_private_key(rule_id: str, category: str = "", title: str = "") -> bool:
    hay = " ".join([rule_id, category, title]).lower().replace("_", "-")
    return "private-key" in hay or "privatekey" in hay or "private key" in hay or "asymmetric" in hay


def remediation(
    rule_id: str,
    category: str = "",
    title: str = "",
    *,
    source_kind: str = "report",
    layer: Optional[str] = None,
) -> str:
    if source_kind == "cluster-config":
        return CLUSTER_CONFIG_FIX
    if is_private_key(rule_id, category, title):
        text = PRIVATE_KEY_FIX
    else:
        provider = provider_for(rule_id, category, title)
        text = _provider_fix(provider) if provider else GENERIC_FIX
    if source_kind == "image" and layer:
        text = f"{text} {LAYER_FIX}"
    return text


def is_placeholder(value: str) -> bool:
    """True for values that are clearly not a real credential."""
    v = (value or "").strip().strip("'\"")
    if len(v) < 8:
        return True
    low = v.lower()
    if low in _PLACEHOLDER_WORDS or _NUMBER_RE.match(v):
        return True
    if "xxx" in low or set(low) <= {"*", "x", "-", "_", "."}:
        return True
    if _TEMPLATE_RE.match(v) or "${" in v or "{{" in v:
        return True
    if low.startswith(("your-", "your_", "<", "changeme", "replace", "example")):
        return True
    if _URL_RE.match(v) and not BASIC_AUTH_URL_RE.search(v):
        return True  # plain URL without userinfo
    if v.startswith("/") and " " not in v and "/" in v[1:]:
        return True  # file path (e.g. PASSWORD_FILE=/run/secrets/db)
    return False


@dataclass
class _Hit:
    rule_id: str
    title: str
    severity: str
    provider: Optional[str]
    masked: str
    value_hash: str


def _value_hits(name: str, value: str) -> List[_Hit]:
    """Credential hits in one (name, value) pair. ``value`` is raw and is reduced
    to masked + hash right here."""
    hits: List[_Hit] = []
    spans: List[Tuple[int, int]] = []

    def overlaps(a: int, b: int) -> bool:
        return any(a < e and s < b for s, e in spans)

    for rule in RULES:
        for m in rule.pattern.finditer(value):
            if overlaps(m.start(), m.end()):
                continue
            raw = m.group(0)
            if rule.id == "private-key":
                block = _PRIVATE_KEY_BLOCK_RE.match(value, m.start())
                raw = block.group(0) if block else raw
            spans.append((m.start(), m.start() + len(raw)))
            masked, digest = _masked_and_hash(raw, rule.id)
            del raw
            hits.append(_Hit(rule.id, rule.title, "HIGH", rule.provider, masked, digest))
    for m in BASIC_AUTH_URL_RE.finditer(value):
        if overlaps(m.start(), m.end()):
            continue
        password = m.group(2)
        # Any literal password in a URL is a leak (no length floor); skip templates/placeholders.
        low = password.lower()
        if _TEMPLATE_RE.match(password) or "${" in password or "$(" in password or "{{" in password \
                or low in _PLACEHOLDER_WORDS or "xxx" in low or set(password) <= {"*"}:
            continue
        spans.append((m.start(), m.end()))
        masked, digest = _masked_and_hash(password)
        del password
        hits.append(_Hit(BASIC_AUTH_RULE_ID, BASIC_AUTH_TITLE, "MEDIUM", None, f"{m.group(1)}:{masked}@", digest))
    if not hits and CREDENTIAL_NAME_RE.search(name or "") and "\n" not in value.strip():
        if not is_placeholder(value):
            masked, digest = _masked_and_hash(value.strip())
            hits.append(_Hit(GENERIC_RULE_ID, GENERIC_TITLE, "MEDIUM", None, masked, digest))
    return hits


def _native_finding(
    hit: _Hit, *, product: str, location: str, category: str = "kubernetes"
) -> Dict[str, Any]:
    fp = fingerprint(CLUSTER_CONFIG_SOURCE, product, location, hit.rule_id, hit.value_hash)
    return {
        "fingerprint": fp,
        "rule_id": hit.rule_id,
        "title": hit.title,
        "category": category,
        "severity": hit.severity,
        "location": location,
        "file": None,
        "line": None,
        "masked": hit.masked,
        "source_kind": "cluster-config",
        "layer": None,
        "commit": None,
        "remediation": CLUSTER_CONFIG_FIX,
    }


def _finding_from_raw(
    raw: Optional[str],
    *,
    source: str,
    product: str,
    rule_id: str,
    title: str,
    category: str,
    severity: Optional[str],
    location: str,
    file: Optional[str],
    line: Optional[int],
    source_kind: str,
    layer: Optional[str] = None,
    commit: Optional[str] = None,
    already_masked: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a stored finding. ``raw`` (if any) is masked + hashed here and dropped;
    ``already_masked`` (trivy's ``Match``) is sanitized and hashed instead."""
    if raw:
        pem = is_private_key(rule_id, category, title) and raw.lstrip().startswith("-----BEGIN")
        masked, digest = _masked_and_hash(raw.strip() if pem else raw, "private-key" if pem else "")
        del raw
    else:
        masked = sanitize_masked(already_masked or "")
        digest = _sha256(already_masked or "")
    sev = sbom_service.normalize_severity(severity) if severity else _default_severity(rule_id, category, title)
    return {
        "fingerprint": fingerprint(source, product, location, rule_id, digest),
        "rule_id": rule_id,
        "title": title or rule_id,
        "category": category or "generic",
        "severity": sev,
        "location": location,
        "file": file or None,
        "line": line,
        "masked": masked,
        "source_kind": source_kind,
        "layer": layer or None,
        "commit": commit or None,
        "remediation": remediation(rule_id, category, title, source_kind=source_kind, layer=layer),
    }


def _default_severity(rule_id: str, category: str, title: str) -> str:
    if is_private_key(rule_id, category, title) or provider_for(rule_id, category, title):
        return "HIGH"
    return "MEDIUM"


def _int_or_none(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def dedupe(findings: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[str] = set()
    out: List[Dict[str, Any]] = []
    for f in findings:
        fp = str(f.get("fingerprint") or "")
        if not fp or fp in seen:
            continue
        seen.add(fp)
        out.append(f)
        if len(out) >= MAX_FINDINGS_PER_DOCUMENT:
            break
    return out


# --- Trivy / Gitleaks parsing -------------------------------------------------------


def _trivy_secret_finding(
    secret: Dict[str, Any], *, target: str, source: str, product: str, source_kind: str
) -> Dict[str, Any]:
    rule_id = _clip(secret.get("RuleID") or secret.get("ruleID") or "unknown", 100)
    title = _clip(secret.get("Title") or secret.get("title") or rule_id, 200)
    category = _clip(secret.get("Category") or secret.get("category") or "", 100)
    line = _int_or_none(secret.get("StartLine") if "StartLine" in secret else secret.get("startLine"))
    layer_obj = secret.get("Layer") or secret.get("layer") or {}
    layer = _clip(layer_obj.get("CreatedBy") or layer_obj.get("createdBy") or "", 300) if isinstance(layer_obj, dict) else ""
    file = _clip(target or secret.get("target") or "", 500)
    return _finding_from_raw(
        None,
        source=source,
        product=product,
        rule_id=rule_id,
        title=title,
        category=category,
        severity=str(secret.get("Severity") or secret.get("severity") or "UNKNOWN"),
        location=file or "(unknown file)",
        file=file or None,
        line=line,
        source_kind=source_kind,
        layer=layer or None,
        already_masked=str(secret.get("Match") or secret.get("match") or ""),
    )


def parse_trivy_secrets(doc: Any, *, source: str, product: str, source_kind: str) -> List[Dict[str, Any]]:
    """``Results[].Secrets[]`` from ``trivy (image|fs|repo) --scanners secret -f json``."""
    if not isinstance(doc, dict) or not isinstance(doc.get("Results", []), (list, type(None))):
        raise SecretReportParseError("Not a Trivy JSON report (expected an object with Results)")
    findings: List[Dict[str, Any]] = []
    for result in doc.get("Results") or []:
        if not isinstance(result, dict):
            continue
        target = str(result.get("Target") or "")
        for secret in result.get("Secrets") or []:
            if isinstance(secret, dict):
                findings.append(
                    _trivy_secret_finding(secret, target=target, source=source, product=product, source_kind=source_kind)
                )
    return dedupe(findings)


_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def parse_gitleaks(items: Any, *, source: str, product: str) -> List[Dict[str, Any]]:
    """Gitleaks JSON (array). ``Secret`` is masked + hashed immediately; ``Match``
    (raw context) is discarded without being stored."""
    if not isinstance(items, list):
        raise SecretReportParseError("Not a Gitleaks JSON report (expected an array)")
    findings: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.pop("Secret", None)
        match = item.pop("Match", None)
        if not raw:
            raw, match = match, None
        del match
        rule_id = _clip(item.get("RuleID") or "unknown", 100)
        title = _clip(item.get("Description") or rule_id, 200)
        file = _clip(item.get("File") or "", 500)
        line = _int_or_none(item.get("StartLine"))
        commit = str(item.get("Commit") or "").strip()
        location = f"{file}:{line}" if file and line is not None else (file or "(unknown file)")
        findings.append(
            _finding_from_raw(
                str(raw) if raw else None,
                source=source,
                product=product,
                rule_id=rule_id,
                title=title,
                category=provider_for(rule_id, "", title) or ("private-key" if is_private_key(rule_id, "", title) else "generic"),
                severity=None,
                location=location,
                file=file or None,
                line=line,
                source_kind="report",
                commit=commit if _COMMIT_RE.match(commit) else None,
            )
        )
        raw = None
    return dedupe(findings)


def parse_report(data: Any, *, source: str, product: str) -> Tuple[str, List[Dict[str, Any]]]:
    """(format, findings) for an uploaded Trivy or Gitleaks JSON report."""
    if isinstance(data, list):
        return "gitleaks", parse_gitleaks(data, source=source, product=product)
    if isinstance(data, dict) and ("Results" in data or "SchemaVersion" in data):
        return "trivy", parse_trivy_secrets(data, source=source, product=product, source_kind="report")
    raise SecretReportParseError(
        "Unrecognized secret report: expected Trivy JSON (Results[].Secrets) or Gitleaks JSON (array)"
    )


def load_report_bytes(data: bytes) -> Any:
    """JSON only (UTF-8, BOM tolerated). Error text never echoes the content."""
    if len(data) > sbom_service.MAX_UPLOAD_BYTES:
        raise SecretReportParseError("Report exceeds the 20 MB limit")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise SecretReportParseError("Report is not UTF-8 text") from None
    except json.JSONDecodeError as e:
        raise SecretReportParseError(f"Report is not valid JSON (line {e.lineno}, column {e.colno})") from None


# --- trivy-operator ExposedSecretReport -------------------------------------------------


def parse_exposed_secret_report(report: Dict[str, Any], *, product: str) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for secret in report.get("secrets") or []:
        if not isinstance(secret, dict):
            continue
        findings.append(
            _trivy_secret_finding(
                secret, target=str(secret.get("target") or ""), source="cluster", product=product, source_kind="image"
            )
        )
    return findings


# --- native cluster-configuration scanner --------------------------------------------


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


_CRONJOB_JOB_RE = re.compile(r"^(.+)-\d{8,}$")


def workload_owner(pod: Any) -> Tuple[str, str]:
    """(kind, name) of the workload that owns ``pod``; ReplicaSet -> Deployment."""
    meta = _attr(pod, "metadata")
    name = str(_attr(meta, "name") or "")
    refs = list(_attr(meta, "owner_references") or [])
    if not refs:
        return "Pod", name
    ref = next((r for r in refs if _attr(r, "controller")), refs[0])
    kind = str(_attr(ref, "kind") or "Pod")
    owner = str(_attr(ref, "name") or name)
    if kind == "ReplicaSet":
        labels = _attr(meta, "labels") or {}
        h = str(labels.get("pod-template-hash") or "") if isinstance(labels, dict) else ""
        if h and owner.endswith("-" + h):
            return "Deployment", owner[: -len(h) - 1]
        if "-" in owner:
            return "Deployment", owner.rsplit("-", 1)[0]
    if kind == "Job":
        m = _CRONJOB_JOB_RE.match(owner)
        if m:
            return "CronJob", m.group(1)
    return kind, owner


def _scan_pod(pod: Any, namespace: str, kind: str, owner: str) -> List[Dict[str, Any]]:
    spec = _attr(pod, "spec")
    out: List[Dict[str, Any]] = []
    groups = (("container", _attr(spec, "containers") or []), ("init container", _attr(spec, "init_containers") or []))
    for label, containers in groups:
        for container in containers:
            cname = str(_attr(container, "name") or "")
            for env in _attr(container, "env") or []:
                if _attr(env, "value_from") is not None:
                    continue
                value = _attr(env, "value")
                if not value or not isinstance(value, str):
                    continue
                ename = str(_attr(env, "name") or "")
                location = f"{kind}/{owner} · {label} {cname} · env {ename}"
                for hit in _value_hits(ename, value):
                    out.append(_native_finding(hit, product=namespace, location=location))
                value = None
    return out


def _scan_configmap(cm: Any, namespace: str) -> List[Dict[str, Any]]:
    name = str(_attr(_attr(cm, "metadata"), "name") or "")
    out: List[Dict[str, Any]] = []
    for key, value in (_attr(cm, "data") or {}).items():
        if not isinstance(value, str) or not value:
            continue
        value = value[:MAX_CONFIGMAP_VALUE_BYTES]
        location = f"ConfigMap/{name} · key {key}"
        hits = _value_hits(str(key), value)
        for hit in hits:
            out.append(_native_finding(hit, product=namespace, location=location))
        if not hits and "\n" in value:
            # Config files: look at `name: value` / `NAME=value` lines.
            for line in value.splitlines():
                m = _INNER_ASSIGN_RE.match(line)
                if not m or not CREDENTIAL_NAME_RE.search(m.group(1)):
                    continue
                for hit in _value_hits(m.group(1), m.group(2)):
                    out.append(_native_finding(hit, product=namespace, location=f"{location} · {m.group(1)}"))
        value = None
    return out


def collect_cluster_config_findings(core_api: Any) -> Dict[str, List[Dict[str, Any]]]:
    """namespace -> findings across pods (deduped by owning workload) and ConfigMaps."""
    from kubernetes.client.rest import ApiException

    try:
        pods = core_api.list_pod_for_all_namespaces()
        cms = core_api.list_config_map_for_all_namespaces()
    except ApiException as e:
        raise SecretScanError(f"Error reading cluster configuration: {e.status} {e.reason}") from None
    except Exception as e:
        raise SecretScanError(f"Error reading cluster configuration: {type(e).__name__}") from None

    by_ns: Dict[str, List[Dict[str, Any]]] = {}
    seen: Set[Tuple[str, str, str]] = set()
    for pod in _attr(pods, "items") or []:
        namespace = str(_attr(_attr(pod, "metadata"), "namespace") or "")
        if not namespace or namespace in EXCLUDED_NAMESPACES:
            continue
        kind, owner = workload_owner(pod)
        key = (namespace, kind, owner)
        if key in seen:
            continue
        seen.add(key)
        by_ns.setdefault(namespace, []).extend(_scan_pod(pod, namespace, kind, owner))
    for cm in _attr(cms, "items") or []:
        namespace = str(_attr(_attr(cm, "metadata"), "namespace") or "")
        if not namespace or namespace in EXCLUDED_NAMESPACES:
            continue
        by_ns.setdefault(namespace, []).extend(_scan_configmap(cm, namespace))
    return {ns: dedupe(f) for ns, f in by_ns.items()}


def scan_cluster_config(db: Session, core_api: Any = None) -> List[models.SbomDocument]:
    """Run the native scanner now; one ``cluster-config`` document per namespace
    with findings (existing documents for now-clean namespaces are reset to 0)."""
    if core_api is None:
        from app.services.security_audit_service import _core_v1_api

        core_api = _core_v1_api(db)
    if core_api is None:
        raise ClusterNotConnected("No cluster connected")
    by_ns = collect_cluster_config_findings(core_api)
    existing = {
        d.product: d
        for d in db.query(models.SbomDocument).filter(models.SbomDocument.source == CLUSTER_CONFIG_SOURCE).all()
    }
    ignored = ignored_fingerprints(db)
    docs: List[models.SbomDocument] = []
    for namespace in sorted(set(by_ns) | set(existing)):
        findings = by_ns.get(namespace, [])
        doc = existing.get(namespace)
        if doc is None:
            if not findings:
                continue
            doc = models.SbomDocument(
                source=CLUSTER_CONFIG_SOURCE,
                product=namespace,
                version="",
                namespaces_json=json.dumps([namespace]),
                status="ready",
                components_json="[]",
                component_count=0,
                analyzed_at=datetime.utcnow(),
            )
            db.add(doc)
        apply_secrets(doc, findings, ignored=ignored)
        docs.append(doc)
    db.commit()
    return docs


# --- storage + read side --------------------------------------------------------------


def document_secrets(doc: models.SbomDocument) -> List[Dict[str, Any]]:
    text = getattr(doc, "secrets_json", None)
    if not text:
        return []
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return []
    return [f for f in value if isinstance(f, dict)] if isinstance(value, list) else []


def ignored_map(db: Session) -> Dict[str, models.SbomSecretIgnore]:
    return {row.fingerprint: row for row in db.query(models.SbomSecretIgnore).all()}


def ignored_fingerprints(db: Session) -> Set[str]:
    return {fp for (fp,) in db.query(models.SbomSecretIgnore.fingerprint).all()}


def _secret_sort_key(f: Dict[str, Any]) -> Tuple[int, str, str]:
    return (-sbom_service.severity_rank(f.get("severity")), str(f.get("title") or ""), str(f.get("location") or ""))


def apply_secrets(
    doc: models.SbomDocument,
    findings: List[Dict[str, Any]],
    *,
    ignored: Set[str],
    status: str = "ready",
    error: Optional[str] = None,
) -> None:
    items = sorted(dedupe(findings), key=_secret_sort_key)
    doc.secrets_json = json.dumps(items)
    doc.secret_count = sum(1 for f in items if f.get("fingerprint") not in ignored)
    doc.secrets_status = status
    doc.secrets_error = error
    doc.secrets_scanned_at = datetime.utcnow()


def mark_error(doc: models.SbomDocument, message: str) -> None:
    """Secret scan failed: keep previous findings, record the error."""
    doc.secrets_status = "error"
    doc.secrets_error = _clip(message, 2000)
    doc.secrets_scanned_at = datetime.utcnow()


def recount(db: Session) -> None:
    ignored = ignored_fingerprints(db)
    for doc in db.query(models.SbomDocument).all():
        doc.secret_count = sum(1 for f in document_secrets(doc) if f.get("fingerprint") not in ignored)


def fingerprint_exists(db: Session, fp: str) -> bool:
    like = f'%"fingerprint": "{fp}"%'
    return db.query(models.SbomDocument.id).filter(models.SbomDocument.secrets_json.like(like)).first() is not None


def ignore(db: Session, fp: str, reason: str, username: str) -> None:
    row = db.query(models.SbomSecretIgnore).filter(models.SbomSecretIgnore.fingerprint == fp).first()
    if row is None:
        row = models.SbomSecretIgnore(fingerprint=fp, reason=reason, ignored_by=username[:200])
        db.add(row)
    else:
        row.reason = reason
        row.ignored_by = username[:200]
        row.created_at = datetime.utcnow()
    db.flush()
    recount(db)
    db.commit()


def unignore(db: Session, fp: str) -> None:
    db.query(models.SbomSecretIgnore).filter(models.SbomSecretIgnore.fingerprint == fp).delete(
        synchronize_session=False
    )
    db.flush()
    recount(db)
    db.commit()


def all_fingerprints(db: Session, include_ignored: bool = False) -> Set[str]:
    ignored = set() if include_ignored else ignored_fingerprints(db)
    out: Set[str] = set()
    for doc in sbom_service.list_documents(db):
        for f in document_secrets(doc):
            fp = str(f.get("fingerprint") or "")
            if fp and fp not in ignored:
                out.add(fp)
    return out


def aggregate_secrets(
    db: Session,
    *,
    product_id: Optional[int] = None,
    q: Optional[str] = None,
    include_ignored: bool = False,
) -> List[Dict[str, Any]]:
    """One row per fingerprint across documents, worst severity first, then title."""
    ignores = ignored_map(db)
    needle = (q or "").strip().lower()
    rows: Dict[str, Dict[str, Any]] = {}
    for doc in sbom_service.list_documents(db):
        if product_id is not None and doc.id != product_id:
            continue
        for f in document_secrets(doc):
            fp = str(f.get("fingerprint") or "")
            if not FINGERPRINT_RE.match(fp):
                continue
            row = rows.get(fp)
            if row is None:
                row = {
                    "fingerprint": fp,
                    "rule_id": str(f.get("rule_id") or ""),
                    "title": str(f.get("title") or f.get("rule_id") or ""),
                    "category": str(f.get("category") or ""),
                    "severity": sbom_service.normalize_severity(f.get("severity")),
                    "location": str(f.get("location") or ""),
                    "file": f.get("file"),
                    "line": f.get("line"),
                    "masked": str(f.get("masked") or ""),
                    "source_kind": str(f.get("source_kind") or "report"),
                    "layer": f.get("layer"),
                    "commit": f.get("commit"),
                    "remediation": str(f.get("remediation") or GENERIC_FIX),
                    "products": [],
                    "ignored": fp in ignores,
                    "ignored_reason": ignores[fp].reason if fp in ignores else None,
                }
                rows[fp] = row
            if not any(p["id"] == doc.id for p in row["products"]):
                row["products"].append(
                    {"id": doc.id, "product": doc.product, "version": doc.version or "", "source": doc.source}
                )
    out: List[Dict[str, Any]] = []
    for row in rows.values():
        if row["ignored"] and not include_ignored:
            continue
        if needle:
            haystack = " ".join(
                [
                    row["title"], row["rule_id"], row["category"], row["location"], str(row.get("file") or ""),
                    " ".join(p["product"] for p in row["products"]),
                ]
            ).lower()
            if needle not in haystack:
                continue
        out.append(row)
    out.sort(key=lambda r: (-sbom_service.severity_rank(r["severity"]), r["title"].lower(), r["location"]))
    return out


def secret_totals(db: Session) -> Dict[str, int]:
    """Unique, non-ignored fingerprints per severity (highest wins on dupes)."""
    ignored = ignored_fingerprints(db)
    by_fp: Dict[str, str] = {}
    for doc in sbom_service.list_documents(db):
        for f in document_secrets(doc):
            fp = str(f.get("fingerprint") or "")
            if not fp or fp in ignored:
                continue
            sev = sbom_service.normalize_severity(f.get("severity"))
            if fp not in by_fp or sbom_service.severity_rank(sev) > sbom_service.severity_rank(by_fp[fp]):
                by_fp[fp] = sev
    counts = {s.lower(): 0 for s in sbom_service.SEVERITIES}
    for sev in by_fp.values():
        counts[sev.lower()] += 1
    return {**counts, "total": sum(counts.values())}
