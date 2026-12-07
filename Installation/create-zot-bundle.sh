#!/usr/bin/env bash
set -euo pipefail

# Build a ZotBundle: a Zot registry whose images are already inside it.
#
# zot keeps images in storage.rootDirectory as plain OCI image layouts, so the whole storage
# tree can be built here (on a machine with skopeo and the image tars) and simply copied into
# place on the target. Installing from a ZotBundle therefore needs no docker on the target and
# performs no `docker load` / `tag` / `push` at all — which is the slowest and most
# failure-prone part of an air-gapped install.
#
# Consumed by: core/install.sh (--zot-bundle) -> core/registry/install-zot.sh
#              (ZOT_IMAGES_SEED_DIR / ZOT_BINARY).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_CORE="${SCRIPT_DIR}/core"
SOURCE_REGISTRY="${SOURCE_CORE}/registry"
SOURCE_APPS=""
OUTPUT_DIR="${SCRIPT_DIR}/dist"
BUNDLE_NAME="ZotBundle"
ARCH="amd64"
REGISTRY_PLACEHOLDER="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"
EXTRA_TARS=()
APPS_BUNDLES=()
COMPONENTS=("metalb" "gateway" "keycloak" "mayastore" "lvmlocalpv" "weaverai")
SKIP_TARBALL=false
SKIP_CORE=false
WITH_APP_CONFIGS=false

usage() {
    cat <<'EOF'
Create a ZotBundle (Zot registry + images pre-seeded as OCI layouts) for the WeaverAI installer.

Usage:
  ./create-zot-bundle.sh [options]

Options:
  --output-dir <path>      Where to write the archive (default: Installation/dist)
  --bundle-name <name>     Top-level folder name inside the archive (default: ZotBundle)
  --source-core <path>     Core root holding <component>/image.tar (default: Installation/core)
  --source-registry <path> Where zot-linux-<arch> lives (default: <source-core>/registry)
  --with-apps              Also include EVERY app image from Installation/apps
  --source-apps <path>     Same, from a specific apps catalog directory
  --apps-bundle <path>     Same, harvested from a built AppsBundle .tar.gz (repeatable)
  --with-app-configs       Also ship the app CONFIGS (charts, pipelines, values) as a
                           sibling "apps/" tree next to the bundle. The images go into the
                           zot, the configs into apps/<cat>/<comp>/ — one delivery folder.
  --no-core                Skip the core components (apps-only bundle)
  --arch <amd64|arm64>     Architecture of the bundled zot binary (default: amd64)
  --image-tar <path>       Extra docker-save archive to include (repeatable)
  --skip-tarball           Leave the staged folder in place, do not create the .tar.gz
  -h, --help               Show this help

Requires: skopeo, tar. Run this on the packaging machine, not on the target.

Everything-in-one-registry build (core + all apps):

  ./create-core-bundle.sh                    # produces core/<component>/image.tar
  ./prepare-apps-images.sh            # produces apps/<cat>/<comp>/image.tar
  ./create-zot-bundle.sh --with-apps         # -> dist/ZotBundle.tar.gz with the lot

With --with-apps the target needs no docker at all: AppsBundle_installer.sh checks each
component against the registry and skips its load/push when the images are already served.
Add --with-app-configs to also carry the app configs (pipeline.yaml, chart .tgz, values.yaml)
as a sibling apps/ tree, so the delivery folder holds both the images (in the zot) and the
configs (apps/) — core/install.sh --zot-bundle <dir> --apps-configs <dir> installs from it.

The resulting archive contains:
  zot-linux-<arch>   the registry binary
  images/            OCI image layouts, one directory tree per repository
  manifest.txt       every repo:tag inside images/ (install.sh verifies each one is served)
  apps/              app configs, when --with-app-configs was given
  VERSION            build metadata
EOF
}

log() { echo "[zotbundle] $*"; }
warn() { echo "[zotbundle][WARN] $*" >&2; }
die() { echo "[zotbundle][ERROR] $*" >&2; exit 1; }
require_cmd() { command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"; }

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --output-dir)
                [[ -n "${2:-}" ]] || die "--output-dir requires a path"
                OUTPUT_DIR="$2"; shift 2 ;;
            --bundle-name)
                [[ -n "${2:-}" ]] || die "--bundle-name requires a name"
                BUNDLE_NAME="$2"; shift 2 ;;
            --source-core)
                [[ -n "${2:-}" ]] || die "--source-core requires a path"
                SOURCE_CORE="$2"; SOURCE_REGISTRY="${SOURCE_CORE}/registry"; shift 2 ;;
            --source-registry)
                [[ -n "${2:-}" ]] || die "--source-registry requires a path"
                SOURCE_REGISTRY="$2"; shift 2 ;;
            --with-apps)
                SOURCE_APPS="${SCRIPT_DIR}/apps"; shift ;;
            --source-apps)
                [[ -n "${2:-}" ]] || die "--source-apps requires a path"
                SOURCE_APPS="$2"; shift 2 ;;
            --apps-bundle)
                [[ -n "${2:-}" ]] || die "--apps-bundle requires a path"
                [[ -f "$2" ]] || die "--apps-bundle not found: $2"
                APPS_BUNDLES[${#APPS_BUNDLES[@]}]="$2"; shift 2 ;;
            --with-app-configs)
                WITH_APP_CONFIGS=true; shift ;;
            --no-core)
                SKIP_CORE=true; shift ;;
            --arch)
                [[ -n "${2:-}" ]] || die "--arch requires a value"
                ARCH="$2"; shift 2 ;;
            --image-tar)
                [[ -n "${2:-}" ]] || die "--image-tar requires a path"
                [[ -f "$2" ]] || die "--image-tar not found: $2"
                EXTRA_TARS[${#EXTRA_TARS[@]}]="$2"; shift 2 ;;
            --skip-tarball)
                SKIP_TARBALL=true; shift ;;
            -h|--help)
                usage; exit 0 ;;
            *)
                die "Unknown argument: $1" ;;
        esac
    done
}

# Every image reference listed in the archive's manifest.json RepoTags arrays.
# Same extraction as core/install.sh / create-core-bundle.sh.
extract_image_tar_repotags() {
    local image_tar="$1"
    [[ -f "${image_tar}" ]] || return 0
    tar -xOf "${image_tar}" manifest.json 2>/dev/null \
      | tr -d '\n' \
      | sed 's/},{/}\n{/g' \
      | sed -n 's/.*"RepoTags":\[\([^]]*\)\].*/\1/p' \
      | tr ',' '\n' \
      | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' \
      | sed 's/^"//;s/"$//' \
      | awk 'NF'
}

# Repository path a given source image ends up at inside the registry.
#
# This MUST match image_to_target() in core/install.sh, because the chart manifests are
# rewritten to "<registry-host>/<repo>:<tag>" using that function. It strips the first
# path segment when there is one (docker.io/library/nginx -> library/nginx,
# library/nginx -> nginx, nginx -> nginx).
image_to_repo_tag() {
    local source_image="$1"
    local no_tag="${source_image%:*}"
    local tag="${source_image##*:}"
    if [[ "${source_image}" == "${no_tag}" ]]; then
        tag="latest"
    fi
    local remainder="${no_tag}"
    if [[ "${no_tag}" == */* ]]; then
        remainder="${no_tag#*/}"
    fi
    printf '%s\t%s\n' "${remainder}" "${tag}"
}

STAGE=""
IMAGES_DIR=""
MANIFEST=""
HARVEST=""
COPIED=0
SKIPPED=0

# Sweep a catalog tree for image.tar files and copy each into the bundle.
# Depth-agnostic on purpose: app images live at <category>/<component>/image.tar, but the
# standalone gpu-operator keeps its own at <root>/gpu-operator/image.tar. _shared/ has none.
#
# Reports through the SWEPT_COUNT global rather than stdout: copy_one_tar logs progress to
# stdout, so a command substitution here would capture the log lines along with the number.
SWEPT_COUNT=0
sweep_catalog() {
    local root="$1" kind="$2" image_tar rel
    SWEPT_COUNT=0
    while IFS= read -r image_tar; do
        [[ -n "${image_tar}" ]] || continue
        rel="${image_tar#"${root}"/}"
        rel="${rel%/image.tar}"
        log "${kind} ${rel}:"
        copy_one_tar "${image_tar}" "${rel}"
        SWEPT_COUNT=$(( SWEPT_COUNT + 1 ))
    done < <(find "${root}" -type f -name image.tar ! -path '*/_shared/*' 2>/dev/null | LC_ALL=C sort)
    return 0
}

# Pull just the image.tar members out of a built AppsBundle. Those archives run to tens of
# GB, so extracting the whole thing is not an option. GNU tar needs --wildcards for a glob
# on extract; bsdtar globs by default.
extract_bundle_image_tars() {
    local bundle="$1" dest="$2"
    mkdir -p "${dest}"
    if tar --version 2>/dev/null | grep -qi 'gnu tar'; then
        tar -xzf "${bundle}" -C "${dest}" --wildcards '*/image.tar' 2>/dev/null || true
    else
        tar -xzf "${bundle}" -C "${dest}" '*/image.tar' 2>/dev/null || true
    fi
    return 0
}

# Copy every app component's config files (NOT image.tar — the images live in the zot)
# into a sibling apps/ tree: <cat>/<comp>/pipeline.yaml, chart-*.tgz, values.yaml, ...
# Only components that actually carry configs (pipeline.yaml or a chart .tgz) are copied.
copy_app_configs() {
    local src="$1" dest="$2" comp
    mkdir -p "${dest}"
    while IFS= read -r comp; do
        [[ -n "${comp}" ]] || continue
        if ! [[ -f "${comp}/pipeline.yaml" ]] && ! ls "${comp}"/*.tgz >/dev/null 2>&1; then
            continue
        fi
        rel="${comp#"${src}"/}"
        mkdir -p "${dest}/${rel}"
        find "${comp}" -mindepth 1 -maxdepth 1 ! -name image.tar \
            -exec cp -a {} "${dest}/${rel}/" \; 2>/dev/null || true
        log "  configs ${rel}"
    done < <(find "${src}" -mindepth 1 -maxdepth 2 -type d ! -path '*/_shared/*' | LC_ALL=C sort)
    return 0
}

cleanup() {
    if [[ "${SKIP_TARBALL}" == "false" && -n "${STAGE}" && -d "${STAGE}" ]]; then
        rm -rf "${STAGE}"
    fi
}
trap cleanup EXIT

copy_one_tar() {
    local image_tar="$1" label="$2"
    local ref repo tag dest line

    local refs=()
    while IFS= read -r ref; do
        [[ -n "${ref}" ]] || continue
        # docker save writes "<none>:<none>" for untagged layers; nothing to serve.
        case "${ref}" in *"<none>"*) continue ;; esac
        refs[${#refs[@]}]="${ref}"
    done < <(extract_image_tar_repotags "${image_tar}")

    if [[ "${#refs[@]}" -eq 0 ]]; then
        warn "${label}: no RepoTags found in $(basename "${image_tar}") — nothing to copy"
        return 0
    fi

    for ref in "${refs[@]}"; do
        line="$(image_to_repo_tag "${ref}")"
        repo="${line%%$'\t'*}"
        tag="${line##*$'\t'}"
        dest="${IMAGES_DIR}/${repo}"
        mkdir -p "${dest}"
        log "  ${ref}  ->  ${REGISTRY_PLACEHOLDER}/${repo}:${tag}"
        # docker-archive:<file>:<reference> selects one image out of a multi-image archive.
        # oci:<dir>:<tag> writes/updates an OCI image layout, which is exactly what zot
        # serves from its storage root.
        if ! skopeo copy --quiet \
                "docker-archive:${image_tar}:${ref}" \
                "oci:${dest}:${tag}" 2>&1 | sed 's/^/      /'; then
            die "skopeo copy failed for ${ref} (from ${image_tar})"
        fi
        printf '%s:%s\n' "${repo}" "${tag}" >> "${MANIFEST}"
        COPIED=$(( COPIED + 1 ))
    done
    return 0
}

main() {
    parse_args "$@"
    require_cmd skopeo
    require_cmd tar
    require_cmd awk
    require_cmd sed

    [[ -d "${SOURCE_CORE}" ]] || die "Source core not found: ${SOURCE_CORE}"

    local zot_binary="${SOURCE_REGISTRY}/zot-linux-${ARCH}"
    [[ -f "${zot_binary}" ]] || die "Zot binary not found: ${zot_binary}
The binary is gitignored; fetch it from https://github.com/project-zot/zot/releases
and place it at ${zot_binary}"

    mkdir -p "${OUTPUT_DIR}"
    STAGE="$(mktemp -d -t weaverai-zotbundle-XXXXXX)"
    local bundle_path="${STAGE}/${BUNDLE_NAME}"
    IMAGES_DIR="${bundle_path}/images"
    MANIFEST="${bundle_path}/manifest.txt"
    mkdir -p "${IMAGES_DIR}"
    : > "${MANIFEST}"

    log "Staging ${BUNDLE_NAME} (arch ${ARCH})"
    install -m 755 "${zot_binary}" "${bundle_path}/zot-linux-${ARCH}"

    local component image_tar found_any=false
    if [[ "${SKIP_CORE}" == "true" ]]; then
        log "Skipping core components (--no-core)"
    else
        for component in "${COMPONENTS[@]}"; do
            image_tar="${SOURCE_CORE}/${component}/image.tar"
            if [[ ! -f "${image_tar}" ]]; then
                warn "${component}: no image.tar — skipping"
                SKIPPED=$(( SKIPPED + 1 ))
                continue
            fi
            found_any=true
            log "core ${component}:"
            copy_one_tar "${image_tar}" "${component}"
        done
    fi

    # Every app image straight from the catalog.
    if [[ -n "${SOURCE_APPS}" ]]; then
        [[ -d "${SOURCE_APPS}" ]] || die "Apps catalog not found: ${SOURCE_APPS}"
        log "Sweeping apps catalog ${SOURCE_APPS}"
        sweep_catalog "${SOURCE_APPS}" "app"
        if (( SWEPT_COUNT == 0 )); then
            warn "No image.tar found under ${SOURCE_APPS} — run ./prepare-apps-images.sh first."
        else
            found_any=true
            log "${SWEPT_COUNT} app component(s) from the catalog"
        fi
    fi

    # Or out of already-built AppsBundle archives.
    local bundle
    for bundle in "${APPS_BUNDLES[@]:-}"; do
        [[ -n "${bundle}" ]] || continue
        log "Harvesting image.tar members from $(basename "${bundle}")"
        HARVEST="${STAGE}/harvest"
        rm -rf "${HARVEST}"
        extract_bundle_image_tars "${bundle}" "${HARVEST}"
        sweep_catalog "${HARVEST}" "bundled"
        if (( SWEPT_COUNT == 0 )); then
            warn "$(basename "${bundle}") contains no image.tar (built with --no-images?)"
        else
            found_any=true
            log "${SWEPT_COUNT} component(s) from $(basename "${bundle}")"
        fi
        rm -rf "${HARVEST}"
    done

    local extra
    for extra in "${EXTRA_TARS[@]:-}"; do
        [[ -n "${extra}" ]] || continue
        found_any=true
        log "extra $(basename "${extra}"):"
        copy_one_tar "${extra}" "extra"
    done

    # App configs shipped alongside the images: the zot holds the blobs, apps/ holds the
    # charts + pipelines + values the catalog needs. Same delivery folder, two trees.
    local app_configs_dir=""
    if [[ "${WITH_APP_CONFIGS}" == "true" ]]; then
        local cfg_src="${SOURCE_APPS:-${SCRIPT_DIR}/apps}"
        [[ -d "${cfg_src}" ]] || die "--with-app-configs: apps catalog not found: ${cfg_src}"
        app_configs_dir="${STAGE}/apps"
        log "Copying app configs ${cfg_src} -> ${app_configs_dir}"
        copy_app_configs "${cfg_src}" "${app_configs_dir}"
    fi

    [[ "${found_any}" == "true" ]] || die "No images found. Looked in ${SOURCE_CORE}${SOURCE_APPS:+ and ${SOURCE_APPS}}; pass --with-apps, --apps-bundle or --image-tar."
    (( COPIED > 0 )) || die "No images were copied — the bundle would be useless"

    # Deduplicate manifest.txt: the same base image can legitimately appear in several
    # components' tars, and skopeo will have written it into the same layout twice.
    LC_ALL=C sort -u "${MANIFEST}" -o "${MANIFEST}"

    {
        echo "bundle=${BUNDLE_NAME}"
        echo "created=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "arch=${ARCH}"
        echo "zot_binary=zot-linux-${ARCH}"
        echo "registry_placeholder=${REGISTRY_PLACEHOLDER}"
        echo "images=$(wc -l < "${MANIFEST}" | tr -d '[:space:]')"
        echo "with_app_configs=$([[ -d "${app_configs_dir}" ]] && echo yes || echo no)"
        echo "skopeo=$(skopeo --version 2>/dev/null | head -1)"
    } > "${bundle_path}/VERSION"

    # Sanity check: every layout zot will scan must be a real OCI image layout.
    local layout_count
    layout_count="$(find "${IMAGES_DIR}" -name oci-layout -type f 2>/dev/null | wc -l | tr -d '[:space:]')"
    (( layout_count > 0 )) || die "No OCI layouts were produced under ${IMAGES_DIR}"

    local repo_dir
    while IFS= read -r repo_dir; do
        [[ -n "${repo_dir}" ]] || continue
        [[ -f "${repo_dir}/index.json" ]] \
            || die "Incomplete OCI layout (no index.json): ${repo_dir}"
    done < <(find "${IMAGES_DIR}" -name oci-layout -type f -exec dirname {} \; 2>/dev/null)

    log "${layout_count} OCI repositories, $(wc -l < "${MANIFEST}" | tr -d '[:space:]') tags"
    if (( SKIPPED > 0 )); then
        warn "${SKIPPED} component(s) had no image.tar — the bundle may be incomplete."
        warn "Run create-core-bundle.sh first, or pass --image-tar for the missing pieces."
    fi

    if [[ "${SKIP_TARBALL}" == "true" ]]; then
        local keep="${OUTPUT_DIR}/${BUNDLE_NAME}"
        rm -rf "${keep}"
        mv "${bundle_path}" "${keep}"
        log "Staged folder kept at ${keep} (--skip-tarball)"
        if [[ -d "${app_configs_dir}" ]]; then
            local keep_apps="${OUTPUT_DIR}/apps"
            rm -rf "${keep_apps}"
            mv "${app_configs_dir}" "${keep_apps}"
            log "App configs kept at ${keep_apps} (--skip-tarball)"
        fi
        return 0
    fi

    local archive="${OUTPUT_DIR}/${BUNDLE_NAME}.tar.gz"
    log "Writing ${archive}"
    local tar_args=("${BUNDLE_NAME}")
    if [[ -n "${app_configs_dir}" && -d "${app_configs_dir}" ]]; then
        tar_args[${#tar_args[@]}]="apps"
    fi
    tar -czf "${archive}" -C "${STAGE}" "${tar_args[@]}"
    log "Done: ${archive} ($(du -h "${archive}" | awk '{print $1}'))"
    log "Install with: core/install.sh --zot-bundle ${archive}"
    return 0
}

main "$@"
