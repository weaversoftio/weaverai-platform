#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
POOL_FILE="${POOL_FILE:-${SCRIPT_DIR}/IPAddressPool.yaml}"
CHART_FILE="${CHART_FILE:-}"
METALLB_IP_RANGE="${METALLB_IP_RANGE:-}"
METALLB_INTERFACE="${METALLB_INTERFACE:-}"
METALLB_IP_MODE="${METALLB_IP_MODE:-range}"
METALLB_IP_LIST="${METALLB_IP_LIST:-}"

log() { echo "[MetalLB] $*"; }
die() { echo "[MetalLB][ERROR] $*" >&2; exit 1; }

if [[ -z "${CHART_FILE}" ]]; then
    shopt -s nullglob
    _charts=("${SCRIPT_DIR}"/*.tgz)
    shopt -u nullglob
    if [[ "${#_charts[@]}" -gt 0 ]]; then
        CHART_FILE="${_charts[0]}"
    fi
fi

[[ -n "${CHART_FILE}" ]] || die "No chart .tgz found in ${SCRIPT_DIR}"
[[ -f "${VALUES_FILE}" ]] || die "Missing values file: ${VALUES_FILE}"
[[ -f "${POOL_FILE}" ]] || die "Missing pool file: ${POOL_FILE}"

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm >/dev/null 2>&1 || die "helm is required"

kubectl get ns "${NAMESPACE}" >/dev/null 2>&1 || kubectl create ns "${NAMESPACE}"

log "Installing chart ${CHART_FILE}"
helm upgrade --install metallb "${CHART_FILE}" \
  -f "${VALUES_FILE}" \
  -n "${NAMESPACE}" \
  --create-namespace \
  --wait \
  --timeout 10m

# The controller serves MetalLB's validating webhook. Without waiting for it the
# IPAddressPool/L2Advertisement apply below races the webhook (connection refused).
kubectl rollout status deployment/metallb-controller -n "${NAMESPACE}" --timeout=300s
log "Waiting for MetalLB webhook endpoints..."
for _i in $(seq 1 60); do
    [[ -n "$(kubectl get endpoints metallb-webhook-service -n "${NAMESPACE}" -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null)" ]] && break
    sleep 2
done

TMP_POOL="$(mktemp)"
cp "${POOL_FILE}" "${TMP_POOL}"

# Build addresses YAML block (4-space-indented list items for IPAddressPool.spec.addresses)
_addresses_block=""
if [[ "${METALLB_IP_MODE}" == "set" && -n "${METALLB_IP_LIST}" ]]; then
    IFS=',' read -ra _ips <<< "${METALLB_IP_LIST}"
    for _ip in "${_ips[@]}"; do
        _ip="${_ip//[[:space:]]/}"
        [[ -n "${_ip}" ]] || continue
        _addresses_block+="    - ${_ip}"$'\n'
    done
    _addresses_block="${_addresses_block%$'\n'}"
elif [[ -n "${METALLB_IP_RANGE}" ]]; then
    _addresses_block="    - ${METALLB_IP_RANGE}"
fi

if [[ -n "${_addresses_block}" ]]; then
    _addr_tmp="$(mktemp)"
    printf '%s' "${_addresses_block}" > "${_addr_tmp}"
    python3 -c "
content = open('${TMP_POOL}').read()
addresses = open('${_addr_tmp}').read()
open('${TMP_POOL}', 'w').write(content.replace('{{METALLB_ADDRESSES}}', addresses))
"
    rm -f "${_addr_tmp}"
fi
if [[ -n "${METALLB_INTERFACE}" ]]; then
    sed -i "s|{{METALLB_INTERFACE}}|${METALLB_INTERFACE}|g" "${TMP_POOL}"
else
    # No interface specified: remove the interfaces stanza so MetalLB uses all interfaces.
    sed -i '/^  interfaces:/,/^    - {{METALLB_INTERFACE}}/d' "${TMP_POOL}"
fi
log "Applying MetalLB address pool..."
for _i in $(seq 1 30); do
    kubectl apply -f "${TMP_POOL}" -n "${NAMESPACE}" && break
    log "Webhook not ready, retrying pool apply (${_i}/30)..."
    sleep 3
done
rm -f "${TMP_POOL}"

# On single-node control-plane clusters Kubernetes auto-labels the node with
# node.kubernetes.io/exclude-from-external-load-balancers, which prevents
# kube-proxy / Cilium eBPF from setting up DNAT rules for LoadBalancer services.
# Remove the label from all nodes so the MetalLB VIP is reachable externally.
log "Removing exclude-from-external-load-balancers label from all nodes (required for single-node control-plane)..."
kubectl get nodes -o name 2>/dev/null | while read -r node; do
    kubectl label "${node}" node.kubernetes.io/exclude-from-external-load-balancers- --overwrite 2>/dev/null || true
done

log "Installation complete."
