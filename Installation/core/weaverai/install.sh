#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAMESPACE="${PLATFORM_NAMESPACE:-platform}"
VALIDATE_ONLY="${VALIDATE_ONLY:-false}"
VALUES_FILE="${VALUES_FILE:-${SCRIPT_DIR}/values.yaml}"
HTTPROUTE_FILE="${HTTPROUTE_FILE:-${SCRIPT_DIR}/HTTPRoute.yaml}"
CHART_FILE="${CHART_FILE:-}"
INSTALL_GATEWAY="${INSTALL_GATEWAY:-false}"
# Apply platform HTTPRoutes even when the Gateway is already installed elsewhere
# (e.g. a second platform UI). Defaults to INSTALL_GATEWAY so existing callers
# keep working.
APPLY_HTTPROUTE="${APPLY_HTTPROUTE:-${INSTALL_GATEWAY}}"
INSTALL_KEYCLOAK="${INSTALL_KEYCLOAK:-false}"
KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME:-}"
KEYCLOAK_OIDC_ENV_FILE="${KEYCLOAK_OIDC_ENV_FILE:-}"
PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME:-platform.example.com}"
API_HOSTNAME="${API_HOSTNAME:-api.platform.example.com}"
ENABLE_GATEWAY_TLS="${ENABLE_GATEWAY_TLS:-false}"
GATEWAY_SCHEME="${GATEWAY_SCHEME:-}"
CLUSTER_NAME="${CLUSTER_NAME:-}"
ENABLE_DEV_MCP_AUTO_INSTALL="${ENABLE_DEV_MCP_AUTO_INSTALL:-false}"
DEV_MCP_IMAGE="${DEV_MCP_IMAGE:-}"
DEV_MCP_GITEA_ADMIN_USER="${DEV_MCP_GITEA_ADMIN_USER:-}"
DEV_MCP_GITEA_ADMIN_PASSWORD="${DEV_MCP_GITEA_ADMIN_PASSWORD:-}"
# Helm fullname prefix for Deployments/Services (weaverai-platform by default;
# a second install can set its own via values fullnameOverride).
PLATFORM_FULLNAME="${PLATFORM_FULLNAME:-}"
# Namespace-suffixed ClusterRoleBinding so a second platform install cannot
# overwrite the first install's weaverai-platform-self subjects.
SELF_CRB_NAME="weaverai-platform-self-${NAMESPACE}"

log() { echo "[WeaverAI] $*"; }
die() { echo "[WeaverAI][ERROR] $*" >&2; exit 1; }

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
[[ -f "${HTTPROUTE_FILE}" ]] || die "Missing HTTPRoute file: ${HTTPROUTE_FILE}"

if [[ -z "${GATEWAY_SCHEME}" ]]; then
    if [[ "${ENABLE_GATEWAY_TLS}" == "true" ]]; then
        GATEWAY_SCHEME="https"
    else
        GATEWAY_SCHEME="http"
    fi
fi

platform_host="${PLATFORM_HOSTNAME#http://}"
platform_host="${platform_host#https://}"
platform_host="${platform_host%%/*}"
platform_host="${platform_host%%:*}"
api_host="${API_HOSTNAME#http://}"
api_host="${api_host#https://}"
api_host="${api_host%%/*}"
api_host="${api_host%%:*}"

kc_host="${KEYCLOAK_HOSTNAME#http://}"
kc_host="${kc_host#https://}"
kc_host="${kc_host%%/*}"
kc_host="${kc_host%%:*}"

cors_origins="$(
  {
    echo "http://${platform_host}"
    echo "https://${platform_host}"
    echo "http://${api_host}"
    echo "https://${api_host}"
    # Include Keycloak origins when installing Keycloak here, or when wiring
    # OIDC against an existing shared Keycloak (KEYCLOAK_OIDC_ENV_FILE set).
    if [[ -n "${kc_host}" ]] && { [[ "${INSTALL_KEYCLOAK}" == "true" ]] || [[ -n "${KEYCLOAK_OIDC_ENV_FILE}" ]]; }; then
      echo "http://${kc_host}"
      echo "https://${kc_host}"
    fi
  } | awk 'NF && !seen[$0]++' | paste -sd',' -
)"

if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    log "Validation successful."
    exit 0
fi

command -v kubectl >/dev/null 2>&1 || die "kubectl is required"
command -v helm >/dev/null 2>&1 || die "helm is required"

kubectl get ns "${NAMESPACE}" >/dev/null 2>&1 || kubectl create ns "${NAMESPACE}"

# Create Docker Hub pull secret if docker credentials exist and secret is absent.
if [[ -f "${HOME}/.docker/config.json" ]]; then
    kubectl create secret generic dockerhub-creds \
      --from-file=.dockerconfigjson="${HOME}/.docker/config.json" \
      --type=kubernetes.io/dockerconfigjson \
      -n "${NAMESPACE}" \
      --dry-run=client -o yaml | kubectl apply -f -
fi

helm upgrade --install weaverai-platform "${CHART_FILE}" \
  -f "${VALUES_FILE}" \
  -n "${NAMESPACE}" \
  --create-namespace \
  --timeout 15m

# Apply HTTPRoutes right after the release is created (the backend/frontend
# Services already exist), so routing is configured even if a later rollout
# wait below errors out (e.g. a transient ProgressDeadlineExceeded).
# ClientSettingsPolicy is only applied when installing/owning the Gateway.
if [[ "${INSTALL_GATEWAY}" == "true" ]]; then
    # Large gallery uploads: ClientSettingsPolicy (body size/timeout) + HTTPRoute
    # request timeouts. SnippetsFilter is not used — NGF 1.5.x has no --snippets.
    CLIENT_POLICY_FILE="${CLIENT_POLICY_FILE:-${SCRIPT_DIR}/../gateway/ClientSettingsPolicy.yaml}"
    if [[ -f "${CLIENT_POLICY_FILE}" ]]; then
        kubectl apply -f "${CLIENT_POLICY_FILE}" -n "${NAMESPACE}"
    fi
fi
# Resolve workload name prefix from values fullnameOverride when unset.
if [[ -z "${PLATFORM_FULLNAME}" ]]; then
    PLATFORM_FULLNAME="$(awk -F'"' '/^[[:space:]]*fullnameOverride:/{print $2; exit}' "${VALUES_FILE}")"
    PLATFORM_FULLNAME="${PLATFORM_FULLNAME:-weaverai-platform}"
fi

if [[ "${APPLY_HTTPROUTE}" == "true" ]]; then
    TMP_ROUTE="$(mktemp)"
    cp "${HTTPROUTE_FILE}" "${TMP_ROUTE}"
    sed -i "s|{{PLATFORM_HOSTNAME}}|${PLATFORM_HOSTNAME}|g" "${TMP_ROUTE}"
    sed -i "s|{{API_HOSTNAME}}|${API_HOSTNAME}|g" "${TMP_ROUTE}"
    sed -i "s|{{PLATFORM_NAMESPACE}}|${NAMESPACE}|g" "${TMP_ROUTE}"
    sed -i "s|{{PLATFORM_FULLNAME}}|${PLATFORM_FULLNAME}|g" "${TMP_ROUTE}"
    # Namespace is embedded in the manifest (parentRefs stay on the shared
    # Gateway in platform); do not pass -n so kubectl cannot fight metadata.namespace.
    kubectl apply -f "${TMP_ROUTE}"
    rm -f "${TMP_ROUTE}"
fi

# Force-correct frontend backend URL in case packaged chart renders invalid
# values (for example `%!d(float64=9000)`), which causes API proxy 504 errors.
kubectl set env "deployment/${PLATFORM_FULLNAME}-frontend" \
  -n "${NAMESPACE}" \
  VITE_BACKEND_URL="http://${PLATFORM_FULLNAME}-backend:9000" \
  VITE_API_URL="${GATEWAY_SCHEME}://${API_HOSTNAME}" \
  VITE_ALLOWED_HOSTS="*" >/dev/null
kubectl rollout status "deployment/${PLATFORM_FULLNAME}-frontend" -n "${NAMESPACE}" --timeout=300s

# Apply feature flags from values.yaml (template doesn't render them).
backup_flag="$(awk -F'"' '/^[[:space:]]*BACKUP_FLAG:/{print $2; exit}' "${VALUES_FILE}")"
backup_flag="${backup_flag:-false}"
skills_flag="$(awk -F'"' '/^[[:space:]]*SKILLS_FLAG:/{print $2; exit}' "${VALUES_FILE}")"
skills_flag="${skills_flag:-false}"
skills_marketplace="$(awk -F'"' '/^[[:space:]]*SKILLS_MARKETPLACE_ENABLED:/{print $2; exit}' "${VALUES_FILE}")"
skills_marketplace="${skills_marketplace:-true}"
assistant_flag="$(awk -F'"' '/^[[:space:]]*ASSISTANT_FLAG:/{print $2; exit}' "${VALUES_FILE}")"
assistant_flag="${assistant_flag:-false}"
apppilot_flag="$(awk -F'"' '/^[[:space:]]*APPPILOT_FLAG:/{print $2; exit}' "${VALUES_FILE}")"
apppilot_flag="${apppilot_flag:-false}"
keycloak_password_login_enabled="$(awk -F'"' '/^[[:space:]]*KEYCLOAK_PASSWORD_LOGIN_ENABLED:/{print $2; exit}' "${VALUES_FILE}")"
keycloak_password_login_enabled="${keycloak_password_login_enabled:-false}"
enable_common_bs_auto_install="$(awk -F'"' '/^[[:space:]]*ENABLE_COMMON_BS_AUTO_INSTALL:/{print $2; exit}' "${VALUES_FILE}")"
enable_common_bs_auto_install="${enable_common_bs_auto_install:-false}"
enable_dev_mcp="$(awk -F'"' '/^[[:space:]]*ENABLE_DEV_MCP:/{print $2; exit}' "${VALUES_FILE}")"
enable_dev_mcp="${enable_dev_mcp:-true}"
enable_dev_mcp_auto_install="$(awk -F'"' '/^[[:space:]]*ENABLE_DEV_MCP_AUTO_INSTALL:/{print $2; exit}' "${VALUES_FILE}")"
enable_dev_mcp_auto_install="${enable_dev_mcp_auto_install:-true}"
dev_mcp_image="$(awk -F'"' '/^[[:space:]]*DEV_MCP_IMAGE:/{print $2; exit}' "${VALUES_FILE}")"
dev_mcp_gitea_url="$(awk -F'"' '/^[[:space:]]*DEV_MCP_GITEA_URL:/{print $2; exit}' "${VALUES_FILE}")"
dev_mcp_gitea_admin_user="$(awk -F'"' '/^[[:space:]]*DEV_MCP_GITEA_ADMIN_USER:/{print $2; exit}' "${VALUES_FILE}")"
dev_mcp_gitea_admin_password="$(awk -F'"' '/^[[:space:]]*DEV_MCP_GITEA_ADMIN_PASSWORD:/{print $2; exit}' "${VALUES_FILE}")"
default_namespace="$(awk -F'"' '/^[[:space:]]*DEFAULT_NAMESPACE:/{print $2; exit}' "${VALUES_FILE}")"
default_namespace="${default_namespace:-platform}"

# Base domain for dev-mcp-created apps' default hostnames (strip PLATFORM_HOSTNAME's
# first label, e.g. "weaverai.platform.example.com" -> "platform.example.com").
platform_base_domain="${PLATFORM_HOSTNAME#*.}"

# Provision an in-cluster cluster-admin token so the backend auto-connects to
# the cluster it runs in (skips the manual ClusterWizard). The backend reads
# CLUSTER_NAME/CLUSTER_API_URL/CLUSTER_TOKEN on startup. Non-fatal: if anything
# fails the wizard stays available as a fallback.
cluster_token=""
log "Provisioning self-management ServiceAccount token..."
if kubectl apply -f - >/dev/null <<EOF
apiVersion: v1
kind: ServiceAccount
metadata:
  name: weaverai-platform-self
  namespace: ${NAMESPACE}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: ${SELF_CRB_NAME}
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: cluster-admin
subjects:
- kind: ServiceAccount
  name: weaverai-platform-self
  namespace: ${NAMESPACE}
---
apiVersion: v1
kind: Secret
metadata:
  name: weaverai-platform-self-token
  namespace: ${NAMESPACE}
  annotations:
    kubernetes.io/service-account.name: weaverai-platform-self
type: kubernetes.io/service-account-token
EOF
then
    # Token controller populates the secret asynchronously; poll briefly.
    for _ in $(seq 1 30); do
        cluster_token="$(kubectl get secret weaverai-platform-self-token -n "${NAMESPACE}" \
            -o jsonpath='{.data.token}' 2>/dev/null | base64 -d 2>/dev/null || true)"
        [[ -n "${cluster_token}" ]] && break
        sleep 1
    done
fi
if [[ -z "${cluster_token}" ]]; then
    log "[WARN] Could not obtain self-management token; cluster auto-connect skipped (wizard remains available)."
fi

# Enforce backend CORS from user-provided hostnames so each client domain works,
# and inject cluster auto-connect credentials when available.
backend_env=(
    CORS_ORIGINS="${cors_origins}"
    BACKUP_FLAG="${backup_flag}"
    PLATFORM_BASE_DOMAIN="${platform_base_domain}"
    SKILLS_FLAG="${skills_flag}"
    SKILLS_MARKETPLACE_ENABLED="${skills_marketplace}"
    ASSISTANT_FLAG="${assistant_flag}"
    APPPILOT_FLAG="${apppilot_flag}"
    KEYCLOAK_PASSWORD_LOGIN_ENABLED="${keycloak_password_login_enabled}"
    ENABLE_COMMON_BS_AUTO_INSTALL="${enable_common_bs_auto_install}"
    DEFAULT_NAMESPACE="${default_namespace}"
    ENABLE_DEV_MCP="${enable_dev_mcp}"
    ENABLE_DEV_MCP_AUTO_INSTALL="${enable_dev_mcp_auto_install}"
    DEV_MCP_IMAGE="${dev_mcp_image}"
    DEV_MCP_GITEA_URL="${dev_mcp_gitea_url}"
    DEV_MCP_GITEA_ADMIN_USER="${dev_mcp_gitea_admin_user}"
    DEV_MCP_GITEA_ADMIN_PASSWORD="${dev_mcp_gitea_admin_password}"
    # The Open WebUI skills tool calls this URL back; it must resolve from the
    # Open WebUI pod, so it is the in-cluster Service, not the public hostname.
    PLATFORM_INTERNAL_URL="http://${PLATFORM_FULLNAME}-backend.${NAMESPACE}.svc:9000"
)
# Auto-bootstrap the built-in dev-mcp MCP Store entry from the bundled registry image.
# Opt-in (ENABLE_DEV_MCP_AUTO_INSTALL=true + DEV_MCP_IMAGE set) so installs that don't
# ship the dev-mcp image are untouched. Gitea admin creds are optional but required for
# dev-mcp to mint per-session Gitea PATs later.
if [[ "${ENABLE_DEV_MCP_AUTO_INSTALL:-false}" == "true" && -n "${DEV_MCP_IMAGE:-}" ]]; then
    backend_env+=(ENABLE_DEV_MCP_AUTO_INSTALL="true" DEV_MCP_IMAGE="${DEV_MCP_IMAGE}")
    [[ -n "${DEV_MCP_GITEA_ADMIN_USER:-}" ]] && backend_env+=(DEV_MCP_GITEA_ADMIN_USER="${DEV_MCP_GITEA_ADMIN_USER}")
    [[ -n "${DEV_MCP_GITEA_ADMIN_PASSWORD:-}" ]] && backend_env+=(DEV_MCP_GITEA_ADMIN_PASSWORD="${DEV_MCP_GITEA_ADMIN_PASSWORD}")
fi
if [[ -n "${cluster_token}" ]]; then
    backend_env+=(CLUSTER_NAME="weaverai" CLUSTER_API_URL="https://kubernetes.default.svc" CLUSTER_TOKEN="${cluster_token}")
fi
kubectl set env "deployment/${PLATFORM_FULLNAME}-backend" \
  -n "${NAMESPACE}" \
  "${backend_env[@]}" >/dev/null

# Configure (or clear) Keycloak OIDC on the backend depending on install mode.
# When INSTALL_KEYCLOAK=false but KEYCLOAK_OIDC_ENV_FILE is set, wire OIDC to an
# *existing* shared Keycloak — never wipe KEYCLOAK_* in that case.
configure_oidc_script="${SCRIPT_DIR}/../keycloak/configure-weaverai-oidc.sh"
if [[ "${INSTALL_KEYCLOAK}" == "true" ]]; then
    [[ -f "${configure_oidc_script}" ]] || die "Missing ${configure_oidc_script}"
    [[ -n "${KEYCLOAK_OIDC_ENV_FILE}" ]] || die "KEYCLOAK_OIDC_ENV_FILE is required when INSTALL_KEYCLOAK=true"
    PLATFORM_NAMESPACE="${NAMESPACE}" \
    KEYCLOAK_OIDC_ENV_FILE="${KEYCLOAK_OIDC_ENV_FILE}" \
    PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME}" \
    API_HOSTNAME="${API_HOSTNAME}" \
    KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME}" \
    GATEWAY_SCHEME="${GATEWAY_SCHEME}" \
    BACKEND_DEPLOYMENT="${PLATFORM_FULLNAME}-backend" \
    bash "${configure_oidc_script}"
elif [[ -n "${KEYCLOAK_OIDC_ENV_FILE}" ]]; then
    [[ -f "${configure_oidc_script}" ]] || die "Missing ${configure_oidc_script}"
    [[ -f "${KEYCLOAK_OIDC_ENV_FILE}" ]] || die "Keycloak OIDC env file missing: ${KEYCLOAK_OIDC_ENV_FILE}"
    log "Configuring OIDC against existing Keycloak (INSTALL_KEYCLOAK=false, env file provided)..."
    PLATFORM_NAMESPACE="${NAMESPACE}" \
    KEYCLOAK_OIDC_ENV_FILE="${KEYCLOAK_OIDC_ENV_FILE}" \
    PLATFORM_HOSTNAME="${PLATFORM_HOSTNAME}" \
    API_HOSTNAME="${API_HOSTNAME}" \
    KEYCLOAK_HOSTNAME="${KEYCLOAK_HOSTNAME}" \
    GATEWAY_SCHEME="${GATEWAY_SCHEME}" \
    BACKEND_DEPLOYMENT="${PLATFORM_FULLNAME}-backend" \
    bash "${configure_oidc_script}"
else
    kubectl set env "deployment/${PLATFORM_FULLNAME}-backend" -n "${NAMESPACE}" \
      KEYCLOAK_ISSUER_URL- \
      KEYCLOAK_INTERNAL_ISSUER_URL- \
      KEYCLOAK_CLIENT_ID- \
      KEYCLOAK_CLIENT_SECRET- \
      KEYCLOAK_ADMIN_SVC_SECRET- \
      OIDC_REDIRECT_URI- \
      SESSION_SECRET_KEY- 2>/dev/null || true
fi

kubectl rollout status "deployment/${PLATFORM_FULLNAME}-backend" -n "${NAMESPACE}" --timeout=300s

# Optional: deny user/agent deletes of core platform resources, Helm releases, PVCs.
# Set PROTECT_PLATFORM=false to skip (e.g. teardown labs).
if [[ "${PROTECT_PLATFORM:-true}" == "true" ]]; then
    protect_script="$(cd "${SCRIPT_DIR}/.." && pwd)/protect-platform/install.sh"
    if [[ -f "${protect_script}" ]]; then
        log "Installing protect-platform RBAC + deny-delete admission policy..."
        if ! bash "${protect_script}"; then
            log "WARN: protect-platform install failed (non-fatal). Re-run: bash Installation/core/protect-platform/install.sh"
        fi
    else
        log "WARN: protect-platform install.sh missing at ${protect_script}"
    fi
fi

log "Installation complete."
