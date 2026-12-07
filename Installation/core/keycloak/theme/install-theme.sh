#!/usr/bin/env bash
# Install / remove the `weaversoft` Keycloak login theme (ConfigMap + Helm overlay).
# Works offline: nothing is pulled, the theme ships inside the repo / Keycloak bundle.
#
#   install-theme.sh preflight   read-only checks against the cluster (prints no secrets)
#   install-theme.sh render      print the ConfigMap YAML (no cluster access)
#   install-theme.sh apply       create ConfigMap + helm upgrade with values-theme.yaml
#   install-theme.sh rollback    helm upgrade without the overlay + delete ConfigMap
#
# apply/rollback only touch the cluster when CONFIRM=yes; otherwise they print what they
# would run. Neither changes the realm's login theme — that is a separate, explicit step.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KC_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
THEME_DIR="${SCRIPT_DIR}/weaversoft/login"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
RELEASE="${KEYCLOAK_RELEASE:-keycloak}"
CM_NAME="keycloak-theme-weaversoft"
CONFIRM="${CONFIRM:-no}"
CHART_FILE="${CHART_FILE:-}"

log() { echo "[keycloak-theme] $*"; }
die() { echo "[keycloak-theme][ERROR] $*" >&2; exit 1; }

if [[ -z "${CHART_FILE}" ]]; then
    shopt -s nullglob
    _charts=("${KC_DIR}"/keycloak-*.tgz "${KC_DIR}"/chart.tgz)
    shopt -u nullglob
    [[ "${#_charts[@]}" -gt 0 ]] && CHART_FILE="${_charts[0]}"
fi

theme_checksum() {
    cat "${THEME_DIR}/theme.properties" "${THEME_DIR}/resources/css/weaversoft.css" \
        "${THEME_DIR}/resources/img/logo-white.png" "${THEME_DIR}/resources/img/favicon.ico" | sha256sum | cut -c1-16
}

configmap_args() {
    echo "--from-file=theme.properties=${THEME_DIR}/theme.properties" \
         "--from-file=weaversoft.css=${THEME_DIR}/resources/css/weaversoft.css" \
         "--from-file=logo-white.png=${THEME_DIR}/resources/img/logo-white.png" \
         "--from-file=favicon.ico=${THEME_DIR}/resources/img/favicon.ico"
}

run() {
    if [[ "${CONFIRM}" == "yes" ]]; then
        log "+ $*"; "$@"
    else
        log "[dry-run] $*"
    fi
}

# Read-only. Prints only the few non-sensitive values we depend on, never the full values.
# Fails if applying the overlay would clobber existing extraVolumes/extraVolumeMounts.
cmd_preflight() {
    command -v helm >/dev/null || die "helm is not installed"
    kubectl config current-context >/dev/null 2>&1 || die "kubectl has no current context"
    log "context=$(kubectl config current-context) namespace=${NAMESPACE} release=${RELEASE}"
    local vals; vals="$(helm get values "${RELEASE}" -n "${NAMESPACE}" -a -o json)" \
        || die "helm release ${RELEASE} not found in ${NAMESPACE}"
    python3 - "${vals}" <<'PY' || exit 1
import json, sys
v = json.loads(sys.argv[1])
print(f"[keycloak-theme] replicaCount={v.get('replicaCount')}")
print(f"[keycloak-theme] image.tag={v.get('image', {}).get('tag')}")
# Our own overlay from a previous apply is fine (re-apply replaces it); anything else would be lost.
vols = v.get("extraVolumes") or []
mounts = v.get("extraVolumeMounts") or []
print(f"[keycloak-theme] existing extraVolumes={len(vols)} extraVolumeMounts={len(mounts)}")
foreign = [x.get("name") for x in vols + mounts if x.get("name") != "weaversoft-theme"]
if foreign:
    sys.exit(f"[keycloak-theme][ERROR] release already sets other extraVolumes/extraVolumeMounts {foreign}; merge them into values-theme.yaml first (lists are replaced, not merged)")
PY
    kubectl get statefulset "${RELEASE}" -n "${NAMESPACE}" \
        -o jsonpath='{.spec.replicas} replica(s), ready={.status.readyReplicas}{"\n"}'
    kubectl get configmap "${CM_NAME}" -n "${NAMESPACE}" >/dev/null 2>&1 \
        && log "ConfigMap ${CM_NAME} already exists (apply will update it)" || log "ConfigMap ${CM_NAME} not present yet"
    log "preflight OK"
}

cmd_render() {
    # shellcheck disable=SC2046
    kubectl create configmap "${CM_NAME}" -n "${NAMESPACE}" $(configmap_args) \
        --dry-run=client -o yaml
}

# Current values are kept (--reuse-values); only the theme overlay is added/removed.
cmd_apply() {
    [[ -n "${CHART_FILE}" ]] || die "No keycloak chart .tgz found in ${KC_DIR} (set CHART_FILE)"
    [[ "${CONFIRM}" != "yes" ]] || cmd_preflight
    local sum; sum="$(theme_checksum)"
    log "Theme checksum ${sum} (rolls the pod when the theme changes)"
    # shellcheck disable=SC2046
    if [[ "${CONFIRM}" == "yes" ]]; then
        kubectl create configmap "${CM_NAME}" -n "${NAMESPACE}" $(configmap_args) \
            --dry-run=client -o yaml | kubectl apply -f -
    else
        log "[dry-run] kubectl create configmap ${CM_NAME} -n ${NAMESPACE} (from ${THEME_DIR}) | kubectl apply -f -"
    fi
    run helm upgrade "${RELEASE}" "${CHART_FILE}" -n "${NAMESPACE}" --reuse-values \
        -f "${SCRIPT_DIR}/values-theme.yaml" \
        --set-string "podAnnotations.weaversoft-theme-checksum=${sum}" \
        --wait --timeout 10m
    [[ "${CONFIRM}" == "yes" ]] && log "Theme mounted. The realm is NOT switched yet — see README.md (Activate)."
}

# Switch the realm back first (README: Rollback), then run this to drop the mount.
cmd_rollback() {
    [[ -n "${CHART_FILE}" ]] || die "No keycloak chart .tgz found in ${KC_DIR} (set CHART_FILE)"
    local values; values="$(mktemp)"
    trap 'rm -f "${values}"' RETURN
    if [[ "${CONFIRM}" == "yes" ]]; then
        # Explicit nulls delete the overlay keys from the stored release values.
        printf 'extraVolumes: null\nextraVolumeMounts: null\npodAnnotations:\n  weaversoft-theme-checksum: null\n' > "${values}"
    fi
    run helm upgrade "${RELEASE}" "${CHART_FILE}" -n "${NAMESPACE}" --reuse-values \
        -f "${values}" --wait --timeout 10m
    run kubectl delete configmap "${CM_NAME}" -n "${NAMESPACE}" --ignore-not-found
}

case "${1:-}" in
    preflight) cmd_preflight ;;
    render)   cmd_render ;;
    apply)    cmd_apply ;;
    rollback) cmd_rollback ;;
    *) sed -n '2,12p' "${BASH_SOURCE[0]}"; exit 1 ;;
esac
