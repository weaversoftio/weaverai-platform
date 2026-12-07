"""SBOM Security Center -- OSV.dev matching, severity derivation, and *verified*
fix recommendations.

Flow for one SBOM (``analyze_components``):

1. Every component whose purl carries a version is sent to OSV
   ``POST /v1/querybatch`` (<=1000 per request, ``next_page_token`` followed).
2. Vulnerability details (``GET /v1/vulns/{id}``) are fetched once and cached
   in-process for 6 h, shared across documents.
3. Per (ecosystem, package, installed version) the minimal fixed version for
   each vuln is read from the OSV ``affected[].ranges`` (ECOSYSTEM/SEMVER),
   ``required = max(...)``.
4. The ecosystem's registry (PyPI / npm / Go proxy / crates.io) is asked which
   stable, non-yanked versions exist >= required; each candidate (same major
   first, max 5) is re-checked against OSV ``POST /v1/query``. The first one
   with no remaining fixable vulns is the ``recommended_version`` with
   ``verified=true``.
5. Distro packages and unsupported ecosystems keep ``recommended_version =
   required`` with ``verified=false`` and a note. Network failures during
   verification never fail the analysis -- they downgrade to unverified + note.

Only a failure of the initial OSV batch query (e.g. air-gapped install) raises
``OsvUnavailableError``; the caller turns that into a document-level error.
"""
from __future__ import annotations

import functools
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

import httpx
from packaging.version import InvalidVersion, Version

from app.config import settings
from app.services.sbom_service import Purl, normalize_severity, parse_purl

logger = logging.getLogger(__name__)

USER_AGENT = "weaverai-sbom-center/1.0 (+https://github.com/weaversoftio)"
HTTP_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
OSV_BATCH_SIZE = 1000
OSV_MAX_PAGE_ROUNDS = 20
MAX_VERIFY_CANDIDATES = 5
VULN_CACHE_TTL_SEC = 6 * 3600
LOOKUP_CACHE_TTL_SEC = 3600

OS_ECOSYSTEMS = frozenset(
    {
        "Debian", "Ubuntu", "Alpine", "Wolfi", "Chainguard", "Red Hat", "Rocky Linux",
        "AlmaLinux", "openSUSE", "SUSE", "Mariner", "Azure Linux",
    }
)
REGISTRY_ECOSYSTEMS = frozenset({"PyPI", "npm", "Go", "crates.io"})

DISTRO_NOTE = "Distro package — rebuild on an updated base image"
NO_FIX_NOTE = "No fixed version has been published for this vulnerability"


class OsvUnavailableError(RuntimeError):
    """OSV.dev could not be queried at all (network / air-gapped / API error)."""


class PackageNotFoundError(LookupError):
    pass


class UnsupportedEcosystemError(LookupError):
    pass


def make_client() -> httpx.Client:
    return httpx.Client(timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


# --- caches -------------------------------------------------------------------

_cache_lock = threading.Lock()
_vuln_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_lookup_cache: Dict[Tuple[str, ...], Tuple[float, Any]] = {}


def clear_caches() -> None:
    with _cache_lock:
        _vuln_cache.clear()
        _lookup_cache.clear()


def _cache_get(store: Dict[Any, Tuple[float, Any]], key: Any, ttl: float) -> Optional[Any]:
    with _cache_lock:
        hit = store.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        if hit:
            store.pop(key, None)
    return None


def _cache_put(store: Dict[Any, Tuple[float, Any]], key: Any, value: Any) -> None:
    with _cache_lock:
        store[key] = (time.monotonic(), value)


# --- version ordering -------------------------------------------------------------

_TOKEN_RE = re.compile(r"\d+|[A-Za-z]+|~")


def _part_tokens(part: str) -> List[Tuple[int, int, str]]:
    out: List[Tuple[int, int, str]] = []
    for tok in _TOKEN_RE.findall(part):
        if tok.isdigit():
            out.append((1, int(tok), ""))
        else:
            out.append((0, 0, tok.lower()))
    return out or [(1, 0, "")]


def _split_semverish(v: str) -> Tuple[List[List[Tuple[int, int, str]]], Optional[List[str]]]:
    s = v.strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    s = s.split("+", 1)[0]
    main, sep, pre = s.partition("-")
    parts = [_part_tokens(p) for p in main.split(".")] if main else [[(1, 0, "")]]
    return parts, (pre.split(".") if sep else None)


def _cmp(a: Any, b: Any) -> int:
    return (a > b) - (a < b)


def _cmp_prerelease(a: List[str], b: List[str]) -> int:
    for x, y in zip(a, b):
        if x == y:
            continue
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            return _cmp(int(x), int(y))
        if xd != yd:
            return -1 if xd else 1  # numeric identifiers sort before alphanumeric
        return _cmp(x, y)
    return _cmp(len(a), len(b))


def _cmp_semverish(a: str, b: str) -> int:
    pa, prea = _split_semverish(a)
    pb, preb = _split_semverish(b)
    pad: List[Tuple[int, int, str]] = [(1, 0, "")]
    for i in range(max(len(pa), len(pb))):
        c = _cmp(pa[i] if i < len(pa) else pad, pb[i] if i < len(pb) else pad)
        if c:
            return c
    if prea is None and preb is None:
        return 0
    if prea is None:
        return 1
    if preb is None:
        return -1
    return _cmp_prerelease(prea, preb)


def _os_tokens(v: str) -> Tuple[int, List[Tuple[int, int, str]]]:
    epoch = 0
    m = re.match(r"^(\d+):(.*)$", v.strip())
    rest = v.strip()
    if m:
        epoch, rest = int(m.group(1)), m.group(2)
    toks: List[Tuple[int, int, str]] = []
    for tok in _TOKEN_RE.findall(rest):
        if tok == "~":
            toks.append((-1, 0, ""))
        elif tok.isdigit():
            toks.append((1, int(tok), ""))
        else:
            toks.append((0, 0, tok))
    return epoch, toks


def _cmp_os(a: str, b: str) -> int:
    """Approximate dpkg/apk/rpm ordering: epoch, then alternating numeric/alpha
    runs; '~' sorts before everything (including end-of-string)."""
    ea, ta = _os_tokens(a)
    eb, tb = _os_tokens(b)
    if ea != eb:
        return _cmp(ea, eb)
    for x, y in zip(ta, tb):
        c = _cmp(x, y)
        if c:
            return c
    if len(ta) == len(tb):
        return 0
    longer, sign = (ta, 1) if len(ta) > len(tb) else (tb, -1)
    nxt = longer[min(len(ta), len(tb))]
    return -sign if nxt[0] == -1 else sign


def compare_versions(a: str, b: str, ecosystem: str = "") -> int:
    """-1/0/1. PEP 440 for PyPI, approximate dpkg-style for distro ecosystems,
    semver-ish (leading 'v' ignored, '-' = pre-release, '+' build ignored) otherwise."""
    if a == b:
        return 0
    if ecosystem == "PyPI":
        try:
            return _cmp(Version(a), Version(b))
        except InvalidVersion:
            pass
    if ecosystem in OS_ECOSYSTEMS:
        return _cmp_os(a, b)
    return _cmp_semverish(a, b)


def version_sort_key(ecosystem: str) -> Callable[[str], Any]:
    return functools.cmp_to_key(lambda x, y: compare_versions(x, y, ecosystem))


def is_prerelease(version: str, ecosystem: str = "") -> bool:
    if ecosystem == "PyPI":
        try:
            return Version(version).is_prerelease
        except InvalidVersion:
            return True
    _, pre = _split_semverish(version)
    return pre is not None


def major_of(version: Optional[str], ecosystem: str = "") -> Optional[int]:
    if not version:
        return None
    if ecosystem == "PyPI":
        try:
            return Version(version).release[0]
        except (InvalidVersion, IndexError):
            pass
    m = re.search(r"\d+", version)
    return int(m.group(0)) if m else None


def same_major(a: Optional[str], b: Optional[str], ecosystem: str = "") -> bool:
    ma, mb = major_of(a, ecosystem), major_of(b, ecosystem)
    return ma is None or mb is None or ma == mb


# --- severity -----------------------------------------------------------------------

_CVSS3_WEIGHTS: Dict[str, Dict[str, float]] = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
}
_CVSS3_PR = {"U": {"N": 0.85, "L": 0.62, "H": 0.27}, "C": {"N": 0.85, "L": 0.68, "H": 0.5}}


def _cvss_roundup(value: float) -> float:
    """CVSS v3.1 Roundup (spec appendix A) -- avoids float artefacts."""
    int_input = round(value * 100000)
    if int_input % 10000 == 0:
        return int_input / 100000.0
    return (math.floor(int_input / 10000) + 1) / 10.0


def cvss3_base_score(vector: str) -> Optional[float]:
    """Base score for a CVSS v3.0/v3.1 vector string, None if not parseable."""
    if not isinstance(vector, str) or not vector.startswith("CVSS:3"):
        return None
    metrics: Dict[str, str] = {}
    for part in vector.split("/")[1:]:
        if ":" in part:
            k, v = part.split(":", 1)
            metrics[k] = v
    try:
        scope = metrics["S"]
        av = _CVSS3_WEIGHTS["AV"][metrics["AV"]]
        ac = _CVSS3_WEIGHTS["AC"][metrics["AC"]]
        pr = _CVSS3_PR[scope][metrics["PR"]]
        ui = _CVSS3_WEIGHTS["UI"][metrics["UI"]]
        c = _CVSS3_WEIGHTS["CIA"][metrics["C"]]
        i = _CVSS3_WEIGHTS["CIA"][metrics["I"]]
        a = _CVSS3_WEIGHTS["CIA"][metrics["A"]]
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    if scope == "U":
        impact = 6.42 * iss
    else:
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    exploitability = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    if scope == "U":
        return _cvss_roundup(min(impact + exploitability, 10))
    return _cvss_roundup(min(1.08 * (impact + exploitability), 10))


def severity_from_score(score: Optional[float]) -> str:
    if score is None:
        return "UNKNOWN"
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MEDIUM"
    if score > 0:
        return "LOW"
    return "UNKNOWN"


def derive_severity(vuln: Dict[str, Any]) -> str:
    """GHSA ``database_specific.severity`` label first, else the highest CVSS v3
    base score in ``severity[]``, else UNKNOWN."""
    db_specific = vuln.get("database_specific") or {}
    label = db_specific.get("severity") if isinstance(db_specific, dict) else None
    if isinstance(label, str):
        norm = normalize_severity(label)
        if norm != "UNKNOWN":
            return norm
    best: Optional[float] = None
    textual: Optional[str] = None
    for entry in vuln.get("severity") or []:
        if not isinstance(entry, dict):
            continue
        raw = str(entry.get("score") or "").strip()
        score: Optional[float] = None
        if raw.startswith("CVSS:3"):
            score = cvss3_base_score(raw)
        else:
            try:
                score = float(raw)
            except ValueError:
                norm = normalize_severity(raw)
                if norm != "UNKNOWN":
                    textual = norm  # e.g. Ubuntu's "medium" priority
        if score is not None and (best is None or score > best):
            best = score
    if best is not None:
        return severity_from_score(best)
    return textual or "UNKNOWN"


def advisory_url(vuln: Dict[str, Any]) -> str:
    refs = [r for r in (vuln.get("references") or []) if isinstance(r, dict) and r.get("url")]
    for ref in refs:
        if str(ref.get("type", "")).upper() == "ADVISORY":
            return str(ref["url"])
    if refs:
        return str(refs[0]["url"])
    return f"https://osv.dev/vulnerability/{quote(str(vuln.get('id') or ''), safe='')}"


def _sorted_aliases(vuln: Dict[str, Any]) -> List[str]:
    aliases = [str(a) for a in (vuln.get("aliases") or []) if a]
    return sorted(set(aliases), key=lambda a: (0 if a.startswith("CVE-") else 1, a))


# --- OSV client -------------------------------------------------------------------


class OsvClient:
    def __init__(self, client: httpx.Client, base_url: Optional[str] = None):
        self.client = client
        self.base_url = (base_url or settings.sbom_osv_api_url).rstrip("/")

    def query_batch(self, queries: Sequence[Dict[str, Any]]) -> List[List[str]]:
        """Vuln ids per query (same order). Raises OsvUnavailableError on failure."""
        results: List[List[str]] = [[] for _ in queries]
        pending: List[Tuple[int, Dict[str, Any]]] = list(enumerate(queries))
        rounds = 0
        while pending and rounds < OSV_MAX_PAGE_ROUNDS:
            rounds += 1
            next_pending: List[Tuple[int, Dict[str, Any]]] = []
            for start in range(0, len(pending), OSV_BATCH_SIZE):
                chunk = pending[start:start + OSV_BATCH_SIZE]
                try:
                    resp = self.client.post(
                        f"{self.base_url}/v1/querybatch", json={"queries": [q for _, q in chunk]}
                    )
                    resp.raise_for_status()
                    body = resp.json()
                except (httpx.HTTPError, ValueError) as e:
                    raise OsvUnavailableError(
                        f"Could not query OSV.dev at {self.base_url} ({type(e).__name__}: {e}). "
                        "Vulnerability matching needs outbound HTTPS access to the OSV API "
                        "(air-gapped installs: set SBOM_OSV_API_URL to a reachable mirror)."
                    ) from e
                batch_results = body.get("results") or []
                for (idx, query), result in zip(chunk, batch_results):
                    result = result or {}
                    for v in result.get("vulns") or []:
                        vid = v.get("id") if isinstance(v, dict) else None
                        if vid and vid not in results[idx]:
                            results[idx].append(str(vid))
                    token = result.get("next_page_token")
                    if token:
                        next_pending.append((idx, {**{k: v for k, v in query.items() if k != "page_token"}, "page_token": token}))
            pending = next_pending
        return results

    def get_vuln(self, vuln_id: str) -> Dict[str, Any]:
        cached = _cache_get(_vuln_cache, vuln_id, VULN_CACHE_TTL_SEC)
        if cached is not None:
            return dict(cached)
        resp = self.client.get(f"{self.base_url}/v1/vulns/{quote(vuln_id, safe='')}")
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("unexpected OSV vuln payload")
        _cache_put(_vuln_cache, vuln_id, data)
        return dict(data)

    def query_version(self, name: str, ecosystem: str, version: str) -> List[Dict[str, Any]]:
        """Vulns (``id`` + ``aliases``) affecting exactly this package version."""
        key = ("osv-query", ecosystem, name, version)
        cached = _cache_get(_lookup_cache, key, LOOKUP_CACHE_TTL_SEC)
        if cached is not None:
            return list(cached)
        out: List[Dict[str, Any]] = []
        payload: Dict[str, Any] = {"package": {"name": name, "ecosystem": ecosystem}, "version": version}
        for _ in range(OSV_MAX_PAGE_ROUNDS):
            resp = self.client.post(f"{self.base_url}/v1/query", json=payload)
            resp.raise_for_status()
            body = resp.json() or {}
            for v in body.get("vulns") or []:
                if isinstance(v, dict) and v.get("id"):
                    out.append({"id": str(v["id"]), "aliases": [str(a) for a in (v.get("aliases") or [])]})
            token = body.get("next_page_token")
            if not token:
                break
            payload = {**payload, "page_token": token}
        _cache_put(_lookup_cache, key, out)
        return list(out)


# --- fixed-version extraction ---------------------------------------------------------


def _norm_name(name: str, ecosystem: str) -> str:
    if ecosystem == "PyPI":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower() if ecosystem in ("npm", "crates.io") else name


def _affected_entries(vuln: Dict[str, Any], package: str, ecosystem: str) -> List[Dict[str, Any]]:
    entries = [a for a in (vuln.get("affected") or []) if isinstance(a, dict)]
    want = _norm_name(package, ecosystem)
    matched = []
    for entry in entries:
        pkg = entry.get("package") or {}
        eco = str(pkg.get("ecosystem") or "").split(":", 1)[0]
        if eco.lower() == ecosystem.lower() and _norm_name(str(pkg.get("name") or ""), ecosystem) == want:
            matched.append(entry)
    return matched or entries


def required_fix_version(vuln: Dict[str, Any], package: str, ecosystem: str, installed: str) -> Optional[str]:
    """Smallest ``fixed`` event (ECOSYSTEM/SEMVER ranges) greater than installed, or None."""
    fixed: List[str] = []
    for entry in _affected_entries(vuln, package, ecosystem):
        for rng in entry.get("ranges") or []:
            if not isinstance(rng, dict) or str(rng.get("type", "")).upper() not in ("ECOSYSTEM", "SEMVER"):
                continue
            for event in rng.get("events") or []:
                value = event.get("fixed") if isinstance(event, dict) else None
                if value and compare_versions(str(value), installed, ecosystem) > 0:
                    fixed.append(str(value))
    if not fixed:
        return None
    return min(fixed, key=version_sort_key(ecosystem))


# --- registry lookups -----------------------------------------------------------------

_GO_MODULE_RE = re.compile(r"^[A-Za-z0-9.\-_~/]+$")


def _go_escape(module: str) -> str:
    """Go module proxy case-encoding: uppercase letters become '!' + lowercase."""
    return "".join(f"!{ch.lower()}" if ch.isupper() else ch for ch in module)


def _registry_label(ecosystem: str) -> str:
    return {"PyPI": "PyPI", "npm": "npm", "Go": "the Go module proxy", "crates.io": "crates.io"}.get(
        ecosystem, ecosystem
    )


def list_published_versions(client: httpx.Client, ecosystem: str, name: str) -> List[str]:
    """Stable, non-yanked/deprecated published versions (unsorted).

    Raises UnsupportedEcosystemError, PackageNotFoundError, or httpx.HTTPError.
    """
    key = ("versions", ecosystem, name)
    cached = _cache_get(_lookup_cache, key, LOOKUP_CACHE_TTL_SEC)
    if cached is not None:
        return list(cached)
    versions: List[str]
    if ecosystem == "PyPI":
        resp = client.get(f"{settings.sbom_pypi_url.rstrip('/')}/pypi/{quote(name, safe='')}/json")
        if resp.status_code == 404:
            raise PackageNotFoundError(name)
        resp.raise_for_status()
        releases = (resp.json() or {}).get("releases") or {}
        versions = []
        for ver, files in releases.items():
            files = files or []
            if files and all(bool(f.get("yanked")) for f in files if isinstance(f, dict)):
                continue
            if not files:
                continue
            versions.append(str(ver))
    elif ecosystem == "npm":
        # Scoped packages: "@scope/name" -> "@scope%2Fname".
        resp = client.get(
            f"{settings.sbom_npm_registry_url.rstrip('/')}/{quote(name, safe='@')}",
            headers={"Accept": "application/vnd.npm.install-v1+json"},
        )
        if resp.status_code == 404:
            raise PackageNotFoundError(name)
        resp.raise_for_status()
        meta = (resp.json() or {}).get("versions") or {}
        versions = [str(v) for v, info in meta.items() if not (isinstance(info, dict) and info.get("deprecated"))]
    elif ecosystem == "Go":
        if not _GO_MODULE_RE.match(name) or any(seg in ("", ".", "..") for seg in name.split("/")):
            raise UnsupportedEcosystemError("Go module path not supported")
        if name == "stdlib" or "/" not in name:
            raise UnsupportedEcosystemError("Go standard library — upgrade the Go toolchain")
        escaped = quote(_go_escape(name), safe="/!")
        resp = client.get(f"{settings.sbom_go_proxy_url.rstrip('/')}/{escaped}/@v/list")
        if resp.status_code in (404, 410):
            raise PackageNotFoundError(name)
        resp.raise_for_status()
        versions = [line.strip() for line in resp.text.splitlines() if line.strip()]
    elif ecosystem == "crates.io":
        resp = client.get(f"https://crates.io/api/v1/crates/{quote(name, safe='')}")
        if resp.status_code == 404:
            raise PackageNotFoundError(name)
        resp.raise_for_status()
        versions = [
            str(v.get("num"))
            for v in ((resp.json() or {}).get("versions") or [])
            if isinstance(v, dict) and v.get("num") and not v.get("yanked")
        ]
    else:
        raise UnsupportedEcosystemError(f"Registry lookup not supported for {ecosystem}")
    stable = [v for v in versions if not is_prerelease(v, ecosystem)]
    _cache_put(_lookup_cache, key, stable)
    return list(stable)


# --- fix recommendation --------------------------------------------------------------


def _base_fix(required: Optional[str], installed: str, ecosystem: str) -> Dict[str, Any]:
    return {
        "fix_available": required is not None,
        "required_version": required,
        "recommended_version": required,
        "verified": False,
        "latest_version": None,
        "latest_clean": None,
        "same_major": same_major(required, installed, ecosystem),
        "verification_note": None if required is not None else NO_FIX_NOTE,
    }


def _ids_of(v: Dict[str, Any]) -> set:
    return {str(v.get("id"))} | {str(a) for a in (v.get("aliases") or [])}


def recommend_fix(
    client: httpx.Client,
    osv: OsvClient,
    *,
    ecosystem: str,
    package: str,
    installed: str,
    required: Optional[str],
    is_os_package: bool,
    unfixed_ids: Optional[set] = None,
) -> Dict[str, Any]:
    """Group-level fix (covers every fixable vuln of this package@installed)."""
    fix = _base_fix(required, installed, ecosystem)
    if required is None:
        return fix
    if is_os_package or ecosystem in OS_ECOSYSTEMS:
        fix["verification_note"] = DISTRO_NOTE
        return fix
    if ecosystem not in REGISTRY_ECOSYSTEMS:
        fix["verification_note"] = f"Registry lookup not supported for {ecosystem}"
        return fix

    label = _registry_label(ecosystem)
    try:
        published = list_published_versions(client, ecosystem, package)
    except UnsupportedEcosystemError as e:
        fix["verification_note"] = str(e) or f"Registry lookup not supported for {ecosystem}"
        return fix
    except PackageNotFoundError:
        fix["verification_note"] = f"{package} was not found on {label}; could not verify"
        return fix
    except (httpx.HTTPError, ValueError) as e:
        fix["verification_note"] = f"Could not reach {label} to verify ({type(e).__name__})"
        return fix

    key = version_sort_key(ecosystem)
    stable = sorted(set(published), key=key)
    latest = stable[-1] if stable else None
    fix["latest_version"] = latest
    candidates = [v for v in stable if compare_versions(v, required, ecosystem) >= 0]
    if not candidates:
        fix["verification_note"] = f"No stable release >= {required} is published on {label}"
        return fix

    inst_major = major_of(installed, ecosystem)
    preferred = [c for c in candidates if major_of(c, ecosystem) == inst_major]
    others = [c for c in candidates if major_of(c, ecosystem) != inst_major]
    ordered = preferred + others
    ignore = unfixed_ids or set()

    def remaining_vulns(version: str) -> List[Dict[str, Any]]:
        vulns = osv.query_version(package, ecosystem, version)
        return [v for v in vulns if not (_ids_of(v) & ignore)]

    verified_version: Optional[str] = None
    network_note: Optional[str] = None
    tried = 0
    for cand in ordered[:MAX_VERIFY_CANDIDATES]:
        tried += 1
        try:
            if not remaining_vulns(cand):
                verified_version = cand
                break
        except (httpx.HTTPError, ValueError) as e:
            network_note = f"Could not verify against OSV.dev ({type(e).__name__})"
            break

    if verified_version:
        fix["recommended_version"] = verified_version
        fix["verified"] = True
        fix["verification_note"] = (
            f"Clean apart from {len(ignore)} vulnerability(ies) with no published fix" if ignore else None
        )
    else:
        fix["recommended_version"] = ordered[0]
        fix["verification_note"] = network_note or (
            f"None of the first {tried} published version(s) >= {required} is free of known vulnerabilities"
        )
    fix["same_major"] = same_major(fix["recommended_version"], installed, ecosystem)

    if latest:
        if verified_version and latest == verified_version:
            fix["latest_clean"] = True
        else:
            try:
                fix["latest_clean"] = not remaining_vulns(latest)
            except (httpx.HTTPError, ValueError):
                fix["latest_clean"] = None
    return fix


# --- analysis ---------------------------------------------------------------------------


def _osv_query_for(purl: Purl, version: str) -> Dict[str, Any]:
    """Language packages: purl (qualifiers stripped). Debian/Alpine with a distro
    qualifier: name + release-qualified ecosystem so the right advisories match."""
    distro = purl.qualifiers.get("distro", "")
    eco = purl.ecosystem
    if eco == "Debian" and distro:
        m = re.search(r"(\d+)", distro)
        if m:
            return {"package": {"name": purl.name, "ecosystem": f"Debian:{m.group(1)}"}, "version": version}
    if eco == "Alpine" and distro:
        m = re.search(r"(\d+)\.(\d+)", distro)
        if m:
            return {
                "package": {"name": purl.name, "ecosystem": f"Alpine:v{m.group(1)}.{m.group(2)}"},
                "version": version,
            }
    return {"package": {"purl": purl.without_qualifiers()}}


def _dedupe_aliases(vulns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """GHSA-x and PYSEC-y describing the same CVE for one package -> keep one (GHSA first)."""
    ordered = sorted(vulns, key=lambda v: (0 if str(v.get("id", "")).startswith("GHSA-") else 1, str(v.get("id"))))
    kept: List[Dict[str, Any]] = []
    seen: set = set()
    for v in ordered:
        ids = _ids_of(v)
        if str(v.get("id")) in seen:
            continue
        kept.append(v)
        seen |= ids
    return kept


def analyze_components(
    components: Sequence[Dict[str, Any]],
    client: Optional[httpx.Client] = None,
    osv_base_url: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return Finding dicts for a normalized component list (see sbom_service).

    Raises OsvUnavailableError if the OSV batch query itself fails.
    """
    own_client = client is None
    http = client or make_client()
    try:
        osv = OsvClient(http, osv_base_url)
        groups: Dict[Tuple[str, str, str], Tuple[Purl, Dict[str, Any]]] = {}
        for comp in components:
            purl = parse_purl(comp.get("purl"))
            if purl is None or not purl.version:
                continue
            key = (purl.ecosystem, purl.package_name, purl.version)
            if key not in groups:
                groups[key] = (purl, _osv_query_for(purl, purl.version))
        if not groups:
            return []

        keys = list(groups.keys())
        id_lists = osv.query_batch([groups[k][1] for k in keys])
        unique_ids = sorted({vid for ids in id_lists for vid in ids})
        details = _fetch_details(osv, unique_ids)

        findings: List[Dict[str, Any]] = []
        for key, ids in zip(keys, id_lists):
            if not ids:
                continue
            ecosystem, package, installed = key
            purl = groups[key][0]
            vulns = _dedupe_aliases([details[i] for i in ids if i in details])
            per_vuln_fixed: Dict[str, Optional[str]] = {
                str(v["id"]): required_fix_version(v, package, ecosystem, installed) for v in vulns
            }
            fixed_values = [f for f in per_vuln_fixed.values() if f]
            required = max(fixed_values, key=version_sort_key(ecosystem)) if fixed_values else None
            unfixed_ids: set = set()
            for v in vulns:
                if per_vuln_fixed[str(v["id"])] is None:
                    unfixed_ids |= _ids_of(v)
            group_fix = recommend_fix(
                http,
                osv,
                ecosystem=ecosystem,
                package=package,
                installed=installed,
                required=required,
                is_os_package=purl.is_os_package,
                unfixed_ids=unfixed_ids,
            )
            for v in vulns:
                vid = str(v["id"])
                fix = dict(group_fix) if per_vuln_fixed[vid] else _base_fix(None, installed, ecosystem)
                findings.append(
                    {
                        "id": vid,
                        "aliases": _sorted_aliases(v),
                        "severity": derive_severity(v),
                        "summary": v.get("summary") or (str(v.get("details") or "")[:300] or None),
                        "url": advisory_url(v),
                        "ecosystem": ecosystem,
                        "package": package,
                        "installed_version": installed,
                        "fix": fix,
                    }
                )
        return findings
    finally:
        if own_client:
            http.close()


def _fetch_details(osv: OsvClient, ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    def one(vid: str) -> Tuple[str, Dict[str, Any]]:
        try:
            return vid, osv.get_vuln(vid)
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("OSV detail fetch failed for %s: %s", vid, type(e).__name__)
            return vid, {"id": vid}

    if not ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(ids))) as pool:
        return dict(pool.map(one, ids))
