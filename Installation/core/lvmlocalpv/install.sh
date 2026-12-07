#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-kube-system}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
STORAGECLASS_FILE="${STORAGECLASS_FILE:-${SCRIPT_DIR}/StorageClass.yaml}"
CHART_FILE="${CHART_FILE:-}"
LVM_VG_NAME="${LVM_VG_NAME:-}"

log()  { echo "[LVM-LocalPV] $*"; }
die()  { echo "[LVM-LocalPV][ERROR] $*" >&2; exit 1; }
warn() { echo "[LVM-LocalPV][WARN] $*"; }

if [[ -z "${CHART_FILE}" ]]; then
    shopt -s nullglob
    _charts=("${SCRIPT_DIR}"/*.tgz)
    shopt -u nullglob
    [[ "${#_charts[@]}" -gt 0 ]] && CHART_FILE="${_charts[0]}"
fi

[[ -n "${CHART_FILE}" ]] || die "No chart .tgz found in ${SCRIPT_DIR}"
[[ -f "${VALUES_FILE}" ]]        || die "Missing values file: ${VALUES_FILE}"
[[ -f "${STORAGECLASS_FILE}" ]]  || die "Missing StorageClass file: ${STORAGECLASS_FILE}"
[[ -n "${LVM_VG_NAME}" ]]        || die "LVM_VG_NAME is required — set it to your LVM volume group name (run 'vgs' on the node)"

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm    >/dev/null 2>&1 || die "helm is required"

# Verify the VG is visible on at least one node
log "Checking volume group '${LVM_VG_NAME}' on cluster nodes..."
vg_found=false
while IFS= read -r node; do
    [[ -n "${node}" ]] || continue
    result="$(kubectl get node "${node}" \
        -o jsonpath='{.metadata.labels.openebs\.io/lvm-vg-'${LVM_VG_NAME}'}' 2>/dev/null || true)"
    # Label check is best-effort; proceed even if not labelled yet
    if kubectl debug node/"${node}" --image=busybox:1.36 -it --attach=false -- \
        sh -c "vgs ${LVM_VG_NAME}" >/dev/null 2>&1; then
        vg_found=true
    fi
done < <(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{end}')

if [[ "${vg_found}" == "false" ]]; then
    warn "Could not verify volume group '${LVM_VG_NAME}' on nodes (this may be a permissions limitation). Proceeding anyway."
fi

log "Installing LVM-LocalPV chart ${CHART_FILE} in namespace ${NAMESPACE}"
helm upgrade --install lvm-localpv "${CHART_FILE}" \
    -f "${VALUES_FILE}" \
    -n "${NAMESPACE}" \
    --create-namespace \
    --wait \
    --timeout 5m

# Apply StorageClass with VG name substituted.
# reclaimPolicy is immutable — delete first so the correct policy is always enforced.
TMP_SC="$(mktemp)"
cp "${STORAGECLASS_FILE}" "${TMP_SC}"
sed -i "s|{{LVM_VG_NAME}}|${LVM_VG_NAME}|g" "${TMP_SC}"
kubectl delete storageclass openebs-lvm --ignore-not-found
kubectl apply -f "${TMP_SC}"
rm -f "${TMP_SC}"

# Wait for node DaemonSet
if kubectl get daemonset lvm-localpv-node -n "${NAMESPACE}" >/dev/null 2>&1; then
    kubectl rollout status daemonset/lvm-localpv-node -n "${NAMESPACE}" --timeout=120s
elif kubectl get daemonset openebs-lvm-localpv-node -n "${NAMESPACE}" >/dev/null 2>&1; then
    kubectl rollout status daemonset/openebs-lvm-localpv-node -n "${NAMESPACE}" --timeout=120s
else
    warn "Could not find LVM-LocalPV node DaemonSet to watch rollout — check pods manually."
fi

log "LVM-LocalPV installed. StorageClass 'openebs-lvm' (default) → volume group '${LVM_VG_NAME}'."
