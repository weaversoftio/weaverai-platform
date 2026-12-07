#!/usr/bin/env bash
# Label core platform Deployments/Services/PVCs so ValidatingAdmissionPolicy
# weaverai-deny-delete-protected blocks user/agent deletes.
set -euo pipefail

PROTECTED_LABEL="weaverai.io/protected=true"
NAMESPACES=("platform")

log() { echo "[protect-platform] $*"; }

label_if_exists() {
  local kind="$1" ns="$2" name="$3"
  if kubectl get "${kind}" "${name}" -n "${ns}" >/dev/null 2>&1; then
    kubectl label "${kind}" "${name}" -n "${ns}" "${PROTECTED_LABEL}" --overwrite
    log "labeled ${ns}/${kind}/${name}"
  fi
}

label_ns_if_exists() {
  local ns="$1"
  if kubectl get ns "${ns}" >/dev/null 2>&1; then
    kubectl label ns "${ns}" "${PROTECTED_LABEL}" --overwrite
    log "labeled namespace/${ns}"
  fi
}

label_helm_pvcs() {
  local ns="$1"
  local pvc rel
  for pvc in $(kubectl get pvc -n "${ns}" -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}' 2>/dev/null || true); do
    [[ -z "${pvc}" ]] && continue
    rel="$(kubectl get pvc "${pvc}" -n "${ns}" -o jsonpath='{.metadata.annotations.meta\.helm\.sh/release-name}' 2>/dev/null || true)"
    case "${rel}" in
      weaverai-platform|keycloak)
        kubectl label pvc "${pvc}" -n "${ns}" "${PROTECTED_LABEL}" --overwrite
        log "labeled ${ns}/pvc/${pvc} (helm ${rel})"
        ;;
    esac
  done
}

for ns in "${NAMESPACES[@]}"; do
  kubectl get ns "${ns}" >/dev/null 2>&1 || continue
  label_ns_if_exists "${ns}"

  for deploy in weaverai-platform-backend weaverai-platform-frontend \
                keycloak keycloak-operator; do
    label_if_exists deploy "${ns}" "${deploy}"
  done

  for pvc in weaverai-platform-backend weaverai-platform-backend-data \
             open-terminal-orchestrator-data; do
    label_if_exists pvc "${ns}" "${pvc}"
  done

  label_helm_pvcs "${ns}"
done

for ns in metallb-system mayastor openebs gateway-system; do
  label_ns_if_exists "${ns}"
done

log "Core resource labeling complete."
