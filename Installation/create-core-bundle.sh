#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Registry host the CoreBundle images are mirrored under (must match the catalog placeholder token).
REGISTRY_HOST="${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE_CORE="${SCRIPT_DIR}/core"
SOURCE_INFRA="${SOURCE_CORE}"
SOURCE_REGISTRY="${SOURCE_CORE}/registry"
OUTPUT_DIR="${SCRIPT_DIR}/dist"
BUNDLE_NAME="CoreBundle"
INCLUDE_IMAGES=true

# weaverai's default values.yaml lives with the backend it configures, not in
# the generic Installation/core/ catalog tree.
WEAVERAI_VALUES="${REPO_ROOT}/backend/deploy/values.yaml"

COMPONENTS=("metalb" "gateway" "keycloak" "mayastore" "lvmlocalpv" "weaverai")

usage() {
    cat <<'EOF'
Create Core Apps Bundle for WeaverAI installer.

Usage:
  ./create-core-bundle.sh [options]

Options:
  --output-dir <path>      Output directory for generated .tar.gz only (default: Installation/dist)
  --bundle-name <name>     Top-level folder name inside the archive (default: CoreBundle)
  --source-core <path>     Source core root: metalb, gateway, mayastore, weaverai, registry/ (default: Installation/core)
  --source-infra <path>    Deprecated alias for --source-core
  --source-registry <path> Registry scripts under core (default: <source-core>/registry)
  --no-images              Do not require/copy image.tar files
  -h, --help               Show this help
EOF
}

log() { echo "[bundle] $*"; }
die() { echo "[bundle][ERROR] $*" >&2; exit 1; }
require_cmd() { command -v "$1" >/dev/null 2>&1 || die "Missing required command: $1"; }

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --output-dir)
                OUTPUT_DIR="$2"
                shift 2
                ;;
            --bundle-name)
                BUNDLE_NAME="$2"
                shift 2
                ;;
            --source-core)
                SOURCE_CORE="$2"
                SOURCE_INFRA="$2"
                SOURCE_REGISTRY="${SOURCE_CORE}/registry"
                shift 2
                ;;
            --source-infra)
                SOURCE_CORE="$2"
                SOURCE_INFRA="$2"
                SOURCE_REGISTRY="${SOURCE_CORE}/registry"
                shift 2
                ;;
            --source-registry)
                SOURCE_REGISTRY="$2"
                shift 2
                ;;
            --no-images)
                INCLUDE_IMAGES=false
                shift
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

first_chart() {
    local dir="$1"
    local charts=()
    shopt -s nullglob
    charts=("${dir}"/*.tgz)
    shopt -u nullglob
    if [[ "${#charts[@]}" -gt 0 ]]; then
        echo "${charts[0]}"
    fi
}

extract_effective_chart_images() {
    local chart_file="$1"
    local values_file="$2"
    local release_name="$3"
    [[ -f "${chart_file}" ]] || return 0
    [[ -f "${values_file}" ]] || return 0

    helm template "${release_name}" "${chart_file}" -f "${values_file}" --namespace platform 2>/dev/null \
      | awk '
          /^[[:space:]]*image:[[:space:]]*/ {
              line=$0
              sub(/^[[:space:]]*image:[[:space:]]*/, "", line)
              gsub(/^"|"$/, "", line)
              gsub(/[[:space:]]+$/, "", line)
              if (length(line) > 0) print line
          }
      ' \
      | awk '!seen[$0]++'
}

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

map_image_to_bundle_registry() {
    local image="$1"
    # CoreBundle images are expected to be mirrored under ${REGISTRY_HOST}.
    local remainder="${image}"
    local first_segment="${image%%/*}"
    if [[ "${image}" == */* ]]; then
        if [[ "${first_segment}" == *.* || "${first_segment}" == *:* || "${first_segment}" == "localhost" ]]; then
            remainder="${image#*/}"
        fi
    fi
    echo "${REGISTRY_HOST}/${remainder}"
}

validate_component_chart_image_parity() {
    local component="$1"
    local src="$2"
    local chart_file="$3"
    local values_file="$4"
    local image_tar="${src}/image.tar"

    [[ -f "${chart_file}" ]] || return 0
    [[ -f "${image_tar}" ]] || return 0
    [[ -f "${values_file}" ]] || return 0

    local required_images=()
    local image
    while IFS= read -r image; do
        [[ -n "${image}" ]] || continue
        required_images+=("$(map_image_to_bundle_registry "${image}")")
    done < <(extract_effective_chart_images "${chart_file}" "${values_file}" "parity-${component}")

    [[ "${#required_images[@]}" -gt 0 ]] || return 0

    local available_images=()
    while IFS= read -r image; do
        [[ -n "${image}" ]] || continue
        available_images+=("$(map_image_to_bundle_registry "${image}")")
    done < <(extract_image_tar_repotags "${image_tar}")

    local missing=()
    local required available found
    for required in "${required_images[@]}"; do
        found=false
        for available in "${available_images[@]}"; do
            if [[ "${available}" == "${required}" ]]; then
                found=true
                break
            fi
        done
        if [[ "${found}" == "false" ]]; then
            missing+=("${required}")
        fi
    done

    if [[ "${#missing[@]}" -gt 0 ]]; then
        echo "[bundle][ERROR] ${component}: chart/image parity check failed. Missing images in ${image_tar}:" >&2
        for image in "${missing[@]}"; do
            echo "[bundle][ERROR]   - ${image}" >&2
        done
        exit 1
    fi
}

copy_component() {
    local component="$1"
    local src="${SOURCE_INFRA}/${component}"
    local dst="${BUNDLE_PATH}/${component}"
    local values_file="${src}/values.yaml"

    if [[ "${component}" == "weaverai" ]]; then
        values_file="${WEAVERAI_VALUES}"
    fi

    [[ -d "${src}" ]] || die "Missing component directory: ${src}"
    [[ -f "${src}/install.sh" ]] || die "Missing ${component}/install.sh"
    [[ -f "${values_file}" ]] || die "Missing values file for ${component}: ${values_file}"

    local chart
    chart="$(first_chart "${src}")"
    [[ -n "${chart}" ]] || die "Missing chart .tgz in ${src}"

    if [[ "${INCLUDE_IMAGES}" == "true" ]]; then
        validate_component_chart_image_parity "${component}" "${src}" "${chart}" "${values_file}"
    fi

    mkdir -p "${dst}"
    if [[ "${INCLUDE_IMAGES}" == "true" ]]; then
        [[ -f "${src}/image.tar" ]] || die "Missing ${component}/image.tar"
        cp -a "${src}/." "${dst}/"
    else
        local entry
        shopt -s dotglob nullglob
        for entry in "${src}"/*; do
            [[ "$(basename "${entry}")" == "image.tar" ]] && continue
            cp -a "${entry}" "${dst}/"
        done
        shopt -u dotglob nullglob
    fi

    cp "${chart}" "${dst}/chart.tgz"
    cp "${values_file}" "${dst}/values.yaml"

    local yaml_found=false
    local yaml_file
    for yaml_file in "${src}"/*.yaml "${src}"/*.yml; do
        [[ -f "${yaml_file}" ]] || continue
        yaml_found=true
    done
    if [[ "${yaml_found}" == "false" && "${component}" != "weaverai" ]]; then
        die "No yaml files found in ${src}"
    fi

    log "Packed ${component}"
}

write_manifest() {
    cat > "${BUNDLE_PATH}/manifest.txt" <<EOF
bundle_name=${BUNDLE_NAME}
created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
include_images=${INCLUDE_IMAGES}
components=${COMPONENTS[*]}
EOF
}

copy_registry_assets() {
    mkdir -p "${BUNDLE_PATH}/registry"
    [[ -f "${SOURCE_REGISTRY}/install-zot.sh" ]] || die "Missing core/registry/install-zot.sh"
    # install-zot.sh sources ca-trust.sh for OS-aware CA anchoring. It carries an inline
    # fallback, but shipping the real file is what we support — fail the build if it went
    # missing (it has before: Installation/core/ is gitignored, so it is easy to lose).
    [[ -f "${SOURCE_REGISTRY}/ca-trust.sh" ]] || die "Missing core/registry/ca-trust.sh"
    cp -a "${SOURCE_REGISTRY}/." "${BUNDLE_PATH}/registry/"
}

main() {
    parse_args "$@"
    require_cmd tar
    require_cmd helm

    [[ -d "${SOURCE_INFRA}" ]] || die "Source core path not found: ${SOURCE_INFRA}"
    [[ -d "${SOURCE_REGISTRY}" ]] || die "Source registry path not found: ${SOURCE_REGISTRY}"

    mkdir -p "${OUTPUT_DIR}"

    # Not local: EXIT trap runs after main() returns and must see this path under set -u.
    _weaverai_core_stage="$(mktemp -d -t weaverai-core-bundle-XXXXXX)"
    trap 'rm -rf "${_weaverai_core_stage:-}"' EXIT

    BUNDLE_PATH="${_weaverai_core_stage}/${BUNDLE_NAME}"
    mkdir -p "${BUNDLE_PATH}"

    local component
    for component in "${COMPONENTS[@]}"; do
        copy_component "${component}"
    done
    copy_registry_assets
    write_manifest

    local archive_path="${OUTPUT_DIR}/${BUNDLE_NAME}.tar.gz"
    tar -czf "${archive_path}" -C "${_weaverai_core_stage}" "${BUNDLE_NAME}"

    log "Core bundle archive: ${archive_path}"
    log "Done."
}

main "$@"
