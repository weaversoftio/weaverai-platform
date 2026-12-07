"""SBOM Security Center -- storage, SBOM parsing and read-side aggregation.

Holds one SBOM per *product* (`models.SbomDocument`): an OCI image from the
platform registry, an image seen on the cluster (trivy-operator SbomReport),
or an uploaded CycloneDX / SPDX JSON file.

This module is pure bookkeeping: parse CycloneDX/SPDX into a normalized
component list, parse purls into OSV ecosystems, persist raw files under
``<data dir>/sbom/<id>.json``, and build the API read models (summaries,
aggregated vulnerability rows). Vulnerability matching and fix verification
live in ``sbom_vuln_service``; SBOM acquisition (trivy, registry, cluster) and
the background job runner live in ``sbom_sources``.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, unquote

from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import models
from app.config import settings

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024

SOURCES = ("registry", "cluster", "upload", "cluster-config")
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
_SEVERITY_RANK = {s: i for i, s in enumerate(reversed(SEVERITIES))}  # UNKNOWN=0 .. CRITICAL=4

# purl type -> OSV ecosystem name.
PURL_TYPE_TO_ECOSYSTEM: Dict[str, str] = {
    "pypi": "PyPI",
    "npm": "npm",
    "golang": "Go",
    "cargo": "crates.io",
    "maven": "Maven",
    "nuget": "NuGet",
    "gem": "RubyGems",
    "composer": "Packagist",
    "hex": "Hex",
    "pub": "Pub",
    "swift": "SwiftURL",
    "cocoapods": "CocoaPods",
    "conan": "ConanCenter",
    "apk": "Alpine",
    "deb": "Debian",
    "rpm": "Red Hat",
}

# Namespaces under OS purl types that map to a different OSV ecosystem.
_OS_NAMESPACE_ECOSYSTEM: Dict[str, Dict[str, str]] = {
    "deb": {"debian": "Debian", "ubuntu": "Ubuntu"},
    "apk": {"alpine": "Alpine", "wolfi": "Wolfi", "chainguard": "Chainguard"},
    "rpm": {
        "redhat": "Red Hat",
        "rocky": "Rocky Linux",
        "almalinux": "AlmaLinux",
        "opensuse": "openSUSE",
        "suse": "SUSE",
        "mariner": "Mariner",
        "azurelinux": "Azure Linux",
    },
}

OS_PURL_TYPES = frozenset({"deb", "apk", "rpm"})


class SbomParseError(ValueError):
    """The uploaded/generated document is not a CycloneDX or SPDX JSON SBOM."""


# --- purl ---------------------------------------------------------------------


@dataclass(frozen=True)
class Purl:
    type: str
    namespace: Optional[str]
    name: str
    version: Optional[str]
    qualifiers: Dict[str, str] = field(default_factory=dict)

    @property
    def ecosystem(self) -> str:
        return purl_ecosystem(self)

    @property
    def package_name(self) -> str:
        """Package name the way OSV / the ecosystem registry spell it."""
        ns = self.namespace
        if self.type == "maven":
            return f"{ns}:{self.name}" if ns else self.name
        if self.type == "npm":
            return f"{ns}/{self.name}" if ns else self.name
        if self.type in ("golang", "composer", "swift"):
            return f"{ns}/{self.name}" if ns else self.name
        if self.type == "pypi":
            return self.name.lower()
        return self.name

    @property
    def is_os_package(self) -> bool:
        return self.type in OS_PURL_TYPES

    def without_qualifiers(self) -> str:
        """Canonical-ish purl string with qualifiers/subpath dropped (OSV-friendly)."""
        parts = ["pkg:", self.type, "/"]
        if self.namespace:
            parts.append("/".join(_purl_quote(seg) for seg in self.namespace.split("/")))
            parts.append("/")
        parts.append(_purl_quote(self.name))
        if self.version:
            parts.append("@")
            parts.append(_purl_quote(self.version))
        return "".join(parts)


def _purl_quote(value: str) -> str:
    return quote(value, safe="@.+-_~!")


def parse_purl(value: Optional[str]) -> Optional[Purl]:
    """Parse a package URL (``pkg:type/namespace/name@version?qualifiers#subpath``).

    Returns None for anything that isn't a well-formed purl. Percent-escapes in
    each segment are decoded.
    """
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s.lower().startswith("pkg:"):
        return None
    s = s[4:].lstrip("/")
    s = s.split("#", 1)[0]
    qualifiers: Dict[str, str] = {}
    if "?" in s:
        s, qs = s.split("?", 1)
        for pair in qs.split("&"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                qualifiers[k.lower()] = unquote(v)
    if "/" not in s:
        return None
    ptype, rest = s.split("/", 1)
    ptype = ptype.lower()
    if not ptype or not rest:
        return None
    version: Optional[str] = None
    # The version separator is the last '@' that isn't the leading '@' of an
    # npm scope segment (`pkg:npm/%40scope/name@1.0` is usually escaped, but
    # unescaped `@scope/name@1.0` shows up in the wild too).
    at = rest.rfind("@")
    if at > 0 and rest[at - 1] != "/":
        rest, version = rest[:at], unquote(rest[at + 1:]) or None
    segments = [unquote(seg) for seg in rest.strip("/").split("/") if seg]
    if not segments:
        return None
    name = segments[-1]
    namespace = "/".join(segments[:-1]) or None
    if not name:
        return None
    return Purl(type=ptype, namespace=namespace, name=name, version=version, qualifiers=qualifiers)


def purl_ecosystem(purl: Purl) -> str:
    """OSV ecosystem (base name, no release suffix) for a parsed purl."""
    if purl.type in _OS_NAMESPACE_ECOSYSTEM and purl.namespace:
        mapped = _OS_NAMESPACE_ECOSYSTEM[purl.type].get(purl.namespace.lower())
        if mapped:
            return mapped
    return PURL_TYPE_TO_ECOSYSTEM.get(purl.type, purl.type)


def ecosystem_for_purl_string(value: Optional[str]) -> str:
    parsed = parse_purl(value)
    return parsed.ecosystem if parsed else "unknown"


# --- SBOM parsing ---------------------------------------------------------------


def detect_format(doc: Any) -> str:
    if not isinstance(doc, dict):
        raise SbomParseError("SBOM must be a JSON object")
    if str(doc.get("bomFormat", "")).lower() == "cyclonedx":
        return "cyclonedx"
    if doc.get("spdxVersion"):
        return "spdx"
    raise SbomParseError(
        "Unrecognized SBOM: expected CycloneDX JSON (bomFormat: CycloneDX) or SPDX JSON (spdxVersion)"
    )


def _component_record(
    name: str,
    version: Optional[str],
    purl_str: Optional[str],
    ctype: str,
    licenses: List[str],
) -> Dict[str, Any]:
    parsed = parse_purl(purl_str)
    display_name = parsed.package_name if parsed else name
    if parsed and not version and parsed.version:
        version = parsed.version
    return {
        "name": display_name or name,
        "version": version or None,
        "purl": purl_str or None,
        "ecosystem": parsed.ecosystem if parsed else "unknown",
        "type": ctype or "library",
        "licenses": licenses,
    }


def _cdx_licenses(component: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for entry in component.get("licenses") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("expression"):
            out.append(str(entry["expression"]))
            continue
        lic = entry.get("license") or {}
        if isinstance(lic, dict):
            value = lic.get("id") or lic.get("name")
            if value:
                out.append(str(value))
    return out


def _iter_cdx_components(components: Iterable[Any]) -> Iterable[Dict[str, Any]]:
    for comp in components or []:
        if not isinstance(comp, dict):
            continue
        yield comp
        nested = comp.get("components")
        if isinstance(nested, list):
            yield from _iter_cdx_components(nested)


_SKIP_WITHOUT_PURL_TYPES = frozenset({"application", "operating-system", "container", "file", "platform"})


def parse_cyclonedx(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    components: List[Dict[str, Any]] = []
    for comp in _iter_cdx_components(doc.get("components") or []):
        name = str(comp.get("name") or "").strip()
        if not name:
            continue
        group = str(comp.get("group") or "").strip()
        ctype = str(comp.get("type") or "library")
        purl_str = comp.get("purl") if isinstance(comp.get("purl"), str) else None
        if not purl_str and ctype in _SKIP_WITHOUT_PURL_TYPES:
            # Trivy emits the OS and each lockfile as purl-less "components";
            # they're containers of packages, not packages.
            continue
        full_name = f"{group}/{name}" if group and not purl_str else name
        version = comp.get("version")
        components.append(
            _component_record(full_name, str(version) if version else None, purl_str, ctype, _cdx_licenses(comp))
        )
    return _dedupe(components)


def _spdx_purl(package: Dict[str, Any]) -> Optional[str]:
    for ref in package.get("externalRefs") or []:
        if not isinstance(ref, dict):
            continue
        if str(ref.get("referenceType", "")).lower() == "purl" and ref.get("referenceLocator"):
            return str(ref["referenceLocator"])
    return None


def _spdx_licenses(package: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for key in ("licenseConcluded", "licenseDeclared"):
        value = package.get(key)
        if value and value not in ("NOASSERTION", "NONE") and value not in out:
            out.append(str(value))
    return out


def parse_spdx(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    described = set(doc.get("documentDescribes") or [])
    for rel in doc.get("relationships") or []:
        if isinstance(rel, dict) and rel.get("relationshipType") == "DESCRIBES":
            target = rel.get("relatedSpdxElement")
            if target:
                described.add(target)
    components: List[Dict[str, Any]] = []
    for pkg in doc.get("packages") or []:
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or "").strip()
        if not name:
            continue
        purl_str = _spdx_purl(pkg)
        if not purl_str and pkg.get("SPDXID") in described:
            continue  # the document's own subject (image / project), not a dependency
        version = pkg.get("versionInfo")
        ptype = "library"
        purpose = str(pkg.get("primaryPackagePurpose") or "").lower()
        if purpose:
            ptype = purpose.replace("_", "-")
        components.append(
            _component_record(name, str(version) if version else None, purl_str, ptype, _spdx_licenses(pkg))
        )
    return _dedupe(components)


def _dedupe(components: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set = set()
    out: List[Dict[str, Any]] = []
    for comp in components:
        key = component_key(comp)
        if key in seen:
            continue
        seen.add(key)
        out.append(comp)
    return out


def component_key(comp: Dict[str, Any]) -> str:
    parsed = parse_purl(comp.get("purl"))
    if parsed:
        return parsed.without_qualifiers()
    return f"{comp.get('name')}@{comp.get('version') or ''}"


def parse_sbom(doc: Any) -> Tuple[str, List[Dict[str, Any]]]:
    """Return (format, normalized components) for a CycloneDX or SPDX JSON document."""
    fmt = detect_format(doc)
    if fmt == "cyclonedx":
        return fmt, parse_cyclonedx(doc)
    return fmt, parse_spdx(doc)


def load_sbom_bytes(data: bytes) -> Any:
    """Decode an uploaded SBOM. JSON only -- never YAML/pickle/XML."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise SbomParseError("SBOM file exceeds the 20 MB limit")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise SbomParseError(f"SBOM is not valid JSON: {e}") from e


# --- storage --------------------------------------------------------------------


def data_dir() -> Path:
    """Directory of the SQLite DB file, else /app/data."""
    try:
        url = make_url(settings.database_url)
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            return Path(os.path.abspath(url.database)).parent
    except Exception:
        pass
    return Path("/app/data")


def sbom_dir() -> Path:
    path = data_dir() / "sbom"
    path.mkdir(parents=True, exist_ok=True)
    return path


def raw_path_for(doc_id: int) -> Path:
    return sbom_dir() / f"{int(doc_id)}.json"


def store_raw(doc: models.SbomDocument, data: bytes) -> None:
    path = raw_path_for(doc.id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    doc.raw_path = str(path)


def delete_raw(doc: models.SbomDocument) -> None:
    for candidate in {doc.raw_path, str(raw_path_for(doc.id))}:
        if not candidate:
            continue
        try:
            Path(candidate).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning("Could not delete raw SBOM for document %s: %s", doc.id, e)


def raw_file(doc: models.SbomDocument) -> Optional[Path]:
    # Only ever serve the path we derive ourselves -- never trust a stored path blindly.
    path = raw_path_for(doc.id)
    return path if path.is_file() else None


def reset_analysis(doc: models.SbomDocument) -> None:
    doc.findings_json = "[]"
    doc.critical_count = doc.high_count = doc.medium_count = doc.low_count = doc.unknown_count = 0
    doc.fixable_count = 0
    doc.error = None


def set_components(doc: models.SbomDocument, fmt: str, components: List[Dict[str, Any]]) -> None:
    doc.format = fmt
    doc.components_json = json.dumps(components)
    doc.component_count = len(components)


def find_by_image(db: Session, source: str, image_ref: str) -> Optional[models.SbomDocument]:
    return (
        db.query(models.SbomDocument)
        .filter(models.SbomDocument.source == source)
        .filter(models.SbomDocument.image_ref == image_ref)
        .order_by(models.SbomDocument.id.asc())
        .first()
    )


def upsert_image_document(
    db: Session,
    *,
    source: str,
    image_ref: str,
    product: str,
    version: str,
    namespaces: Optional[List[str]] = None,
    status: str = "pending",
) -> models.SbomDocument:
    """Create, or reset in place, the document for (source, image_ref)."""
    doc = find_by_image(db, source, image_ref)
    if doc is None:
        doc = models.SbomDocument(source=source, image_ref=image_ref, product=product, version=version)
        db.add(doc)
    doc.product = product
    doc.version = version
    doc.namespaces_json = json.dumps(sorted(set(namespaces or [])))
    doc.status = status
    reset_analysis(doc)
    db.flush()
    return doc


def apply_findings(doc: models.SbomDocument, findings: List[Dict[str, Any]]) -> None:
    doc.findings_json = json.dumps(findings)
    counts = severity_counts(findings)
    doc.critical_count = counts["critical"]
    doc.high_count = counts["high"]
    doc.medium_count = counts["medium"]
    doc.low_count = counts["low"]
    doc.unknown_count = counts["unknown"]
    doc.fixable_count = sum(1 for f in findings if (f.get("fix") or {}).get("fix_available"))


def severity_counts(findings: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Counts of unique vulnerability ids per severity (highest severity wins on dupes)."""
    by_id: Dict[str, str] = {}
    for f in findings:
        vid = str(f.get("id") or "")
        sev = normalize_severity(f.get("severity"))
        if vid not in by_id or _SEVERITY_RANK[sev] > _SEVERITY_RANK[by_id[vid]]:
            by_id[vid] = sev
    counts = {s.lower(): 0 for s in SEVERITIES}
    for sev in by_id.values():
        counts[sev.lower()] += 1
    return counts


def normalize_severity(value: Any) -> str:
    upper = str(value or "UNKNOWN").upper()
    if upper == "MODERATE":
        return "MEDIUM"
    return upper if upper in SEVERITIES else "UNKNOWN"


def severity_rank(value: Any) -> int:
    return _SEVERITY_RANK[normalize_severity(value)]


# --- read models ----------------------------------------------------------------


def _loads_list(text: Optional[str]) -> List[Any]:
    if not text:
        return []
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return []
    return value if isinstance(value, list) else []


def document_components(doc: models.SbomDocument) -> List[Dict[str, Any]]:
    return [c for c in _loads_list(doc.components_json) if isinstance(c, dict)]


def document_findings(doc: models.SbomDocument) -> List[Dict[str, Any]]:
    return [f for f in _loads_list(doc.findings_json) if isinstance(f, dict)]


def document_summary(doc: models.SbomDocument) -> Dict[str, Any]:
    return {
        "id": doc.id,
        "source": doc.source,
        "product": doc.product,
        "version": doc.version or "",
        "image_ref": doc.image_ref,
        "namespaces": [str(n) for n in _loads_list(doc.namespaces_json)],
        "status": doc.status,
        "error": doc.error,
        "component_count": doc.component_count or 0,
        "counts": {
            "critical": doc.critical_count or 0,
            "high": doc.high_count or 0,
            "medium": doc.medium_count or 0,
            "low": doc.low_count or 0,
            "unknown": doc.unknown_count or 0,
        },
        "fixable_count": doc.fixable_count or 0,
        "created_at": doc.created_at or datetime.utcnow(),
        "analyzed_at": doc.analyzed_at,
        "secret_count": doc.secret_count or 0,
        "secrets_status": doc.secrets_status,
        "secrets_scanned_at": doc.secrets_scanned_at,
    }


def document_detail(doc: models.SbomDocument) -> Dict[str, Any]:
    detail = document_summary(doc)
    detail["components"] = document_components(doc)
    detail["findings"] = sorted(document_findings(doc), key=_finding_sort_key)
    return detail


def _finding_sort_key(f: Dict[str, Any]) -> Tuple[int, str, str]:
    return (-severity_rank(f.get("severity")), str(f.get("id") or ""), str(f.get("package") or ""))


def list_documents(db: Session) -> List[models.SbomDocument]:
    return db.query(models.SbomDocument).order_by(models.SbomDocument.id.desc()).all()


def aggregate_vulnerabilities(
    docs: Iterable[models.SbomDocument],
    severity: Optional[str] = None,
    product_id: Optional[int] = None,
    q: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """One row per (vuln id, ecosystem, package) across documents."""
    from app.services.sbom_vuln_service import compare_versions

    wanted_severities: Optional[set] = None
    if severity:
        wanted_severities = {normalize_severity(s.strip()) for s in severity.split(",") if s.strip()}
    needle = (q or "").strip().lower()

    rows: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for doc in docs:
        if product_id is not None and doc.id != product_id:
            continue
        for f in document_findings(doc):
            vid = str(f.get("id") or "")
            eco = str(f.get("ecosystem") or "unknown")
            pkg = str(f.get("package") or "")
            key = (vid, eco, pkg)
            row = rows.get(key)
            fix = dict(f.get("fix") or {})
            if row is None:
                row = {
                    "id": vid,
                    "aliases": list(f.get("aliases") or []),
                    "severity": normalize_severity(f.get("severity")),
                    "summary": f.get("summary"),
                    "url": f.get("url"),
                    "ecosystem": eco,
                    "package": pkg,
                    "installed_versions": [],
                    "products": [],
                    "fix": fix,
                }
                rows[key] = row
            else:
                row["fix"] = _better_fix(row["fix"], fix, eco, compare_versions)
            installed = str(f.get("installed_version") or "")
            if installed and installed not in row["installed_versions"]:
                row["installed_versions"].append(installed)
            if not any(p["id"] == doc.id for p in row["products"]):
                row["products"].append({"id": doc.id, "product": doc.product, "version": doc.version or ""})

    out: List[Dict[str, Any]] = []
    for row in rows.values():
        if wanted_severities is not None and row["severity"] not in wanted_severities:
            continue
        if needle:
            haystack = " ".join(
                [row["id"], row["package"], str(row.get("summary") or ""), " ".join(row["aliases"])]
            ).lower()
            if needle not in haystack:
                continue
        out.append(row)
    out.sort(key=lambda r: (-severity_rank(r["severity"]), r["id"], r["package"]))
    return out


def aggregate_fixes(
    docs: Iterable[models.SbomDocument], product_id: Optional[int] = None
) -> List[Dict[str, Any]]:
    """The upgrade to-do list: one row per (ecosystem, package, installed version)
    across documents, with every advisory it carries and the single recommended
    upgrade. Sorted worst severity first, then by number of issues."""
    from app.services.sbom_vuln_service import compare_versions

    rows: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for doc in docs:
        if product_id is not None and doc.id != product_id:
            continue
        for f in document_findings(doc):
            eco = str(f.get("ecosystem") or "unknown")
            pkg = str(f.get("package") or "")
            installed = str(f.get("installed_version") or "")
            key = (eco, pkg, installed)
            fix = dict(f.get("fix") or {})
            row = rows.get(key)
            if row is None:
                row = {
                    "ecosystem": eco,
                    "package": pkg,
                    "installed_version": installed,
                    "fix": fix,
                    "issues": {},
                    "unfixed_ids": set(),
                    "products": [],
                }
                rows[key] = row
            elif fix.get("fix_available"):
                row["fix"] = (
                    _better_fix(row["fix"], fix, eco, compare_versions)
                    if row["fix"].get("fix_available")
                    else fix
                )
            vid = str(f.get("id") or "")
            sev = normalize_severity(f.get("severity"))
            prev = row["issues"].get(vid)
            if prev is None or _SEVERITY_RANK[sev] > _SEVERITY_RANK[prev["severity"]]:
                row["issues"][vid] = {
                    "id": vid,
                    "aliases": list(f.get("aliases") or []),
                    "severity": sev,
                    "summary": f.get("summary"),
                    "url": f.get("url"),
                }
            if not fix.get("fix_available"):
                row["unfixed_ids"].add(vid)
            if not any(p["id"] == doc.id for p in row["products"]):
                row["products"].append({"id": doc.id, "product": doc.product, "version": doc.version or ""})

    out: List[Dict[str, Any]] = []
    for row in rows.values():
        issues = sorted(row["issues"].values(), key=lambda i: (-severity_rank(i["severity"]), i["id"]))
        counts = severity_counts(issues)
        fix = row["fix"]
        if fix.get("fix_available") and fix.get("recommended_version"):
            action = "upgrade" if fix.get("verified") else "upgrade_unverified"
        else:
            action = "no_fix"
        out.append(
            {
                "ecosystem": row["ecosystem"],
                "package": row["package"],
                "installed_version": row["installed_version"],
                "worst_severity": issues[0]["severity"] if issues else "UNKNOWN",
                "counts": counts,
                "issue_count": len(issues),
                "unfixed_count": len(row["unfixed_ids"] & set(row["issues"])),
                "action": action,
                "fix": fix,
                "issues": issues,
                "products": row["products"],
            }
        )
    out.sort(key=lambda r: (-severity_rank(r["worst_severity"]), -r["issue_count"], r["package"]))
    return out


def _better_fix(current: Dict[str, Any], candidate: Dict[str, Any], eco: str, compare: Any) -> Dict[str, Any]:
    """Across installed versions keep the fix that covers all of them: the one with
    the highest required version (ties: prefer a verified recommendation)."""
    if not candidate.get("fix_available"):
        return current
    if not current.get("fix_available"):
        return candidate
    cur_req = current.get("required_version") or ""
    cand_req = candidate.get("required_version") or ""
    cmp = compare(cand_req, cur_req, eco) if cur_req and cand_req else 0
    if cmp > 0:
        return candidate
    if cmp == 0 and candidate.get("verified") and not current.get("verified"):
        return candidate
    return current


def summary(db: Session) -> Dict[str, Any]:
    from app.services.sbom_secrets import secret_totals

    docs = list_documents(db)
    component_keys: set = set()
    all_findings: List[Dict[str, Any]] = []
    last: Optional[datetime] = None
    for doc in docs:
        for comp in document_components(doc):
            component_keys.add(component_key(comp))
        all_findings.extend(document_findings(doc))
        if doc.analyzed_at and (last is None or doc.analyzed_at > last):
            last = doc.analyzed_at
    counts = severity_counts(all_findings)
    rows = aggregate_vulnerabilities(docs)
    return {
        "products": len(docs),
        "components": len(component_keys),
        "vulnerabilities": {**counts, "total": sum(counts.values())},
        "secrets": secret_totals(db),
        "fixable": sum(1 for r in rows if r["fix"].get("fix_available")),
        "verified_fixes": sum(1 for r in rows if r["fix"].get("fix_available") and r["fix"].get("verified")),
        "last_analyzed_at": last,
    }


_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def export_filename(doc: models.SbomDocument) -> str:
    base = _FILENAME_SAFE.sub("-", doc.product or f"sbom-{doc.id}").strip("-.") or f"sbom-{doc.id}"
    return f"{base[:100]}-sbom.json"
