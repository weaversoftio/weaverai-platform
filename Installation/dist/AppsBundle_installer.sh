#!/usr/bin/env bash
# AppsBundle_installer.sh — push app images and sync catalog to running WeaverAI backend.
#
# Usage:
#   NAMESPACE=platform REGISTRY_HOST=weaverai-registry.local \
#   REGISTRY_MODE=zot REGISTRY_INSECURE=false \
#   bash AppsBundle_installer.sh /path/to/AppsBundle.tar.gz [--only <path>]...
#
# Also accepts a plain configs FOLDER (the apps/ tree shipped next to the ZotBundle) —
# e.g. bash AppsBundle_installer.sh /delivery/apps. In folder mode nothing is pushed:
# the images are expected to already be served by the registry (the zot), so only the
# catalog configs are synced. An interactive checklist lets you pick which apps to sync.
#
# Called automatically by core/install.sh when --apps-bundle / --apps-configs is provided.
# Can also be run standalone after core install.

set -euo pipefail

# ---------------------------------------------------------------------------
# Args / env
# ---------------------------------------------------------------------------
NAMESPACE="${NAMESPACE:-platform}"
REGISTRY_HOST="${REGISTRY_HOST:-${WEAVERAI_REGISTRY_HOST:-weaverai-registry.local}}"
# Catalog/bundle YAMLs carry this placeholder token for the registry host; it is
# rewritten to the real REGISTRY_HOST at install time. Do not change it.
REGISTRY_PLACEHOLDER="weaverai-registry.local"
REGISTRY_MODE="${REGISTRY_MODE:-zot}"        # zot | your_registry | internet
REGISTRY_INSECURE="${REGISTRY_INSECURE:-false}"
BUNDLE_PATH=""
ONLY_PATHS=()
# "all" (or a non-tty stdin) skips the interactive checklist in folder mode.
APPS_SELECT="${APPS_SELECT:-}"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
log_info()    { echo -e "${BLUE}[apps-install]${NC} $*"; }
log_success() { echo -e "${GREEN}[apps-install]${NC} $*"; }
log_warn()    { echo -e "${YELLOW}[apps-install][WARN]${NC} $*"; }
log_error()   { echo -e "${RED}[apps-install][ERROR]${NC} $*" >&2; }
die()         { log_error "$*"; exit 1; }

usage() {
    cat <<'EOF'
Usage:
  bash AppsBundle_installer.sh <bundle.tar.gz|configs-dir> [--only <category/component>]...

Pass a .tar.gz (App sBundle, pushes images unless already served) or a plain configs
folder (apps/ tree next to a ZotBundle — no image handling, syncs catalog only).

Env vars (set by install.sh or manually):
  NAMESPACE          Kubernetes namespace (default: platform)
  REGISTRY_HOST      Registry hostname (default: $WEAVERAI_REGISTRY_HOST, else weaverai-registry.local)
  REGISTRY_MODE      zot | your_registry | internet (default: zot)
  REGISTRY_INSECURE  true to skip TLS verify on push (default: false)
  APPS_SELECT        all | blank — folder-mode interactive checklist: set "all" to sync
                     everything without prompting.

Options:
  --only <path>   Include only this component path (e.g. chat/open-webui or gpu-operator).
                  Repeatable. If omitted, all components in the bundle are installed.
  -h, --help      Show this help.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --only)   ONLY_PATHS+=("$2"); shift 2 ;;
        -h|--help) usage; exit 0 ;;
        -*)       die "Unknown option: $1" ;;
        *)
            [[ -z "${BUNDLE_PATH}" ]] || die "Unexpected argument: $1"
            BUNDLE_PATH="$1"
            shift
            ;;
    esac
done

[[ -n "${BUNDLE_PATH}" ]] || { usage; die "Bundle path required."; }
[[ -f "${BUNDLE_PATH}" || -d "${BUNDLE_PATH}" ]] || die "Bundle path not found: ${BUNDLE_PATH}"

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v helm  >/dev/null 2>&1 \
    || log_warn "helm not found — folder-mode image verification against ${REGISTRY_HOST} will be skipped."

# docker is checked lazily by ensure_docker(): images that the registry already serves are
# never loaded or pushed, so a target seeded from a ZotBundle needs no docker at all.
DOCKER_CHECKED=false
ensure_docker() {
    [[ "${DOCKER_CHECKED}" == "false" ]] || return 0
    command -v docker >/dev/null 2>&1 || die "docker is required to push app images to ${REGISTRY_HOST}.
Either install docker, or pre-seed the registry with a ZotBundle built by
Installation/create-zot-bundle.sh --with-apps (then no push is needed)."
    DOCKER_CHECKED=true
    return 0
}

# ---------------------------------------------------------------------------
# Resolve input: archive or folder
# ---------------------------------------------------------------------------
WORK_DIR="$(mktemp -d -t weaverai-apps-bundle-XXXXXX)"
cleanup() { rm -rf "${WORK_DIR}"; }
trap cleanup EXIT

MODE=""
BUNDLE_ROOT=""
if [[ -d "${BUNDLE_PATH}" ]]; then
    MODE="folder"
    BUNDLE_ROOT="$(cd "${BUNDLE_PATH}" && pwd)"
    log_info "Configs-folder mode: ${BUNDLE_ROOT}"
else
    MODE="archive"
    log_info "Extracting bundle ${BUNDLE_PATH} ..."
    tar -xzf "${BUNDLE_PATH}" -C "${WORK_DIR}"

    # Find bundle root (directory containing manifest.json)
    while IFS= read -r mf; do
        BUNDLE_ROOT="$(dirname "${mf}")"
        break
    done < <(find "${WORK_DIR}" -name "manifest.json" -maxdepth 3)
    [[ -n "${BUNDLE_ROOT}" ]] || die "manifest.json not found in bundle"
    log_info "Bundle root: ${BUNDLE_ROOT}"
fi

# ---------------------------------------------------------------------------
# Discover components in a configs folder: any dir with pipeline.yaml or a chart .tgz.
# Emits the same "path" lines the archive manifest carries (has_image/has_pipeline unused
# in folder mode — there are no image.tars to push).
# ---------------------------------------------------------------------------
discover_components() {
    local root="$1" f rel
    find "${root}" -type f \( -name "pipeline.yaml" -o -name "*.tgz" \) \
        ! -path '*/_shared/*' 2>/dev/null \
      | while IFS= read -r f; do
            [[ -n "${f}" ]] || continue
            rel="$(dirname "${f}")"
            rel="${rel#"${root}"/}"
            echo "${rel}"
        done \
      | LC_ALL=C sort -u
    return 0
}

# ---------------------------------------------------------------------------
# Read manifest and resolve component list
# ---------------------------------------------------------------------------
if [[ "${MODE}" == "archive" ]]; then
    COMPONENTS="$(python3 - <<PY
import json, sys, os
from pathlib import Path

root = Path("${BUNDLE_ROOT}")
manifest = json.loads((root / "manifest.json").read_text())
components = manifest.get("components", [])

only = [p.strip() for p in """${ONLY_PATHS[*]:-}""".split() if p.strip()]

if only:
    components = [c for c in components if c.get("path") in only]

for c in components:
    path = c.get("path","").strip().strip("/")
    if not path:
        continue
    has_img  = str(c.get("has_image_tar", False)).lower()
    has_pipe = str(c.get("has_pipeline",  False)).lower()
    print(f"{path}|{has_img}|{has_pipe}")
PY
)"
else
    COMPONENTS="$(discover_components "${BUNDLE_ROOT}")"
    [[ -n "${COMPONENTS}" ]] || die "No app configs found under ${BUNDLE_ROOT} (no pipeline.yaml or *.tgz)"

    if [[ ${#ONLY_PATHS[@]} -gt 0 ]]; then
        # Keep only the requested paths that were actually discovered.
        list="${COMPONENTS}"
        COMPONENTS=""
        while IFS= read -r line; do
            [[ -n "${line}" ]] || continue
            for p in "${ONLY_PATHS[@]}"; do
                if [[ "${line}" == "${p}" ]]; then
                    COMPONENTS="${COMPONENTS}${line}"$'\n'
                    break
                fi
            done
        done <<< "${list}"
        COMPONENTS="$(printf '%s' "${COMPONENTS}" | awk 'NF')"
        [[ -n "${COMPONENTS}" ]] || die "None of --only paths match discovered apps (${ONLY_PATHS[*]:-})"
    elif [[ "${APPS_SELECT}" != "all" && -t 0 ]]; then
        # Interactive checklist: the operator picks which apps to sync.
        i=0
        echo
        log_info "Discovered apps in the configs folder:"
        while IFS= read -r line; do
            [[ -n "${line}" ]] || continue
            i=$(( i + 1 ))
            printf '  %2d) %s\n' "${i}" "${line}"
        done <<< "${COMPONENTS}"
        echo
        read -r -p "  Select apps to sync (numbers, comma/space separated; blank or 'all' = all): " raw 2>&1 || true
        raw="${raw:-all}"
        if [[ "${raw}" != "all" && -n "${raw}" ]]; then
            list2="${COMPONENTS}"
            j=0
            COMPONENTS=""
            while IFS= read -r line; do
                [[ -n "${line}" ]] || continue
                j=$(( j + 1 ))
                match=false
                for n in ${raw//[,;]/ }; do
                    n="${n//[^0-9]/}"
                    [[ -n "${n}" ]] || continue
                    if (( n == j )); then match=true; fi
                done
                [[ "${match}" == "true" ]] && COMPONENTS="${COMPONENTS}${line}"$'\n'
            done <<< "${list2}"
            COMPONENTS="$(printf '%s' "${COMPONENTS}" | awk 'NF')"
        fi
        [[ -n "${COMPONENTS}" ]] || { log_warn "No apps selected — nothing to sync."; exit 0; }
    fi

    # Re-encode to the same pipe format as the archive manifest.
    COMPONENTS="$(printf '%s' "${COMPONENTS}" | awk '{print $0 "|false|true"}')"
fi

[[ -n "${COMPONENTS}" ]] || die "No components found in manifest (check --only paths)"

# ---------------------------------------------------------------------------
# Find backend pod
# ---------------------------------------------------------------------------
log_info "Locating backend pod in namespace '${NAMESPACE}'..."
BACKEND_POD=""
for selector in \
    "app.kubernetes.io/component=backend,app.kubernetes.io/name=weaverai-platform" \
    "app.kubernetes.io/component=backend" \
    "app=weaverai-platform-backend" \
    "app.kubernetes.io/name=weaverai-platform-backend"; do
    pod="$(kubectl get pod -n "${NAMESPACE}" -l "${selector}" \
           --field-selector=status.phase=Running \
           -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true)"
    if [[ -n "${pod}" ]]; then
        BACKEND_POD="${pod}"
        break
    fi
done
[[ -n "${BACKEND_POD}" ]] || die "Could not find running backend pod in namespace '${NAMESPACE}'. Is the platform installed?"
log_success "Backend pod: ${BACKEND_POD}"

# ---------------------------------------------------------------------------
# Helper: image_to_target — same mapping as install.sh / registry_push.py
#   strips leading registry segment (contains '.'), prepends REGISTRY_HOST
# ---------------------------------------------------------------------------
image_to_target() {
    local src="$1"
    local tag="${src##*:}"
    local no_tag="${src%:*}"
    # Strip leading registry segment if it looks like a hostname (contains '.')
    local first="${no_tag%%/*}"
    local remainder
    if [[ "${no_tag}" == */* ]] && [[ "${first}" == *.* || "${first}" == "localhost" ]]; then
        remainder="${no_tag#*/}"
    else
        remainder="${no_tag}"
    fi
    echo "${REGISTRY_HOST}/${remainder}:${tag}"
}

# ---------------------------------------------------------------------------
# Already-in-registry detection
#
# Lets a target whose registry was pre-seeded (ZotBundle) skip the whole
# docker load / tag / push cycle — and therefore skip needing docker at all.
# RepoTags are read straight out of the archive with tar, so this costs no docker either.
# ---------------------------------------------------------------------------
registry_manifest_exists() {
    local repo="$1" tag="$2"
    local url="https://${REGISTRY_HOST}/v2/${repo}/manifests/${tag}"
    local args=(--silent --head --fail --max-time 10
        -H "Accept: application/vnd.oci.image.manifest.v1+json"
        -H "Accept: application/vnd.oci.image.index.v1+json"
        -H "Accept: application/vnd.docker.distribution.manifest.v2+json"
        -H "Accept: application/vnd.docker.distribution.manifest.list.v2+json")
    curl "${args[@]}" -o /dev/null "${url}" 2>/dev/null && return 0
    # Retry ignoring TLS: a self-signed Zot CA may not be trusted by this shell's curl even
    # though containerd trusts it. Presence is all we are asking about here.
    curl "${args[@]}" --insecure -o /dev/null "${url}" 2>/dev/null && return 0
    return 1
}

image_tar_repotags() {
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

# 0 = every image in this archive is already served by the registry.
component_images_present() {
    local image_tar="$1"
    local ref target repo_tag repo tag found_any=false
    command -v curl >/dev/null 2>&1 || return 1
    command -v tar  >/dev/null 2>&1 || return 1
    while IFS= read -r ref; do
        [[ -n "${ref}" ]] || continue
        case "${ref}" in *"<none>"*) continue ;; esac
        found_any=true
        target="$(image_to_target "${ref}")"
        repo_tag="${target#"${REGISTRY_HOST}"/}"
        repo="${repo_tag%:*}"
        tag="${repo_tag##*:}"
        registry_manifest_exists "${repo}" "${tag}" || return 1
    done < <(image_tar_repotags "${image_tar}")
    [[ "${found_any}" == "true" ]]
}

# Folder mode: there are no image.tars, so the zot is the only image source. Render the
# chart with the (already rewritten) values.yaml, extract every effective image ref and
# check each against the registry. Echoes the number of images NOT served (0 = all good).
# Best-effort: charts without a values.yaml or plain "image:" fields are skipped.
verify_component_images_served() {
    local comp_dir="$1" charts=() chart_file="" values_file="${1}/values.yaml" images
    shopt -s nullglob
    charts=("${comp_dir}"/*.tgz)
    shopt -u nullglob
    [[ "${#charts[@]}" -gt 0 ]] || { echo 0; return 0; }
    chart_file="${charts[0]}"
    [[ -f "${values_file}" ]] || { echo 0; return 0; }
    command -v helm >/dev/null 2>&1 || { echo 0; return 0; }
    command -v curl >/dev/null 2>&1 || { echo 0; return 0; }

    images="$(helm template "verify-$(basename "${comp_dir}")" "${chart_file}" -f "${values_file}" \
        --namespace "${NAMESPACE}" 2>/dev/null \
        | awk '/^[[:space:]]*image:[[:space:]]*/{line=$0; sub(/^[[:space:]]*image:[[:space:]]*/, "", line); gsub(/^"|"$/, "", line); gsub(/[[:space:]]+$/, "", line); if(length(line)>0) print line}' \
        | awk '!seen[$0]++')" || true
    [[ -n "${images}" ]] || { echo 0; return 0; }

    local missing=0 ref repo_tag repo tag
    while IFS= read -r ref; do
        [[ -n "${ref}" ]] || continue
        repo_tag="${ref#"${REGISTRY_HOST}"/}"
        if [[ "${repo_tag}" == "${ref}" ]]; then
            # Not pointing at this registry (still an upstream ref) — cannot be served offline.
            log_warn "  ${comp_path}: image '${ref}' is not rewritten to ${REGISTRY_HOST} — will not be served offline"
            missing=$(( missing + 1 ))
            continue
        fi
        repo="${repo_tag%:*}"
        tag="${repo_tag##*:}"
        if ! registry_manifest_exists "${repo}" "${tag}"; then
            log_warn "  ${comp_path}: missing from ${REGISTRY_HOST}: ${repo_tag}"
            missing=$(( missing + 1 ))
        fi
    done <<< "${images}"
    echo "${missing}"
}

# ---------------------------------------------------------------------------
# Process components
# ---------------------------------------------------------------------------
PUSH_ERRORS=0
SYNC_ERRORS=0
SKIPPED_PUSHES=0
APP_MISSING=()

while IFS='|' read -r comp_path has_img has_pipe; do
    log_info "─── Component: ${comp_path} ───────────────────────"
    comp_dir="${BUNDLE_ROOT}/${comp_path}"
    [[ -d "${comp_dir}" ]] || { log_warn "Directory not found: ${comp_dir}, skipping"; continue; }

    # ------------------------------------------------------------------
    # 1. Push images (unless internet mode)
    # ------------------------------------------------------------------
    if [[ "${has_img}" == "true" && "${REGISTRY_MODE}" != "internet" ]]; then
        image_tar="${comp_dir}/image.tar"
        [[ -f "${image_tar}" ]] || { log_warn "image.tar missing for ${comp_path}, skipping push"; PUSH_ERRORS=$((PUSH_ERRORS+1)); }

        if [[ -f "${image_tar}" ]] && component_images_present "${image_tar}"; then
            log_success "All images for ${comp_path} are already in ${REGISTRY_HOST} — no push needed."
            SKIPPED_PUSHES=$((SKIPPED_PUSHES+1))
            image_tar=""
        fi

        if [[ -n "${image_tar}" && -f "${image_tar}" ]]; then
            ensure_docker
            log_info "Loading images from ${image_tar} ..."
            load_out="$(docker load -i "${image_tar}" 2>&1)" || { log_error "docker load failed:\n${load_out}"; PUSH_ERRORS=$((PUSH_ERRORS+1)); }

            if [[ -n "${load_out}" ]]; then
                while IFS= read -r line; do
                    [[ "${line}" == "Loaded image: "* ]] || continue
                    src="${line#Loaded image: }"
                    dst="$(image_to_target "${src}" )"
                    log_info "  push ${src} → ${dst}"
                    docker tag "${src}" "${dst}" \
                        || { log_error "docker tag failed: ${src} → ${dst}"; PUSH_ERRORS=$((PUSH_ERRORS+1)); continue; }
                    if [[ "${REGISTRY_INSECURE}" == "true" ]]; then
                        docker push --tls-verify=false "${dst}" 2>/dev/null \
                            || docker push "${dst}" \
                            || { log_error "docker push failed: ${dst}"; PUSH_ERRORS=$((PUSH_ERRORS+1)); }
                    else
                        docker push "${dst}" \
                            || { log_error "docker push failed: ${dst}"; PUSH_ERRORS=$((PUSH_ERRORS+1)); }
                    fi
                done <<< "${load_out}"
            fi
        fi
    fi

    # ------------------------------------------------------------------
    # 2. Sync catalog files to backend pod
    # ------------------------------------------------------------------
    log_info "Syncing catalog for ${comp_path} → /app/data/weaverai-catalog/${comp_path}"

    # Rewrite registry in YAML copies (in-place in our temp copy)
    if [[ "${REGISTRY_MODE}" != "internet" ]]; then
        find "${comp_dir}" -maxdepth 3 \( -name "*.yaml" -o -name "*.yml" \) | while IFS= read -r yf; do
            [[ "${yf}" == *"/templates/"* ]] && continue
            sed -i "s|${REGISTRY_PLACEHOLDER}|${REGISTRY_HOST}|g" "${yf}" 2>/dev/null || true
        done
    fi

    # Folder mode: the zot is the only image source, so verify every chart image is actually
    # served before syncing the configs. Warn + continue; the summary fails the run.
    if [[ "${MODE}" == "folder" && "${REGISTRY_MODE}" != "internet" ]]; then
        miss="$(verify_component_images_served "${comp_dir}")"
        if [[ "${miss}" -gt 0 ]]; then
            log_warn "  ${comp_path}: ${miss} chart image(s) not served by ${REGISTRY_HOST} — installs will fail to pull. Configs synced anyway."
            APP_MISSING[${#APP_MISSING[@]}]="${comp_path}"
        fi
    fi

    # Create target dir inside pod then copy contents (excluding image.tar — too large)
    catalog_dest="/app/data/weaverai-catalog/${comp_path}"
    kubectl exec -n "${NAMESPACE}" "${BACKEND_POD}" -- mkdir -p "${catalog_dest}" 2>/dev/null || true

    # Copy each file except image.tar
    find "${comp_dir}" -maxdepth 1 -type f ! -name "image.tar" | while IFS= read -r f; do
        fname="$(basename "${f}")"
        kubectl cp "${f}" "${NAMESPACE}/${BACKEND_POD}:${catalog_dest}/${fname}" \
            || { log_error "kubectl cp failed: ${f}"; SYNC_ERRORS=$((SYNC_ERRORS+1)); }
    done

    # Copy subdirectories (chart-relative files like logos/, templates/ — skip templates)
    find "${comp_dir}" -mindepth 1 -maxdepth 1 -type d | while IFS= read -r sub; do
        dname="$(basename "${sub}")"
        [[ "${dname}" == "templates" ]] && continue
        kubectl exec -n "${NAMESPACE}" "${BACKEND_POD}" -- mkdir -p "${catalog_dest}/${dname}" 2>/dev/null || true
        find "${sub}" -type f | while IFS= read -r f; do
            rel="${f#${comp_dir}/}"
            kubectl cp "${f}" "${NAMESPACE}/${BACKEND_POD}:${catalog_dest}/${rel}" \
                || { log_error "kubectl cp failed: ${f}"; SYNC_ERRORS=$((SYNC_ERRORS+1)); }
        done
    done

    log_success "  ${comp_path} done"
done <<< "${COMPONENTS}"

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
if [[ "${SKIPPED_PUSHES}" -gt 0 ]]; then
    log_info "${SKIPPED_PUSHES} component(s) needed no image push — already present in ${REGISTRY_HOST}."
fi
if [[ "${#APP_MISSING[@]}" -gt 0 ]]; then
    log_warn "Apps whose chart images are NOT served by ${REGISTRY_HOST} (installing them from the catalog will fail to pull):"
    for c in "${APP_MISSING[@]}"; do
        log_warn "  - ${c}"
    done
fi
if [[ "${PUSH_ERRORS}" -eq 0 && "${SYNC_ERRORS}" -eq 0 && "${#APP_MISSING[@]}" -eq 0 ]]; then
    log_success "Apps bundle applied successfully."
else
    [[ "${PUSH_ERRORS}" -eq 0 ]]  || log_warn "${PUSH_ERRORS} image push error(s)"
    [[ "${SYNC_ERRORS}" -eq 0 ]]  || log_warn "${SYNC_ERRORS} catalog sync error(s)"
    [[ "${#APP_MISSING[@]}" -eq 0 ]] || log_warn "${#APP_MISSING[@]} app(s) with unsupported images (see above)"
    log_warn "Apps bundle applied with warnings — review errors above."
    exit 1
fi
