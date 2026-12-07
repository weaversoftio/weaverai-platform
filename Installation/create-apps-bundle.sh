#!/usr/bin/env bash
set -euo pipefail

# Pack Installation/apps into AppsBundle.tar.gz + manifest.json (staging in temp; only .tar.gz lands in dist).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_CATALOG="${SCRIPT_DIR}/apps"
OUTPUT_DIR="${SCRIPT_DIR}/dist"
BUNDLE_BASE_NAME="AppsBundle"
TIMESTAMP="$(date -u +%Y%m%d-%H%M)"
BUNDLE_NAME="${BUNDLE_BASE_NAME}-${TIMESTAMP}"
# Optional: only include selected paths (repeatable). Examples: ui-monitoring/coworker, gpu-operator
BUNDLE_ONLY_PATHS=()

usage() {
    cat <<'EOF'
Create WeaverAI AppsBundle (application charts, pipelines, image tars).

Writes only the archive to the output directory (no extracted bundle folder).

Usage:
  ./create-apps-bundle.sh [options]

Options:
  --output-dir <path>      Output directory for .tar.gz (default: Installation/dist)
  --bundle-name <name>     Base name for top-level folder inside archive and archive base (timestamp appended; default: AppsBundle)
  --source-catalog <path>  Source apps root (default: Installation/apps)
  --only <path>            Include only this catalog path (repeatable). Use category/component (e.g. ui-monitoring/coworker) or gpu-operator
  -h, --help               Show this help
EOF
}

log() { echo "[apps-bundle] $*"; }
die() { echo "[apps-bundle][ERROR] $*" >&2; exit 1; }

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --output-dir)
                OUTPUT_DIR="$2"
                shift 2
                ;;
            --bundle-name)
                BUNDLE_BASE_NAME="$2"
                BUNDLE_NAME="${BUNDLE_BASE_NAME}-${TIMESTAMP}"
                shift 2
                ;;
            --source-catalog)
                SOURCE_CATALOG="$2"
                shift 2
                ;;
            --only)
                BUNDLE_ONLY_PATHS+=("$2")
                shift 2
                ;;
            -h|--help)
                usage
                exit 0
                ;;
            *)
                die "Unknown argument: $1"
                ;;
        esac
    done
}

write_manifest_json() {
    local root="$1"
    local out="$2"
    local only_csv=""
    if [[ ${#BUNDLE_ONLY_PATHS[@]} -gt 0 ]]; then
        only_csv="$(IFS=,; echo "${BUNDLE_ONLY_PATHS[*]}")"
    fi
    export BUNDLE_ONLY_PATHS_CSV="${only_csv}"
    python3 <<PY
import json
import os
import sys
from pathlib import Path
from datetime import datetime, timezone

root = Path("${root}")
bundle_name = "${BUNDLE_NAME}"
only_raw = (os.environ.get("BUNDLE_ONLY_PATHS_CSV") or "").strip()
only_paths = [p.strip() for p in only_raw.split(",") if p.strip()] if only_raw else []

# Top-level dirs under the catalog root to skip here (gpu-operator is appended separately below).
BUNDLE_SKIP_TOP_LEVEL = frozenset({"gpu-operator"})

def discover_categories(catalog_root: Path):
    if not catalog_root.is_dir():
        return []
    names = []
    for p in sorted(catalog_root.iterdir(), key=lambda x: x.name):
        if (
            p.is_dir()
            and not p.name.startswith(".")
            and p.name not in BUNDLE_SKIP_TOP_LEVEL
        ):
            names.append(p.name)
    return names

categories = discover_categories(root)
components = []

def scan_component(category: str, comp_dir: Path) -> dict:
    name = comp_dir.name
    has_image_tar = (comp_dir / "image.tar").is_file()
    has_pipeline = (comp_dir / "pipeline.yaml").is_file()
    chart_files = sorted(p.name for p in comp_dir.glob("*.tgz"))
    yaml_files = sorted(
        p.relative_to(comp_dir).as_posix()
        for p in comp_dir.rglob("*")
        if p.is_file()
        and p.suffix.lower() in (".yaml", ".yml")
        and "/templates/" not in p.relative_to(comp_dir).as_posix()
    )
    return {
        "category": category,
        "name": name,
        "path": f"{category}/{name}",
        "has_image_tar": has_image_tar,
        "has_pipeline": has_pipeline,
        "chart_tgz_files": chart_files,
        "yaml_relative_paths": yaml_files[:200],
    }

def append_gpu_operator():
    go = root / "gpu-operator"
    if not go.is_dir():
        return
    tgz = sorted(p.name for p in go.glob("gpu-operator*.tgz"))
    components.append({
        "category": "gpu-operator",
        "name": "gpu-operator",
        "path": "gpu-operator",
        "has_image_tar": (go / "image.tar").is_file(),
        "has_pipeline": (go / "pipeline.yaml").is_file(),
        "chart_tgz_files": tgz,
        "yaml_relative_paths": sorted(
            p.relative_to(go).as_posix()
            for p in go.rglob("*")
            if p.is_file() and p.suffix.lower() in (".yaml", ".yml")
        )[:200],
    })

if only_paths:
    for rel in only_paths:
        if rel == "gpu-operator":
            append_gpu_operator()
            continue
        if "/" not in rel:
            raise SystemExit(
                f"Invalid --only path '{rel}': use category/component (e.g. ui-monitoring/coworker) or gpu-operator"
            )
        cat, name = rel.split("/", 1)
        comp_dir = root / cat / name
        if not comp_dir.is_dir():
            raise SystemExit(f"--only path not found: {rel} ({comp_dir})")
        components.append(scan_component(cat, comp_dir))
else:
    for cat in categories:
        base = root / cat
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                components.append(scan_component(cat, child))

    append_gpu_operator()

manifest = {
    "bundle_name": bundle_name,
    "schema_version": 1,
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "components": components,
}
Path("${out}").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
PY
}

main() {
    parse_args "$@"
    [[ -d "${SOURCE_CATALOG}" ]] || die "Source apps catalog not found: ${SOURCE_CATALOG}"

    mkdir -p "${OUTPUT_DIR}"

    local bundle_root archive_path
    # Stage beside the source catalog so `cp -al` (hardlinks) works — same filesystem required.
    # Hardlink staging avoids duplicating multi-GB image.tar files on disk (matters on small
    # build hosts); tar reads the real content and the manifest is written as a normal file.
    # Falls back to a full copy if hardlinking is unavailable (cross-fs).
    local _stage_parent="${SOURCE_CATALOG%/*}"
    [[ -d "${_stage_parent}" ]] || _stage_parent="$(dirname "${OUTPUT_DIR}")"
    _weaverai_apps_stage="$(mktemp -d "${_stage_parent}/.weaverai-apps-bundle-XXXXXX")"
    trap 'rm -rf "${_weaverai_apps_stage:-}"' EXIT

    local _cp="cp -al"
    if ! ( : > "${_weaverai_apps_stage}/.hltest" && ln "${_weaverai_apps_stage}/.hltest" "${_weaverai_apps_stage}/.hltest2" ) 2>/dev/null; then
        _cp="cp -a"; log "Hardlinks unavailable on stage fs; falling back to full copy"
    fi
    rm -f "${_weaverai_apps_stage}/.hltest" "${_weaverai_apps_stage}/.hltest2" 2>/dev/null || true

    bundle_root="${_weaverai_apps_stage}/${BUNDLE_NAME}"
    mkdir -p "${bundle_root}"

    if [[ ${#BUNDLE_ONLY_PATHS[@]} -gt 0 ]]; then
        log "Staging selected paths only: ${BUNDLE_ONLY_PATHS[*]}"
        for rel in "${BUNDLE_ONLY_PATHS[@]}"; do
            if [[ "${rel}" == "gpu-operator" ]]; then
                [[ -d "${SOURCE_CATALOG}/gpu-operator" ]] || die "Not found: ${SOURCE_CATALOG}/gpu-operator"
                ${_cp} "${SOURCE_CATALOG}/gpu-operator" "${bundle_root}/"
                continue
            fi
            [[ "${rel}" == */* ]] || die "--only must be category/component or gpu-operator, got: ${rel}"
            cat="${rel%%/*}"
            comp="${rel#*/}"
            src="${SOURCE_CATALOG}/${cat}/${comp}"
            [[ -d "${src}" ]] || die "Not found: ${src}"
            mkdir -p "${bundle_root}/${cat}"
            ${_cp} "${src}" "${bundle_root}/${cat}/"
        done
    else
        log "Staging ${SOURCE_CATALOG} -> bundle root (${_cp})"
        ${_cp} "${SOURCE_CATALOG}/." "${bundle_root}/"
    fi

    write_manifest_json "${bundle_root}" "${bundle_root}/manifest.json"

    archive_path="${OUTPUT_DIR}/${BUNDLE_NAME}.tar.gz"
    tar -czf "${archive_path}" -C "${_weaverai_apps_stage}" "${BUNDLE_NAME}"

    log "Apps bundle archive: ${archive_path}"
    log "Done."
}

main "$@"
