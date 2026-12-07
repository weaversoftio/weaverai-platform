#!/usr/bin/env bash
set -euo pipefail
# Download the WeaverAI platform images (backend + frontend) from the public registry and
# save them as Installation/core/weaverai/image.tar, tagged the way the core bundle expects
# (<registry placeholder>/weaverai_platform-<name>:<tag>).
#
# Run this before create-core-bundle.sh when you install in Zot or YourRegistry mode.
# InternetAccess mode does not need it: the installer pulls the images directly.
#
#   Installation/fetch-platform-images.sh            # tag read from backend/deploy/values.yaml
#   PLATFORM_TAG=1.9.0 Installation/fetch-platform-images.sh
#
# Needs docker (or skopeo).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VALUES="${REPO_ROOT}/backend/deploy/values.yaml"
OUT="${SCRIPT_DIR}/core/weaverai/image.tar"

PUBLIC_REGISTRY="${WEAVERAI_PUBLIC_REGISTRY:-docker.io/weaversoft}"
REGISTRY_PLACEHOLDER="weaverai-registry.local"   # must match the token in values.yaml

die() { echo "[platform-images][ERROR] $*" >&2; exit 1; }
log() { echo "[platform-images] $*"; }

[[ -f "${VALUES}" ]] || die "Missing ${VALUES}"

# Tag: PLATFORM_TAG, else the first image tag in values.yaml (backend and frontend share it).
TAG="${PLATFORM_TAG:-$(grep -m1 -E '^[[:space:]]+tag:[[:space:]]*"' "${VALUES}" | sed -E 's/.*tag:[[:space:]]*"([^"]+)".*/\1/')}"
[[ -n "${TAG}" ]] || die "Could not read the image tag from ${VALUES}; set PLATFORM_TAG"

IMAGES=(weaverai_platform-backend weaverai_platform-frontend)
mkdir -p "$(dirname "${OUT}")"

if command -v docker >/dev/null 2>&1; then
    refs=()
    for name in "${IMAGES[@]}"; do
        src="${PUBLIC_REGISTRY}/${name}:${TAG}"
        dst="${REGISTRY_PLACEHOLDER}/${name}:${TAG}"
        log "pull ${src}"
        docker pull --platform linux/amd64 "${src}" || die "docker pull failed: ${src}"
        docker tag "${src}" "${dst}"
        refs+=("${dst}")
    done
    log "save -> ${OUT}"
    docker save -o "${OUT}" "${refs[@]}"
elif command -v skopeo >/dev/null 2>&1; then
    command -v python3 >/dev/null 2>&1 || die "python3 is required with skopeo (to merge the archives)"
    tmp="$(mktemp -d)"; trap 'rm -rf "${tmp}"' EXIT
    tars=()
    for name in "${IMAGES[@]}"; do
        src="${PUBLIC_REGISTRY}/${name}:${TAG}"
        dst="${REGISTRY_PLACEHOLDER}/${name}:${TAG}"
        log "copy ${src} (${dst})"
        skopeo copy --override-os linux --override-arch amd64 \
            "docker://${src}" "docker-archive:${tmp}/${name}.tar:${dst}" \
            || die "skopeo copy failed: ${src}"
        tars+=("${tmp}/${name}.tar")
    done
    log "merge -> ${OUT}"
    python3 "${SCRIPT_DIR}/merge-docker-archives.py" "${tars[@]}" "${OUT}"
else
    die "docker or skopeo is required"
fi

log "done: ${OUT} (tag ${TAG})"
