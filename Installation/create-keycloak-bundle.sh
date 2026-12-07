#!/usr/bin/env bash
set -euo pipefail

# Pack Installation/core/keycloak into KeycloakBundle.tar.gz for retrofit SSO installs.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_KEYCLOAK="${SCRIPT_DIR}/core/keycloak"
SOURCE_INSTALLER="${SCRIPT_DIR}/keycloak-bundle/install.sh"
OUTPUT_DIR="${SCRIPT_DIR}/dist"
BUNDLE_BASE_NAME="KeycloakBundle"
TIMESTAMP="$(date -u +%Y%m%d-%H%M)"
BUNDLE_NAME="${BUNDLE_BASE_NAME}-${TIMESTAMP}"
INCLUDE_IMAGES=true

usage() {
    cat <<'EOF'
Create a standalone Keycloak bundle for existing WeaverAI deployments.

Writes KeycloakBundle-<timestamp>.tar.gz to the output directory.

Usage:
  ./create-keycloak-bundle.sh [options]

Options:
  --output-dir <path>      Output directory (default: Installation/dist)
  --bundle-name <name>     Top-level folder name inside archive (timestamp appended)
  --source-keycloak <path> Source keycloak dir (default: Installation/core/keycloak)
  --no-images              Do not require/copy image.tar
  -h, --help               Show this help
EOF
}

log() { echo "[keycloak-bundle] $*"; }
die() { echo "[keycloak-bundle][ERROR] $*" >&2; exit 1; }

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
            --source-keycloak)
                SOURCE_KEYCLOAK="$2"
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
    [[ "${#charts[@]}" -gt 0 ]] && echo "${charts[0]}"
}

main() {
    parse_args "$@"
    [[ -d "${SOURCE_KEYCLOAK}" ]] || die "Source keycloak path not found: ${SOURCE_KEYCLOAK}"
    [[ -f "${SOURCE_KEYCLOAK}/install.sh" ]] || die "Missing ${SOURCE_KEYCLOAK}/install.sh"
    [[ -f "${SOURCE_KEYCLOAK}/values.yaml" ]] || die "Missing ${SOURCE_KEYCLOAK}/values.yaml"
    [[ -f "${SOURCE_INSTALLER}" ]] || die "Missing ${SOURCE_INSTALLER}"
    chart="$(first_chart "${SOURCE_KEYCLOAK}")"
    [[ -n "${chart}" ]] || die "Missing chart .tgz in ${SOURCE_KEYCLOAK}"
    if [[ "${INCLUDE_IMAGES}" == "true" ]]; then
        [[ -f "${SOURCE_KEYCLOAK}/image.tar" ]] || die "Missing ${SOURCE_KEYCLOAK}/image.tar (use --no-images to skip)"
    fi

    mkdir -p "${OUTPUT_DIR}"
    stage="$(mktemp -d -t weaverai-keycloak-bundle-XXXXXX)"
    trap 'rm -rf "${stage}"' EXIT

    bundle_root="${stage}/${BUNDLE_NAME}"
    mkdir -p "${bundle_root}/keycloak"

    if [[ "${INCLUDE_IMAGES}" == "true" ]]; then
        cp -a "${SOURCE_KEYCLOAK}/." "${bundle_root}/keycloak/"
        rm -f "${bundle_root}/keycloak/keycloak-oidc.env"
    else
        local entry
        shopt -s dotglob nullglob
        for entry in "${SOURCE_KEYCLOAK}"/*; do
            base="$(basename "${entry}")"
            [[ "${base}" == "image.tar" || "${base}" == "keycloak-oidc.env" ]] && continue
            cp -a "${entry}" "${bundle_root}/keycloak/"
        done
        shopt -u dotglob nullglob
    fi

    rm -f "${bundle_root}/keycloak/keycloak-oidc.env"

    cp "${chart}" "${bundle_root}/keycloak/chart.tgz"
    cp "${SOURCE_KEYCLOAK}/configure-weaverai-oidc.sh" "${bundle_root}/keycloak/"
    cp "${SOURCE_INSTALLER}" "${bundle_root}/install.sh"
    chmod +x "${bundle_root}/install.sh" "${bundle_root}/keycloak/"*.sh

    cat > "${bundle_root}/manifest.txt" <<EOF
bundle_name=${BUNDLE_NAME}
created_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
include_images=${INCLUDE_IMAGES}
purpose=Add Keycloak SSO to an existing WeaverAI deployment (Gateway required)
EOF

    archive_path="${OUTPUT_DIR}/${BUNDLE_NAME}.tar.gz"
    tar -czf "${archive_path}" -C "${stage}" "${BUNDLE_NAME}"

    log "Keycloak bundle archive: ${archive_path}"
    log "Extract and run: tar -xzf ${BUNDLE_NAME}.tar.gz && cd ${BUNDLE_NAME} && ./install.sh"
    log "Done."
}

main "$@"
