"""SBOM Security Center: parsing, purl/ecosystem mapping, version ordering,
severity derivation, and verified fix recommendations (OSV/PyPI mocked with
httpx.MockTransport -- no network)."""
import json
from typing import Any, Callable, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from app import models
from app.main import app as fastapi_app
from app.services import auth_service, sbom_service, sbom_sources, sbom_vuln_service
from app.services.sbom_vuln_service import (
    DISTRO_NOTE,
    OsvClient,
    OsvUnavailableError,
    analyze_components,
    compare_versions,
    cvss3_base_score,
    derive_severity,
    recommend_fix,
    required_fix_version,
)

OSV = "https://osv.test"
PYPI = "https://pypi.test"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    sbom_vuln_service.clear_caches()
    monkeypatch.setattr(sbom_vuln_service.settings, "sbom_osv_api_url", OSV)
    monkeypatch.setattr(sbom_vuln_service.settings, "sbom_pypi_url", PYPI)
    yield
    sbom_vuln_service.clear_caches()


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- parsing -----------------------------------------------------------------------

CYCLONEDX = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.5",
    "metadata": {"component": {"type": "container", "name": "weaverai-registry.local/apps/demo"}},
    "components": [
        {"type": "operating-system", "name": "debian", "version": "12.5"},
        {"type": "application", "name": "requirements.txt"},
        {
            "type": "library",
            "name": "Requests",
            "version": "2.25.0",
            "purl": "pkg:pypi/requests@2.25.0",
            "licenses": [{"license": {"id": "Apache-2.0"}}],
            "components": [
                {"type": "library", "name": "core", "group": "@angular", "version": "16.0.0",
                 "purl": "pkg:npm/%40angular/core@16.0.0", "licenses": [{"expression": "MIT"}]},
            ],
        },
        {"type": "library", "name": "openssl", "version": "3.0.11-1~deb12u2",
         "purl": "pkg:deb/debian/openssl@3.0.11-1~deb12u2?arch=amd64&distro=debian-12.5"},
        # duplicate of requests (same purl) -> deduped
        {"type": "library", "name": "requests", "version": "2.25.0", "purl": "pkg:pypi/requests@2.25.0"},
    ],
}

SPDX = {
    "spdxVersion": "SPDX-2.3",
    "SPDXID": "SPDXRef-DOCUMENT",
    "documentDescribes": ["SPDXRef-root"],
    "packages": [
        {"SPDXID": "SPDXRef-root", "name": "my-product", "versionInfo": "1.0"},
        {
            "SPDXID": "SPDXRef-a", "name": "lodash", "versionInfo": "4.17.20",
            "licenseConcluded": "MIT", "licenseDeclared": "NOASSERTION",
            "externalRefs": [{"referenceCategory": "PACKAGE-MANAGER", "referenceType": "purl",
                              "referenceLocator": "pkg:npm/lodash@4.17.20"}],
        },
        {
            "SPDXID": "SPDXRef-b", "name": "github.com/gin-gonic/gin", "versionInfo": "v1.9.0",
            "externalRefs": [{"referenceCategory": "PACKAGE_MANAGER", "referenceType": "purl",
                              "referenceLocator": "pkg:golang/github.com/gin-gonic/gin@v1.9.0"}],
        },
        {"SPDXID": "SPDXRef-c", "name": "no-purl-lib", "versionInfo": "0.1"},
    ],
}


def test_parse_cyclonedx_normalizes_and_dedupes():
    fmt, comps = sbom_service.parse_sbom(CYCLONEDX)
    assert fmt == "cyclonedx"
    by_name = {c["name"]: c for c in comps}
    assert set(by_name) == {"requests", "@angular/core", "openssl"}
    assert by_name["requests"]["ecosystem"] == "PyPI"
    assert by_name["requests"]["licenses"] == ["Apache-2.0"]
    assert by_name["@angular/core"]["ecosystem"] == "npm"
    assert by_name["@angular/core"]["licenses"] == ["MIT"]
    assert by_name["openssl"]["ecosystem"] == "Debian"
    assert by_name["openssl"]["version"] == "3.0.11-1~deb12u2"


def test_parse_spdx_reads_purls_and_skips_described_root():
    fmt, comps = sbom_service.parse_sbom(SPDX)
    assert fmt == "spdx"
    by_name = {c["name"]: c for c in comps}
    assert "my-product" not in by_name
    assert by_name["lodash"]["ecosystem"] == "npm"
    assert by_name["lodash"]["licenses"] == ["MIT"]
    assert by_name["github.com/gin-gonic/gin"]["ecosystem"] == "Go"
    assert by_name["no-purl-lib"]["ecosystem"] == "unknown"
    assert by_name["no-purl-lib"]["version"] == "0.1"


def test_parse_rejects_unknown_format_and_bad_json():
    with pytest.raises(sbom_service.SbomParseError):
        sbom_service.parse_sbom({"hello": "world"})
    with pytest.raises(sbom_service.SbomParseError):
        sbom_service.load_sbom_bytes(b"{not json")
    with pytest.raises(sbom_service.SbomParseError):
        sbom_service.load_sbom_bytes(b" " * (sbom_service.MAX_UPLOAD_BYTES + 1))


@pytest.mark.parametrize(
    "purl,ecosystem,name,version",
    [
        ("pkg:pypi/Django@4.2.1", "PyPI", "django", "4.2.1"),
        ("pkg:npm/%40babel/core@7.22.0", "npm", "@babel/core", "7.22.0"),
        ("pkg:npm/left-pad@1.3.0", "npm", "left-pad", "1.3.0"),
        ("pkg:golang/golang.org/x/net@v0.17.0", "Go", "golang.org/x/net", "v0.17.0"),
        ("pkg:cargo/serde@1.0.188", "crates.io", "serde", "1.0.188"),
        ("pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1", "Maven", "org.apache.logging.log4j:log4j-core", "2.14.1"),
        ("pkg:deb/ubuntu/libc6@2.35-0ubuntu3?distro=ubuntu-22.04", "Ubuntu", "libc6", "2.35-0ubuntu3"),
        ("pkg:apk/alpine/musl@1.2.4-r1?distro=3.18.4", "Alpine", "musl", "1.2.4-r1"),
        ("pkg:rpm/redhat/openssl@1:3.0.7-24.el9", "Red Hat", "openssl", "1:3.0.7-24.el9"),
        ("pkg:gem/rails@7.0.0", "RubyGems", "rails", "7.0.0"),
        ("pkg:weird/thing@1", "weird", "thing", "1"),
    ],
)
def test_purl_to_ecosystem(purl, ecosystem, name, version):
    parsed = sbom_service.parse_purl(purl)
    assert parsed is not None
    assert parsed.ecosystem == ecosystem
    assert parsed.package_name == name
    assert parsed.version == version


def test_purl_invalid_and_qualifier_strip():
    assert sbom_service.parse_purl("not-a-purl") is None
    assert sbom_service.parse_purl("pkg:pypi") is None
    p = sbom_service.parse_purl("pkg:deb/debian/openssl@3.0.11?arch=amd64&distro=debian-12")
    assert p is not None and p.qualifiers["distro"] == "debian-12" and p.is_os_package
    assert p.without_qualifiers() == "pkg:deb/debian/openssl@3.0.11"


# --- version ordering ----------------------------------------------------------------


@pytest.mark.parametrize(
    "a,b,eco,expected",
    [
        ("1.10.0", "1.9.0", "PyPI", 1),
        ("2.0.0rc1", "2.0.0", "PyPI", -1),
        ("1.0.post1", "1.0", "PyPI", 1),
        ("1.0", "1.0.0", "PyPI", 0),
        ("v1.2.10", "v1.2.9", "Go", 1),
        ("1.0.0-alpha", "1.0.0", "npm", -1),
        ("1.0.0-alpha.1", "1.0.0-beta", "npm", -1),
        ("1.0.0-rc.10", "1.0.0-rc.9", "npm", 1),
        ("1.2.3+build5", "1.2.3", "npm", 0),
        ("2.0", "10.0", "crates.io", -1),
        ("1:1.0-1", "2.0-1", "Debian", 1),
        ("3.0.11-1~deb12u2", "3.0.11-1", "Debian", -1),
    ],
)
def test_compare_versions(a, b, eco, expected):
    assert compare_versions(a, b, eco) == expected
    assert compare_versions(b, a, eco) == -expected


def test_prerelease_and_major_helpers():
    assert sbom_vuln_service.is_prerelease("3.0.0rc1", "PyPI")
    assert not sbom_vuln_service.is_prerelease("3.0.0", "PyPI")
    assert sbom_vuln_service.is_prerelease("v0.0.0-20230101-abcdef", "Go")
    assert sbom_vuln_service.major_of("v2.3.4", "Go") == 2
    assert sbom_vuln_service.same_major("2.31.0", "2.25.0", "PyPI")
    assert not sbom_vuln_service.same_major("3.0.0", "2.25.0", "PyPI")


# --- severity -------------------------------------------------------------------------


def test_cvss3_base_scores():
    assert cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:U/C:H/I:N/A:N") == 6.5
    assert cvss3_base_score("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H") == 10.0
    assert cvss3_base_score("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N") == 1.8
    assert cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N") == 0.0
    assert cvss3_base_score("CVSS:2.0/AV:N") is None
    assert cvss3_base_score("CVSS:3.1/AV:X/AC:L") is None


def test_derive_severity():
    assert derive_severity({"database_specific": {"severity": "MODERATE"}}) == "MEDIUM"
    assert derive_severity({"database_specific": {"severity": "CRITICAL"}}) == "CRITICAL"
    # GHSA label wins over the vector
    assert derive_severity({
        "database_specific": {"severity": "LOW"},
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
    }) == "LOW"
    assert derive_severity({
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}]
    }) == "CRITICAL"
    assert derive_severity({
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:U/C:H/I:N/A:N"}]
    }) == "MEDIUM"
    assert derive_severity({"id": "X"}) == "UNKNOWN"


# --- fix recommendation ------------------------------------------------------------------


def _vuln(vid: str, package: str, fixed: List[str], ecosystem: str = "PyPI", **extra: Any) -> Dict[str, Any]:
    events: List[Dict[str, str]] = [{"introduced": "0"}] + [{"fixed": f} for f in fixed]
    return {
        "id": vid,
        "summary": f"{vid} summary",
        "aliases": extra.pop("aliases", []),
        "affected": [{"package": {"ecosystem": ecosystem, "name": package},
                      "ranges": [{"type": "ECOSYSTEM", "events": events}]}],
        "references": [{"type": "WEB", "url": "https://example.test/web"},
                       {"type": "ADVISORY", "url": f"https://example.test/{vid}"}],
        **extra,
    }


def _pypi_releases(*versions: str, yanked: tuple = ()) -> Dict[str, Any]:
    return {"releases": {v: [{"filename": f"x-{v}.tar.gz", "yanked": v in yanked}] for v in versions}}


def _handler(
    *,
    pypi: Dict[str, Any],
    osv_query: Dict[str, List[Dict[str, Any]]],
    calls: List[str],
) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(f"{PYPI}/pypi/"):
            calls.append(f"pypi:{request.url.path}")
            return httpx.Response(200, json=pypi)
        if url == f"{OSV}/v1/query":
            body = json.loads(request.content)
            calls.append(f"osv:{body['version']}")
            return httpx.Response(200, json={"vulns": osv_query.get(body["version"], [])})
        return httpx.Response(404)

    return handle


def test_required_fix_version_picks_smallest_fixed_above_installed():
    v = _vuln("GHSA-1", "requests", ["2.20.0", "2.31.0", "2.32.0"])
    assert required_fix_version(v, "requests", "PyPI", "2.25.0") == "2.31.0"
    assert required_fix_version(v, "requests", "PyPI", "2.40.0") is None


def test_recommend_fix_verified_clean_candidate():
    calls: List[str] = []
    http = _client(_handler(
        pypi=_pypi_releases("2.25.0", "2.30.0", "2.31.0", "2.32.0", "3.0.0rc1", "2.31.5", yanked=("2.31.5",)),
        osv_query={},
        calls=calls,
    ))
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="PyPI", package="requests",
                        installed="2.25.0", required="2.31.0", is_os_package=False)
    assert fix["fix_available"] is True
    assert fix["recommended_version"] == "2.31.0"
    assert fix["verified"] is True
    assert fix["latest_version"] == "2.32.0"  # rc and yanked excluded
    assert fix["latest_clean"] is True
    assert fix["same_major"] is True
    assert "osv:2.31.0" in calls


def test_recommend_fix_steps_past_still_vulnerable_candidate():
    calls: List[str] = []
    http = _client(_handler(
        pypi=_pypi_releases("2.25.0", "2.31.0", "2.32.0", "3.1.0"),
        osv_query={"2.31.0": [{"id": "GHSA-later", "aliases": ["CVE-2024-1"]}]},
        calls=calls,
    ))
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="PyPI", package="requests",
                        installed="2.25.0", required="2.31.0", is_os_package=False)
    assert fix["recommended_version"] == "2.32.0"
    assert fix["verified"] is True
    assert fix["same_major"] is True  # same major preferred over 3.1.0
    assert fix["latest_version"] == "3.1.0"
    assert calls.index("osv:2.31.0") < calls.index("osv:2.32.0")


def test_recommend_fix_ignores_vulns_without_any_fix():
    http = _client(_handler(
        pypi=_pypi_releases("2.31.0"),
        osv_query={"2.31.0": [{"id": "GHSA-nofix", "aliases": []}]},
        calls=[],
    ))
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="PyPI", package="requests",
                        installed="2.25.0", required="2.31.0", is_os_package=False,
                        unfixed_ids={"GHSA-nofix"})
    assert fix["verified"] is True
    assert "no published fix" in (fix["verification_note"] or "")


def test_recommend_fix_os_package_is_unverified():
    def boom(request: httpx.Request) -> httpx.Response:  # must not be called
        raise AssertionError(f"unexpected request {request.url}")

    http = _client(boom)
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="Debian", package="openssl",
                        installed="3.0.11-1~deb12u2", required="3.0.13-1~deb12u1", is_os_package=True)
    assert fix["fix_available"] is True
    assert fix["recommended_version"] == "3.0.13-1~deb12u1"
    assert fix["verified"] is False
    assert fix["verification_note"] == DISTRO_NOTE


def test_recommend_fix_unsupported_ecosystem():
    http = _client(lambda r: httpx.Response(500))
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="Maven", package="g:a",
                        installed="1.0", required="1.1", is_os_package=False)
    assert fix["verified"] is False
    assert fix["verification_note"] == "Registry lookup not supported for Maven"


def test_recommend_fix_network_error_is_unverified_with_note():
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    http = _client(offline)
    fix = recommend_fix(http, OsvClient(http, OSV), ecosystem="PyPI", package="requests",
                        installed="2.25.0", required="2.31.0", is_os_package=False)
    assert fix["fix_available"] is True
    assert fix["recommended_version"] == "2.31.0"
    assert fix["verified"] is False
    assert "Could not reach PyPI" in fix["verification_note"]


def test_npm_scoped_name_is_url_quoted():
    seen: List[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json={"versions": {"7.23.0": {}, "7.24.0": {"deprecated": "x"}}})

    versions = sbom_vuln_service.list_published_versions(_client(handle), "npm", "@babel/core")
    assert seen == ["/@babel%2Fcore"]
    assert versions == ["7.23.0"]


# --- end-to-end analysis -------------------------------------------------------------------


def _analysis_handler(osv_query: Dict[str, List[Dict[str, Any]]]) -> Callable[[httpx.Request], httpx.Response]:
    vulns = {
        "GHSA-aaaa": _vuln("GHSA-aaaa", "requests", ["2.31.0"], aliases=["CVE-2023-32681", "PYSEC-1"],
                           database_specific={"severity": "MODERATE"}),
        "PYSEC-1": _vuln("PYSEC-1", "requests", ["2.31.0"], aliases=["CVE-2023-32681", "GHSA-aaaa"]),
        "DEBIAN-CVE-2024-0001": _vuln("DEBIAN-CVE-2024-0001", "openssl", ["3.0.13-1~deb12u1"],
                                      ecosystem="Debian:12",
                                      severity=[{"type": "CVSS_V3",
                                                 "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}]),
    }

    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{OSV}/v1/querybatch":
            queries = json.loads(request.content)["queries"]
            results = []
            for q in queries:
                pkg = q["package"]
                if pkg.get("purl", "").startswith("pkg:pypi/requests@2.25.0"):
                    results.append({"vulns": [{"id": "GHSA-aaaa"}, {"id": "PYSEC-1"}]})
                elif pkg.get("name") == "openssl" and pkg.get("ecosystem") == "Debian:12":
                    results.append({"vulns": [{"id": "DEBIAN-CVE-2024-0001"}]})
                else:
                    results.append({})
            return httpx.Response(200, json={"results": results})
        if url.startswith(f"{OSV}/v1/vulns/"):
            vid = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=vulns[vid])
        if url == f"{OSV}/v1/query":
            body = json.loads(request.content)
            return httpx.Response(200, json={"vulns": osv_query.get(body["version"], [])})
        if url.startswith(f"{PYPI}/pypi/requests/json"):
            return httpx.Response(200, json=_pypi_releases("2.25.0", "2.31.0", "2.32.3"))
        return httpx.Response(404)

    return handle


def test_analyze_components_end_to_end():
    _, comps = sbom_service.parse_sbom(CYCLONEDX)
    findings = analyze_components(comps, client=_client(_analysis_handler({})))
    by_id = {f["id"]: f for f in findings}
    # GHSA and PYSEC alias each other -> one finding (GHSA kept)
    assert set(by_id) == {"GHSA-aaaa", "DEBIAN-CVE-2024-0001"}
    ghsa = by_id["GHSA-aaaa"]
    assert ghsa["severity"] == "MEDIUM"
    assert ghsa["aliases"][0] == "CVE-2023-32681"
    assert ghsa["url"] == "https://example.test/GHSA-aaaa"
    assert ghsa["installed_version"] == "2.25.0"
    assert ghsa["fix"]["recommended_version"] == "2.31.0"
    assert ghsa["fix"]["verified"] is True
    deb = by_id["DEBIAN-CVE-2024-0001"]
    assert deb["severity"] == "CRITICAL"
    assert deb["fix"]["verified"] is False
    assert deb["fix"]["recommended_version"] == "3.0.13-1~deb12u1"

    counts = sbom_service.severity_counts(findings)
    assert counts == {"critical": 1, "high": 0, "medium": 1, "low": 0, "unknown": 0}


def test_analyze_components_osv_unreachable_raises():
    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure", request=request)

    _, comps = sbom_service.parse_sbom(CYCLONEDX)
    with pytest.raises(OsvUnavailableError) as exc:
        analyze_components(comps, client=_client(offline))
    assert "OSV" in str(exc.value)


def test_osv_querybatch_follows_page_tokens():
    pages: List[Dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        pages.append(body)
        if "page_token" in body["queries"][0]:
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "B"}]}]})
        return httpx.Response(200, json={"results": [{"vulns": [{"id": "A"}], "next_page_token": "t1"}]})

    ids = OsvClient(_client(handle), OSV).query_batch([{"package": {"purl": "pkg:pypi/x@1"}}])
    assert ids == [["A", "B"]]
    assert pages[1]["queries"][0]["page_token"] == "t1"


# --- image refs + aggregation ---------------------------------------------------------------


@pytest.mark.parametrize(
    "ref,ok",
    [
        ("weaverai-registry.local/apps/todo:1.0.0", True),
        ("weaverai-registry.local:5000/a/b@sha256:" + "a" * 64, True),
        ("docker.io/library/nginx:1.25", True),
        ("nginx:latest", False),
        ("weaverai-registry.local/apps/todo:1.0;rm -rf /", False),
        ("--help/x:1", False),
        ("Weaverai-registry.local/apps/todo:1", False),
    ],
)
def test_validate_image_ref(ref, ok):
    assert sbom_sources.validate_image_ref(ref) is ok


def test_aggregate_vulnerabilities_merges_across_documents(db):
    finding = {
        "id": "GHSA-x", "aliases": ["CVE-1"], "severity": "HIGH", "summary": "s", "url": "u",
        "ecosystem": "PyPI", "package": "requests", "installed_version": "2.25.0",
        "fix": {"fix_available": True, "required_version": "2.31.0", "recommended_version": "2.31.0",
                "verified": True, "latest_version": "2.32.0", "latest_clean": True, "same_major": True,
                "verification_note": None},
    }
    newer = {**finding, "installed_version": "2.30.0",
             "fix": {**finding["fix"], "required_version": "2.32.0", "recommended_version": "2.32.0"}}
    low = {**finding, "id": "GHSA-low", "severity": "LOW"}
    a = models.SbomDocument(source="upload", product="a", version="1", findings_json=json.dumps([finding, low]))
    b = models.SbomDocument(source="upload", product="b", version="2", findings_json=json.dumps([newer]))
    db.add_all([a, b])
    db.commit()

    rows = sbom_service.aggregate_vulnerabilities([a, b])
    assert [r["id"] for r in rows] == ["GHSA-x", "GHSA-low"]  # severity desc
    top = rows[0]
    assert sorted(top["installed_versions"]) == ["2.25.0", "2.30.0"]
    assert {p["product"] for p in top["products"]} == {"a", "b"}
    assert top["fix"]["recommended_version"] == "2.32.0"  # covers every installed version
    assert [r["id"] for r in sbom_service.aggregate_vulnerabilities([a, b], severity="low")] == ["GHSA-low"]
    assert sbom_service.aggregate_vulnerabilities([a, b], product_id=b.id)[0]["products"] == [
        {"id": b.id, "product": "b", "version": "2"}
    ]
    assert sbom_service.aggregate_vulnerabilities([a, b], q="cve-1") != []
    assert sbom_service.aggregate_vulnerabilities([a, b], q="nomatch") == []


# --- routes -------------------------------------------------------------------------------


def _token_headers(db, role_name: str, username: str) -> Dict[str, str]:
    role = db.query(models.Role).filter(models.Role.name == role_name).first()
    if role is None:
        role = models.Role(name=role_name)
        db.add(role)
        db.commit()
        db.refresh(role)
    if role_name == "admin":
        user = db.query(models.User).filter(models.User.role_id == role.id).first()
    else:
        user = db.query(models.User).filter(models.User.username == username).first()
        if user is None:
            user = models.User(username=username, password_hash=auth_service.hash_password("x"), role_id=role.id)
            db.add(user)
            db.commit()
            db.refresh(user)
    token, _ = auth_service.create_access_token(db, user_id=user.id)
    return {"Authorization": f"Bearer {token}"}


def test_viewer_is_forbidden(db):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "viewer", "sbom-viewer-test")
    assert client.get("/api/sbom/documents", headers=headers).status_code == 403
    assert client.get("/api/sbom/summary", headers=headers).status_code == 403


def test_upload_analyze_detail_export_delete(db, monkeypatch):
    def fake_analyze(components, client=None, osv_base_url=None):
        return [{
            "id": "GHSA-up", "aliases": [], "severity": "CRITICAL", "summary": "x", "url": None,
            "ecosystem": "PyPI", "package": "requests", "installed_version": "2.25.0",
            "fix": {"fix_available": True, "required_version": "2.31.0", "recommended_version": "2.31.0",
                    "verified": True, "latest_version": "2.31.0", "latest_clean": True, "same_major": True,
                    "verification_note": None},
        }]

    monkeypatch.setattr(sbom_vuln_service, "analyze_components", fake_analyze)
    monkeypatch.setattr(sbom_sources, "submit_analysis", lambda doc_id: sbom_sources._run_analysis(doc_id))

    client = TestClient(fastapi_app)
    headers = _token_headers(db, "admin", "")
    resp = client.post(
        "/api/sbom/upload",
        headers=headers,
        files={"file": ("bom.json", json.dumps(CYCLONEDX), "application/json")},
        data={"product": "Demo App", "version": "1.0"},
    )
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    assert resp.json()["source"] == "upload"

    detail = client.get(f"/api/sbom/documents/{doc_id}", headers=headers).json()
    assert detail["status"] == "ready"
    assert detail["counts"]["critical"] == 1
    assert detail["fixable_count"] == 1
    assert len(detail["components"]) == 3
    assert detail["findings"][0]["fix"]["verified"] is True

    summary = client.get("/api/sbom/summary", headers=headers).json()
    assert summary["vulnerabilities"]["critical"] >= 1
    assert summary["verified_fixes"] >= 1

    rows = client.get("/api/sbom/vulnerabilities?severity=critical", headers=headers).json()
    assert any(r["id"] == "GHSA-up" for r in rows)

    export = client.get(f"/api/sbom/documents/{doc_id}/export", headers=headers)
    assert export.status_code == 200
    assert "Demo-App-sbom.json" in export.headers["content-disposition"]
    assert export.json()["bomFormat"] == "CycloneDX"

    bad = client.post(
        "/api/sbom/upload", headers=headers,
        files={"file": ("bom.json", b"{}", "application/json")}, data={"product": "x"},
    )
    assert bad.status_code == 400

    assert client.delete(f"/api/sbom/documents/{doc_id}", headers=headers).status_code == 204
    assert client.get(f"/api/sbom/documents/{doc_id}", headers=headers).status_code == 404


def test_registry_scan_rejects_invalid_refs(db):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "admin", "")
    resp = client.post("/api/sbom/registry/scan", headers=headers, json={"images": ["nginx;id"]})
    assert resp.status_code == 400


def test_cluster_import_conflict_without_trivy_operator(db):
    client = TestClient(fastapi_app)
    headers = _token_headers(db, "admin", "")
    resp = client.post("/api/sbom/cluster/import", headers=headers)
    assert resp.status_code == 409
    assert "trivy-operator" in resp.json()["detail"]


# --- upgrade to-do list (aggregate_fixes / GET /api/sbom/fixes) ---------------------------


def _fx(vid, severity, version, fixed=True, verified=True, rec="2.0.0", pkg="requests", eco="PyPI"):
    return {
        "id": vid, "aliases": [], "severity": severity, "summary": vid, "url": None,
        "ecosystem": eco, "package": pkg, "installed_version": version,
        "fix": {"fix_available": fixed, "required_version": rec if fixed else None,
                "recommended_version": rec if fixed else None, "verified": verified and fixed,
                "latest_version": rec, "latest_clean": True, "same_major": True,
                "verification_note": None},
    }


def _fix_doc(doc_id, product, findings):
    return models.SbomDocument(id=doc_id, source="upload", product=product, version="",
                               status="ready", findings_json=json.dumps(findings))


def test_aggregate_fixes_groups_per_package_and_sorts_worst_first():
    a = _fix_doc(1, "backend", [
        _fx("GHSA-1", "HIGH", "1.0.0"), _fx("GHSA-2", "LOW", "1.0.0"),
        _fx("GHSA-3", "CRITICAL", "0.9.0", pkg="pyjwt", rec="2.10.0"),
    ])
    b = _fix_doc(2, "worker", [_fx("GHSA-1", "HIGH", "1.0.0")])
    rows = sbom_service.aggregate_fixes([a, b])
    assert [r["package"] for r in rows] == ["pyjwt", "requests"]
    req = rows[1]
    assert req["issue_count"] == 2 and req["worst_severity"] == "HIGH"
    assert req["counts"]["high"] == 1 and req["counts"]["low"] == 1
    assert req["action"] == "upgrade" and req["fix"]["recommended_version"] == "2.0.0"
    assert [p["product"] for p in req["products"]] == ["backend", "worker"]
    assert [i["id"] for i in req["issues"]] == ["GHSA-1", "GHSA-2"]
    assert len(sbom_service.aggregate_fixes([a, b], product_id=2)) == 1


def test_aggregate_fixes_actions_and_unfixed_count():
    doc = _fix_doc(1, "p", [
        _fx("GHSA-a", "HIGH", "1.0.0", rec="1.5.0"),
        _fx("GHSA-b", "MEDIUM", "1.0.0", fixed=False),
        _fx("GHSA-c", "HIGH", "3.0.0", pkg="jose", fixed=False),
        _fx("GHSA-d", "LOW", "0.1.0", pkg="lodash", eco="npm", verified=False, rec="0.2.0"),
    ])
    by_pkg = {r["package"]: r for r in sbom_service.aggregate_fixes([doc])}
    assert by_pkg["requests"]["action"] == "upgrade"
    assert by_pkg["requests"]["fix"]["recommended_version"] == "1.5.0"  # unfixed vuln doesn't erase the fix
    assert by_pkg["requests"]["unfixed_count"] == 1
    assert by_pkg["jose"]["action"] == "no_fix"
    assert by_pkg["lodash"]["action"] == "upgrade_unverified"


def test_fixes_route(db):
    client = TestClient(fastapi_app)
    admin = _token_headers(db, "admin", "")
    doc = models.SbomDocument(source="upload", product="p", version="1", status="ready",
                              findings_json=json.dumps([_fx("GHSA-r", "HIGH", "1.0.0")]))
    db.add(doc)
    db.commit()
    rows = client.get("/api/sbom/fixes", headers=admin).json()
    assert rows[0]["package"] == "requests" and rows[0]["action"] == "upgrade"
    viewer = _token_headers(db, "viewer", "sbom-fixes-viewer")
    assert client.get("/api/sbom/fixes", headers=viewer).status_code == 403
