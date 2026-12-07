#!/usr/bin/env bash
# Install protect-platform: agent no-delete ClusterRole + ValidatingAdmissionPolicy
# that blocks deletes of core Helm releases, labeled PVCs, and labeled resources.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFESTS="${SCRIPT_DIR}/manifests"

log() { echo "[protect-platform] $*"; }
die() { echo "[protect-platform][ERROR] $*" >&2; exit 1; }

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"

# ValidatingAdmissionPolicy is GA in 1.30; warn but still apply RBAC on older clusters.
minor="$(kubectl version -o json 2>/dev/null | sed -n 's/.*"minor": "\([0-9]*\).*/\1/p' | head -n1 || true)"
if [[ -n "${minor}" && "${minor}" -lt 28 ]]; then
  die "Kubernetes 1.28+ required for ValidatingAdmissionPolicy (got minor=${minor})"
fi

log "Applying agent RBAC (weaverai-agent-no-delete)..."
kubectl apply -f "${MANIFESTS}/agent-rbac.yaml"

# Break-glass SA in every platform plane namespace that exists; rebuild CRB subjects.
breakglass_subjects=()
for ns in platform; do
  if kubectl get ns "${ns}" >/dev/null 2>&1; then
    kubectl apply -f - <<EOF
apiVersion: v1
kind: ServiceAccount
metadata:
  name: weaverai-breakglass
  namespace: ${ns}
  labels:
    app.kubernetes.io/name: protect-platform
    app.kubernetes.io/part-of: weaverai-platform
EOF
    breakglass_subjects+=("  - kind: ServiceAccount
    name: weaverai-breakglass
    namespace: ${ns}")
    log "break-glass ServiceAccount ready in ${ns}"
  fi
done

if [[ "${#breakglass_subjects[@]}" -gt 0 ]]; then
  {
    cat <<EOF
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: weaverai-protect-breakglass
  labels:
    app.kubernetes.io/name: protect-platform
    app.kubernetes.io/part-of: weaverai-platform
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: cluster-admin
subjects:
EOF
    printf '%s\n' "${breakglass_subjects[@]}"
  } | kubectl apply -f -
fi

log "Applying ValidatingAdmissionPolicy (deny-delete)..."
if ! kubectl apply -f "${MANIFESTS}/deny-delete-policy.yaml"; then
  die "Failed to apply ValidatingAdmissionPolicy — is admissionregistration.k8s.io/v1 available?"
fi

log "Labeling core platform resources..."
bash "${SCRIPT_DIR}/label-core-resources.sh"

log "Installed. Agents/users cannot delete protected resources, core Helm releases, or labeled PVCs."
log "Bind limited subjects with ClusterRole weaverai-agent-no-delete."
log "Break-glass: kubectl -n platform delete ... --as=system:serviceaccount:platform:weaverai-breakglass"
